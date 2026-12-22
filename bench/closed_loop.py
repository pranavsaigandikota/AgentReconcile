"""Paired closed-loop experiments against the Java engine. Uses only Python's standard library and the SDK."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
import math
from pathlib import Path
import random
import statistics

from agentreconcile import Client

SCENARIOS = ["rollback", "irrelevant", "history", "retrieval", "churn", "payment", "inventory", "steady", "untrusted"]
STRATEGIES = {
    "no_validation": ("UNVALIDATED", "PREFIX"),
    "ttl": ("TTL", "PREFIX"),
    "full_rerun": ("FULL_RERUN", "PREFIX"),
    "validated_replay": ("VALIDATED_REPLAY", "PREFIX"),
    "fixed_repair": ("SELECTIVE", "PREFIX"),
    "joint": ("SELECTIVE", "FRESHNESS_AWARE"),
}


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * fraction) - 1]


def good(result):
    return result["correct"] and result["fresh"] and result["onTime"]


def oracle(condition, at):
    scenario = condition["scenario"]
    if scenario == "payment":
        return "Payment provider timeout"
    if scenario == "inventory":
        return "Inventory dependency degraded"
    change_at = condition["change_at_ms"]
    restored = scenario == "rollback" and at >= change_at
    if scenario == "churn" and at >= 12:
        revision = min(27, (at - 12) // max(8, change_at // 4))
        restored = revision % 2 == 0
    return "Checkout healthy after rollback" if restored else "Checkout regression from release v14"


def summarize(rows):
    results = [row["result"] for row in rows]
    elapsed = [item["elapsedMs"] for item in results]
    timely = sum(map(good, results))
    compute = sum(item["computeMs"] for item in results)
    return {
        "trials": len(results),
        "correct_fresh_on_time": timely,
        "stale_emitted": sum(item["diagnosis"] is not None and not item["fresh"] for item in results),
        "abstained": sum(item["status"] == "ABSTAINED" for item in results),
        "elapsed_p50_ms": percentile(elapsed, .5),
        "elapsed_p95_ms": percentile(elapsed, .95),
        "elapsed_p99_ms": percentile(elapsed, .99),
        "modeled_compute_ms_per_success": round(compute / timely, 2) if timely else None,
    }


def paired_interval(fixed, joint):
    pairs = defaultdict(list)
    for baseline, candidate in zip(fixed, joint, strict=True):
        assert baseline["condition"] == candidate["condition"]
        pairs[baseline["condition"]["seed"]].append(int(good(candidate["result"])) - int(good(baseline["result"])))
    seed_means = [statistics.mean(delta) for delta in pairs.values()]
    generator = random.Random(1229)
    sample = [statistics.mean(generator.choices(seed_means, k=len(seed_means))) for _ in range(2000)]
    return {"estimate": statistics.mean(seed_means), "ci95": [percentile(sample, .025), percentile(sample, .975)]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("bench/results/closed-loop"))
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    if args.trials < 1 or not 1 <= args.workers <= 12:
        parser.error("trials must be positive and workers must be between 1 and 12")
    client = Client()
    conditions = [
        {"scenario": scenario, "seed": seed, "deadline_ms": deadline, "congestion": congestion,
         "change_at_ms": timing}
        for scenario, seed, (deadline, congestion, timing) in itertools.product(
            SCENARIOS, range(args.trials), [(800, 45, 70), (310, 85, 45), (550, 100, 112)])
    ]

    def trial(job):
        name, condition = job
        mode, routing = STRATEGIES[name]
        result = client.incident(**condition, mode=mode, routing=routing, persist=False)
        expected = oracle(condition, result["elapsedMs"])
        if expected != result["groundTruth"] or result["correct"] != (result["diagnosis"] == expected):
            raise ValueError(f"Reference mismatch for {condition} at t={result['elapsedMs']}")
        return {"condition": condition, "strategy": name, "result": result}

    args.output.mkdir(parents=True, exist_ok=True)
    groups = defaultdict(list)
    with ThreadPoolExecutor(args.workers) as pool, (args.output / "runs.jsonl").open("w", encoding="utf-8") as raw:
        for row in pool.map(trial, itertools.product(STRATEGIES, conditions)):
            groups[row["strategy"]].append(row)
            raw.write(json.dumps(row, separators=(",", ":")) + "\n")
    report = {
        "schema_version": 1, "clock": "logical milliseconds", "seeds": list(range(args.trials)),
        "conditions_per_strategy": len(conditions),
        "strategies": {name: summarize(rows) for name, rows in groups.items()},
        "joint_minus_fixed_goodput_fraction": paired_interval(groups["fixed_repair"], groups["joint"]),
        "by_scenario": {scenario: {name: summarize([row for row in rows if row["condition"]["scenario"] == scenario])
                                   for name, rows in groups.items()} for scenario in SCENARIOS},
    }
    (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["strategies"], indent=2))


if __name__ == "__main__":
    main()
