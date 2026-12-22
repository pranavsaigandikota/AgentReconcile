"""Shadow-mode analysis: what a commit gate would have held, computed from traces after the fact.

Trace rows (JSONL):
  {"type": "step", "run", "id", "kind": "read"|"model"|"write", "at", "after": [...],
   "resource"?, "version"?, "tokens"?, "latency_ms"?, "tool_call_id"?}
  {"type": "observe", "resource", "version", "at", "source"?}

A read's T0 is its recorded version. A write's T1 for each read is the latest observation of that
resource at or after the read and no later than the write (plus a probe window for resources other
than the write target, whose later observations would include the write's own effect).
"""

import json
from bisect import bisect_right
from collections.abc import Iterable
from math import fsum, isfinite
from pathlib import Path

from .graph import Graph
from .model import Node, Observation

SCHEMA = "korson.shadow-report/1"
KINDS = {"read", "model", "write"}


def load_trace(path: str | Path) -> list[dict]:
    rows = []
    with Path(path).open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as error:
                    raise ValueError(f"Trace line {number} is not JSON") from error
    return rows


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
        raise ValueError(f"Trace field {name} must be a nonnegative number")
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError(f"Trace field {name} must be a nonempty string")
    return value


def _parse(events: Iterable[dict]) -> tuple[dict[str, dict[str, dict]], dict[str, list[tuple[float, str]]]]:
    runs: dict[str, dict[str, dict]] = {}
    observed: dict[str, list[tuple[float, str]]] = {}
    for row in events:
        if not isinstance(row, dict) or row.get("type") not in {"step", "observe"}:
            raise ValueError("Trace rows must be step or observe objects")
        if row["type"] == "observe":
            version = row.get("version")
            if version is not None:
                observed.setdefault(_text(row.get("resource"), "resource"), []).append(
                    (_number(row.get("at"), "at"), _text(version, "version")))
            continue
        run, step_id = _text(row.get("run"), "run"), _text(row.get("id"), "id")
        kind = row.get("kind")
        after = row.get("after", [])
        if kind not in KINDS or not isinstance(after, list):
            raise ValueError("Trace step needs a known kind and a list of predecessors")
        step = {
            "id": step_id, "kind": kind, "at": _number(row.get("at"), "at"),
            "after": tuple(_text(item, "after") for item in after),
            "tokens": None if row.get("tokens") is None else _number(row["tokens"], "tokens"),
            "latency_ms": None if row.get("latency_ms") is None else _number(row["latency_ms"], "latency_ms"),
            "tool_call_id": row.get("tool_call_id"),
        }
        if kind in {"read", "write"}:
            step["resource"] = _text(row.get("resource"), "resource")
        if kind == "read":
            version = row.get("version")
            step["version"] = None if version is None else _text(version, "version")
        steps = runs.setdefault(run, {})
        if step_id in steps:
            raise ValueError(f"Duplicate step {step_id} in run {run}")
        steps[step_id] = step
    for run, steps in runs.items():
        for step in steps.values():
            if not set(step["after"]) <= steps.keys():
                raise ValueError(f"Step {step['id']} in run {run} depends on an unknown step")
    for items in observed.values():
        items.sort()
    return runs, observed


def _closure(steps: dict[str, dict], root: str) -> list[dict]:
    seen, stack = set(), [root]
    while stack:
        current = stack.pop()
        if current not in seen:
            seen.add(current)
            stack.extend(steps[current]["after"])
    return sorted((steps[item] for item in seen), key=lambda step: (step["at"], step["id"]))


def _t1(observed: list[tuple[float, str]], start: float, end: float) -> str | None:
    index = bisect_right(observed, (end, "\U0010ffff"))
    latest = observed[index - 1] if index else None
    return latest[1] if latest and latest[0] >= start else None


def analyze(events: Iterable[dict], *, probe_window_s: float = 2.0) -> dict:
    runs, observed = _parse(events)
    counts = {"total": 0, "clean": 0, "stale": 0, "abstain": 0, "unverified": 0}
    races, abstentions, unverified = [], [], []
    full_tokens, selective_tokens, full_latency, selective_latency = [], [], [], []
    reads = versioned = 0
    for run in sorted(runs):
        steps = runs[run]
        for step in steps.values():
            if step["kind"] == "read":
                reads += 1
                versioned += step["version"] is not None
        writes = sorted((step for step in steps.values() if step["kind"] == "write"),
                        key=lambda step: (step["at"], step["id"]))
        for write in writes:
            counts["total"] += 1
            closure = _closure(steps, write["id"])
            inputs = [step for step in closure if step["kind"] == "read"]
            missing = sorted({step["resource"] for step in inputs if step["version"] is None})
            if missing:
                counts["abstain"] += 1
                abstentions.append({"run": run, "write": write["id"], "target": write["resource"],
                                    "unversioned": missing})
                continue
            delta, blind = {}, set()
            for read in inputs:
                window = 0 if read["resource"] == write["resource"] else probe_window_s
                current = _t1(observed.get(read["resource"], []), read["at"], write["at"] + window)
                if current is None:
                    blind.add(read["resource"])
                elif current != read["version"]:
                    delta[read["resource"]] = {"t0": read["version"], "t1": current}
            if not delta:
                kind = "unverified" if blind else "clean"
                counts[kind] += 1
                if blind:
                    unverified.append({"run": run, "write": write["id"], "unobserved": sorted(blind)})
                continue
            counts["stale"] += 1
            graph = Graph.build((Node(step["id"], step["after"], (Observation(step["resource"], step["version"]),)
                                      if step["kind"] == "read" else (), step["tool_call_id"])
                                 for step in closure), ())
            dirty, reused, _ = graph.impact(set(delta))
            by_id = {step["id"]: step for step in closure}
            for field, full, selective in (("tokens", full_tokens, selective_tokens),
                                           ("latency_ms", full_latency, selective_latency)):
                values = [step[field] for step in closure]
                full.append(None if None in values else fsum(values))
                selective.append(None if None in values else fsum(by_id[item][field] for item in dirty))
            races.append({
                "run": run, "write": write["id"], "tool_call_id": write["tool_call_id"],
                "target": write["resource"], "changed": sorted(delta),
                "delta": delta, "invalidated_tool_call_ids": list(graph.tool_calls(set(delta))),
                "dirty": list(dirty), "reused": list(reused), "unobserved": sorted(blind),
            })
    savings = {"repairs": len(races)}
    for unit, full, selective in (("tokens", full_tokens, selective_tokens),
                                  ("latency_ms", full_latency, selective_latency)):
        # One race without recorded costs makes the total unknown rather than understated.
        known = None not in full
        total_full, total_selective = (fsum(full), fsum(selective)) if known else (None, None)
        saved_key = "tokens_saved" if unit == "tokens" else "latency_saved_ms"
        savings.update({
            f"full_rerun_{unit}": _whole(total_full), f"selective_{unit}": _whole(total_selective),
            saved_key: _whole(total_full - total_selective) if known else None,
        })
    return {
        "schema": SCHEMA, "probe_window_s": probe_window_s, "runs": len(runs), "writes": counts,
        "races": races, "abstentions": abstentions, "unverified": unverified, "savings": savings,
        "coverage": {"reads": reads, "versioned_reads": versioned, "observed_resources": len(observed)},
    }


def _whole(value: float | None) -> int | float | None:
    if value is None:
        return None
    return int(value) if float(value).is_integer() else round(value, 3)


def _cell(value: float | None) -> str:
    return "not measured" if value is None else str(value)


def render_markdown(report: dict) -> str:
    writes, savings, coverage = report["writes"], report["savings"], report["coverage"]
    lines = [
        "# Pilot Drift & Savings Report",
        "",
        ("Shadow mode forwarded every request. The figures are what a commit gate would have decided, "
        "computed from the recorded trace; nothing was blocked."),
        "",
        "| Write outcome at commit time | Count |",
        "| --- | ---: |",
        f"| Writes observed | {writes['total']} |",
        f"| Fresh: every read confirmed unchanged | {writes['clean']} |",
        f"| Stale: would have been held with `REPAIR_REQUIRED` | {writes['stale']} |",
        f"| Unversioned read: would have escalated with `ABSTAIN` | {writes['abstain']} |",
        f"| Unverified: no observation between read and write | {writes['unverified']} |",
        "",
        "## Races",
        "",
    ]
    if not report["races"]:
        lines.append("No stale writes in this trace.")
    for race in report["races"]:
        changes = ", ".join(f"`{name}` {item['t0']} → {item['t1']}" for name, item in race["delta"].items())
        calls = ", ".join(f"`{item}`" for item in race["invalidated_tool_call_ids"]) or "none recorded"
        lines.append(f"- Run `{race['run']}`, write `{race['tool_call_id'] or race['write']}` on `{race['target']}`: "
                     f"{changes} after it was "
                     f"read. Invalidated tool calls: {calls}. Repair recomputes {len(race['dirty'])} steps and reuses "
                     f"{len(race['reused'])}.")
    lines += [
        "",
        "## Selective repair compared with a full rerun",
        "",
        "Counterfactual: recorded step costs of the dirty branch against every step that led to the write.",
        "",
        "| Work for the repairs | Full rerun | Selective repair | Saved |",
        "| --- | ---: | ---: | ---: |",
        (f"| Tokens | {_cell(savings['full_rerun_tokens'])} | {_cell(savings['selective_tokens'])} "
        f"| {_cell(savings['tokens_saved'])} |"),
        (f"| Summed step latency (ms) | {_cell(savings['full_rerun_latency_ms'])} "
        f"| {_cell(savings['selective_latency_ms'])} | {_cell(savings['latency_saved_ms'])} |"),
        "",
        "## Coverage and limits",
        "",
        "- A proxy sees tool traffic, not model calls. Token savings need a trace that records model steps.",
        (f"- {coverage['versioned_reads']} of {coverage['reads']} reads carried a version; "
        f"{coverage['observed_resources']} resources had observations."),
        ("- A write is only called stale when an observation shows the change. Unobserved changes are reported "
        "as unverified, not as fresh."),
        "- Summed latency assumes steps ran one after another; parallel steps would lower both columns.",
    ]
    return "\n".join(lines) + "\n"


def synthetic_incident_trace() -> list[dict]:
    """A fictional checkout incident: one rollback races a hotfix, one run is clean, one cannot be versioned."""

    def step(run, id, kind, at, *, after=(), resource=None, version=None, tokens=0, latency_ms=0, call=None):
        row = {"type": "step", "run": run, "id": id, "kind": kind, "at": at, "after": list(after),
               "tokens": tokens, "latency_ms": latency_ms}
        if resource:
            row["resource"] = resource
        if kind == "read":
            row["version"] = version
        if call:
            row["tool_call_id"] = call
        return row

    def observe(resource, version, at):
        return {"type": "observe", "resource": resource, "version": version, "at": at, "source": "synthetic"}

    race, clean, unversioned = "incident-checkout-1", "incident-checkout-2", "incident-checkout-3"
    return [
        step(race, "deploy", "read", 10.0, resource="deploy/checkout", version='"r42"', tokens=420,
             latency_ms=180, call="toolu_deploy"),
        step(race, "errors", "read", 10.4, resource="metrics/checkout-5xx", version='"m17"', tokens=650,
             latency_ms=240, call="toolu_errors"),
        step(race, "changes", "read", 10.9, resource="changes/checkout", version='"c9"', tokens=900,
             latency_ms=310, call="toolu_changes"),
        step(race, "runbook", "read", 11.3, resource="runbook/rollback", version='"b3"', tokens=1200,
             latency_ms=150, call="toolu_runbook"),
        step(race, "triage", "model", 15.0, after=("deploy", "errors", "changes"), tokens=2600, latency_ms=3400),
        step(race, "plan", "model", 18.2, after=("triage", "runbook"), tokens=1900, latency_ms=2600),
        step(race, "rollback", "write", 18.6, after=("plan",), resource="deploy/checkout", tokens=60,
             latency_ms=220, call="toolu_rollback"),
        observe("metrics/checkout-5xx", '"m16"', 9.0),
        observe("metrics/checkout-5xx", '"m18"', 14.1),
        observe("deploy/checkout", '"r42"', 18.4),
        observe("changes/checkout", '"c9"', 18.5),
        observe("runbook/rollback", '"b3"', 18.5),
        step(clean, "deploy", "read", 40.0, resource="deploy/search", version='"s7"', tokens=400, latency_ms=170),
        step(clean, "plan", "model", 43.0, after=("deploy",), tokens=1500, latency_ms=2100),
        step(clean, "scale", "write", 43.5, after=("plan",), resource="deploy/search", tokens=50, latency_ms=200),
        observe("deploy/search", '"s7"', 43.4),
        step(unversioned, "thread", "read", 60.0, resource="chat/incident-thread", version=None, tokens=800),
        step(unversioned, "plan", "model", 62.0, after=("thread",), tokens=1200, latency_ms=1800),
        step(unversioned, "page", "write", 62.4, after=("plan",), resource="oncall/page", tokens=40),
    ]
