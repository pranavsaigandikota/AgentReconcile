import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from korson import (
    ContextSpan,
    Guard,
    MemoryTool,
    Node,
    Observation,
    Principal,
    Store,
    ToolPolicy,
)
from korson.proof import verify_bundle


class GuardTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Store(Path(root.name) / "guard.db")
        self.actor = Principal("team", "alice")
        self.other = Principal("team", "bob")
        self.deploy = self.store.write_resource("team", "checkout", "v1")
        self.signal = self.store.write_resource("team", "health", "ok")
        self.guard = Guard(self.store, {"rollback": MemoryTool(self.store, ToolPolicy(
            ("checkout",), ("health",), roots=("decide",),
        ))})
        self.run = self.guard.open(self.actor, (
            Node("deployment", reads=(Observation("checkout", self.deploy),)),
            Node("health", reads=(Observation("health", self.signal),)),
            Node("decide", after=("deployment", "health")),
            Node("unrelated"),
        ), (ContextSpan("history", "decide", ("health",)),))

    def invoke(self, key="once", args=None, run=None, actor=None, mode="GUARD", budget_ms=2000):
        return self.guard.invoke(actor or self.actor, run or self.run, "rollback",
                                 args or {"target": "checkout", "value": "v0"}, key,
                                 mode=mode, budget_ms=budget_ms)

    def test_allow_idempotency_and_actor_scope(self):
        first = self.invoke()
        self.assertEqual((first.verdict, first.status), ("ALLOW", "APPLIED"))
        self.assertEqual(self.invoke().receipt, first.receipt)
        self.assertEqual(self.store.read_resource("team", "checkout").value, "v0")
        self.assertEqual(self.store.count_effects("team"), 1)
        self.assertEqual(self.invoke(args={"target": "checkout", "value": "changed"}).verdict, "ABSTAIN")
        self.assertEqual(self.invoke(actor=self.other).verdict, "ABSTAIN")

    def test_out_of_order_events_cannot_hide_drift_or_keep_stale_context(self):
        self.assertEqual(self.guard.event(self.actor, self.run, "health", 8), "observed")
        self.assertEqual(self.guard.event(self.actor, self.run, "health", 7), "out_of_order")
        self.assertEqual(self.guard.event(self.actor, self.run, "health", 8), "duplicate")
        self.store.write_resource("team", "health", "degraded")
        result = self.invoke()
        self.assertEqual(result.verdict, "REPAIR_REQUIRED")
        self.assertEqual(result.dirty, ("decide", "health"))
        self.assertEqual(result.discard_spans, ("history",))
        self.assertEqual(result.reused, ("deployment", "unrelated"))
        self.assertEqual(self.store.count_effects("team"), 0)

    def test_repair_replaces_dirty_context_and_rechecks(self):
        self.store.write_resource("team", "health", "degraded")
        decision = self.invoke()
        called = []

        def rebuild(node):
            called.append(node.id)
            if node.id == "health":
                return Node("health", reads=(Observation("health", self.store.read_resource("team", "health").version),))
            return node

        repaired = self.guard.repair(self.actor, self.run, decision, rebuild)
        self.assertEqual(called, ["health", "decide"])
        self.assertEqual(self.invoke(run=repaired).status, "APPLIED")
        self.assertEqual(self.invoke(key="old-run").verdict, "ABSTAIN")

    def test_unprovable_reads_deadline_and_argument_policy_abstain(self):
        unversioned = self.guard.open(self.actor, (
            Node("decide", reads=(Observation("health", None), Observation("checkout", self.deploy))),
        ))
        self.assertEqual(self.invoke(run=unversioned).verdict, "ABSTAIN")
        self.assertEqual(self.invoke(budget_ms=0).verdict, "ABSTAIN")
        self.assertEqual(self.invoke(args={"target": "unknown", "value": "v0"}).verdict, "ABSTAIN")
        self.assertEqual(self.invoke(args={"target": "checkout", "value": "v0", "approval": True}).verdict, "ABSTAIN")
        self.assertEqual(self.store.count_effects("team"), 0)

    def test_approval_uses_trusted_control_plane(self):
        strict = Guard(self.store, {"rollback": MemoryTool(self.store, ToolPolicy(
            ("checkout",), ("health",), roots=("decide",), requires_approval=True,
        ))})
        args = {"target": "checkout", "value": "v0"}
        self.assertEqual(strict.invoke(self.actor, self.run, "rollback", args, "key").verdict, "ABSTAIN")
        strict.approve(self.other, self.actor, self.run, "rollback", args, ttl_seconds=30)
        self.assertEqual(strict.invoke(self.actor, self.run, "rollback", args, "key").status, "APPLIED")

    def test_check_to_apply_race_conflicts(self):
        tool = self.guard.tools["rollback"]
        original = tool.apply

        def drift(*args):
            self.store.write_resource("team", "health", "changed during dispatch")
            return original(*args)

        tool.apply = drift
        result = self.invoke()
        self.assertEqual((result.verdict, result.status), ("REPAIR_REQUIRED", "CONFLICT"))
        self.assertEqual(self.store.count_effects("team"), 0)

    def test_two_concurrent_writes_to_one_revision_apply_at_most_once(self):
        barrier = Barrier(2)
        tool = self.guard.tools["rollback"]
        original = tool.apply

        def concurrent(*args):
            barrier.wait(timeout=5)
            return original(*args)

        tool.apply = concurrent
        with ThreadPoolExecutor(2) as executor:
            results = list(executor.map(self.invoke, ("first", "second")))
        self.assertEqual(sorted(result.status for result in results), ["APPLIED", "CONFLICT"])
        self.assertEqual(self.store.count_effects("team"), 1)

    def test_shadow_reports_would_block_without_vetoing_or_replaying(self):
        self.store.write_resource("team", "health", "degraded")
        result = self.invoke(mode="SHADOW")
        self.assertEqual((result.verdict, result.status), ("REPAIR_REQUIRED", "SHADOW_APPLIED"))
        self.invoke(mode="SHADOW")
        self.assertEqual(self.store.count_effects("team"), 1)

    def test_proof_rejects_alteration_wrong_key_and_truncation(self):
        self.guard.event(self.actor, self.run, "health", 8)
        self.invoke()
        key = b"local-test-key-" * 4
        bundle = self.guard.proof(self.actor, self.run, key)
        result = verify_bundle(bundle, key)
        self.assertEqual(result["run"], self.run)
        self.assertGreaterEqual(result["records"], 4)
        for invalid, verification_key in ((bundle.replace(b'"APPLIED"', b'"ALTERED"'), key),
                                          (bytes([10]).join(bundle.splitlines()[:-1]), key), (bundle, b"x" * 32)):
            with self.assertRaises(ValueError):
                verify_bundle(invalid, verification_key)
        with self.assertRaises(KeyError):
            self.guard.proof(self.other, self.run, key)


if __name__ == "__main__":
    unittest.main()
