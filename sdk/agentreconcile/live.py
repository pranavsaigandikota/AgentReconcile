"""Read-only model-driven investigation with selective repair on live evidence."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from time import monotonic
from typing import Literal
from uuid import uuid4

from .live_models import Analysis, Plan, diagnosis_schema

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Evidence:
    id: str
    tool: str
    version: str
    data: dict
    observed_at: str
    max_age_seconds: int


@dataclass(frozen=True)
class Trace:
    kind: str
    tool: str
    elapsed_ms: int
    model_ms: int | None = None
    first_content_ms: int | None = None
    replica: str | None = None


@dataclass(frozen=True)
class LiveRun:
    id: str
    target: str
    provider: str
    model: str
    status: Literal["verified", "abstained"]
    diagnosis: dict | None
    reason: str | None
    window_start: str
    window_end: str
    checked_at: str
    elapsed_ms: int
    repairs: int
    repair_strategy: Literal["selective", "full_rerun"]
    reused_analyses: int
    input_tokens: int | None
    output_tokens: int | None
    evidence: list[Evidence]
    trace: list[Trace]


class Unverified(ValueError):
    """A release precondition was not satisfied."""


class Investigator:
    def __init__(self, telemetry, model, *, seconds=120, max_attempts=3):
        self.telemetry = telemetry
        self.model = model
        self.seconds = seconds
        self.max_attempts = max_attempts

    def run(self, question: str, strategy: Literal["selective", "full_rerun"] = "selective") -> LiveRun:
        if strategy not in ("selective", "full_rerun"):
            raise ValueError("Unknown repair strategy")
        work = _Investigation(self, question, strategy)
        try:
            diagnosis = work.execute()
            return work.finish("verified", diagnosis, None)
        except Unverified as error:
            return work.finish("abstained", None, str(error))
        except (OSError, ValueError, KeyError, TypeError) as error:
            LOG.warning("live investigation dependency failed type=%s", type(error).__name__)
            return work.finish("abstained", None, "A telemetry source or the model could not return a valid response.")


class _Investigation:
    def __init__(self, investigator, question, strategy):
        self.investigator = investigator
        self.question = question
        self.strategy = strategy
        now = datetime.now(timezone.utc)
        # Leave two full minutes for CloudWatch's one-minute publishing interval.
        ending = now.replace(second=0, microsecond=0) - timedelta(minutes=2)
        self.window = Window(ending - timedelta(minutes=15), ending)
        self.started_at = monotonic()
        self.trace = []
        self.baseline = {}
        self.analysis = {}
        self.repairs = 0
        self.reused_analyses = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.usage_complete = True

    def remaining(self):
        remaining = self.investigator.seconds - (monotonic() - self.started_at)
        if remaining < 1:
            raise Unverified("The investigation exceeded its deadline.")
        return remaining

    def elapsed(self):
        return round((monotonic() - self.started_at) * 1000)

    def call(self, stage, payload, schema):
        start = monotonic()
        reply = self.investigator.model.complete(stage, payload, schema, min(45, self.remaining()))
        self.trace.append(Trace("model", stage, self.elapsed(), round((monotonic() - start) * 1000),
                                reply.first_content_ms, reply.replica))
        if reply.input_tokens is None or reply.output_tokens is None:
            self.usage_complete = False
        else:
            self.input_tokens += reply.input_tokens
            self.output_tokens += reply.output_tokens
        self.remaining()
        return schema.model_validate(reply.output)

    def observe(self, tools, step):
        evidence = {}
        for tool in tools:
            self.remaining()
            max_age = getattr(self.investigator.telemetry, "max_age_seconds", {}).get(tool, 0)
            previous = self.baseline.get(tool)
            if step == "validate" and previous and max_age and self.age(previous) <= max_age:
                evidence[tool] = previous
                self.trace.append(Trace("age_checked", tool, self.elapsed()))
                continue
            data = self.investigator.telemetry.read(tool, self.window)
            serialized = json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
            if len(serialized) > 24_000:
                raise Unverified("A telemetry response exceeded the investigation size limit.")
            version = hashlib.sha256(serialized).hexdigest()
            evidence[tool] = Evidence(f"{tool}:{version[:12]}", tool, version, data,
                                      datetime.now(timezone.utc).isoformat(), max_age)
            self.trace.append(Trace(step, tool, self.elapsed()))
        self.remaining()
        return evidence

    @staticmethod
    def age(item):
        return (datetime.now(timezone.utc) - datetime.fromisoformat(item.observed_at)).total_seconds()

    def execute(self):
        available = self.investigator.telemetry.tools
        plan = self.call("plan", {"question": self.question, "available_tools": available}, Plan)
        if any(tool not in available for tool in plan.tools):
            raise Unverified("The model requested a tool outside the configured read-only allowlist.")
        tools = list(dict.fromkeys(["health", *plan.tools]))
        self.baseline = self.observe(tools, "read")
        for attempt in range(self.investigator.max_attempts):
            evidence = []
            for tool, item in self.baseline.items():
                if tool not in self.analysis:
                    self.analysis[tool] = self.call("analyse:" + tool, {
                        "question": self.question, "evidence_id": item.id, "data": item.data,
                    }, Analysis)
                else:
                    self.reused_analyses += 1
                    self.trace.append(Trace("reused", tool, self.elapsed()))
                evidence.append({"id": item.id, "source": tool, "observed_at": item.observed_at,
                                 "sample_max_age_seconds": item.max_age_seconds or None,
                                 "facts": reportable_facts(item.data), "analysis": self.analysis[tool].finding})
            candidates = {
                f"F{index}": {"evidence_id": item["id"], "source": item["source"], "field": field, "value": value}
                for index, (item, field, value) in enumerate(
                    ((item, field, value) for item in evidence for field, value in item["facts"].items()), start=1)
            }
            if not candidates:
                raise Unverified("No measured fields were available for a diagnosis.")
            diagnosis = self.call("diagnosis", {
                "question": self.question,
                "facts": {key: {name: value for name, value in fact.items() if name != "evidence_id"}
                          for key, fact in candidates.items()},
                "analysis": {item["source"]: item["analysis"] for item in evidence},
                "available_tools": available,
            }, diagnosis_schema(candidates, available))
            report = ground(diagnosis, candidates, self.baseline["health"], available)
            validated = self.observe(tools, "validate")
            changed = [tool for tool, item in validated.items() if self.baseline[tool].version != item.version
                       or (item.max_age_seconds and self.age(item) > item.max_age_seconds)]
            self.baseline = validated
            if not changed:
                self.trace.append(Trace("released", "diagnosis", self.elapsed()))
                return report
            for tool in changed:
                self.trace.append(Trace("invalidated", tool, self.elapsed()))
                self.analysis.pop(tool)
            if attempt + 1 < self.investigator.max_attempts:
                if self.strategy == "full_rerun":
                    self.analysis.clear()
                self.repairs += 1
        raise Unverified("Evidence continued to change during inference. A current diagnosis could not be released.")

    def finish(self, status, diagnosis, reason):
        return LiveRun(
            str(uuid4()), self.investigator.telemetry.target, self.investigator.model.provider,
            self.investigator.model.model, status, diagnosis, reason, self.window.start.isoformat(),
            self.window.end.isoformat(), datetime.now(timezone.utc).isoformat(), self.elapsed(), self.repairs,
            self.strategy, self.reused_analyses,
            self.input_tokens if self.usage_complete else None, self.output_tokens if self.usage_complete else None,
            list(self.baseline.values()), self.trace,
        )


def reportable_facts(data):
    facts = {}
    for key, value in data.items():
        if key in {"source", "scope", "window_ended_at", "statistic", "period_seconds"} or value is None:
            continue
        if key == "series":
            for metric, samples in value.items():
                facts[f"{metric}.sample_count"] = len(samples)
                if samples:
                    facts[f"{metric}.latest"] = samples[-1][1]
            continue
        if isinstance(value, dict):
            facts.update({f"{key}.{label}": count for label, count in value.items()})
        elif isinstance(value, (str, int, float, bool)):
            facts[key] = value
    return facts


def ground(diagnosis, candidates, health, tools):
    findings = []
    unique = set()
    claims = [item for item in candidates.values() if item["evidence_id"] == health.id
              and item["field"] in {"status", "desired", "running"}]
    claims.extend(candidates[fact_id] for fact_id in diagnosis.findings)
    for item in claims:
        evidence_id, field = item["evidence_id"], item["field"]
        key = (evidence_id, field)
        if key not in unique:
            unique.add(key)
            value = item["value"]
            label = field.replace("_", " ").replace(".", " · ")
            findings.append({"statement": f"{label}: {value}", "evidence_ids": [evidence_id],
                             "field": field, "value": value})
    lead = " · ".join(finding["statement"] for finding in findings[:2])
    return {"summary": lead, "severity": health_rank(health.data), "findings": findings,
            "next_checks": [tools[tool] for tool in dict.fromkeys(diagnosis.next_tools)]}


def health_rank(data):
    if data.get("status") in {"DOWN", "OUT_OF_SERVICE"}:
        return "critical"
    if data.get("status") == "UP":
        return "info"
    desired = data.get("desired", 0)
    if desired:
        healthy = data.get("target_states", {}).get("healthy", 0)
        if not healthy:
            return "critical"
        if data["running"] < desired or healthy < desired:
            return "warning"
        return "info"
    return "unknown"
