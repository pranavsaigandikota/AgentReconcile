"""Check a saved local investigation against its underlying observations."""

import argparse
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID


def read(url):
    with urlopen(url, timeout=10) as response:
        return json.load(response)


def expect_status(request, expected):
    try:
        with urlopen(request, timeout=10) as response:
            actual = response.status
    except HTTPError as error:
        with error:
            actual = error.code
    if actual != expected:
        raise AssertionError(f"Expected HTTP {expected} for {request.full_url}, got {actual}")


def verify(run):
    if run["status"] != "verified" or run["provider"] != "openai-compatible-gateway":
        raise AssertionError("Expected a verified run from the live Java model gateway")
    if not run["input_tokens"] or not run["output_tokens"]:
        raise AssertionError("The live provider did not report nonzero token counts")
    stages = [event for event in run["trace"] if event["kind"] == "model"]
    if not stages or any(event["first_content_ms"] is None or not event["replica"] for event in stages):
        raise AssertionError("Missing first-content latency or upstream identity")
    sources = {item["id"]: item["data"] for item in run["evidence"]}
    if not run["diagnosis"]["findings"]:
        raise AssertionError("A released diagnosis must have source-backed findings")
    for finding in run["diagnosis"]["findings"]:
        value = sources[finding["evidence_ids"][0]]
        for field in finding["field"].split("."):
            value = value[field]
        if finding["value"] != value:
            raise AssertionError(f"Finding does not match its cited field: {finding['field']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dashboard", default="http://127.0.0.1:3030")
    parser.add_argument("--agent", default="http://127.0.0.1:8090")
    parser.add_argument("--id")
    args = parser.parse_args()
    dashboard = args.dashboard.rstrip("/")
    agent = args.agent.rstrip("/")
    run_id = str(UUID(args.id)) if args.id else read(dashboard + "/api/live/runs")[0]["id"]
    run = read(f"{dashboard}/api/live/runs/{run_id}")
    verify(run)
    expect_status(Request(agent + "/live/runs"), 401)
    expect_status(Request(dashboard + "/api/live/runs", method="POST",
                          headers={"Origin": "https://unrelated.example", "Content-Type": "application/json"},
                          data=b'{"question":"Check service health."}'), 403)
    expect_status(Request(dashboard + "/api/incidents", method="POST",
                          headers={"Content-Type": "application/json"}, data=b"{}"), 404)
    print(json.dumps({"run_id": run_id, "verified_findings": len(run["diagnosis"]["findings"]),
                      "model": run["model"], "model_stages": len([item for item in run["trace"] if item["kind"] == "model"]),
                      "token_counts": [run["input_tokens"], run["output_tokens"]],
                      "guards": ["live API requires token", "cross-origin writes rejected", "simulator proxy disabled"]}))


if __name__ == "__main__":
    main()
