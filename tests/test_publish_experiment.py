import json
import tempfile
import unittest
from pathlib import Path

from curatebench.experiment import sha256_file
from curatebench.publish_experiment import publish_experiment


class PublishExperimentTests(unittest.TestCase):
    def make_inputs(self, root: Path, label: str = "A2"):
        run = root / "source" / label / "run"
        evaluation = root / "source" / label / "evaluation"
        judged = root / "source" / label / "judged"
        run.mkdir(parents=True)
        evaluation.mkdir(parents=True)
        judged.mkdir(parents=True)
        manifest = {"run_id": "run-1", "data": {"selected_pmids": ["12", "34"]}}
        (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (run / "summary.json").write_text("{}", encoding="utf-8")
        for pmid in ("12", "34"):
            for folder, suffix in (("prompts", ".txt"), ("raw", ".txt"), ("parsed", ".json"), ("metadata", ".json")):
                path = run / folder / (pmid + suffix)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"{pmid}:{folder}", encoding="utf-8")
        for name in ("prompt.txt", "raw.txt", "parsed.json", "metadata.json"):
            path = run / "calls" / "12" / "001_gene-a" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name, encoding="utf-8")
        (run / "unrelated.bin").write_bytes(b"do not export")
        (evaluation / "evaluation_manifest.json").write_text(
            json.dumps({"source": {"run_id": "run-1", "run_manifest_sha256": sha256_file(run / "manifest.json")}}),
            encoding="utf-8",
        )
        for name in (
            "evaluation_state.json", "summary.json", "fact_level.csv", "evidence_level.csv",
            "model_summary.csv", "run_quality.csv", "judge_requests.jsonl", "judge_prompt_bundle.jsonl",
        ):
            (evaluation / name).write_text(name, encoding="utf-8")
        (judged / "judge_summary.json").write_text("{}", encoding="utf-8")
        for name in ("fact_level_judged.csv", "evidence_level_judged.csv", "model_summary_judged.csv"):
            (judged / name).write_text(name, encoding="utf-8")
        decisions = root / "source" / label / "decisions.jsonl"
        decisions.write_text('{"request_id":"one","reason":"reviewed"}\n', encoding="utf-8")
        return run, evaluation, judged, decisions

    def test_exports_exact_paper_files_and_judge_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run, evaluation, judged, decisions = self.make_inputs(root)
            comparison = root / "source" / "comparison"
            comparison.mkdir()
            (comparison / "comparison.json").write_text("{}", encoding="utf-8")
            (comparison / "category_scores.csv").write_text("track,category,tp,fp,fn\nA2,bp,0,1,2\n", encoding="utf-8")
            (comparison / "report.md").write_text("# Summary\n", encoding="utf-8")
            exact_comparison = root / "source" / "comparison_exact"
            exact_comparison.mkdir()
            (exact_comparison / "comparison.json").write_text('{"stage":"exact"}', encoding="utf-8")
            (exact_comparison / "category_scores.csv").write_text("track,category,tp,fp,fn\nA2,bp,0,2,2\n", encoding="utf-8")
            (exact_comparison / "report.md").write_text("# Exact summary\n", encoding="utf-8")
            output = root / "publication" / "bundle"

            manifest = publish_experiment(
                output=output,
                runs={"A2": run},
                evaluations={"A2": evaluation},
                judged={"A2": judged},
                decisions={"A2": decisions},
                comparison=comparison,
                comparison_exact=exact_comparison,
                pmids=["12"],
                repo_root=root,
            )

            self.assertTrue((output / "inference/A2/calls/12/001_gene-a/prompt.txt").exists())
            self.assertTrue((output / "inference/A2/raw/12.txt").exists())
            self.assertFalse((output / "inference/A2/raw/34.txt").exists())
            self.assertFalse((output / "inference/A2/unrelated.bin").exists())
            self.assertEqual((output / "judged/A2/decisions.jsonl").read_bytes(), decisions.read_bytes())
            self.assertTrue((output / "comparison/report.md").exists())
            self.assertTrue((output / "comparison/category_scores.csv").exists())
            self.assertEqual(
                (output / "comparison/exact/comparison.json").read_text(encoding="utf-8"),
                '{"stage":"exact"}',
            )
            self.assertEqual(
                manifest["comparison_exact_source"], "source/comparison_exact"
            )
            self.assertEqual(manifest["tracks"]["A2"]["exported_pmids"], ["12"])
            self.assertEqual(manifest["tracks"]["A2"]["run_selected_pmids"], ["12", "34"])
            self.assertEqual(manifest["tracks"]["A2"]["run_source"], "source/A2/run")
            for row in manifest["files"]:
                self.assertEqual(sha256_file(output / row["path"]), row["sha256"])

            with self.assertRaises(FileExistsError):
                publish_experiment(output=output, runs={"A2": run}, evaluations={"A2": evaluation})
            self.assertEqual((output / "judged/A2/decisions.jsonl").read_bytes(), decisions.read_bytes())

    def test_mismatched_evaluation_and_nested_output_are_rejected_before_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run, evaluation, _, _ = self.make_inputs(root)
            output = root / "bundle"
            manifest_path = evaluation / "evaluation_manifest.json"
            manifest_path.write_text(json.dumps({"source": {"run_id": "other", "run_manifest_sha256": "wrong"}}), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "different run ID"):
                publish_experiment(output=output, runs={"A2": run}, evaluations={"A2": evaluation})
            self.assertFalse(output.exists())
            with self.assertRaisesRegex(ValueError, "inside any source"):
                publish_experiment(output=run / "bundle", runs={"A2": run}, evaluations={"A2": evaluation})

    def test_overlarge_file_does_not_create_partial_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run, evaluation, _, _ = self.make_inputs(root)
            (run / "raw/12.txt").write_bytes(b"x" * 2_000_001)
            output = root / "bundle"
            with self.assertRaisesRegex(ValueError, "exceeds"):
                publish_experiment(output=output, runs={"A2": run}, evaluations={"A2": evaluation})
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
