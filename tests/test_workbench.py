"""HTTP integration on a clone-sized bundle with an isolated local review database."""

import io
import json
import logging
import os
import shutil
import tempfile
import time
import unittest
from email.parser import BytesHeaderParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from curatebench.workbench import Handler, Workbench

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = Path("data/samples/task1_gold8_budgeted_20261016.jsonl")
BUNDLE = Path("results/experiments/task1_gold8_budgeted_20261016/bundle")


class WorkbenchHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        directory = Path(self.temp.name).resolve()
        self.workspace, self.state = directory / "project", directory / "local-state"
        (self.workspace / SAMPLE.parent).mkdir(parents=True)
        shutil.copyfile(ROOT / SAMPLE, self.workspace / SAMPLE)
        shutil.copytree(ROOT / BUNDLE, self.workspace / BUNDLE)
        for name in ("curatebench", "curatebench_evaluation.py"):
            (self.workspace / name).symlink_to(ROOT / name)
        self.app = Workbench(self.workspace, self.state)

    def request(self, path, *, params=None, data=None, headers=None, expected=200):
        # Run the standard HTTP request parser and the production handler with in-memory
        # streams. This exercises request headers, routing and downloads without binding a port.
        handler = Handler.__new__(Handler)
        handler.server = SimpleNamespace(server_address=("127.0.0.1", 8765), app=self.app)
        handler.client_address = ("127.0.0.1", 1234)
        method = "GET" if data is None else "POST"
        body = b""
        if data is not None:
            body = data if isinstance(data, bytes) else json.dumps(data).encode()
        fields = {"Host": "127.0.0.1:8765"}
        if data is not None:
            fields.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
        fields.update(headers or {})
        if params:
            path += "?" + urlencode(params)
        header_text = "\r\n".join(f"{name}: {value}" for name, value in fields.items())
        handler.rfile = io.BytesIO(f"{method} {path} HTTP/1.0\r\n{header_text}\r\n\r\n".encode() + body)
        handler.wfile = io.BytesIO()
        if expected >= 400:
            with self.assertLogs(level=logging.WARNING):
                handler.handle_one_request()
        else:
            handler.handle_one_request()
        head, response = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
        status, headers = head.split(b"\r\n", 1)
        metadata = BytesHeaderParser().parsebytes(headers)
        self.assertEqual(int(status.split()[1]), expected, response[:200])
        self.assertEqual(int(metadata["Content-Length"]), len(response))
        if metadata.get_content_type() == "application/json":
            return json.loads(response), metadata
        return response.decode(), metadata

    def select(self, pmid, track):
        catalog, _ = self.request("/api/catalog")
        article = next(p for p in catalog["papers"] if p["pmid"] == pmid)
        run = next(r["id"] for r in article["runs"] if r["track"] == track)
        keys = {"pmid": pmid, "run": run}
        detail, _ = self.request("/api/paper", params=keys)
        return keys, detail

    def test_study_reports_are_read_only_and_available_without_a_local_study(self):
        with patch("subprocess.Popen", side_effect=AssertionError):
            view, _ = self.request("/")
            self.assertIn('src="/studies.js"', view)
            script, headers = self.request("/studies.js")
            self.assertIn("function studyView()", script)
            self.assertEqual(headers.get_content_type(), "text/javascript")
            data, _ = self.request("/api/studies")
            self.assertEqual(data, dict(studies=[], limits=None, skipped=0))
            self.assertEqual(self.app.jobs.list(), [])

    def test_private_model_connection_and_changed_settings(self):
        config = self.workspace / ".env"
        config.write_text("CURATEBENCH_BASE_URL=https://example.invalid/v1\n"
                          "CURATEBENCH_API_KEY=fixture-private-key\n"
                          "CURATEBENCH_MODELS=team/model-a,team/model-b\n"
                          "CURATEBENCH_JUDGE_MODEL=team/reviewer\n")
        with patch.dict(os.environ, {}, clear=True), patch("subprocess.Popen", side_effect=AssertionError):
            catalog, _ = self.request("/api/catalog")
            options = catalog["job_options"]
            self.assertEqual(options["output_limits"], [1536, 2048, 4096])
            self.assertEqual([m["id"] for m in options["models"]], ["team/model-a", "team/model-b"])
            self.assertEqual(options["judge"], "team/reviewer")
            for private in ("fixture-private-key", "example.invalid"):
                self.assertNotIn(private, json.dumps(catalog))
            keys, result = self.select("21253570", "A1")
            job = {**keys, "paper_sha256": result["view"]["paper_sha256"], "action": "extract",
                   "model": "team/model-a", "confirm_live": True, "connection_revision": options["revision"]}
            for change in ({"model": "unknown"}, {"confirm_live": False}, {"backend": "chat"},
                           {"max_completion_tokens": -1}, {"max_completion_tokens": True},
                           {"max_completion_tokens": 12345}, {"max_completion_tokens": "2048"},
                           {"base_url": "http://localhost"}, {"judge_model": "other"}):
                self.request("/api/jobs", data={**job, **change}, expected=400)
            config.write_text(config.read_text().replace("example.invalid", "changed.invalid"))
            self.request("/api/jobs", data=job, expected=400)
            config.write_text("CURATEBENCH_MODELS=team/model-a\n")
            catalog, _ = self.request("/api/catalog")
            self.assertEqual(catalog["job_options"]["models"], [])
            self.assertEqual(len(catalog["papers"]), 8)
            self.assertEqual(self.app.jobs.list(), [])

    def test_export_current_annotations_without_sample_data(self):
        app = Workbench(self.workspace / "blank")
        self.assertEqual(app.catalog()["papers"], [])
        app.post("/api/papers", {"pmid": "777", "text": "A new article.", "target_genes": ["abc-1"]})
        initial, _ = app.selection({"pmid": "777"})
        app.post("/api/annotations", {
            "pmid": "777", "paper_sha256": initial["paper_sha256"], "expected_revision": 0,
            "facts": [{"gene_name": "abc-1", "category": "gene_expression", "ontology_label": "muscle"}],
            "annotation_status": "complete",
        })
        folder = app.root / "outputs/benchmark_inputs/new-study"
        for selection in ([], ["777", 777], ["777", "missing"]):
            with self.assertRaises(ValueError):
                app.export_inputs(selection, folder)
        self.assertFalse(folder.exists())
        snapshot = app.export_inputs(["777"], folder)
        self.assertEqual(snapshot["papers"][0]["revision"], 1)
        self.assertEqual(json.loads((folder / "selection.json").read_text()), ["777"])
        record = json.loads((folder / "papers.jsonl").read_text())
        self.assertEqual(record["annotation_status"], "complete")
        self.assertEqual(record["facts"][0]["ontology_label"], "muscle")
        self.assertEqual(record["target_genes"], ["abc-1"])
        self.assertNotIn("human_review", record)
        with self.assertRaises(FileExistsError):
            app.export_inputs(["777"], folder)

    def test_catalog_select_judge_export_and_reopen(self):
        catalog, headers = self.request("/api/catalog")
        self.assertEqual(len(catalog["papers"]), 8)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual({r["track"] for r in catalog["papers"][0]["runs"]}, {"A1", "A2", "B"})
        keys, result = self.select("21253570", "B")
        self.assertTrue(result["detail"]["raw"])
        prediction = next(p for p in result["detail"]["predictions"] if p["category"] in catalog["categories"])
        human = result["human"]
        verdict = {**keys, "paper_sha256": result["view"]["paper_sha256"], "scope_id": human["scope_id"],
                   "expected_version": human["version"], "prediction_id": prediction["prediction_id"],
                   "verdict": "no_match", "reason": "The target differs."}
        saved, _ = self.request("/api/decisions", data=verdict)
        self.assertEqual(saved["decisions"][0]["reason"], "The target differs.")
        self.request("/api/decisions", data=verdict, expected=409)
        self.app = Workbench(self.workspace, self.state)
        exported, headers = self.request("/api/export", params={**keys, "format": "json"})
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(exported["human_review"]["decisions"], saved["decisions"])
        self.assertEqual(exported["run"]["metrics"], result["detail"]["metrics"])
        self.request("/api/export", params={**keys, "format": "json", "version": 0}, expected=409)
        self.request("/api/export", params={**keys, "paper_sha256": "stale"}, expected=409)
        markdown, headers = self.request("/api/export", params={**keys, "format": "md"})
        self.assertEqual(headers.get_content_type(), "text/markdown")
        self.assertIn("21253570", markdown)
        self.assertIn("The target differs.", markdown)

    def test_annotation_history_reads_archived_and_local_snapshots_without_changing_them(self):
        keys, original = self.select("21253570", "A1")
        source = original["view"]
        path = "/api/annotation-history"
        params = {"pmid": keys["pmid"], "paper_sha256": source["paper_sha256"]}
        facts = source["record"]["facts"]
        initial, _ = self.request(path, params={**params, "revision": 0})
        self.assertEqual(initial, {"revision": 0, "annotation_status": "complete", "facts": facts,
                                   "previous_status": None, "added": [], "removed": []})
        self.assertEqual(self.app.store.list_papers(), [])
        replacement = {"gene_name": "xyz-1", "category": "gene_expression", "ontology_label": "muscle"}
        changed, _ = self.request("/api/annotations", data={
            **params, "expected_revision": 0, "annotation_status": "complete",
            "facts": [replacement, *reversed(facts[1:])],
        })
        updated = changed["record"]["facts"]
        latest, _ = self.request("/api/annotations", data={
            "pmid": keys["pmid"], "paper_sha256": changed["paper_sha256"],
            "expected_revision": 1, "annotation_status": "pending", "facts": updated[::-1],
        })
        self.app = Workbench(self.workspace, self.state)
        self.request(path, params={**params, "revision": 1}, expected=409)
        current = {**params, "paper_sha256": latest["paper_sha256"]}
        self.assertEqual(self.request(path, params={**current, "revision": 0})[0], initial)
        history, _ = self.request(path, params={**current, "revision": 1})
        self.assertEqual(history, {"revision": 1, "annotation_status": "complete", "facts": updated,
                                   "previous_status": "complete", "added": [updated[0]], "removed": [facts[0]]})
        status, _ = self.request(path, params={**current, "revision": 2})
        self.assertEqual(status, {"revision": 2, "annotation_status": "pending", "facts": updated[::-1],
                                  "previous_status": "complete", "added": [], "removed": []})
        for bad in ("", "-1", "1.2", "a"):
            self.request(path, params={**current, "revision": bad}, expected=400)
        self.request(path, params={**current, "revision": 3}, expected=404)
        self.request(path, params={**current, "revision": 0, "pmid": "777"}, expected=404)
        self.assertEqual(self.request("/api/paper", params=keys)[0]["view"], latest)

    def test_paper_comparisons_use_saved_scores_and_skip_incompatible_results(self):
        keys, selected = self.select("21906946", "A1")
        params = {**keys, "paper_sha256": selected["view"]["paper_sha256"],
                  "fingerprint": selected["detail"]["fingerprint"]}
        self.request("/api/comparison", params={**params, "fingerprint": "stale"}, expected=409)
        comparison, _ = self.request("/api/comparison", params=params)
        self.assertEqual({r["track"] for r in comparison["rows"]}, {"A1", "A2", "B"})
        for row in comparison["rows"]:
            self.assertNotIn("paper", row)
            self.assertNotIn("raw", row)
            self.assertNotIn("predictions", row)
            self.assertEqual(row["mode"], "reviewed")
            saved, _ = self.request("/api/paper", params={**keys, "run": row["run"]["id"]})
            self.assertEqual(saved["detail"]["metrics"], row["metrics"])

        original = self.app.data.detail

        def changed(pmid, run):
            detail = original(pmid, run)
            if detail["track"] == "B":
                detail["references"][0]["annotation"] = "Revised wording"
            if detail["track"] == "A2":
                detail["score_stage"] = "judge_adjusted_partial"
            return detail

        with patch.object(self.app.data, "detail", side_effect=changed):
            comparison, _ = self.request("/api/comparison", params=params)
        self.assertEqual([r["track"] for r in comparison["rows"]], ["A1"])
        self.assertEqual(comparison["skipped"], {"different": 1, "incomplete": 1, "unavailable": 0})

    def test_history_of_new_paper_starts_with_empty_pending_revision(self):
        self.request("/api/papers", data={"pmid": "777", "text": "A new paper."})
        source = self.request("/api/paper", params={"pmid": "777"})[0]["view"]
        latest, _ = self.request("/api/annotations", data={
            "pmid": "777", "paper_sha256": source["paper_sha256"], "expected_revision": 0,
            "facts": [], "annotation_status": "complete",
        })
        result, _ = self.request("/api/annotation-history", params={
            "pmid": "777", "paper_sha256": latest["paper_sha256"], "revision": 1,
        })
        self.assertEqual(result, {"revision": 1, "annotation_status": "complete", "facts": [],
                                  "previous_status": "pending", "added": [], "removed": []})

    def test_revised_archive_runs_one_paper_offline_then_appears_in_catalog(self):
        keys, selected = self.select("21253570", "A2")
        view = selected["view"]
        revision = {"pmid": keys["pmid"], "paper_sha256": view["paper_sha256"],
                    "expected_revision": view["revision"], "annotation_status": "complete", "facts": []}
        updated, _ = self.request("/api/annotations", data=revision)
        self.assertEqual(updated["revision"], view["revision"] + 1)
        self.request("/api/annotations", data=revision, expected=409)
        job, _ = self.request("/api/jobs", data={**keys, "paper_sha256": updated["paper_sha256"],
                                                  "action": "evaluate"}, expected=202)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            row, _ = self.request("/api/jobs", params={"id": job["id"]})
            if row["status"] in {"completed", "failed"}:
                break
            time.sleep(.03)
        self.assertEqual(row["status"], "completed", row.get("error"))
        self.assertEqual((row["track"], row["expected_extraction_calls"]), ("A2", 0))
        catalog, _ = self.request("/api/catalog")
        article = next(p for p in catalog["papers"] if p["pmid"] == keys["pmid"])
        run = next(r for r in article["runs"] if r.get("job_id") == row["id"])
        rescored, _ = self.request("/api/paper", params={**keys, "run": run["id"]})
        self.assertEqual(rescored["view"]["paper_sha256"], updated["paper_sha256"])
        self.assertEqual(rescored["detail"]["references"], [])
        self.assertEqual(rescored["detail"]["quality"]["ground_truth_fact_count"], 0)
        old, _ = self.request("/api/paper", params=keys)
        self.assertEqual(old["detail"]["references"], selected["detail"]["references"])
        self.assertFalse((self.workspace / "outputs").exists())

    def test_shared_review_without_archived_files_and_returned_student_verdict(self):
        sender = self.app
        keys, selected = self.select("21253570", "B")
        prediction = next(p for p in selected["detail"]["predictions"] if p["candidates"])
        decision = {"prediction_id": prediction["prediction_id"], "verdict": "no_match", "expected_version": 0}
        self.request("/api/decisions", data={**decision, **keys, "scope_id": selected["human"]["scope_id"],
                                            "paper_sha256": selected["view"]["paper_sha256"], "reason": "Peer check"})
        exported, _ = self.request("/api/export", params={**keys, "format": "json", "reviewer": "Reader A"})
        self.app = Workbench(self.state / "empty-clone")
        received, _ = self.request("/api/papers", data=exported)
        shared = {"pmid": keys["pmid"], "run": received["run_id"]}
        catalog, _ = self.request("/api/catalog")
        self.assertEqual(catalog["papers"][0]["runs"][0]["id"], shared["run"])
        peer, _ = self.request("/api/paper", params=shared)
        self.assertEqual(peer["detail"]["received"]["decisions"][0]["reason"], "Peer check")
        self.assertEqual(peer["detail"]["received"]["reviewer"], "Reader A")
        self.assertEqual(peer["detail"]["predictions"], selected["detail"]["predictions"])
        self.assertEqual(peer["detail"]["metrics"], selected["detail"]["metrics"])
        self.assertEqual(peer["human"]["decisions"], [])
        context = {**shared, "paper_sha256": peer["view"]["paper_sha256"]}
        self.request("/api/jobs", data={**context, "action": "evaluate", "run_dir": str(BUNDLE)}, expected=400)
        self.assertEqual(self.request("/api/jobs")[0], [])
        self.request("/api/decisions", data={**context, **decision, "scope_id": peer["human"]["scope_id"],
                                            "reason": "Second <review>."})
        report, _ = self.request("/api/export", params={**shared, "format": "md", "reviewer": "Reader B"})
        self.assertIn("Reader A", report)
        self.assertIn("Reader B", report)
        self.assertIn("Second &lt;review&gt;.", report)
        returned, _ = self.request("/api/export", params={**shared, "format": "json", "reviewer": "Reader B"})
        self.app = sender
        result, _ = self.request("/api/papers", data=returned)
        reopened, _ = self.request("/api/paper", params={**keys, "run": result["run_id"]})
        self.assertEqual(reopened["detail"]["received"]["reviewer"], "Reader B")
        self.assertEqual(reopened["detail"]["received"]["decisions"][0]["reason"], "Second <review>.")
        self.assertEqual(reopened["original_review"]["decisions"][0]["reason"], "Peer check")
        original, _ = self.request("/api/paper", params=keys)
        self.assertEqual(original["human"]["decisions"][0]["reason"], "Peer check")

    def test_import_without_predictions_and_local_http_boundaries(self):
        paper = {"pmid": "777", "title": "Imported article", "text": "The original article text."}
        imported, _ = self.request("/api/papers", data=paper)
        self.assertEqual(imported, {"pmid": "777"})
        self.request("/api/papers", data=paper, expected=409)
        picked, _ = self.request("/api/paper", params=imported)
        self.assertEqual(picked["view"]["annotation_status"], "pending")
        self.assertIsNone(picked["detail"])
        exported, _ = self.request("/api/export", params={**imported, "format": "json"})
        self.assertEqual(exported["paper"]["pmid"], "777")
        self.request("/api/catalog", headers={"Host": "outside.invalid"}, expected=403)
        self.request("/api/papers", data=paper, headers={"Origin": "https://outside.invalid"}, expected=403)
        self.request("/api/papers", data=paper, headers={"Content-Type": "text/plain"}, expected=415)
        self.request("/api/papers", data=paper, headers={"Content-Length": "100000000"}, expected=413)
        self.request("/.env", expected=404)
        job = {"pmid": "777", "paper_sha256": picked["view"]["paper_sha256"], "action": "extract"}
        self.request("/api/jobs", data=job, expected=400)
        self.assertEqual(self.request("/api/jobs")[0], [])

    def test_folder_sync_and_external_evaluations_are_independent(self):
        from curatebench_evaluation import evaluate_tracked_run

        folder = self.workspace / "data/inbox"
        folder.mkdir()
        (folder / "6789.txt").write_text("New article\nA finding.", encoding="utf-8")
        (folder / "mixed.jsonl").write_text(
            '{"pmid":"123","text":"Another paper."}\n{"pmid":"124","pmid":"125","text":"Conflict"}\n'
        )
        catalog, _ = self.request("/api/catalog")
        self.assertNotIn("6789", {x["pmid"] for x in catalog["papers"]})
        self.request("/api/sync", data={"folder": "/another/folder"}, expected=400)
        result, _ = self.request("/api/sync", data={})
        self.assertEqual(set(result["imported"]), {"123", "6789"})
        self.assertEqual(result["errors"][0]["line"], 2)
        self.assertIn("Duplicate JSON field", result["errors"][0]["message"])
        self.assertEqual(self.request("/api/jobs")[0], [])
        self.assertEqual(self.request("/api/sync", data={})[0]["imported"], [])
        pmid = "21253570"
        output = self.workspace / "outputs/evaluation/new_external_run"
        evaluate_tracked_run(self.workspace / BUNDLE / "inference/B", self.workspace / SAMPLE,
                             output, paper_ids=[pmid])
        fresh, _ = self.request("/api/catalog")
        runs = next(row for row in fresh["papers"] if row["pmid"] == pmid)["runs"]
        run = next(row for row in runs if row["evaluation_dir"] == "outputs/evaluation/new_external_run")
        detail, _ = self.request("/api/paper", params={"pmid": pmid, "run": run["id"]})
        self.assertEqual(detail["detail"]["score_stage"], "deterministic_pre_judge")

    def test_invalid_json_is_actionable_and_cannot_create_a_paper(self):
        invalid = [
            (b'{"pmid":"5","text":"Some text",}', "Invalid JSON"),
            (b'{"pmid":"5","pmid":"6","text":"Some text"}', "Duplicate JSON field"),
            (b'{"pmid":"5","text":"Some text","score":NaN}', "finite numbers"),
            (b'{"pmid":"5","text":"Some text","score":1e999}', "finite numbers"),
            (b'{"pmid":"5","text":"\\ud800"}', "UTF-8"),
        ]
        for payload, message in invalid:
            with self.subTest(message=message):
                result, _ = self.request("/api/papers", data=payload, expected=400)
                self.assertIn(message, result["error"])
        self.assertEqual(self.app.store.list_papers(), [])

    def test_external_result_cannot_attach_to_different_local_article(self):
        keys, _ = self.select("21253570", "B")
        # Simulate a private paper that was present before a study was restored.
        self.app.store.import_paper({"pmid": keys["pmid"], "title": "Local article", "text": "Other text."})
        catalog, _ = self.request("/api/catalog")
        paper = next(row for row in catalog["papers"] if row["pmid"] == keys["pmid"])
        self.assertEqual(paper["runs"], [])
        self.assertIn("different article text", " ".join(catalog["warnings"]))
        self.request("/api/paper", params=keys, expected=409)
        local, _ = self.request("/api/paper", params={"pmid": keys["pmid"]})
        self.assertEqual(local["view"]["record"]["title"], "Local article")

    def test_unfinished_job_receipt_does_not_block_the_library(self):
        folder = self.state / "jobs" / ("b" * 32)
        folder.mkdir(parents=True)
        (folder / "status.json").write_text("{")
        catalog, _ = self.request("/api/catalog")
        self.assertEqual(len(catalog["papers"]), 8)
        self.assertTrue(catalog["warnings"])
        self.assertEqual(self.request("/api/jobs")[0], [])


if __name__ == "__main__":
    unittest.main()
