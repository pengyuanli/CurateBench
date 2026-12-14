import json
import tempfile
import unittest
from pathlib import Path

from curatebench_evaluation import evaluate_tracked_run, load_prepared_papers


class AnnotationLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = self.root / "run"
        self.data = self.root / "papers.jsonl"
        (self.run / "metadata").mkdir(parents=True)
        (self.run / "parsed").mkdir()
        (self.run / "manifest.json").write_text(json.dumps({
            "run_id": "run", "test": "A", "experiment_track": "A1",
            "model": {"id": "fixture"}, "data": {"selected_pmids": ["1", "2"]},
        }))
        for pmid in ("1", "2"):
            (self.run / "metadata" / f"{pmid}.json").write_text(json.dumps({
                "run_id": "run", "model": "fixture", "pmid": pmid, "status": "valid", "test": "A",
            }))
            (self.run / "parsed" / f"{pmid}.json").write_text(json.dumps({"fixture": [
                {"gene_name": "abc-1", "properties": {"gene_expression": [
                    {"statement": "abc-1 is expressed in muscle"}
                ]}}
            ]}))

    def test_pending_and_confirmed_empty_in_same_run(self):
        self.data.write_text("\n".join(json.dumps({
            "pmid": pmid, "target_genes": ["abc-1"], "facts": [], "annotation_status": status,
        }) for pmid, status in [("1", "pending"), ("2", "complete")]))
        result = evaluate_tracked_run(self.run, self.data, self.root / "evaluation")
        pending, complete = result["run_rows"]
        self.assertEqual(pending["evaluation_status"], "pending_annotation")
        self.assertIsNone(pending["FP"])
        self.assertEqual(pending["prediction_fact_count"], 1)
        self.assertEqual(complete["FP"], 1)
        self.assertEqual([r["status"] for r in result["fact_rows"]], ["UNSCORED_PENDING_ANNOTATION", "FP"])
        summary = result["model_summary"][0]
        self.assertEqual((summary["scored_papers"], summary["attempted_papers"]), (1, 2))
        self.assertEqual(summary["target_scoped_FP"], 1)

    def test_unlabelled_inputs_and_versioned_rescoring(self):
        self.data.write_text('{"pmid":"1","facts":[]}\n{"pmid":"2"}')
        out = self.root / "evaluation"
        pending = evaluate_tracked_run(self.run, self.data, out)
        self.assertIsNone(pending["model_summary"][0]["f1"])
        self.assertFalse(pending["judge_requests"])
        self.data.write_text('{"pmid":"1","annotation_status":"complete","facts":[]}\n')
        with self.assertRaisesRegex(ValueError, "new output directory"):
            evaluate_tracked_run(self.run, self.data, out)
        revised = evaluate_tracked_run(self.run, self.data, self.root / "revision")
        self.assertEqual(revised["run_rows"][1]["evaluation_status"], "missing_ground_truth")
        self.assertEqual(revised["model_summary"][0]["FP"], 1)

    def test_corrupt_parsed_file_is_detected_but_failed_attempt_cannot_claim_a_match(self):
        self.data.write_text('{"pmid":"1","annotation_status":"complete","facts":[]}')
        (self.run / "parsed" / "1.json").unlink()
        with self.assertRaisesRegex(ValueError, "damaged run artifact"):
            evaluate_tracked_run(self.run, self.data, self.root / "evaluation")
        meta = self.run / "metadata" / "1.json"
        data = json.loads(meta.read_text())
        meta.write_text(json.dumps({**data, "status": "failed"}))
        result = evaluate_tracked_run(self.run, self.data, self.root / "evaluation", paper_ids=["1"])
        self.assertEqual(result["run_rows"][0]["parse_state"], "failed_attempt")
        self.assertEqual(result["run_rows"][0]["prediction_fact_count"], 0)
        self.assertEqual(result["summary"]["run_quality"]["selected_papers"], 1)

    def test_duplicate_paper_records_and_ambiguous_complete_annotations(self):
        self.data.write_text('{"pmid":"1"}\n{"pmid":"1"}')
        with self.assertRaisesRegex(ValueError, "Duplicate PMID"):
            load_prepared_papers(self.data)
        self.data.write_text('{"pmid":"1","annotation_status":"complete"}')
        with self.assertRaisesRegex(ValueError, "requires a reference list"):
            evaluate_tracked_run(self.run, self.data, self.root / "evaluation")
