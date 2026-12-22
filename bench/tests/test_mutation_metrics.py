import unittest

from bench.mutation_metrics import (
    MutationObservation, TaskOutcome, drift_adjusted_goodput, mutation_counts, paired_work_savings,
)


class MutationMetricsTest(unittest.TestCase):
    def test_retries_and_preflight_apply_conflicts_count_one_prevented_action(self):
        attempts = [
            MutationObservation("rollback", "GUARD", "DRIFT_BLOCKED", True, "PREFLIGHT"),
            MutationObservation("rollback", "GUARD", "DRIFT_BLOCKED", True, "APPLY"),
            MutationObservation("rollback", "GUARD", "APPLIED", False, "APPLY"),
        ]
        result = mutation_counts(attempts)
        self.assertEqual(result["prevented_stale_mutations"], 1)
        self.assertEqual(result["preflight_prevented"], 1)
        self.assertEqual(result["apply_prevented"], 1)
        self.assertEqual(result["stale_actions_applied"], 0)

    def test_shadow_and_unrelated_denials_have_no_prevention_credit(self):
        result = mutation_counts([
            MutationObservation("shadow", "SHADOW", "WOULD_BLOCK", True, "PREFLIGHT"),
            MutationObservation("permission", "GUARD", "OTHER_BLOCK", True, "PREFLIGHT"),
            MutationObservation("blocked-unknown", "GUARD", "DRIFT_BLOCKED", None, "PREFLIGHT"),
            MutationObservation("false-block", "GUARD", "DRIFT_BLOCKED", False, "PREFLIGHT"),
            MutationObservation("escape", "GUARD", "APPLIED", True, "APPLY"),
            MutationObservation("shadow-effect", "SHADOW", "APPLIED", True, "APPLY"),
        ])
        self.assertEqual(result["prevented_stale_mutations"], 0)
        self.assertEqual(result["shadow_confirmed_would_block"], 1)
        self.assertEqual(result["unknown_action_outcomes"], 1)
        self.assertEqual(result["false_drift_blocks"], 1)
        self.assertEqual(result["stale_actions_applied"], 2)

    def test_policy_freshness_and_strict_freshness_have_separate_numerators(self):
        result = drift_adjusted_goodput([
            TaskOutcome("fresh", True, True, True, True, True),
            TaskOutcome("bounded", True, True, True, False, True),
            TaskOutcome("late", True, True, True, True, False),
            TaskOutcome("abstained", False, None, None, None, True),
            TaskOutcome("stale", True, True, False, False, True),
        ], gpu_seconds=10, dollars=2)
        self.assertEqual(result["offered_tasks"], 5)
        self.assertEqual(result["valid_per_gpu_second"], 0.2)
        self.assertEqual(result["strict_per_gpu_second"], 0.1)
        self.assertEqual(result["valid_per_dollar"], 1)
        self.assertEqual(result["cost_per_valid_task"], 1)

    def test_unknown_or_zero_expenditure_has_no_goodput_rate(self):
        task = TaskOutcome("fresh", True, True, True, True, True)
        result = drift_adjusted_goodput([task], gpu_seconds=None, dollars=0)
        self.assertIsNone(result["valid_per_gpu_second"])
        self.assertIsNone(result["valid_per_dollar"])
        self.assertEqual(result["cost_per_valid_task"], 0)
        with self.assertRaises(ValueError):
            drift_adjusted_goodput([task, task], gpu_seconds=1, dollars=1)

    def test_paired_savings_preserve_baseline_wins_and_report_incomplete_coverage(self):
        result = paired_work_savings(
            {"matched": 10, "baseline-only": 90, "unknown": None},
            {"matched": 12, "unknown": 8},
        )
        self.assertEqual(result, {"matched_pairs": 1, "unmatched_or_unknown": 2, "mean_work_saved": -2})
        self.assertIsNone(paired_work_savings({}, {"missing-nonaligned": 3})["mean_work_saved"])


if __name__ == "__main__":
    unittest.main()
