import json
import tempfile
import unittest
from pathlib import Path

from curatebench.judge_runner import (
    parse_and_validate_decision,
    run_judge_bundle,
)


class FakeBackend:
    def __init__(self):
        self.calls = []

    def provenance(self):
        return {"provider": "fake", "model": "fake-judge-v1"}

    def generate(self, prompt, task):
        self.calls.append((prompt, task))
        if task == "task1_fact_equivalence":
            if len([call for call in self.calls if call[1] == task]) == 1:
                return "not json", {"input_tokens": 10, "output_tokens": 2}
            return (
                json.dumps(
                    {
                        "equivalent": False,
                        "relation": "related",
                        "confidence": 0.9,
                        "reason": "Related but not the same annotation.",
                    }
                ),
                {"input_tokens": 10, "output_tokens": 20},
            )
        return (
            json.dumps(
                {
                    "supports_fact": "Yes",
                    "evidence_class": "direct_experimental",
                    "experimental_support": True,
                    "experiment_type": "loss-of-function assay",
                    "faithfulness_score": 9,
                    "hallucination": False,
                    "reason": "The result directly supports the fact.",
                }
            ),
            {"input_tokens": 12, "output_tokens": 24},
        )


class JudgeRunnerTests(unittest.TestCase):
    def test_validation_attaches_request_id_and_rejects_bad_types(self):
        request = {
            "request_id": "request-1",
            "task": "task1_fact_equivalence",
        }
        decision, validation = parse_and_validate_decision(
            request,
            '{"equivalent":true,"relation":"exact","confidence":0.8,'
            '"reason":"same"}',
        )
        self.assertTrue(validation["valid"])
        self.assertEqual(decision["request_id"], "request-1")

        decision, validation = parse_and_validate_decision(
            request,
            '{"equivalent":"yes","relation":"exact","confidence":2,'
            '"reason":"same"}',
        )
        self.assertIsNone(decision)
        self.assertIn("equivalent_must_be_boolean", validation["errors"])
        self.assertIn("confidence_must_be_between_0_and_1", validation["errors"])

    def test_run_retries_invalid_json_and_resumes_without_new_calls(self):
        requests = [
            {
                "request_id": "fact-1",
                "task": "task1_fact_equivalence",
                "prompt": "Judge the fact pair and return JSON.",
            },
            {
                "request_id": "evidence-1",
                "task": "task2_evidence_support",
                "prompt": "Judge the evidence and return JSON.",
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "bundle.jsonl"
            bundle.write_text(
                "".join(json.dumps(row) + "\n" for row in requests),
                encoding="utf-8",
            )
            output = root / "judge-run"
            backend = FakeBackend()
            result = run_judge_bundle(
                bundle,
                output,
                backend,
                max_attempts=2,
            )

            self.assertEqual(result["manifest"]["counts"]["valid"], 2)
            self.assertEqual(len(result["decisions"]), 2)
            self.assertEqual(len(backend.calls), 3)
            self.assertTrue((output / "decisions.jsonl").is_file())
            self.assertTrue((output / "manifest.json").is_file())
            self.assertTrue(any((output / "raw").rglob("attempt-01.txt")))

            resumed = run_judge_bundle(
                bundle,
                output,
                backend,
                max_attempts=2,
            )
            self.assertEqual(resumed["manifest"]["counts"]["valid"], 2)
            self.assertEqual(len(backend.calls), 3)
            self.assertEqual(resumed["manifest"]["skipped_this_invocation"], 2)


if __name__ == "__main__":
    unittest.main()
