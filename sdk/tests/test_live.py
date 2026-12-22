import unittest
from typing import ClassVar

from agentreconcile.live import Investigator
from agentreconcile.live_models import ModelReply


class ChangingTelemetry:
    target = "test"
    tools: ClassVar[dict[str, str]] = {"health": "Current service health", "traffic": "Observed requests"}

    def __init__(self, flap=False):
        self.reads = {"health": 0, "traffic": 0}
        self.flap = flap

    def read(self, tool, window):
        self.reads[tool] += 1
        version = self.reads[tool] if self.flap else min(2, self.reads[tool])
        return {"state": "healthy"} if tool == "health" else {"requests": version}


class StubModel:
    provider = "test"
    model = "test"

    def __init__(self, bad_citation=False):
        self.stages = []
        self.bad_citation = bad_citation

    def complete(self, stage, payload, schema, timeout):
        self.stages.append(stage)
        if stage == "plan":
            output = {"tools": ["traffic"]}
        elif stage.startswith("analyse:"):
            output = {"finding": "A reading was returned."}
        else:
            citation = "unknown" if self.bad_citation else next(iter(payload["facts"]))
            output = {"findings": [citation], "next_tools": ["traffic"]}
        return ModelReply(output, 10, 5)


class LiveInvestigatorTest(unittest.TestCase):
    def test_changed_evidence_repairs_only_dependent_model_work(self):
        model = StubModel()
        run = Investigator(ChangingTelemetry(), model).run("Is checkout healthy?")
        self.assertEqual(run.status, "verified")
        self.assertEqual(run.repairs, 1)
        self.assertEqual(model.stages.count("analyse:health"), 1)
        self.assertEqual(model.stages.count("analyse:traffic"), 2)
        self.assertEqual(run.input_tokens, 60)
        self.assertEqual(run.reused_analyses, 1)
        self.assertEqual(run.diagnosis["findings"][0]["value"], "healthy")
        self.assertTrue(any(e.kind == "invalidated" and e.tool == "traffic" for e in run.trace))

    def test_repeated_changes_fail_closed(self):
        run = Investigator(ChangingTelemetry(flap=True), StubModel()).run("Check checkout")
        self.assertEqual(run.status, "abstained")
        self.assertIsNone(run.diagnosis)

    def test_full_rerun_spends_an_additional_analysis_on_unchanged_evidence(self):
        model = StubModel()
        run = Investigator(ChangingTelemetry(), model).run("Check checkout", "full_rerun")
        self.assertEqual(run.status, "verified")
        self.assertEqual(model.stages.count("analyse:health"), 2)
        self.assertEqual(run.reused_analyses, 0)

    def test_unknown_citations_fail_closed(self):
        run = Investigator(ChangingTelemetry(), StubModel(bad_citation=True)).run("Check checkout")
        self.assertEqual(run.status, "abstained")
        self.assertIsNone(run.diagnosis)


if __name__ == "__main__":
    unittest.main()
