import csv
import json
import tempfile
import unittest
from pathlib import Path

from curatebench_evaluation import (
    apply_judge_decisions,
    build_judge_prompt,
    evaluate_tracked_run,
    judge_request_sha256,
)


def _metadata(pmid, *, parse_error, hit_limit=False, run_id="synthetic-run"):
    checks_pass = not parse_error
    return {
        "schema_version": "1.0",
        "run_id": run_id,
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
    def test_evidence_judge_prompt_separates_exact_quote_from_hallucination(self):
        prompt = build_judge_prompt({
            "task": "task2_evidence_support",
            "gene_statement": "abc-1 is involved in cell cycle",
            "evidence_sentence": "A near-verbatim source sentence.",
            "from_paper": False,
            "section_type": "INTRO",
        })
        self.assertIn("literal-string check", prompt)
        self.assertIn("near-verbatim source-grounded quote", prompt)
        self.assertIn("materially invented or unsupported", prompt)
        self.assertIn("Exact sentence found in paper: False", prompt)

    def test_target_scoped_scores_preserve_native_and_penalize_off_target_hits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_dir = root / "synthetic-targeted"
            (run_dir / "metadata").mkdir(parents=True)
            (run_dir / "parsed").mkdir()
            (run_dir / "manifest.json").write_text(json.dumps({
                "run_id": "synthetic-targeted",
                "status": "complete",
                "test": "A",
                "model": {"id": "example/model"},
                "data": {"selected_pmids": ["7"]},
            }), encoding="utf-8")
            paper = {
                "pmid": "7",
                "target_genes": ["ABC-1"],
                "target_gene_source": "title_abstract",
                "sections": [{"section_type": "RESULTS", "text": "Results."}],
                "facts": [
                    {"gene_name": "abc-1", "category": "biological_processes",
                     "ontology_label": "cell cycle", "ontology_id": "GO:1"},
                    {"gene_name": "abc-1", "category": "molecular_functions",
                     "ontology_label": "ATP binding", "ontology_id": "GO:2"},
                    {"gene_name": "off-1", "category": "biological_processes",
                     "ontology_label": "growth", "ontology_id": "GO:3"},
                    {"gene_name": "off-2", "category": "molecular_functions",
                     "ontology_label": "actin binding", "ontology_id": "GO:4"},
                ],
            }
            gt_file = root / "papers.jsonl"
            gt_file.write_text(json.dumps(paper) + "\n", encoding="utf-8")
            response = [
                {"gene_name": "abc-1", "properties": {
                    "biological_processes": [{"statement": "abc-1 is involved in cell cycle"}]}},
                {"gene_name": "off-1", "properties": {
                    "biological_processes": [{"statement": "off-1 is involved in growth"}]}},
                {"gene_name": "ghost-1", "properties": {
                    "biological_processes": [{"statement": "ghost-1 is involved in growth"}]}},
            ]
            (run_dir / "parsed" / "7.json").write_text(
                json.dumps({"example/model": response}), encoding="utf-8"
            )
            (run_dir / "metadata" / "7.json").write_text(
                json.dumps(_metadata("7", parse_error=False, run_id="synthetic-targeted")), encoding="utf-8"
            )

            result = evaluate_tracked_run(run_dir, gt_file, root / "evaluation")
            native = result["model_summary"][0]
            paper_row = result["run_rows"][0]
            self.assertEqual((native["TP"], native["FP"], native["FN"]), (2, 1, 2))
            self.assertEqual(
                (native["target_scoped_TP"], native["target_scoped_FP"], native["target_scoped_FN"]),
                (1, 2, 1),
            )
            self.assertEqual(native["target_scoped_precision"], 0.3333)
            self.assertEqual(native["target_scoped_recall"], 0.5)
            self.assertEqual(native["target_scoped_f1"], 0.4)
            self.assertEqual(native["target_scoped_out_of_target_prediction_count"], 2)
            self.assertEqual(native["target_scoped_out_of_target_native_tp_count"], 1)
            self.assertEqual(native["target_scoped_ground_truth_fact_count"], 2)
            self.assertEqual(native["target_gene_source_counts"], {"title_abstract": 1})
            self.assertEqual(paper_row["target_gene_source"], "title_abstract")
            self.assertEqual(paper_row["target_scope_status"], "scored")
            self.assertEqual(result["summary"]["schema_version"], "1.2")
            with (root / "evaluation" / "model_summary.csv").open(
                newline="", encoding="utf-8"
            ) as handle:
                csv_row = next(csv.DictReader(handle))
            self.assertEqual(csv_row["target_scoped_FP"], "2")
            # The supplementary score must never mutate native fact matches.
            native_off_target_hit = next(
                row for row in result["fact_rows"]
                if row["gene"] == "off-1" and row["status"] == "TP"
            )
            self.assertEqual(native_off_target_hit["match_method"], "exact_term")

    def test_target_scope_is_null_for_open_test_and_missing_targets(self):
        for test, targets, expected_status in (
            ("B", ["abc-1"], "not_applicable_test_B"),
            ("A", [], "incomplete_target_scope"),
        ):
            with self.subTest(test=test, targets=targets), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                run_dir = root / "run"
                (run_dir / "metadata").mkdir(parents=True)
                (run_dir / "parsed").mkdir()
                (run_dir / "manifest.json").write_text(json.dumps({
                    "run_id": "run", "test": test,
                    "model": {"id": "example/model"},
                    "data": {"selected_pmids": ["1"]},
                }), encoding="utf-8")
                (run_dir / "metadata" / "1.json").write_text(
                    json.dumps({**_metadata("1", parse_error=True, run_id="run"), "test": test}),
                    encoding="utf-8",
                )
                (run_dir / "parsed" / "1.json").write_text(
                    json.dumps({"example/model": {"_parse_error": True}}),
                    encoding="utf-8",
                )
                gt_file = root / "papers.jsonl"
                gt_file.write_text(json.dumps({
                    "pmid": "1", "target_genes": targets,
                    "target_gene_source": "title_abstract" if targets else "none",
                    "sections": [],
                    "facts": [{"gene_name": "abc-1", "category": "biological_processes",
                               "ontology_label": "cell cycle", "ontology_id": "GO:1"}],
                }) + "\n", encoding="utf-8")
                result = evaluate_tracked_run(run_dir, gt_file, root / "evaluation")
                summary = result["model_summary"][0]
                self.assertEqual((summary["TP"], summary["FP"], summary["FN"]), (0, 0, 1))
                self.assertEqual(summary["target_scope_status"], expected_status)
                self.assertIsNone(summary["target_scoped_recall"])
                self.assertIsNone(summary["target_scoped_FN"])
                self.assertEqual(
                    result["run_rows"][0]["target_scope_status"],
                    "not_applicable_test_B" if test == "B" else "missing_target_genes",
                )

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

        by_request = {r["request_id"]: r for r in requests}
        for decision in decisions:
            request = by_request[decision["request_id"]]
            decision["request_sha256"] = judge_request_sha256(request)
            decision["reason"] = "Test verdict"
            if request["task"] == "task1_fact_equivalence":
                decision["relation"] = "exact"
            else:
                decision["experiment_type"] = None

        with tempfile.TemporaryDirectory() as directory:
            judged = apply_judge_decisions(
                {"fact_rows": facts, "evidence_rows": evidence_rows, "judge_requests": requests},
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
