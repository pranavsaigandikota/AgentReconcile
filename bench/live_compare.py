"""Compare real model repair under controlled changes from actual local HTTP traffic."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import statistics
from time import sleep
from urllib.request import Request, urlopen


QUESTION = ("How healthy is the service? Read application HTTP status counts and the JVM resource sample. "
            "Report the measured request count, current health, and committed heap.")


def query(dashboard, strategy):
    request = Request(dashboard + "/api/live/runs",
                      data=json.dumps({"question": QUESTION, "strategy": strategy}).encode(),
                      headers={"Content-Type": "application/json", "Origin": dashboard})
    with urlopen(request, timeout=140) as response:
        return json.load(response)


def traffic(engine, seconds):
    sleep(seconds)
    key = os.environ.get("AR_TOKEN", "agentreconcile-local-demo")
    request = Request(engine + "/v1/runs", headers={"Authorization": f"Bearer {key}"})
    with urlopen(request, timeout=10) as response:
        response.read()
        return response.status


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dashboard", default="http://127.0.0.1:3030")
    parser.add_argument("--engine", default="http://127.0.0.1:8080")
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--inject-after", type=float, default=1.0)
    parser.add_argument("--output", type=Path, default=Path("bench/results/live"))
    args = parser.parse_args()
    if not 1 <= args.pairs <= 10 or args.inject_after < 0:
        parser.error("Choose between one and ten pairs and a nonnegative delay.")
    dashboard, engine = args.dashboard.rstrip("/"), args.engine.rstrip("/")
    for _ in range(5):
        traffic(engine, 0)
    query(dashboard, "selective")
    args.output.mkdir(parents=True, exist_ok=True)
    summary = {}
    results = {"selective": [], "full_rerun": []}
    with (args.output / "runs.jsonl").open("w", encoding="utf-8") as raw, ThreadPoolExecutor(1) as pool:
        for pair in range(args.pairs):
            order = list(results) if pair % 2 == 0 else list(reversed(results))
            for strategy in order:
                request = pool.submit(traffic, engine, args.inject_after)
                run = query(dashboard, strategy)
                status = request.result()
                observed = any(item["kind"] == "invalidated" and item["tool"] == "traffic" for item in run["trace"])
                results[strategy].append((run, observed))
                raw.write(json.dumps({"pair": pair, "strategy": strategy, "http_status": status,
                                      "traffic_change_observed": observed, "run": run}, allow_nan=False) + "\n")
    for strategy, records in results.items():
        relevant = [run for run, observed in records if observed and run["status"] == "verified"]
        summary[strategy] = {
            "runs": len(records), "verified_with_traffic_repair": len(relevant),
            "reused_analyses": sum(run["reused_analyses"] for run in relevant),
            "median_elapsed_ms": statistics.median(run["elapsed_ms"] for run in relevant) if relevant else None,
            "median_input_tokens": statistics.median(run["input_tokens"] for run in relevant)
            if relevant and all(run["input_tokens"] is not None for run in relevant) else None,
        }
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
