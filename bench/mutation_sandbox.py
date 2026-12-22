"""Deterministic mutation sandbox: eight commit policies under scripted drift.

Every cost is a fixed simulation parameter, not a measurement of a model, API or cluster. An oracle
that sees the true world version at the instant a write applies decides whether it was stale.
Baselines named after published systems are approximations of their commit behavior, not
reimplementations.

    python -m bench.mutation_sandbox --trials 200 --out bench/results/mutation-sandbox
"""

import argparse
import json
import random
from dataclasses import dataclass
from math import fsum
from pathlib import Path

from korson.graph import Graph
from korson.model import Node, Observation

from bench.mutation_metrics import (
    MutationObservation,
    TaskOutcome,
    drift_adjusted_goodput,
    mutation_counts,
    paired_work_savings,
)


@dataclass(frozen=True)
class Step:
    id: str
    tokens: int
    latency_ms: float
    after: tuple[str, ...] = ()
    resource: str | None = None


# An incident rollback: the plan reads deployment, health and metrics; a changelog summary is a side branch.
STEPS = (
    Step("read_deploy", 200, 300, resource="deploy"),
    Step("read_health", 150, 250, resource="health"),
    Step("read_metrics", 300, 400, resource="metrics"),
    Step("read_changelog", 400, 500, resource="changelog"),
    Step("summary", 800, 1500, ("read_changelog",)),
    Step("plan", 3000, 4000, ("read_deploy", "read_health", "read_metrics")),
)
ALL = tuple(step.id for step in STEPS)
READS = tuple(step.id for step in STEPS if step.resource)
DECISION_READS = ("read_deploy", "read_health", "read_metrics")
TARGET_READ = "read_deploy"
RESOURCE = {step.id: step.resource for step in STEPS if step.resource}
WRITE_TOKENS, WRITE_MS = 50, 100
PROBE_MS, DISPATCH_MS, MAX_REPAIRS, TTL_MS = 20, 5, 2, 30_000

POLICIES = {
    "no_validation": "Apply whatever the plan decided.",
    "ttl": f"Re-read and re-plan when any decision read is older than {TTL_MS // 1000} s; no commit check.",
    "naive_occ": "If-Match on the write target only; on 412 rerun everything.",
    "full_rerun": "Check every read's version at commit; on any change rerun everything; If-Match on the target.",
    "concord_refresh": "Re-read every observation at commit; on any change re-plan all model steps.",
    "validated_replay": "Check every recorded read; replay steps downstream of any change; no apply precondition.",
    "selective_proxy": "Check decision reads; repair only the dirty branch; If-Match on the target (proxy tier).",
    "selective_transactional": "As selective_proxy, plus every decision read re-checked atomically at apply.",
}


@dataclass(frozen=True)
class Scenario:
    name: str
    summary: str
    drift: str | None = None
    late: str | None = None
    churn: str | None = None
    plan_ms: float = 4000
    deadline_ms: float = 20_000


SCENARIOS = {scenario.name: scenario for scenario in (
    Scenario("no_drift", "Nothing changes."),
    Scenario("irrelevant_drift", "The changelog, outside the decision, changes once.", drift="changelog"),
    Scenario("target_drift", "The deployment being rolled back changes once.", drift="deploy"),
    Scenario("dependency_drift", "Service health, read by the plan, changes once.", drift="health"),
    Scenario("late_dependency_drift", "Health changes after the commit check and before dispatch.", late="health"),
    Scenario("churn", "Health keeps changing, on average every 3 s.", churn="health"),
    Scenario("slow_quiet", "A 90 s approval wait inside planning; nothing changes.", plan_ms=90_000,
             deadline_ms=200_000),
    Scenario("slow_drift", "A 90 s approval wait; health changes once.", drift="health", plan_ms=90_000,
             deadline_ms=200_000),
)}


def _latency(scenario: Scenario, step: Step) -> float:
    return scenario.plan_ms if step.id == "plan" else step.latency_ms


class World:
    def __init__(self, scenario: Scenario, seed: int):
        rng = random.Random(f"{scenario.name}:{seed}")
        self.changes: dict[str, list[float]] = {resource: [] for resource in RESOURCE.values()}
        horizon = fsum(_latency(scenario, step) for step in STEPS)
        if scenario.drift:
            self.changes[scenario.drift].append(rng.uniform(0, horizon))
        if scenario.churn:
            moment = rng.uniform(0, 2000)
            while moment < 10 * horizon:
                self.changes[scenario.churn].append(moment)
                moment += rng.expovariate(1 / 3000)
        self.late = scenario.late

    def version(self, resource: str, at: float) -> int:
        return sum(moment <= at for moment in self.changes[resource])

    def interleave_late_change(self, at: float) -> None:
        if self.late:
            self.changes[self.late].append(at)
            self.late = None


class Run:
    def __init__(self, world: World, scenario: Scenario):
        self.world, self.scenario = world, scenario
        self.clock = 0.0
        self.tokens = 0.0
        self.versions: dict[str, int] = {}
        self.read_at: dict[str, float] = {}

    def execute(self, ids) -> None:
        for step in STEPS:
            if step.id in ids:
                self.clock += _latency(self.scenario, step)
                self.tokens += step.tokens
                if step.resource:
                    self.versions[step.id] = self.world.version(step.resource, self.clock)
                    self.read_at[step.id] = self.clock

    def probe(self, ids) -> dict[str, int]:
        self.clock += PROBE_MS * len(ids)
        return {item: self.world.version(RESOURCE[item], self.clock) for item in ids}

    def refresh(self, ids) -> dict[str, int]:
        current = {}
        for step in STEPS:
            if step.id in ids:
                self.clock += step.latency_ms
                self.tokens += step.tokens
                current[step.id] = self.world.version(step.resource, self.clock)
        return current

    def stale(self) -> bool:
        return any(self.world.version(RESOURCE[item], self.clock) != self.versions[item] for item in DECISION_READS)

    def dirty(self, changed_reads: set[str]) -> tuple[str, ...]:
        graph = Graph.build((Node(step.id, step.after, (Observation(step.resource, str(self.versions[step.id])),)
                                  if step.resource else ()) for step in STEPS), ())
        return graph.impact({RESOURCE[item] for item in changed_reads})[0]


def simulate(scenario: Scenario, policy: str, seed: int) -> dict:
    if policy not in POLICIES:
        raise ValueError(f"Unknown policy {policy}")
    world, action = World(scenario, seed), f"{scenario.name}:{seed}"
    run = Run(world, scenario)
    run.execute(ALL)
    observations: list[MutationObservation] = []
    mode = "UNGATED" if policy in {"no_validation", "ttl"} else "GUARD"
    applied = stale = False
    refreshed = False

    def repair(changed: set[str]) -> None:
        if policy in {"naive_occ", "full_rerun"}:
            run.execute(ALL)
        else:
            run.execute(run.dirty(changed))

    for _ in range(MAX_REPAIRS + 1):
        if policy == "ttl" and not refreshed and any(run.clock - run.read_at[item] > TTL_MS for item in DECISION_READS):
            run.execute(set(DECISION_READS) | {"plan"})
            refreshed = True
        elif policy == "concord_refresh":
            current = run.refresh(READS)
            changed = {item for item in READS if current[item] != run.versions[item]}
            if changed:
                observations.append(MutationObservation(action, mode, "DRIFT_BLOCKED", run.stale(), "PREFLIGHT"))
                run.versions.update(current)
                run.execute({"summary", "plan"})
                continue
        elif policy not in {"no_validation", "ttl", "naive_occ"}:
            scope = READS if policy in {"full_rerun", "validated_replay"} else DECISION_READS
            current = run.probe(scope)
            changed = {item for item in scope if current[item] != run.versions[item]}
            if changed:
                observations.append(MutationObservation(action, mode, "DRIFT_BLOCKED", run.stale(), "PREFLIGHT"))
                repair(changed)
                continue
        world.interleave_late_change(run.clock + 1)
        run.clock += DISPATCH_MS
        if policy == "selective_transactional":
            changed = {item for item in DECISION_READS
                       if world.version(RESOURCE[item], run.clock) != run.versions[item]}
        elif policy in {"naive_occ", "full_rerun", "selective_proxy"}:
            changed = {TARGET_READ} if world.version("deploy", run.clock) != run.versions[TARGET_READ] else set()
        else:
            changed = set()
        if changed:
            observations.append(MutationObservation(action, mode, "DRIFT_BLOCKED", run.stale(), "APPLY"))
            repair(changed)
            continue
        stale, applied = run.stale(), True
        observations.append(MutationObservation(action, mode, "APPLIED", stale, "APPLY"))
        run.clock += WRITE_MS
        run.tokens += WRITE_TOKENS
        break
    return {"action": action, "applied": applied, "stale": applied and stale, "tokens": run.tokens,
            "latency_ms": run.clock, "on_time": run.clock <= scenario.deadline_ms, "observations": observations}


def evaluate(scenario: Scenario, policy: str, trials: int) -> dict:
    results = [simulate(scenario, policy, seed) for seed in range(trials)]
    baseline = [simulate(scenario, "full_rerun", seed) for seed in range(trials)]
    counts = mutation_counts(event for result in results for event in result["observations"])
    goodput = drift_adjusted_goodput([
        TaskOutcome(result["action"], result["applied"], not result["stale"] if result["applied"] else None,
                    True, not result["stale"] if result["applied"] else None, result["on_time"])
        for result in results
    ], gpu_seconds=None, dollars=None)
    tokens = fsum(result["tokens"] for result in results)
    savings = paired_work_savings({result["action"]: result["tokens"] for result in baseline},
                                  {result["action"]: result["tokens"] for result in results})
    return {
        "scenario": scenario.name, "policy": policy, "trials": trials,
        "applied": sum(result["applied"] for result in results),
        "abstained": sum(not result["applied"] for result in results),
        "stale_applied": counts["stale_actions_applied"],
        "prevented_stale_mutations": counts["prevented_stale_mutations"],
        "false_drift_blocks": counts["false_drift_blocks"],
        "valid_on_time_completions": goodput["strictly_fresh_completions"],
        "mean_tokens": round(tokens / trials, 1),
        "mean_latency_ms": round(fsum(result["latency_ms"] for result in results) / trials, 1),
        "goodput_per_1k_tokens": round(goodput["strictly_fresh_completions"] / (tokens / 1000), 4) if tokens else None,
        "tokens_saved_vs_full_rerun": round(savings["mean_work_saved"], 1),
    }


def markdown(rows: list[dict], trials: int) -> str:
    lines = [
        "# Mutation sandbox results",
        "",
        (f"Deterministic simulation, {trials} seeded trials per cell. Costs are fixed parameters in "
        "`bench/mutation_sandbox.py`, not measurements. Goodput counts fresh, on-time completions per "
        "1,000 simulated tokens. Token savings are paired against full rerun on the same seeds."),
        "",
    ]
    for name, scenario in SCENARIOS.items():
        lines += [f"## {name}", "", scenario.summary, "",
                  ("| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time "
                  "| Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |"),
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for row in rows:
            if row["scenario"] == name:
                lines.append(f"| {row['policy']} | {row['applied']} | {row['stale_applied']} | "
                             f"{row['prevented_stale_mutations']} | {row['false_drift_blocks']} | {row['abstained']} | "
                             f"{row['valid_on_time_completions']} | {row['mean_tokens']} | {row['mean_latency_ms']} | "
                             f"{row['goodput_per_1k_tokens']} | {row['tokens_saved_vs_full_rerun']} |")
        lines.append("")
    lines += ["## Policies", ""] + [f"- `{name}`: {text}" for name, text in POLICIES.items()]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--trials", type=int, default=200)
    parser.add_argument("--out", type=Path, default=Path("bench/results/mutation-sandbox"))
    args = parser.parse_args(argv)
    rows = [evaluate(scenario, policy, args.trials) for scenario in SCENARIOS.values() for policy in POLICIES]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps({
        "trials": args.trials, "parameters": {"probe_ms": PROBE_MS, "dispatch_ms": DISPATCH_MS,
                                              "max_repairs": MAX_REPAIRS, "ttl_ms": TTL_MS},
        "policies": POLICIES, "scenarios": {name: scenario.summary for name, scenario in SCENARIOS.items()},
        "rows": rows}, indent=2), encoding="utf-8")
    (args.out / "summary.md").write_text(markdown(rows, args.trials), encoding="utf-8")
    print(f"Wrote {len(rows)} cells to {args.out}")


if __name__ == "__main__":
    main()
