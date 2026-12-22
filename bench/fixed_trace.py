"""Independent open-loop replica queue model. No engine, GPU, or network required."""

import argparse
from collections import OrderedDict
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import random
import statistics


@dataclass(frozen=True)
class Request:
    arrival: int
    session: int
    prefix: str
    prefill: int
    decode: int
    deadline: int


def generate(seed, count):
    rng = random.Random(seed)
    at = 0
    for index in range(count):
        at += rng.randrange(1, 12) if index % 40 < 16 else rng.randrange(5, 34)
        session = rng.randrange(12)
        family = session % 4 if index % 7 else rng.randrange(12)
        yield Request(at, session, f"compatible-{family}", rng.randrange(15, 80),
                      rng.randrange(10, 32), rng.randrange(60, 290))


def simulate(trace, strategy, warm):
    finish = [0] * 3
    caches = [OrderedDict() for _ in finish]
    if warm:
        for index, cache in enumerate(caches):
            cache[f"compatible-{index}"] = 0
    sticky = {}
    for index, request in enumerate(trace):
        queue = [max(0, release - request.arrival) for release in finish]
        hit = [cache.get(request.prefix, request.arrival + 1) <= request.arrival for cache in caches]
        prefill = [max(1, request.prefill // 3) if cached else request.prefill for cached in hit]
        if strategy == "round_robin":
            replica = index % len(finish)
        elif strategy == "sticky" and request.session in sticky and queue[sticky[request.session]] <= 45:
            replica = sticky[request.session]
        elif strategy == "prefix":
            replica = min(range(len(finish)), key=lambda r: queue[r] + prefill[r])
        else:
            replica = min(range(len(finish)), key=queue.__getitem__)
        ttft = queue[replica] + prefill[replica]
        total = ttft + request.decode
        # Rejected work consumes no service. Protect the modeled FIFO from unbounded queue growth.
        accepted = queue[replica] <= 250
        if accepted:
            sticky[request.session] = replica
            finish[replica] = request.arrival + total
            cache = caches[replica]
            cache[request.prefix] = finish[replica]
            cache.move_to_end(request.prefix)
            if len(cache) > 4:
                cache.popitem(last=False)
        yield {
            "index": index, "arrival_ms": request.arrival, "replica": replica, "queue_ms": queue[replica],
            "ttft_ms": ttft if accepted else None, "elapsed_ms": total if accepted else None,
            "accepted": accepted, "prefix_hit": hit[replica] and accepted,
            "on_time": accepted and total <= request.deadline,
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("bench/results/fixed-trace"))
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()
    if args.count < 1 or args.trials < 1:
        parser.error("count and trials must be positive")
    args.output.mkdir(parents=True, exist_ok=True)
    overview = []
    with (args.output / "offered.jsonl").open("w", encoding="utf-8") as inputs, (
            args.output / "routes.jsonl").open("w", encoding="utf-8") as output:
        for seed in range(args.trials):
            trace = list(generate(seed, args.count))
            for item in trace:
                inputs.write(json.dumps({"seed": seed, **asdict(item)}) + "\n")
            for warm in [False, True]:
                for strategy in ["round_robin", "least_loaded", "sticky", "prefix"]:
                    rows = list(simulate(trace, strategy, warm))
                    tags = {"seed": seed, "strategy": strategy, "initial_cache": "warm" if warm else "cold"}
                    for row in rows:
                        output.write(json.dumps({**tags, **row}) + "\n")
                    ttft = [row["ttft_ms"] for row in rows if row["accepted"]]
                    overview.append({**tags, "offered": len(trace), "accepted": len(ttft),
                                     "deadline_completions": sum(row["on_time"] for row in rows),
                                     "prefix_hits": sum(row["prefix_hit"] for row in rows),
                                     "p50_ttft_ms": statistics.median(ttft) if ttft else None,
                                     "p95_ttft_ms": statistics.quantiles(ttft, n=100, method="inclusive")[94]
                                     if len(ttft) > 1 else next(iter(ttft), None)})
    (args.output / "summary.json").write_text(json.dumps(overview, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(overview)} trials to {args.output}")


if __name__ == "__main__":
    main()
