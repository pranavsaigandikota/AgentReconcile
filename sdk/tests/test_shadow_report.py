import json
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from korson.shadow import analyze, load_trace, render_markdown, synthetic_incident_trace


def step(run, id, kind, at, *, after=(), resource=None, version=None, tokens=0, latency_ms=0, tool_call_id=None):
    row = {"type": "step", "run": run, "id": id, "kind": kind, "at": at, "after": list(after),
           "tokens": tokens, "latency_ms": latency_ms}
    if resource is not None:
        row["resource"] = resource
    if kind == "read":
        row["version"] = version
    if tool_call_id:
        row["tool_call_id"] = tool_call_id
    return row


def observe(resource, version, at):
    return {"type": "observe", "resource": resource, "version": version, "at": at, "source": "probe"}


TRACE = [
    step("r1", "deploy", "read", 1.0, resource="deploy", version="v1", tokens=200, latency_ms=300, tool_call_id="call_1"),
    step("r1", "health", "read", 1.1, resource="health", version="h1", tokens=150, latency_ms=250, tool_call_id="call_2"),
    step("r1", "log", "read", 1.2, resource="changelog", version="c1", tokens=400, latency_ms=500),
    step("r1", "plan", "model", 5.0, after=("deploy", "health", "log"), tokens=3000, latency_ms=4000),
    step("r1", "rollback", "write", 6.0, after=("plan",), resource="deploy", tokens=50, latency_ms=100),
    observe("deploy", "v0", 0.5),
    observe("health", "h2", 3.0),
    observe("changelog", "c1", 5.5),
    observe("deploy", "v2", 6.5),
    step("r2", "read", "read", 1.0, resource="flag", version="f1"),
    step("r2", "write", "write", 2.0, after=("read",), resource="flag"),
    observe("flag", "f1", 1.9),
    step("r3", "read", "read", 1.0, resource="notes", version=None),
    step("r3", "write", "write", 2.0, after=("read",), resource="flag2"),
    step("r4", "read", "read", 1.0, resource="queue", version="q1"),
    step("r4", "write", "write", 2.0, after=("read",), resource="queue"),
]


class ShadowReportTests(unittest.TestCase):
    def test_classifies_races_clean_unversioned_and_unverified_writes(self):
        report = analyze(TRACE)
        self.assertEqual(report["writes"], {"total": 4, "clean": 1, "stale": 1, "abstain": 1, "unverified": 1})
        race = report["races"][0]
        self.assertEqual((race["run"], race["write"], race["changed"]), ("r1", "rollback", ["health"]))
        self.assertEqual(race["delta"], {"health": {"t0": "h1", "t1": "h2"}})
        self.assertEqual(race["invalidated_tool_call_ids"], ["call_2"])
        self.assertEqual(race["dirty"], ["health", "plan", "rollback"])
        self.assertEqual(race["reused"], ["deploy", "log"])
        self.assertEqual(report["abstentions"][0]["unversioned"], ["notes"])

    def test_selective_repair_savings_are_measured_against_full_rerun(self):
        savings = analyze(TRACE)["savings"]
        self.assertEqual((savings["full_rerun_tokens"], savings["selective_tokens"], savings["tokens_saved"]),
                         (3800, 3200, 600))
        self.assertEqual((savings["full_rerun_latency_ms"], savings["selective_latency_ms"]), (5150, 4350))

    def test_event_arrival_order_does_not_change_the_report(self):
        shuffled = list(TRACE)
        random.Random(7).shuffle(shuffled)
        self.assertEqual(analyze(shuffled), analyze(TRACE))

    def test_trace_round_trip_and_markdown_wording(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        path = Path(root.name) / "trace.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in TRACE), encoding="utf-8")
        report = analyze(load_trace(path))
        markdown = render_markdown(report)
        self.assertIn("Pilot Drift & Savings Report", markdown)
        self.assertIn("would have been held", markdown)
        self.assertNotIn("prevented", markdown.lower())

    def test_rejects_malformed_trace_rows(self):
        with self.assertRaises(ValueError):
            analyze([{"type": "step", "run": "r", "id": "w", "kind": "write", "at": 1, "after": ["missing"]}])
        with self.assertRaises(ValueError):
            analyze([{"type": "mystery"}])

    def test_synthetic_incident_contains_one_race_and_measured_savings(self):
        report = analyze(synthetic_incident_trace())
        self.assertEqual(report["writes"]["stale"], 1)
        self.assertGreater(report["savings"]["tokens_saved"], 0)


if __name__ == "__main__":
    unittest.main()
