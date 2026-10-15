import csv
import json
import tempfile
import unittest
from pathlib import Path

from curatebench_evaluation import apply_judge_decisions, evaluate_tracked_run


def _metadata(pmid, *, parse_error, hit_limit=False):
    checks_pass = not parse_error
    return {
        "schema_version": "1.0",
        "run_id": "synthetic-run",
        "status": "invalid",
        "pmid": pmid,
        "model": "example/model",
        "task": "task1",
        "test": "A",
        "parsed_file": f"parsed/{pmid}.json",
        "parse_error": parse_error,
        "hit_output_token_limit": hit_limit,
        "prompt_truncated": False,
        "input_tokens": 100,
        "output_tokens": 50,
        "elapsed_seconds": 1.0,
        "validation": {
            "valid": False,
            "checks": {
                "json_valid": checks_pass,
                "schema_valid": checks_pass,
                "target_genes_valid": checks_pass,
                "statement_templates_valid": checks_pass,
                "verbatim_evidence_valid": checks_pass,
            },
        },
    }


class TrackedEvaluationTests(unittest.TestCase):
    def test_tracked_run_scores_only_annotated_categories_and_keeps_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_dir = root / "runs" / "synthetic-run"
            (run_dir / "metadata").mkdir(parents=True)
            (run_dir / "parsed").mkdir()
            manifest = {
                "schema_version": "1.0",
                "run_id": "synthetic-run",
                "status": "interrupted",
                "task": "task1",
                "test": "A",
                "model": {"id": "example/model"},
                "data": {"selected_pmids": ["1", "2"]},
            }
            (run_dir / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )

            papers = [
                {
                    "pmid": "1",
                    "sections": [
                        {"section_type": "RESULTS", "text": "abc-1 controls cell cycle."}
                    ],
                    "facts": [
                        {
                            "category": "biological_processes",
                            "gene_name": "abc-1",
                            "ontology_id": "GO:0007049",
                            "ontology_label": "cell cycle",
                            "statement": "abc-1 is annotated to the biological process cell cycle",
                        }
                    ],
                },
                {
                    "pmid": "2",
                    "sections": [
                        {"section_type": "RESULTS", "text": "xyz-1 binds ATP."}
                    ],
                    "facts": [
                        {
                            "category": "molecular_functions",
                            "gene_name": "xyz-1",
                            "ontology_id": "GO:0005524",
                            "ontology_label": "ATP binding",
                            "statement": "xyz-1 is annotated to the molecular function ATP binding",
                        }
                    ],
                },
            ]
            gt_file = root / "papers.jsonl"
            gt_file.write_text(
                "".join(json.dumps(record) + "\n" for record in papers),
                encoding="utf-8",
            )

            response = [
                {
                    "gene_name": "abc-1",
                    "properties": {
                        "biological_processes": [
                            {
                                "statement": "abc-1 is involved in cell cycle",
                                "evidence_sentences": ["abc-1 controls cell cycle."],
                            }
                        ],
                        "molecular_functions": [],
                        "gene_expression": [],
                        "relevance_to_disease": [],
                        "interactions": [
                            {
                                "statement": "abc-1 interacts with xyz-1",
                                "evidence_sentences": ["abc-1 controls cell cycle."],
                            }
                        ],
                        "pathways": [],
                        "modifiers": [],
                    },
                }
            ]
            (run_dir / "parsed" / "1.json").write_text(
                json.dumps({"example/model": response}), encoding="utf-8"
            )
            (run_dir / "metadata" / "1.json").write_text(
                json.dumps(_metadata("1", parse_error=False)), encoding="utf-8"
            )
            (run_dir / "parsed" / "2.json").write_text(
                json.dumps(
                    {"example/model": {"_raw": "unfinished", "_parse_error": True}}
                ),
                encoding="utf-8",
            )
            (run_dir / "metadata" / "2.json").write_text(
                json.dumps(_metadata("2", parse_error=True, hit_limit=True)),
                encoding="utf-8",
            )

            output_dir = root / "evaluation"
            result = evaluate_tracked_run(run_dir, gt_file, output_dir)

            summary = result["model_summary"][0]
            self.assertEqual((summary["TP"], summary["FP"], summary["FN"]), (1, 0, 1))
            self.assertEqual(summary["precision"], 1.0)
            self.assertEqual(summary["recall"], 0.5)
            self.assertEqual(summary["unscored_prediction_count"], 1)
            self.assertEqual(summary["content_evaluable_papers"], 1)

            interaction = next(
                row for row in result["fact_rows"] if row["category"] == "interactions"
            )
            self.assertEqual(interaction["status"], "UNSCORED_NO_GROUND_TRUTH")
            self.assertFalse(interaction["scoring_eligible"])

            quality = result["summary"]["run_quality"]
            self.assertEqual(quality["attempted_papers"], 2)
            self.assertEqual(quality["parse_error_papers"], 1)
            self.assertEqual(quality["output_limit_papers"], 1)
            self.assertFalse(result["summary"]["judge"]["executed"])

            expected_files = {
                "fact_level.csv",
                "evidence_level.csv",
                "model_summary.csv",
                "run_quality.csv",
                "summary.json",
                "evaluation_manifest.json",
                "judge_requests.jsonl",
                "judge_prompt_bundle.jsonl",
                "evaluation_state.json",
            }
            self.assertTrue(all((output_dir / name).is_file() for name in expected_files))
            with open(output_dir / "fact_level.csv", newline="", encoding="utf-8") as handle:
                statuses = {row["status"] for row in csv.DictReader(handle)}
            self.assertEqual(statuses, {"TP", "FN", "UNSCORED_NO_GROUND_TRUTH"})

    def test_judge_enforces_one_to_one_and_reports_task2_fact_metrics(self):
        def fact(prediction_id, status, ground_truth_id):
            return {
                "prediction_id": prediction_id,
                "pmid": "1",
                "model": "example/model",
                "test": "A",
                "gene": "abc-1",
                "category": "biological_processes",
                "statement": prediction_id,
                "term": prediction_id,
                "status": status,
                "match_method": "unmatched",
                "ground_truth_id": ground_truth_id,
            }

        facts = [
            fact("p-low", "FP", "gt-1"),
            fact("p-high", "FP", "gt-1"),
            fact("", "FN", "gt-1"),
            fact("p-exact", "TP", "gt-2"),
            fact("p-conflict", "FP", "gt-2"),
        ]

        def evidence(prediction_id, sentence, request_id):
            return {
                "judge_request_id": request_id,
                "prediction_id": prediction_id,
                "pmid": "1",
                "model": "example/model",
                "test": "A",
                "gene": "abc-1",
                "category": "biological_processes",
                "statement": prediction_id,
                "evidence_sentence": sentence,
                "from_paper": True,
                "section_type": "RESULTS",
                "experimental_section": True,
                "background_section": False,
                "hallucination": False,
                "missing_evidence": False,
            }

        evidence_rows = [
            evidence("p-low", "direct sentence", "ev-direct"),
            evidence("p-low", "background sentence", "ev-background"),
            # Same text, different occurrence: a decision for the first row
            # must not silently annotate this one as well.
            evidence("p-low", "background sentence", "ev-background-duplicate"),
            evidence("p-high", "speculative sentence", "ev-speculative"),
        ]
        requests = [
            {
                "request_id": "fact-low",
                "task": "task1_fact_equivalence",
                "prediction_id": "p-low",
                "ground_truth_id": "gt-1",
                "model": "example/model",
                "pmid": "1",
            },
            {
                "request_id": "fact-high",
                "task": "task1_fact_equivalence",
                "prediction_id": "p-high",
                "ground_truth_id": "gt-1",
                "model": "example/model",
                "pmid": "1",
            },
            {
                "request_id": "fact-conflict",
                "task": "task1_fact_equivalence",
                "prediction_id": "p-conflict",
                "ground_truth_id": "gt-2",
                "model": "example/model",
                "pmid": "1",
            },
        ]
        evidence_specs = [
            ("ev-direct", "p-low", "direct sentence"),
            ("ev-background", "p-low", "background sentence"),
            ("ev-speculative", "p-high", "speculative sentence"),
        ]
        requests.extend(
            {
                "request_id": request_id,
                "task": "task2_evidence_support",
                "prediction_id": prediction_id,
                "evidence_sentence": sentence,
            }
            for request_id, prediction_id, sentence in evidence_specs
        )
        decisions = [
            {"request_id": "fact-low", "equivalent": True, "confidence": 0.6},
            {"request_id": "fact-high", "equivalent": True, "confidence": 0.9},
            {"request_id": "fact-conflict", "equivalent": True, "confidence": 0.99},
            {
                "request_id": "ev-direct",
                "supports_fact": "Yes",
                "evidence_class": "direct_experimental",
                "experimental_support": True,
                "faithfulness_score": 8,
                "hallucination": False,
            },
            {
                "request_id": "ev-background",
                "supports_fact": "Partial/Weak",
                "evidence_class": "background_only",
                "experimental_support": False,
                "faithfulness_score": 5,
                "hallucination": False,
            },
            {
                "request_id": "ev-speculative",
                "supports_fact": "No",
                "evidence_class": "interpretive_or_speculative",
                "experimental_support": False,
                "faithfulness_score": 2,
                "hallucination": True,
            },
        ]

        with tempfile.TemporaryDirectory() as directory:
            judged = apply_judge_decisions(
                {"fact_rows": facts, "evidence_rows": evidence_rows},
                decisions,
                requests=requests,
                output_dir=directory,
            )

        by_prediction = {
            row["prediction_id"]: row
            for row in judged["fact_rows"]
            if row["prediction_id"]
        }
        self.assertEqual(by_prediction["p-high"]["status"], "TP")
        self.assertEqual(by_prediction["p-low"]["status"], "FP")
        self.assertEqual(
            by_prediction["p-low"]["judge_assignment"],
            "ground_truth_already_matched",
        )
        self.assertEqual(by_prediction["p-exact"]["status"], "TP")
        self.assertEqual(by_prediction["p-conflict"]["status"], "FP")
        self.assertEqual(
            by_prediction["p-conflict"]["judge_assignment"],
            "ground_truth_already_matched",
        )
        self.assertEqual(
            sum(row["status"] == "TP" for row in judged["fact_rows"]), 2
        )

        summary = judged["model_summary"][0]
        self.assertEqual(summary["sentence_direct_experimental_rate"], 0.3333)
        self.assertEqual(summary["sentence_background_only_rate"], 0.3333)
        self.assertEqual(
            summary["sentence_interpretive_or_speculative_rate"], 0.3333
        )
        self.assertEqual(summary["sentence_hallucinated_rate"], 0.3333)
        self.assertEqual(
            summary["fact_with_any_direct_experimental_evidence_rate"], 0.5
        )
        self.assertEqual(
            summary["fact_with_any_hallucinated_evidence_rate"], 0.0
        )
        self.assertEqual(
            summary["judge_fact_with_any_hallucinated_evidence_rate"], 0.5
        )
        self.assertEqual(summary["avg_best_evidence_faithfulness_per_fact"], 5.0)
        duplicate = next(
            row
            for row in judged["evidence_rows"]
            if row["judge_request_id"] == "ev-background-duplicate"
        )
        self.assertNotIn("judge_faithfulness_score", duplicate)
        self.assertEqual(
            judged["judge_summary"]["score_stage"], "judge_adjusted_complete"
        )


if __name__ == "__main__":
    unittest.main()
