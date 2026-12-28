import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from curatebench.compare_experiments import compare_experiments, main
from curatebench_evaluation import apply_judge_decisions, evaluate_evidence, judge_request_sha256, match_facts


def fact(pmid, gene, status, **extra):
    return {
        "pmid": pmid,
        "gene": gene,
        "status": status,
        "category": "biological_processes",
        **extra,
    }


def run(pmid, label, **extra):
    return {
        "pmid": pmid,
        "run_id": label.lower(),
        "model": "example/model",
        "test": "B" if label == "B" else "A",
        "strict_valid": True,
        "content_evaluable": True,
        "hit_output_token_limit": False,
        **extra,
    }


def write_csv(path, rows):
    keys = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


class ThreeTrackComparisonTests(unittest.TestCase):
    def test_portable_pilots_reproduce_gene_discovery_without_local_outputs(self):
        studies = (("task1_two_paper_pilot_20261016", "task1_pilot_2papers_20261016"),
                   ("task1_gold8_budgeted_20261016", "task1_gold8_budgeted_20261016"))
        for study, sample in studies:
            with self.subTest(study=study), tempfile.TemporaryDirectory() as tmp:
                bundle = Path(tmp) / "bundle"
                shutil.copytree(Path("results/experiments") / study / "bundle", bundle)
                archive = json.loads((bundle / "comparison/comparison.json").read_text())
                evaluations = [bundle / "evaluation" / track for track in ("A1", "A2", "B")]
                papers = Path("data/samples") / f"{sample}.jsonl"
                output = Path(tmp) / "replay"
                result = compare_experiments(*evaluations, papers, output)
                self.assertEqual(result["coverage"]["status"], "complete_selected_set")
                self.assertEqual(result["gene_discovery"], archive["gene_discovery"])
                next((bundle / "inference/B/parsed").glob("*.json")).write_text("{}")
                with self.assertRaisesRegex(ValueError, "changed bundle file"):
                    compare_experiments(*evaluations, papers, output)

    def _runs_with_manifest(self, root, label, pmids, selected):
        run_dir = root / f"{label.lower()}_source_run"
        metadata_dir = run_dir / "metadata"
        metadata_dir.mkdir(parents=True)
        (run_dir / "manifest.json").write_text(
            json.dumps({"data": {"selected_pmids": selected}}), encoding="utf-8"
        )
        return [
            run(pmid, label, metadata_file=str(metadata_dir / f"{pmid}.json"))
            for pmid in pmids
        ]

    def _state(self, root, label, facts, runs, evidence=()):
        path = root / label.lower()
        path.mkdir()
        (path / "evaluation_state.json").write_text(
            json.dumps(
                {
                    "fact_rows": facts,
                    "evidence_rows": list(evidence),
                    "run_rows": runs,
                    "summary": {"scoring_policy": {"scored_categories": ["biological_processes"]}},
                }
            ),
            encoding="utf-8",
        )
        return path

    def _papers(self, root):
        path = root / "papers.jsonl"
        path.write_text(
            "\n".join(
                json.dumps({"pmid": pmid, "target_genes": ["target-1"]})
                for pmid in ("1", "2", "3")
            )
            + "\n",
            encoding="utf-8",
        )
        return path

    def test_comparison_uses_common_papers_and_separate_score_scopes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = self._papers(root)
            a1 = self._state(
                root,
                "A1",
                [
                    fact("1", "target-1", "TP"),
                    fact("2", "target-1", "TP"),
                    fact("2", "target-1", "FN"),
                    fact("2", "other-2", "TP"),
                    fact("2", "other-3", "FN"),
                ],
                [run("1", "A1"), run("2", "A1", strict_valid=False)],
            )
            a2 = self._state(
                root,
                "A2",
                [
                    fact("2", "target-1", "TP"),
                    fact("2", "target-1", "TP"),
                    fact("2", "other-3", "FN"),
                    fact("3", "target-1", "TP"),
                ],
                [run("2", "A2"), run("3", "A2")],
            )
            blind = self._state(
                root,
                "B",
                [
                    fact("2", "target-1", "TP"),
                    fact("2", "other-2", "TP"),
                    fact("2", "other-3", "FN"),
                ],
                [run("2", "B", hit_output_token_limit=True)],
            )
            output = root / "comparison"
            result = compare_experiments(a1, a2, blind, papers, output)

            self.assertEqual(result["common_pmids"], ["2"])
            self.assertEqual(result["score_stage"], "deterministic_pre_judge")
            self.assertEqual(
                result["tracks"]["A1"]["target_gene_scope"],
                {"TP": 1, "FP": 1, "FN": 1, "precision": 0.5, "recall": 0.5, "f1": 0.5},
            )
            self.assertIsNone(result["tracks"]["B"]["target_gene_scope"])
            self.assertEqual(result["tracks"]["A1"]["native_all_ground_truth_scope"]["f1"], 0.6667)
            self.assertEqual(result["tracks"]["B"]["native_all_ground_truth_scope"]["f1"], 0.8)
            self.assertEqual(result["a2_minus_a1_target"]["f1"], 0.5)
            self.assertEqual(result["b_minus_a1_native"]["f1"], 0.1333)
            self.assertEqual(result["tracks"]["A1"]["run_quality"]["strict_valid_paper_count"], 0)
            self.assertTrue((output / "comparison.json").is_file())
            self.assertTrue((output / "per_paper.csv").is_file())
            with (output / "category_scores.csv").open(encoding="utf-8", newline="") as handle:
                categories = list(csv.DictReader(handle))
            self.assertEqual(len(categories), 25)  # five categories x native A1/A2/B + target A1/A2
            a1_bp = next(
                row for row in categories
                if row["track"] == "A1"
                and row["scope"] == "native_all_ground_truth"
                and row["category"] == "biological_processes"
            )
            self.assertEqual((a1_bp["TP"], a1_bp["FP"], a1_bp["FN"]), ("2", "0", "2"))
            self.assertEqual(a1_bp["score_stage"], "deterministic_pre_judge")
            self.assertFalse(any(row["track"] == "B" and row["scope"] == "target_gene" for row in categories))
            report = (output / "report.md").read_text(encoding="utf-8")
            self.assertIn("same reference denominator", report)
            self.assertIn("Scores by annotated category", report)
            self.assertIn("strict-invalid", " ".join(result["warnings"]))

    def test_judged_comparison_uses_adjusted_fact_rows_and_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = self._papers(root)
            evaluations, judged_dirs = {}, {}
            for label in ("A1", "A2", "B"):
                test = "B" if label == "B" else "A"
                prediction = {
                    "pmid": "2", "model": "example/model", "test": test, "prediction_id": f"{label}:0",
                    "gene": "target-1", "category": "biological_processes",
                    "statement": "target-1 is involved in division", "term": "division", "term_norm": "division",
                    "evidence_sentences": ["Experiment reported division."],
                }
                reference = {"pmid": "2", "gene": "target-1", "category": "biological_processes",
                             "ground_truth_id": "gt", "annotation": "target-1 is involved in cell division",
                             "term": "cell division", "term_norm": "cell division", "ontology_id": ""}
                facts, fact_requests = match_facts([prediction], [reference])
                evidence, evidence_requests = evaluate_evidence([prediction], {"sections": []})
                evaluations[label] = self._state(root, label, facts, [run("2", label)], evidence)
                path = evaluations[label] / "evaluation_state.json"
                state = json.loads(path.read_text())
                state["judge_requests"] = fact_requests + evidence_requests
                path.write_text(json.dumps(state))
                verdicts = [
                    {"equivalent": True, "relation": "exact", "confidence": 1, "reason": "Equivalent in context."},
                    {"supports_fact": "Yes", "evidence_class": "direct_experimental", "experimental_support": True,
                     "experiment_type": "imaging", "faithfulness_score": 8, "hallucination": False,
                     "reason": "A measured phenotype."},
                ]
                decisions = [{**verdict, "request_id": request["request_id"],
                              "request_sha256": judge_request_sha256(request)}
                             for verdict, request in zip(verdicts, state["judge_requests"])]
                judged = root / f"{label.lower()}_judged"
                apply_judge_decisions(state, decisions, output_dir=judged)
                judged_dirs[label] = judged
            result = compare_experiments(
                evaluations["A1"],
                evaluations["A2"],
                evaluations["B"],
                papers,
                root / "out",
                a1_judged=judged_dirs["A1"],
                a2_judged=judged_dirs["A2"],
                b_judged=judged_dirs["B"],
            )
            self.assertEqual(result["score_stage"], "judge_adjusted_complete")
            self.assertEqual(result["tracks"]["A1"]["native_all_ground_truth_scope"]["TP"], 1)
            self.assertEqual(result["tracks"]["B"]["native_all_ground_truth_scope"]["FN"], 0)
            evidence = result["tracks"]["A2"]["reviewed_evidence"]
            self.assertEqual(evidence["reviewed_evidence_sentence_count"], 1)
            self.assertEqual(evidence["mean_best_faithfulness_per_reviewed_fact_1_to_10"], 8.0)
            self.assertEqual(evidence["reviewed_fact_any_direct_experimental_rate"], 1.0)
            with (root / "out" / "category_scores.csv").open(encoding="utf-8", newline="") as handle:
                judged_categories = list(csv.DictReader(handle))
            judged_bp = next(
                row for row in judged_categories
                if row["track"] == "B"
                and row["scope"] == "native_all_ground_truth"
                and row["category"] == "biological_processes"
            )
            self.assertEqual((judged_bp["TP"], judged_bp["FP"], judged_bp["FN"]), ("1", "0", "0"))
            self.assertEqual(judged_bp["score_stage"], "judge_adjusted_complete")
            self.assertIn("Reviewed evidence", (root / "out" / "report.md").read_text())

    def test_rejects_incomplete_judged_inputs_and_missing_target_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = self._papers(root)
            evaluations = {
                label: self._state(root, label, [], [run("2", label)])
                for label in ("A1", "A2", "B")
            }
            with self.assertRaisesRegex(ValueError, "all three tracks or none"):
                compare_experiments(
                    evaluations["A1"], evaluations["A2"], evaluations["B"],
                    papers, root / "out", a1_judged=root / "unused",
                )
            papers.write_text(json.dumps({"pmid": "2", "target_genes": []}) + "\n")
            with self.assertRaisesRegex(ValueError, "target genes are missing"):
                compare_experiments(
                    evaluations["A1"], evaluations["A2"], evaluations["B"],
                    papers, root / "out",
                )

    def test_blind_gene_discovery_counts_factless_genes_and_parse_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = root / "papers.jsonl"
            papers.write_text(
                "\n".join(
                    json.dumps(
                        {
                            "pmid": pmid,
                            "target_genes": ["supplied-1"],
                            "facts": [{"gene_name": name} for name in curated],
                        }
                    )
                    for pmid, curated in (
                        ("1", ["gene-a", "gene-b", "gene-b"]),
                        ("2", ["gene-c"]),
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            parsed_1, parsed_2 = root / "b1.json", root / "b2.json"
            parsed_1.write_text(
                json.dumps(
                    {
                        "example/model": [
                            {"gene_name": "gene-a", "properties": {}},
                            {"gene_name": "novel-x", "properties": {}},
                            {"gene_name": "gene-a", "properties": {}},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            parsed_2.write_text(
                json.dumps({"example/model": {"_parse_error": "incomplete JSON"}}),
                encoding="utf-8",
            )
            evaluations = {}
            for label in ("A1", "A2", "B"):
                runs = [run("1", label), run("2", label)]
                if label == "B":
                    runs[0]["parsed_file"] = str(parsed_1)
                    runs[1]["parsed_file"] = str(parsed_2)
                    runs[1]["parse_error"] = True
                    runs[1]["hit_output_token_limit"] = True
                evaluations[label] = self._state(
                    root,
                    label,
                    [fact("1", "gene-a", "FN"), fact("2", "gene-c", "FN")],
                    runs,
                )
            result = compare_experiments(
                evaluations["A1"], evaluations["A2"], evaluations["B"],
                papers, root / "out",
            )
            blind = result["gene_discovery"]["B"]
            self.assertEqual((blind["TP"], blind["FP"], blind["FN"]), (1, 1, 2))
            self.assertEqual((blind["precision"], blind["recall"], blind["f1"]), (0.5, 0.3333, 0.4))
            self.assertEqual(blind["curated_gene_count"], 3)
            self.assertEqual(blind["discovered_gene_count"], 2)
            self.assertEqual(blind["unavailable_parsed_gene_list_paper_count"], 1)
            with (root / "out" / "per_paper.csv").open(encoding="utf-8", newline="") as handle:
                per_paper = {row["pmid"]: row for row in csv.DictReader(handle)}
            self.assertEqual(per_paper["1"]["b_gene_discovered_gene_count"], "2")
            self.assertEqual(per_paper["2"]["b_gene_FN"], "1")
            self.assertEqual(per_paper["2"]["b_gene_parsed_gene_list_available"], "False")
            report = (root / "out" / "report.md").read_text(encoding="utf-8")
            self.assertIn("B (blind) | 1/1/2", report)
            self.assertIn("Gene discovery does not indicate gene–term fact correctness", report)

    def test_cli_writes_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = self._papers(root)
            evaluations = {
                label: self._state(root, label, [fact("2", "target-1", "TP")], [run("2", label)])
                for label in ("A1", "A2", "B")
            }
            code = main(
                [
                    "--a1-evaluation", str(evaluations["A1"]),
                    "--a2-evaluation", str(evaluations["A2"]),
                    "--b-evaluation", str(evaluations["B"]),
                    "--papers", str(papers),
                    "--output-dir", str(root / "out"),
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue((root / "out" / "report.md").is_file())

    def test_complete_frozen_selection_is_explicit_without_listing_pmids(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = self._papers(root)
            evaluations = {
                label: self._state(
                    root,
                    label,
                    [fact(pmid, "target-1", "FN") for pmid in ("1", "2", "3")],
                    self._runs_with_manifest(root, label, ("1", "2", "3"), ["1", "2", "3"]),
                )
                for label in ("A1", "A2", "B")
            }
            result = compare_experiments(
                evaluations["A1"], evaluations["A2"], evaluations["B"],
                papers, root / "out",
            )
            self.assertEqual(result["coverage"]["status"], "complete_selected_set")
            self.assertEqual(result["coverage"]["tracks"]["A1"]["selected_papers"], 3)
            report = (root / "out" / "report.md").read_text(encoding="utf-8")
            self.assertIn("All papers in the same selected PMID set", report)
            self.assertIn("Common attempted papers scored: 3", report)
            self.assertNotIn("(1, 2, 3)", report)
            self.assertNotIn("not a full-benchmark score", report)
            self.assertIn("selected-but-unattempted papers do not", report)

    def test_partial_selection_discloses_excluded_paper(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = self._papers(root)
            selected = ["1", "2", "3"]
            evaluations = {}
            for label in ("A1", "A2", "B"):
                attempted = ["1", "2"] if label == "A2" else selected
                evaluations[label] = self._state(
                    root,
                    label,
                    [fact(pmid, "target-1", "FN") for pmid in attempted],
                    self._runs_with_manifest(root, label, attempted, selected),
                )
            result = compare_experiments(
                evaluations["A1"], evaluations["A2"], evaluations["B"],
                papers, root / "out",
            )
            self.assertEqual(result["common_pmids"], ["1", "2"])
            self.assertEqual(result["coverage"]["status"], "partial_selected_set")
            self.assertEqual(result["coverage"]["tracks"]["A2"]["selected_not_attempted"], 1)
            self.assertEqual(result["coverage"]["tracks"]["A1"]["attempted_outside_common"], 1)
            report = (root / "out" / "report.md").read_text(encoding="utf-8")
            self.assertIn("only the common attempted subset", report)
            self.assertIn("| A2 | 3 | 2 | 2 | 0 | 1 |", report)

    def test_different_selected_sets_are_not_reported_as_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = self._papers(root)
            evaluations = {}
            for label in ("A1", "A2", "B"):
                selected = ["1", "2"] if label == "A2" else ["1", "2", "3"]
                evaluations[label] = self._state(
                    root,
                    label,
                    [fact(pmid, "target-1", "FN") for pmid in selected],
                    self._runs_with_manifest(root, label, selected, selected),
                )
            result = compare_experiments(
                evaluations["A1"], evaluations["A2"], evaluations["B"],
                papers, root / "out",
            )
            self.assertEqual(result["coverage"]["status"], "selection_mismatch")
            self.assertIn(
                "selected PMID sets differ",
                (root / "out" / "report.md").read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
