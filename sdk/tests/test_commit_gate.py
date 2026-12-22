import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from korson import (
    ContextSpan,
    ETagTool,
    Guard,
    MemoryTool,
    Node,
    Observation,
    Principal,
    Store,
    ToolPolicy,
)
from korson.receipts import verify_chain

KEY = b"receipt-test-key-" * 2


class CommitGateTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Store(Path(root.name) / "gate.db")
        self.actor = Principal("team", "alice")
        self.deploy = self.store.write_resource("team", "checkout", "v1")
        self.health = self.store.write_resource("team", "health", "ok")
        self.guard = self.make_guard()
        self.run = self.guard.open(self.actor, (
            Node("deployment", reads=(Observation("checkout", self.deploy),), tool_call_id="call_deploy"),
            Node("health", reads=(Observation("health", self.health),), tool_call_id="call_health"),
            Node("decide", after=("deployment", "health")),
            Node("unrelated", tool_call_id="call_unrelated"),
        ), (ContextSpan("deploy-evidence", "decide", ("deployment",), start_token=120),
            ContextSpan("health-evidence", "decide", ("health",), start_token=480)))

    def make_guard(self, **options):
        return Guard(self.store, {"rollback": MemoryTool(self.store, ToolPolicy(
            ("checkout",), ("health",), roots=("decide",),
        ))}, receipt_key=KEY, **options)

    def invoke(self, guard=None, key="k1", **kwargs):
        return (guard or self.guard).invoke(self.actor, self.run, "rollback",
                                            {"target": "checkout", "value": "v0"}, key, **kwargs)

    def test_allow_carries_signed_receipt_with_equal_t0_t1_versions(self):
        decision = self.invoke()
        self.assertEqual((decision.verdict, decision.status), ("ALLOW", "APPLIED"))
        receipt = decision.commit_receipt
        self.assertEqual(receipt["verdict"], "ALLOW")
        self.assertEqual(receipt["versions"]["health"], {"t0": self.health, "t1": self.health})
        self.assertEqual(receipt["versions"]["checkout"], {"t0": self.deploy, "t1": self.deploy})
        self.assertEqual(receipt["effect"]["target"], "checkout")
        self.assertRegex(receipt["hash"], "^[0-9a-f]{64}$")
        self.assertRegex(receipt["signature"], "^[0-9a-f]{64}$")

    def test_t0_to_t1_drift_names_tool_calls_delta_and_reused_branches(self):
        current = self.store.write_resource("team", "health", "degraded")
        decision = self.invoke()
        self.assertEqual(decision.verdict, "REPAIR_REQUIRED")
        self.assertEqual(decision.dirty, ("decide", "health"))
        self.assertEqual(decision.reused, ("deployment", "unrelated"))
        self.assertEqual(decision.invalidated_tool_calls, ("call_health",))
        self.assertEqual(decision.delta, {"health": {"t0": self.health, "t1": current}})
        self.assertIsNone(decision.truncate_prefix_at)
        self.assertEqual(decision.commit_receipt["drift"], ["health"])
        self.assertEqual(self.store.count_effects("team"), 0)

    def test_context_span_invalidation_is_conservative_and_kv_markers_are_opt_in(self):
        self.store.write_resource("team", "health", "degraded")
        hosted = self.invoke()
        # A dirty consumer discards every span it holds, including evidence whose source did not change.
        self.assertEqual(hosted.discard_spans, ("deploy-evidence", "health-evidence"))
        self_hosted = self.invoke(guard=self.make_guard(kv_markers=True), key="k2")
        self.assertEqual(self_hosted.truncate_prefix_at, 120)

    def test_missing_versions_escalate_instead_of_allowing(self):
        unversioned = self.guard.open(self.actor, (
            Node("decide", reads=(Observation("health", None), Observation("checkout", self.deploy))),
        ))
        decision = self.guard.invoke(self.actor, unversioned, "rollback", {"target": "checkout", "value": "v0"}, "k3")
        self.assertEqual((decision.verdict, decision.status, decision.reason),
                         ("ABSTAIN", "ESCALATE", "INCOMPLETE_VERSIONS"))
        expired = self.invoke(key="k4", budget_ms=0)
        self.assertEqual((expired.verdict, expired.status), ("ABSTAIN", "ESCALATE"))
        self.assertEqual(self.store.count_effects("team"), 0)

    def test_receipts_form_a_verifiable_hash_chain(self):
        self.store.write_resource("team", "health", "degraded")
        self.invoke(key="a")
        self.invoke(key="b", mode="SHADOW")
        exported = self.guard.receipts(self.actor)
        summary = verify_chain(exported, KEY)
        # One guard preflight, then shadow preflight and shadow pass-through apply.
        self.assertEqual(summary["records"], 3)
        lines = exported.splitlines(keepends=True)
        tampered = (
            exported.replace(b'"REPAIR_REQUIRED"', b'"ALLOW"', 1),
            lines[1],
            lines[1] + lines[0],
        )
        for bad in tampered:
            with self.assertRaises(ValueError):
                verify_chain(bad, KEY)
        with self.assertRaises(ValueError):
            verify_chain(exported, b"w" * 32)
        self.assertEqual(verify_chain(exported)["records"], 3)

    def test_out_of_order_events_do_not_mask_commit_time_drift(self):
        self.assertEqual(self.guard.event(self.actor, self.run, "health", 5), "observed")
        self.store.write_resource("team", "health", "degraded")
        self.assertEqual(self.guard.event(self.actor, self.run, "health", 4), "out_of_order")
        self.assertEqual(self.invoke().verdict, "REPAIR_REQUIRED")


class _Unversioned(BaseHTTPRequestHandler):
    body = b'{"status":"ok"}'

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        return


class ContentHashTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Unversioned)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/status"

    def test_content_hash_detects_drift_but_cannot_authorize_an_unconditional_write(self):
        policy = ToolPolicy(("status",), roots=("read",))
        plain = ETagTool(policy, {"status": self.url})
        hashed = ETagTool(policy, {"status": self.url}, content_hash=True)
        principal = Principal("t", "a")
        self.assertIsNone(plain.version(principal, "status", 2))
        version = hashed.version(principal, "status", 2)
        self.assertTrue(version.startswith("sha256:"))
        self.assertFalse(hashed.enforceable("status", {"status": version}))
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        guard = Guard(Store(Path(root.name) / "h.db"), {"put": hashed})
        run = guard.open(principal, (Node("read", reads=(Observation("status", version),)),))
        decision = guard.invoke(principal, run, "put", {"target": "status", "value": "x"}, "k")
        self.assertEqual((decision.verdict, decision.status, decision.reason),
                         ("ABSTAIN", "ESCALATE", "ATOMIC_PRECONDITION_UNAVAILABLE"))


if __name__ == "__main__":
    unittest.main()
