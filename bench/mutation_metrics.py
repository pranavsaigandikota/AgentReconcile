"""Reference accounting for the proposed mutation benchmark.

Inputs are adjudicated experimental observations, not live gate decisions.
"""

from dataclasses import dataclass
from math import fsum, isfinite
from typing import Iterable, Literal, Mapping


@dataclass(frozen=True)
class MutationObservation:
    action_id: str
    mode: Literal["SHADOW", "GUARD", "UNGATED"]
    outcome: Literal["DRIFT_BLOCKED", "OTHER_BLOCK", "WOULD_BLOCK", "APPLIED", "UNKNOWN"]
    oracle_stale: bool | None
    boundary: Literal["PREFLIGHT", "APPLY"]


def mutation_counts(observations: Iterable[MutationObservation]) -> dict[str, int]:
    """Count logical actions once per metric, even when the request was retried."""
    prevented = set()
    preflight = set()
    apply = set()
    escaped = set()
    shadow = set()
    false_blocks = set()
    unknown = set()
    for event in observations:
        if not event.action_id:
            raise ValueError("A logical action ID is required")
        if event.oracle_stale is None or event.outcome == "UNKNOWN":
            unknown.add(event.action_id)
        if event.mode == "SHADOW" and event.outcome == "WOULD_BLOCK" and event.oracle_stale is True:
            shadow.add(event.action_id)
        if event.outcome == "APPLIED" and event.oracle_stale is True:
            escaped.add(event.action_id)
        if event.mode != "GUARD" or event.outcome != "DRIFT_BLOCKED":
            continue
        if event.oracle_stale is False:
            false_blocks.add(event.action_id)
        if event.oracle_stale is True:
            prevented.add(event.action_id)
            (preflight if event.boundary == "PREFLIGHT" else apply).add(event.action_id)
    return {
        "prevented_stale_mutations": len(prevented),
        "preflight_prevented": len(preflight),
        "apply_prevented": len(apply),
        "stale_actions_applied": len(escaped),
        "shadow_confirmed_would_block": len(shadow),
        "false_drift_blocks": len(false_blocks),
        "unknown_action_outcomes": len(unknown),
    }


@dataclass(frozen=True)
class TaskOutcome:
    task_id: str
    completed: bool
    correct: bool | None
    policy_valid: bool | None
    strict_fresh: bool | None
    on_time: bool


def drift_adjusted_goodput(
    outcomes: Iterable[TaskOutcome], *, gpu_seconds: float | None, dollars: float | None
) -> dict[str, int | float | None]:
    """Use workload-wide measured expenditure, including work on unsuccessful tasks."""
    records = list(outcomes)
    if len({record.task_id for record in records}) != len(records):
        raise ValueError("Provide one adjudicated outcome per offered task")
    for value in (gpu_seconds, dollars):
        if value is not None and (not isfinite(value) or value < 0):
            raise ValueError("Measured expenditure must be finite and nonnegative")
    eligible = [
        record for record in records
        if record.completed and record.correct is True and record.policy_valid is True and record.on_time
    ]
    strict = sum(record.strict_fresh is True for record in eligible)
    valid = len(eligible)
    return {
        "offered_tasks": len(records),
        "valid_completions": valid,
        "strictly_fresh_completions": strict,
        "valid_per_gpu_second": valid / gpu_seconds if gpu_seconds else None,
        "valid_per_dollar": valid / dollars if dollars else None,
        "strict_per_gpu_second": strict / gpu_seconds if gpu_seconds else None,
        "strict_per_dollar": strict / dollars if dollars else None,
        "cost_per_valid_task": dollars / valid if dollars is not None and valid else None,
    }


def paired_work_savings(
    baseline: Mapping[str, float | None], guard: Mapping[str, float | None]
) -> dict[str, int | float | None]:
    """Compare one common work unit over pre-matched trial IDs."""
    differences = []
    trial_ids = baseline.keys() | guard.keys()
    for trial_id in sorted(trial_ids):
        original, guarded = baseline.get(trial_id), guard.get(trial_id)
        if any(value is not None and (not isfinite(value) or value < 0) for value in (original, guarded)):
            raise ValueError("Reported work must be finite and nonnegative")
        if original is not None and guarded is not None:
            differences.append(original - guarded)
    return {
        "matched_pairs": len(differences),
        "unmatched_or_unknown": len(trial_ids) - len(differences),
        "mean_work_saved": fsum(differences) / len(differences) if differences else None,
    }
