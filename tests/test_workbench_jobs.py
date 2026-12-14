"""Workbench job orchestration against the published sample; no hosted models."""

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from curatebench import workbench_jobs as jobs
from curatebench.prompts import CATEGORIES

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = Path("results/experiments/task1_gold8_budgeted_20261016/bundle/inference")
SAMPLE = ROOT / "data/samples/task1_gold8_budgeted_20261016.jsonl"


class WorkbenchJobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve() / "jobs"
        self.manager = jobs.WorkbenchJobs(ROOT, self.folder)
        with SAMPLE.open(encoding="utf-8") as source:
            self.paper = json.loads(source.readline())

    def wait(self, job_id):
        limit = time.monotonic() + 12
        while time.monotonic() < limit:
            item = self.manager.get(job_id)
            if item["status"] in {"completed", "failed"}:
                return item
            time.sleep(.03)
        self.fail("The one-paper offline worker did not finish")

    def test_read_and_unconfirmed_requests_have_no_side_effects(self):
        self.assertEqual(self.manager.list(), [])
        with patch.object(subprocess, "Popen", side_effect=AssertionError("live run")):
            for options in ({}, {"action": "evaluate", "semantic": True, "run_dir": BUNDLE / "B"},
                            {"confirm_live": True, "model": "--run"}, {"confirm_live": "false"},
                            {"action": "evaluate", "run_dir": "../private"},
                            {"confirm_live": True, "track": "C"}):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    self.manager.start(self.paper, **options)
            with self.assertRaises(ValueError):
                self.manager.start({**self.paper, "target_genes": []}, track="A2", confirm_live=True)
            with self.assertRaises(ValueError):
                self.manager.start({**self.paper, "pmid": "../../foo"}, confirm_live=True)
        self.assertFalse(self.folder.exists())

    def test_reviewed_annotation_is_scored_offline_using_published_extraction(self):
        paper = {**self.paper, "facts": [], "annotation_status": "complete"}
        start = self.manager.start(paper, action="evaluate", run_dir=BUNDLE / "B")
        done = self.wait(start["id"])
        self.assertEqual(done["status"], "completed", done["error"])
        self.assertEqual((done["pmid"], done["track"], done["expected_extraction_calls"]),
                         (paper["pmid"], "B", 0))
        directory = Path(done["evaluation_dir"])
        self.assertTrue(directory.is_relative_to(self.folder))
        state = json.loads((directory / "evaluation_state.json").read_text())
        self.assertEqual([r["pmid"] for r in state["run_rows"]], [paper["pmid"]])
        self.assertEqual(state["run_rows"][0]["ground_truth_fact_count"], 0)
        self.assertEqual(state["run_rows"][0]["evaluation_status"], "evaluated")
        self.assertIsNone(done["judged_dir"])
        self.assertEqual(jobs.WorkbenchJobs(ROOT, self.folder).list(), [done])
        self.assertEqual(json.loads(Path(done["dataset"]).read_text()), paper)
        self.assertTrue((directory / "evaluation_manifest.json").is_file())

    def test_changed_gene_scope_cannot_reuse_targeted_extraction(self):
        paper = {**self.paper, "target_genes": ["abc-1"]}
        start = self.manager.start(paper, action="evaluate", run_dir=BUNDLE / "A2")
        done = self.wait(start["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("target genes changed", done["error"])
        self.assertIsNone(done["evaluation_dir"])

    def test_empty_review_queue_writes_native_judge_receipt_without_a_provider(self):
        # An unannotated article has no match/evidence requests. Run the actual
        # review stage in-process here so any attempt at a model call fails.
        paper = {**self.paper, "annotation_status": "pending"}
        start = self.manager.start(paper, action="evaluate", run_dir=BUNDLE / "B")
        done = self.wait(start["id"])
        folder = self.folder / done["id"]
        jobs._status(folder, done, status="queued", semantic=True, judge_model=jobs.JUDGE_MODEL)
        with patch("curatebench.codex_pilot_review._codex_extract",
                   side_effect=AssertionError("Unexpected live review")) as provider:
            jobs._work(folder)
        reviewed = self.manager.get(done["id"])
        self.assertEqual(reviewed["status"], "completed", reviewed["error"])
        provider.assert_not_called()
        summary = json.loads((Path(reviewed["judged_dir"]) / "judge_summary.json").read_text())
        self.assertEqual(summary["score_stage"], "not_evaluated")

    def test_live_backend_uses_fixed_argv_and_provider_key_stays_outside_receipt(self):
        for provider, cap in [("sail", n) for n in jobs.OUTPUT_LIMITS] + [("codex", None)]:
            with self.subTest(provider=provider, cap=cap):
                model = jobs.MODELS[provider][0]
                self.folder.mkdir(exist_ok=True)
                row = {"id": "1" * 32, "backend": provider, "track": "A2", "model": model,
                       "max_completion_tokens": cap}
                with patch.object(jobs, "_sail_api_key", return_value="private-test-credential"), \
                        patch.object(jobs.shutil, "which", return_value="codex"), \
                        patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as runner:
                    result = jobs._extraction(row, Path("paper.jsonl"), self.folder)
                args = runner.call_args.args[0]
                self.assertIn("curatebench.sail_inference" if provider == "sail" else "curatebench.codex_pilot", args)
                self.assertEqual(args[args.index("--tracks") + 1], "A2")
                self.assertEqual("--execute" in args, provider == "sail")
                if provider == "sail":
                    self.assertEqual(args[args.index("--max-completion-tokens") + 1], str(cap))
                else:
                    self.assertNotIn("--max-completion-tokens", args)
                self.assertFalse(runner.call_args.kwargs.get("shell", False))
                self.assertNotIn("private-test-credential", str(args) + (self.folder / "status.json").read_text())
                self.assertEqual(result.name, f"wb_{row['id']}_a2")

    def test_all_tracks_generate_discoverable_native_outputs_through_the_worker(self):
        workspace = self.folder.parent / "workspace"
        workspace.mkdir()
        for item in ("curatebench", "curatebench_evaluation.py"):
            (workspace / item).symlink_to(ROOT / item)
        provider = workspace / "codex"
        provider.write_text(
            f"#!{sys.executable}\nimport json, sys\n"
            "prompt = sys.stdin.read()\n"
            "genes = ['abc-1'] if 'abc-1.' in prompt and 'xyz-2.' not in prompt else ['xyz-2']\n"
            f"props = {{k: [] for k in {CATEGORIES!r}}}\n"
            "rows = [dict(gene_name=g, species='Caenorhabditis elegans', properties=props) for g in genes]\n"
            "print(json.dumps(dict(type='thread.started', thread_id='offline-fixture')))\n"
            "print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text=json.dumps(rows)))))\n"
            "print(json.dumps(dict(type='turn.completed', usage={})))\n",
            encoding="utf-8",
        )
        provider.chmod(0o700)
        self.manager = jobs.WorkbenchJobs(workspace)
        record = {"pmid": "777", "title": "Fixture", "sections": [{"section_type": "RESULTS", "text": "A paper."}],
                  "target_genes": ["abc-1", "xyz-2"], "facts": [], "annotation_status": "complete"}
        with patch.dict(os.environ, PATH=str(workspace) + os.pathsep + os.environ["PATH"]):
            for track in ("B", "A1", "A2"):
                start = self.manager.start(record, backend="codex", track=track, confirm_live=True)
                done = self.wait(start["id"])
                self.assertEqual(done["status"], "completed", done["error"])
                self.assertEqual(done["expected_extraction_calls"], 2 if track == "A2" else 1)
                run = workspace / done["run_dir"]
                self.assertTrue((run / "parsed/777.json").is_file())
                self.assertEqual(json.loads((run / "manifest.json").read_text())["experiment_track"], track)
                if track == "A2":
                    self.assertEqual(len(list(run.glob("calls/777/*/raw.txt"))), 2)
                state = json.loads((workspace / done["evaluation_dir"] / "evaluation_state.json").read_text())
                self.assertEqual([r["pmid"] for r in state["run_rows"]], ["777"])


    def test_configured_extraction_and_review_share_a_private_connection(self):
        workspace = self.folder.parent
        (workspace / ".env").write_text(
            "CURATEBENCH_BASE_URL=https://example.invalid/v1\nCURATEBENCH_API_KEY=offline-secret\n"
            "CURATEBENCH_MODELS=team/extractor\nCURATEBENCH_JUDGE_MODEL=team/reviewer\n"
        )
        manager = jobs.WorkbenchJobs(workspace, self.folder)
        record = {"pmid": "777", "title": "Example", "annotation_status": "complete",
                  "sections": [{"section_type": "RESULTS", "text": "A paper."}],
                  "facts": [{"gene_name": "abc-1", "category": "gene_expression",
                             "ontology_label": "muscle", "ontology_id": "TEST:1",
                             "statement": "abc-1 is expressed in muscle"}]}
        props = {key: [] for key in CATEGORIES}
        props["gene_expression"] = [{"statement": "abc-1 is expressed in muscle tissue", "evidence_sentences": []}]
        answer = [{"gene_name": "abc-1", "species": "Caenorhabditis elegans", "properties": props}]
        verdict = [{"case_id": 1, "equivalent": True, "relation": "exact", "confidence": 1, "reason": "Fixture."}]

        def response(data):
            return io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(data)}}]}).encode())

        with chdir(workspace), patch.dict(os.environ, {}, clear=True), redirect_stdout(io.StringIO()), \
                patch("curatebench.chat_endpoint.build_opener") as client:
            send = client.return_value.open
            send.side_effect = [response(answer), response(verdict)]
            with patch.object(subprocess, "Popen"), patch.object(jobs.threading.Thread, "start"):
                row = manager.start(record, model="team/extractor", track="B", semantic=True, confirm_live=True)
            jobs._work(self.folder / row["id"])
            done = manager.get(row["id"])
            self.assertEqual(done["status"], "completed", done["error"])
            self.assertEqual([json.loads(c.args[0].data)["model"] for c in send.call_args_list],
                             ["team/extractor", "team/reviewer"])
            summary = json.loads((Path(done["judged_dir"]) / "judge_summary.json").read_text())
            self.assertEqual(summary["score_stage"], "judge_adjusted_complete")
            self.assertEqual(summary["model_summary"][0]["TP"], 1)
            for folder in (self.folder, Path("outputs")):
                for path in folder.rglob("*"):
                    if path.is_file():
                        self.assertNotIn(b"offline-secret", path.read_bytes())


if __name__ == "__main__":
    unittest.main()
