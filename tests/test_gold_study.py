"""Offline smoke test for the same paid-study pipeline, with no API key or user files."""
import csv
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from curatebench import gold_study as gs
from curatebench.prompts import CATEGORIES


class FixtureBudget:
    def __init__(self):
        self.stopped = Event()
        self.calls = 0
        self.batches = 0

    @staticmethod
    def response(payload, text):
        return {"model": payload["model"], "choices": [
            {"message": {"content": json.dumps(text)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 300, "completion_tokens": 80}}

    def request(self, path, key, payload):
        assert path == "chat/completions"
        self.calls += 1
        props = {k: [] for k in CATEGORIES}
        props["gene_expression"] = [{"statement": "abc-1 is expressed in muscle cell",
                                     "evidence_sentences": ["We saw abc-1 in a muscle cell."]}]
        return self.response(payload, [
            {"gene_name": "abc-1", "species": "Caenorhabditis elegans", "properties": props}])

    def judge(self, payload):
        self.batches += 1
        prompt = payload["messages"][0]["content"]
        ids = re.findall(r"\nCase (\d+)\n", prompt)
        assert ids and not any(m in prompt for m in gs.MODELS.values())
        return self.response(payload, [
            {"case_id": int(i), "equivalent": True, "relation": "exact",
             "confidence": 0.94, "reason": "Equivalent fixture."} for i in ids])


class GoldStudyTests(unittest.TestCase):
    def setUp(self):
        previous = Path.cwd()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.chdir, previous)
        os.chdir(self.tmp.name)
        gs.INPUT.mkdir(parents=True)
        self.budget = FixtureBudget()

    def test_real_driver_to_ui_with_mock_transport_and_resume(self):
        sample = {"pmid":"777", "title":"Review fixture",
                  "sections":[{"section_type":"RESULTS","text":"We saw abc-1 in a muscle cell."}],
                  "target_genes":["abc-1","xyz-2"], "target_gene_source":"title_abstract",
                  "facts":[{"gene_name":"abc-1","category":"gene_expression","ontology_label":"muscle",
                            "statement":"abc-1 is expressed in muscle", "ontology_id":"TEST:1"}]}
        gs.DATA.write_text(json.dumps(sample)+"\n")
        gs.freeze(gs.INPUT/"pilot.json",["777"])
        gs.pilot(self.budget, {"777":sample})
        self.assertEqual(self.budget.calls,8)
        self.assertEqual(self.budget.batches,1)
        receipt = gs.load(gs.PILOT_DIR/"ui_check.json")
        self.assertEqual(receipt["reviewed_rows"],6)
        self.assertEqual(receipt["paper_count"],1)
        folder = gs.EVAL/"study"
        cfg = gs.config("pilot",gs.PILOT,folder)
        gs.run_group(self.budget, {"777":sample},"core","pilot",gs.PILOT,cfg,folder)
        self.assertEqual((self.budget.calls,self.budget.batches),(8,1))
        self.assertTrue(gs.ready(folder))
        with (folder/"per_paper.csv").open() as f:
            for row in csv.DictReader(f):
                self.assertEqual(row["TP"], "1" if row["stage"] == "fact_reviewed" else "0")
        (folder/"scores.csv").write_text("changed")
        with self.assertRaises(gs.Pause):
            gs.ready(folder)

    def test_primary_and_answer_derived_strata_are_disjoint_with_100_paper_checkpoint(self):
        ids = [str(i) for i in range(1,469)]
        gs.GOLD.parent.mkdir(parents=True)
        gs.freeze(gs.GOLD,ids)
        for name, selected in {"main":ids[:440],"pilot":ids[:1],"anchor":ids[1:25],
                               "sensitivity":ids[440:]}.items():
            gs.freeze(gs.INPUT/(name+".json"),selected)
        split = gs.blocks()
        parts = list(split["primary"].values())
        self.assertEqual(list(map(len, parts[:2])), [1, 3])
        self.assertTrue(all(len(block) == 4 for block in parts[2:]))
        self.assertEqual(sum(parts[2:8], []), ids[1:25])
        self.assertEqual(sum(map(len, parts[:26])), 100)
        self.assertEqual(gs.blocks(), split)
        self.assertEqual(sum(map(len,split["primary"].values())),440)
        self.assertEqual(sum(map(len,split["sensitivity"].values())),28)
        gs.atomic_json(gs.INPUT/"sensitivity.json",ids[:28])
        with self.assertRaises(gs.Pause):
            gs.blocks()

    def test_systemic_unusable_results_pause_but_low_scores_do_not(self):
        cfg = {"evaluations":{"B":{"fixture":"run"}}}
        def check(n):
            gs.atomic_json(Path("run/evaluation_state.json"),{"run_rows":[
                {"content_evaluable": i < n, "strict_valid":False, "TP":0} for i in range(20)]})
            gs.quality_gate(cfg)
        check(2)
        with self.assertRaises(gs.Pause):
            check(1)

    def test_rolling_failure_check_spans_three_short_blocks(self):
        cfgs = []
        for i in range(3):
            part = Path(f"part{i}")
            cfgs.append({"evaluations":{"A2":{"model":str(part)}}})
            gs.atomic_json(part/"evaluation_state.json",
                           {"run_rows":[{"content_evaluable":False}] * 4})
        gs.quality_gate(cfgs[1], cfgs[:1])
        with self.assertRaises(gs.Pause):
            gs.quality_gate(cfgs[2], cfgs[:2])

    def test_status_counts_gene_calls_separately_from_merged_metadata(self):
        gs.DATA.write_text(json.dumps({"pmid":"123", "target_genes":["a", "b"]})+"\n")
        gs.freeze(gs.INPUT/"anchor01.json", ["123"])
        gs.freeze(gs.ROOT/"status.json", {"panel":"core", "cohort":"anchor01", "status":"extracting"})
        gs.freeze(gs.EVAL/"task1_gold26_core_primary_4"/"verified.json", {})
        root = Path("outputs/inference/Sail/runs")
        for track in ("b","a1","a2"):
            run = root/(gs.label("anchor01","glm")+"_"+track)
            gs.freeze(run/"metadata/123.json", {})
        gs.freeze(run/"calls/123/001_a/metadata.json", {})
        gs.freeze(run/"calls/123/002_b/metadata.json", {})
        progress = gs.session_progress()
        self.assertEqual(progress["saved_extractions"], 4)
        self.assertEqual(progress["expected_extractions"], 20)
        self.assertEqual(progress["verified_core_papers"], 4)

    def test_timed_session_stops_at_last_verified_checkpoint(self):
        gs.freeze(gs.PILOT_DIR/"comparison_manifest.json", {})
        gs.freeze(gs.ROOT/"pilot_ok.json", {"receipt":gs.sha256_file(gs.PILOT_DIR/"comparison_manifest.json")})
        gs.freeze(gs.LEGACY/"verified.json", {})
        gs.freeze(gs.ROOT/"anchor_review_ok.json", {"legacy_sha256":gs.sha256_file(gs.LEGACY/"verified.json")})
        groups = {"primary":{"pilot":["1"],"screen":["2","3","4"],"anchor01":["5","6","7","8"]}}
        def verify(folder):
            return not folder.name.endswith("_anchor01")
        def group(budget, papers, panel, cohort, aliases, cfg, folder):
            self.assertIn(cohort, ("pilot", "screen"))
            for evaluations in cfg["evaluations"].values():
                for directory in evaluations.values():
                    gs.freeze(Path(directory)/"evaluation_state.json", {"run_rows":[{"content_evaluable":True}]})
        deadline = gs.finish_timestamp("2026-12-14T10:00:00-05:00")
        self.assertEqual(deadline, gs.finish_timestamp("2026-12-14T15:00:00Z"))
        with patch.object(gs, "ready", side_effect=verify), patch.object(gs, "run_group", side_effect=group), \
                patch.object(gs, "checkpoint", return_value=Path("report_4")) as publish, \
                patch.object(gs.time, "time", return_value=deadline - gs.BLOCK_BUFFER):
            result = gs.full(self.budget, {}, groups, through_core=8, finish_by=deadline)
        self.assertEqual(result, Path("report_4"))
        publish.assert_called_once()

    def test_four_paper_checkpoint_does_not_start_the_next_batch(self):
        gs.freeze(gs.PILOT_DIR/"comparison_manifest.json", {})
        gs.freeze(gs.ROOT/"pilot_ok.json", {"receipt":gs.sha256_file(gs.PILOT_DIR/"comparison_manifest.json")})
        gs.freeze(gs.LEGACY/"verified.json", {})
        gs.freeze(gs.ROOT/"anchor_review_ok.json", {"legacy_sha256":gs.sha256_file(gs.LEGACY/"verified.json")})
        groups = {"primary":{"pilot":["1"], "screen":["2","3","4"], "anchor":["5"]}}
        def done(budget, papers, panel, cohort, aliases, cfg, folder):
            self.assertNotEqual(cohort, "anchor")
            for evaluations in cfg["evaluations"].values():
                for directory in evaluations.values():
                    gs.freeze(Path(directory)/"evaluation_state.json", {"run_rows":[{"content_evaluable":True}]})
        with patch.object(gs, "ready", return_value=True), patch.object(gs, "run_group", side_effect=done), \
                patch.object(gs, "checkpoint", return_value=Path("report")) as publish:
            result = gs.full(self.budget, {}, groups, through_core=4)
        self.assertEqual(result, Path("report"))
        publish.assert_called_once()
        self.assertEqual(publish.call_args.args[0], "core_primary_4")
        with self.assertRaises(ValueError):
            gs.full(self.budget, {}, groups, through_core=5)
