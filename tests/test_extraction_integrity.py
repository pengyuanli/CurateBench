import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from curatebench import codex_pilot, hf_inference as hf, per_gene_inference as per_gene, sail_inference
from curatebench.prompts import CATEGORIES


def paper(pmid="98765", targets=None):
    return {
        "pmid": pmid,
        "target_genes": ["abc-1", "def-2"] if targets is None else targets,
        "sections": [{"section_type": "RESULTS", "text": "abc-1 and def-2 are expressed here."}],
    }


def response(evidence):
    properties = {category: [] for category in CATEGORIES}
    properties["gene_expression"] = [{"statement": "abc-1 is expressed in muscle",
                                      "evidence_sentences": evidence}]
    return json.dumps([{"gene_name": "abc-1", "species": "Caenorhabditis elegans",
                        "properties": properties}])


class ExtractionIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.dataset = self.root / "papers.jsonl"
        self.dataset.write_text(json.dumps(paper()) + "\n", encoding="utf-8")
        self.args = ["--model", "mock", "--dataset", str(self.dataset), "--selection", "",
                     "--output-root", str(self.root), "--run-id", "demo"]
        self.run_dir = self.root / "mock" / "runs" / "demo"

        def fake_load(generator):
            generator.device, generator.dtype, generator.resolved_revision = "cpu", "float32", "fake"
            return generator

        self.stack.enter_context(mock.patch.object(hf.HuggingFaceGenerator, "load", fake_load))
        self.generate = self.stack.enter_context(mock.patch.object(
            hf.HuggingFaceGenerator, "generate",
            return_value=(response(None), {"elapsed_seconds": 0.0}),
        ))

    def test_malformed_evidence_is_invalid_and_preserves_fact_and_raw(self):
        for value, expected in [(None, []), (9, []), ({"snippet": "not a citation"}, []),
                                ([3, {}, None, " a sentence "], ["a sentence"])]:
            with self.subTest(value=value):
                raw = response(value)
                result = hf.normalize_response(hf.parse_json_response(raw))
                fact = result[0]["properties"]["gene_expression"][0]
                self.assertEqual(fact["evidence_sentences"], expected)
                self.assertEqual(fact["statement"], "abc-1 is expressed in muscle")
        self.assertEqual(hf.main(self.args), 0)
        pmid = paper()["pmid"]
        self.assertEqual((self.run_dir/"raw"/f"{pmid}.txt").read_bytes(), response(None).encode())
        meta = json.loads((self.run_dir/"metadata"/f"{pmid}.json").read_text())
        self.assertFalse(meta["validation"]["valid"])

    def test_raw_survives_postprocessing_failure_for_all_transports(self):
        pmid = paper()["pmid"]
        for module, raw in [(hf, self.run_dir/"raw"/f"{pmid}.txt"),
                            (per_gene, self.run_dir/"calls"/pmid/"001_abc-1"/"raw.txt")]:
            with self.subTest(module=module.__name__):
                args = self.args[:-1] + [module.__name__]
                path = self.root / "mock" / "runs" / module.__name__ / raw.relative_to(self.run_dir)
                with mock.patch.object(module, "normalize_response", side_effect=ValueError("parser failed")):
                    self.assertEqual(module.main(args), 1)
                self.assertEqual(path.read_bytes(), response(None).encode())
        dest = self.root/"hosted"
        with mock.patch.object(codex_pilot, "normalize_response", side_effect=ValueError("parser failed")):
            with self.assertRaisesRegex(ValueError, "parser failed"):
                codex_pilot._run_call(lambda *_: (response(None), {}), dest, "run", "model", "A",
                                      paper(), "prompt", None, dest/"prompt", dest/"raw",
                                      dest/"parsed", dest/"metadata")
        self.assertEqual((dest/"raw").read_bytes(), response(None).encode())

    def test_resume_rebuilds_paper_from_verified_calls_and_binds_prompt_and_loader(self):
        self.assertEqual(per_gene.main(self.args), 0)
        self.assertEqual(self.generate.call_count, 2)
        pmid = paper()["pmid"]
        target = self.run_dir / "calls" / pmid / "001_abc-1" / "raw.txt"
        target.unlink()
        self.assertEqual(per_gene.main([*self.args,"--resume"]), 0)
        self.assertTrue(target.exists())
        self.assertEqual(self.generate.call_count, 3)
        merged = self.run_dir / "parsed" / f"{pmid}.json"
        merged.write_text("{}")
        self.assertEqual(per_gene.main([*self.args,"--resume"]), 0)
        self.assertIn("mock", json.loads(merged.read_text()))
        self.assertEqual(self.generate.call_count, 3)
        with self.assertRaisesRegex(SystemExit, "kind"):
            per_gene.main([*self.args,"--resume","--model-kind","causal"])
        with mock.patch.object(per_gene, "build_task1_single_gene_prompt", return_value="changed contract text"):
            with self.assertRaisesRegex(ValueError, "Rendered prompts"):
                per_gene.main([*self.args,"--resume"])
        self.assertEqual(self.generate.call_count, 3)

    def test_missing_targets_fail_before_hosted_submission_or_local_generation(self):
        self.dataset.write_text(json.dumps(paper(targets=[]))+"\n")
        for mod in (hf,per_gene):
            with self.subTest(module=mod.__name__), self.assertRaisesRegex(ValueError,"requires labelled"):
                mod.main(self.args)
        self.generate.assert_not_called()
        selection = self.root/"selection.json"
        selection.write_text(json.dumps([paper()["pmid"]]))
        backend = mock.Mock(spec=codex_pilot.ReplayBackend)
        with self.assertRaisesRegex(ValueError,"requires labelled"):
            codex_pilot.run_track("A2","mock","empty",1,backend=backend,dataset=self.dataset,selection=selection)
        with mock.patch.object(sail_inference, "_flex_results") as submit, mock.patch.object(
            sail_inference,"_sail_api_key",return_value="unused",
        ), mock.patch("sys.argv",["sail","--execute","--tier","flex","--tracks","A2",
                                  "--dataset",str(self.dataset),"--selection",str(selection)]):
            with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                sail_inference.main()
            submit.assert_not_called()
        self.assertEqual(hf.main([*self.args,"--test","B","--dry-run"]),0)

    def test_selection_checks_full_input_for_duplicates_and_missing_ids_even_with_limit(self):
        self.dataset.write_text("\n".join(json.dumps(paper(pmid)) for pmid in ("1","2","1")))
        with self.assertRaisesRegex(ValueError,"Duplicate PMID"):
            hf.select_records(self.dataset, {"1","2"},set(),1)
        self.dataset.write_text(json.dumps(paper("1"))+"\n")
        with self.assertRaisesRegex(ValueError,"missing"):
            hf.select_records(self.dataset, {"1","2"},{"1","2"},1)
        with self.assertRaisesRegex(ValueError,"outside"):
            hf.select_records(self.dataset, {"1"},{"2"},1)

    def test_kimi_sampling_defaults_and_immutable_resume(self):
        from curatebench.workbench_data import _manifest_settings
        selection = self.root / "selection.json"
        selection.write_text(json.dumps([paper()["pmid"]]))
        args = ["sail", "--execute", "--dataset", str(self.dataset), "--selection", str(selection),
                "--model", sail_inference.KIMI_MODEL, "--label", "defaults", "--tracks", "A2"]
        reply = {"choices": [{"message": {"content": "[]"}, "finish_reason": "stop"}]}
        with contextlib.chdir(self.root), mock.patch.object(sail_inference, "_request", return_value=reply) as send, \
                mock.patch.object(sail_inference, "_sail_api_key", return_value="offline"), \
                mock.patch("sys.argv", args):
            sail_inference.main()
            self.assertEqual(send.call_count, 2)
            for call in send.call_args_list:
                self.assertTrue({"temperature", "top_p"}.isdisjoint(call.args[2]))
            folder = Path("outputs/inference/Sail/runs/defaults_a2")
            path = folder / "manifest.json"
            manifest = json.loads(path.read_text())
            self.assertIsNone(manifest["generation"]["top_p"])
            # Recreate the original representation in the isolated fixture.
            for file in (path, folder / "metadata" / (paper()["pmid"] + ".json")):
                saved = json.loads(file.read_text())
                saved.get("generation", saved)["top_p"] = .95
                file.write_text(json.dumps(saved))
            legacy = json.loads(path.read_text())
            self.assertNotIn("top_p", _manifest_settings(legacy))
            before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
            send.reset_mock()
            sail_inference.main()
            send.assert_not_called()
            self.assertEqual(before, {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()})
            legacy["generation"]["temperature"] = .2
            self.assertEqual(_manifest_settings(legacy)["top_p"], .95)
            path.write_text(json.dumps(legacy))
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                sail_inference.main()
            send.assert_not_called()

    def test_sail_completion_budget_in_dry_run_and_unchanged_default_label(self):
        with mock.patch.object(sail_inference, "_sail_api_key", side_effect=AssertionError("unexpected key read")):
            for cap, suffix in [(None, "gold8"), ("4096", "gold8_cap4096")]:
                args = ["sail", "--tracks", "B"]
                if cap:
                    args.extend(["--max-completion-tokens", cap])
                out = io.StringIO()
                with mock.patch("sys.argv", args), contextlib.redirect_stdout(out):
                    sail_inference.main()
                self.assertIn(f"cap={cap or '2048'}, label=sail_zai-org_GLM-5.3-Flash_{suffix}\n", out.getvalue())
            with mock.patch("sys.argv", ["sail", "--execute", "--max-completion-tokens", "0"]), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                sail_inference.main()

    def test_sail_budget_is_bound_to_submission_and_saved_run(self):
        selection = self.root / "selection.json"
        selection.write_text(json.dumps([paper()["pmid"]]))
        baseline = codex_pilot.BASELINE.resolve()
        payloads = []

        def offline_request(path, key, payload=None, **kwargs):
            if path == "chat/completions":
                payloads.append(payload["max_completion_tokens"])
                return {"choices": [{"message": {"content": "[]"}}]}
            if path == "batches":
                request = payload["requests"][0]
                payloads.append(request["params"]["max_output_tokens"])
                return {"id": request["custom_id"]}
            body = {"status": "completed", "output": [{"content": [{"type": "output_text", "text": "[]"}]}]}
            return {"status": "completed", "results": [
                {"custom_id": path.split("/")[-1], "response": {"body": body}},
            ]}

        with contextlib.chdir(self.root), mock.patch.object(codex_pilot, "BASELINE", baseline), \
                mock.patch.object(sail_inference, "_request", side_effect=offline_request), \
                mock.patch.object(sail_inference, "_sail_api_key", return_value="offline"):
            for tier in ("asap", "flex"):
                args = ["sail", "--execute", "--dataset", str(self.dataset), "--selection", str(selection),
                        "--label", tier, "--tier", tier, "--tracks", "B"]
                with mock.patch("sys.argv", [*args, "--max-completion-tokens", "4096"]):
                    sail_inference.main()
                manifest = self.root / "outputs/inference/Sail/runs" / f"{tier}_b" / "manifest.json"
                self.assertEqual(json.loads(manifest.read_text())["generation"]["max_new_tokens"], 4096)
                error = io.StringIO()
                with mock.patch("sys.argv", args), contextlib.redirect_stderr(error), self.assertRaises(SystemExit):
                    sail_inference.main()
                self.assertIn("changed generation", error.getvalue())
        self.assertEqual(payloads, [4096, 4096])

    def test_revised_anchor_articles_can_run_under_the_same_pmid(self):
        baseline, canonical = codex_pilot.BASELINE.resolve(), codex_pilot.DATASET.resolve()
        record = paper("18316409", ["new-1"])
        self.dataset.write_text(json.dumps(record)+"\n")
        selection = self.root/"selection.json"
        selection.write_text(json.dumps([record["pmid"]]))
        captures = []
        def extract(prompt, _model):
            captures.append(prompt)
            return "[]", {}
        backend = codex_pilot.ReplayBackend("test", "offline", extract, {}, "test", {})
        evaluation = {"summary":{"run_quality":{}}, "model_summary":[], "output_dir":"test"}
        with mock.patch.object(codex_pilot,"DATASET",canonical),mock.patch.object(
            codex_pilot,"BASELINE",baseline,
        ),mock.patch.object(codex_pilot,"evaluate_tracked_run",return_value=evaluation),contextlib.chdir(self.root):
            for track in ("A1","A2","B"):
                codex_pilot.run_track(track,"offline","revision",1,backend=backend,
                                      dataset=self.dataset,selection=selection)
                folder = self.root / "outputs/inference/offline/runs" / f"revision_{track.lower()}"
                before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.rglob("*") if p.is_file()}
                codex_pilot.run_track(track,"offline","revision",1,backend=backend,
                                      dataset=self.dataset,selection=selection)
                self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                          for p in folder.rglob("*") if p.is_file()})
        self.assertEqual(len(captures),3)
        self.assertTrue(all(record["sections"][0]["text"] in text for text in captures))
        self.assertNotIn("new-1",captures[-1])

    def test_intact_hf_runs_skip_model_load_and_leave_every_run_file_untouched(self):
        for track, module in (("A1", hf), ("A2", per_gene), ("B", hf)):
            with self.subTest(track=track):
                args = self.args[:-1] + [track, "--test", "B" if track == "B" else "A"]
                self.assertEqual(module.main(args), 0)
                folder = self.root / "mock" / "runs" / track
                before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.rglob("*") if p.is_file()}
                with mock.patch.object(hf.HuggingFaceGenerator, "load", side_effect=AssertionError("model loaded")):
                    self.assertEqual(module.main([*args, "--resume"]), 0)
                    self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                              for p in folder.rglob("*") if p.is_file()})
                    if track == "A2":
                        merged = folder / "parsed" / f"{paper()['pmid']}.json"
                        merged.write_text("{}")
                        self.assertEqual(module.main([*args, "--resume"]), 0)
                        self.assertEqual(merged.read_bytes(), before[merged][0])
                        manifest = folder / "manifest.json"
                        self.assertEqual(manifest.read_bytes(), before[manifest][0])

    def test_blind_unannotated_article_finishes_with_saved_predictions_and_no_f1(self):
        baseline = codex_pilot.BASELINE.resolve()
        record = {**paper(targets=[]), "annotation_status": "pending", "facts": []}
        self.dataset.write_text(json.dumps(record) + "\n")
        selection = self.root / "selection.json"
        selection.write_text(json.dumps([record["pmid"]]))
        backend = codex_pilot.ReplayBackend(
            "test", "offline", lambda *_: (response(["abc-1 and def-2 are expressed here."]), {}),
            {}, "test", {},
        )
        output = io.StringIO()
        with mock.patch.object(codex_pilot, "BASELINE", baseline), contextlib.chdir(self.root), contextlib.redirect_stdout(output):
            codex_pilot.run_track("B", "offline", "pending", 1, backend=backend,
                                  dataset=self.dataset, selection=selection)
        run = self.root / "outputs/inference/offline/runs/pending_b"
        self.assertEqual(json.loads((run / "manifest.json").read_text())["status"], "completed")
        self.assertTrue((run / "parsed" / f"{record['pmid']}.json").is_file())
        evaluation = json.loads((self.root / "outputs/evaluation/pending_b/evaluation_state.json").read_text())
        self.assertEqual(evaluation["run_rows"][0]["evaluation_status"], "pending_annotation")
        self.assertIsNone(evaluation["model_summary"][0]["f1"])
        self.assertIn("F1 unavailable", output.getvalue())


if __name__ == "__main__":
    unittest.main()
