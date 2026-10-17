import csv
import json
import tempfile
import unittest
from pathlib import Path

from curatebench.compare_tracks import compare_tracks, main


def fact(pmid, gene, status):
    return {"pmid": pmid, "gene": gene, "status": status}


def run(pmid, run_id, **overrides):
    row = {
        "pmid": pmid,
        "run_id": run_id,
        "model": "example/model",
        "test": "A",
        "content_evaluable": True,
        "strict_valid": True,
        "json_valid": True,
        "schema_valid": True,
        "target_genes_valid": True,
        "statement_templates_valid": True,
        "verbatim_evidence_valid": True,
        "parse_error": False,
        "hit_output_token_limit": False,
        "prompt_truncated": False,
        "input_tokens": 100,
        "output_tokens": 20,
        "elapsed_seconds": 2,
    }
    row.update(overrides)
    return row


class CompareTracksTests(unittest.TestCase):
    def _write_state(self, directory, facts, runs):
        directory.mkdir()
        (directory / "evaluation_state.json").write_text(
            json.dumps({"fact_rows": facts, "run_rows": runs}), encoding="utf-8"
        )

    def test_comparison_uses_overlap_and_target_gene_primary_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = root / "papers.jsonl"
            papers.write_text(
                "\n".join(
                    json.dumps({"pmid": pmid, "target_genes": genes})
                    for pmid, genes in (
                        ("1", ["only-a1"]),
                        ("2", ["ABC-1"]),
                        ("3", ["only-a2"]),
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            a1, a2 = root / "a1", root / "a2"
            self._write_state(
                a1,
                [
                    fact("1", "only-a1", "TP"),
                    fact("2", "abc-1", "TP"),
                    fact("2", "abc-1", "FN"),
                    fact("2", "off-target", "FP"),
                ],
                [run("1", "a1"), run("2", "a1", input_tokens=120, elapsed_seconds=3)],
            )
            self._write_state(
                a2,
                [
                    fact("2", "abc-1", "TP"),
                    fact("2", "abc-1", "TP"),
                    fact("2", "off-target", "FN"),
                    fact("3", "only-a2", "TP"),
                ],
                [
                    run("2", "a2", input_tokens=240, output_tokens=30, elapsed_seconds=7),
                    run("3", "a2"),
                ],
            )
            output = root / "comparison"
            result = compare_tracks(a1, a2, papers, output)

            self.assertEqual(result["overlap_pmids"], ["2"])
            a1_primary = result["tracks"]["a1"]["primary_target_gene_scope"]
            a2_primary = result["tracks"]["a2"]["primary_target_gene_scope"]
            self.assertEqual(a1_primary["TP"], 1)
            self.assertEqual(a1_primary["FP"], 1)
            self.assertEqual(a1_primary["FN"], 1)
            self.assertEqual(a1_primary["f1"], 0.5)
            self.assertEqual(a2_primary["TP"], 2)
            self.assertEqual(a2_primary["f1"], 1.0)
            self.assertEqual(
                result["tracks"]["a1"]["secondary_native_all_ground_truth_scope"]["FP"],
                1,
            )
            self.assertEqual(result["tracks"]["a1"]["out_of_target_scored_prediction_count"], 1)
            self.assertEqual(result["a2_minus_a1"]["primary_target_gene_scope"]["f1"], 0.5)
            self.assertEqual(
                result["a2_minus_a1"]["run_quality"]["a2_over_a1_total_input_tokens_ratio"],
                2.0,
            )
            self.assertTrue((output / "comparison.json").is_file())
            self.assertTrue((output / "track_summary.csv").is_file())
            self.assertTrue((output / "per_paper.csv").is_file())
            with (output / "track_summary.csv").open(encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["track"] for row in rows], ["A1", "A2"])

    def test_primary_score_penalizes_out_of_target_predictions_but_not_truth(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = root / "papers.jsonl"
            papers.write_text(
                json.dumps({"pmid": "7", "target_genes": ["abc-1"]}) + "\n",
                encoding="utf-8",
            )
            a1, a2 = root / "a1", root / "a2"
            facts = [
                fact("7", "abc-1", "TP"),
                fact("7", "off-target", "FP"),
                fact("7", "off-target-hit", "TP"),
                fact("7", "off-target", "FN"),
            ]
            self._write_state(a1, facts, [run("7", "a1")])
            self._write_state(a2, facts, [run("7", "a2")])

            result = compare_tracks(a1, a2, papers, root / "out")
            primary = result["tracks"]["a1"]["primary_target_gene_scope"]
            native = result["tracks"]["a1"]["secondary_native_all_ground_truth_scope"]
            self.assertEqual((primary["TP"], primary["FP"], primary["FN"]), (1, 2, 0))
            self.assertEqual((native["TP"], native["FP"], native["FN"]), (2, 1, 1))
            self.assertEqual(primary["precision"], 0.3333)
            self.assertEqual(primary["recall"], 1.0)
            self.assertEqual(primary["f1"], 0.5)
            self.assertEqual(result["tracks"]["a1"]["out_of_target_scored_prediction_count"], 2)
            with (root / "out" / "per_paper.csv").open(encoding="utf-8") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual((row["a1_primary_TP"], row["a1_primary_FP"], row["a1_primary_FN"]), ("1", "2", "0"))
            self.assertIn("out-of-target native TP scored as primary FP", result["policy"]["primary_score"])
            self.assertEqual(facts[-2]["status"], "TP")

    def test_no_overlap_is_rejected_clearly(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = root / "papers.jsonl"
            papers.write_text(
                json.dumps({"pmid": "1", "target_genes": ["abc-1"]}) + "\n"
                + json.dumps({"pmid": "2", "target_genes": ["def-2"]}) + "\n",
                encoding="utf-8",
            )
            a1, a2 = root / "a1", root / "a2"
            self._write_state(a1, [], [run("1", "a1")])
            self._write_state(a2, [], [run("2", "a2")])
            with self.assertRaisesRegex(ValueError, "no overlapping PMIDs"):
                compare_tracks(a1, a2, papers, root / "out")

    def test_cli_writes_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            papers = root / "papers.jsonl"
            papers.write_text(
                json.dumps({"pmid": "1", "target_genes": ["abc-1"]}) + "\n",
                encoding="utf-8",
            )
            a1, a2 = root / "a1", root / "a2"
            self._write_state(a1, [fact("1", "abc-1", "TP")], [run("1", "a1")])
            self._write_state(a2, [fact("1", "abc-1", "TP")], [run("1", "a2")])
            output = root / "out"
            code = main(
                [
                    "--a1-evaluation", str(a1),
                    "--a2-evaluation", str(a2),
                    "--papers", str(papers),
                    "--output-dir", str(output),
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue((output / "comparison.json").is_file())


if __name__ == "__main__":
    unittest.main()
