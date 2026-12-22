import unittest

from bench.mutation_sandbox import POLICIES, SCENARIOS, evaluate, simulate


class MutationSandboxTest(unittest.TestCase):
    def cell(self, scenario, policy, trials=40):
        return evaluate(SCENARIOS[scenario], policy, trials)

    def test_simulation_is_deterministic(self):
        for policy in POLICIES:
            self.assertEqual(simulate(SCENARIOS["churn"], policy, 3), simulate(SCENARIOS["churn"], policy, 3))

    def test_dependency_drift_escapes_target_only_occ_but_not_the_commit_gate(self):
        occ = self.cell("dependency_drift", "naive_occ")
        gate = self.cell("dependency_drift", "selective_proxy")
        self.assertGreater(occ["stale_applied"], 0)
        self.assertEqual(gate["stale_applied"], 0)
        self.assertEqual(gate["prevented_stale_mutations"], occ["stale_applied"])
        self.assertGreater(gate["tokens_saved_vs_full_rerun"], 0)

    def test_target_only_drift_is_caught_by_naive_occ(self):
        self.assertEqual(self.cell("target_drift", "naive_occ")["stale_applied"], 0)

    def test_validation_is_pure_overhead_when_nothing_changes(self):
        quiet = self.cell("no_drift", "no_validation")
        gate = self.cell("no_drift", "selective_proxy")
        self.assertEqual(quiet["stale_applied"], 0)
        self.assertEqual(quiet["mean_tokens"], gate["mean_tokens"])
        self.assertLess(quiet["mean_latency_ms"], gate["mean_latency_ms"])

    def test_preflight_only_dependencies_miss_a_late_race_that_a_transaction_catches(self):
        self.assertEqual(self.cell("late_dependency_drift", "selective_proxy")["stale_applied"], 40)
        self.assertEqual(self.cell("late_dependency_drift", "selective_transactional")["stale_applied"], 0)

    def test_irrelevant_drift_does_not_trigger_selective_repair(self):
        gate = self.cell("irrelevant_drift", "selective_proxy")
        concord = self.cell("irrelevant_drift", "concord_refresh")
        self.assertEqual(gate["false_drift_blocks"], 0)
        self.assertLess(gate["mean_tokens"], concord["mean_tokens"])


if __name__ == "__main__":
    unittest.main()
