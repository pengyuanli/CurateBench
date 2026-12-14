import json
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory
import unittest

from curatebench.workbench_data import WorkbenchData, _judge_model, _manifest_settings, comparison_row
from curatebench_evaluation import apply_judge_decisions, evaluate_tracked_run


class WorkbenchDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        project = Path(__file__).resolve().parents[1]
        sample = Path("data/samples/task1_gold8_budgeted_20261016.jsonl")
        (self.root / sample.parent).mkdir(parents=True)
        copy2(project / sample, self.root / sample)
        bundle = Path("results/experiments/task1_gold8_budgeted_20261016/bundle")
        self.bundle = self.root / bundle
        copytree(project / bundle, self.bundle)
        self.data = WorkbenchData(self.root)
        self.pmid = "21253570"

    def test_portable_bundle_preserves_review_and_source_links(self):
        self.assertEqual(len(self.data.papers()), 8)
        tracks = {r["track"]: r for r in self.data.runs(self.pmid)}
        self.assertEqual(set(tracks), {"B", "A1", "A2"})
        detail = self.data.detail(self.pmid, tracks["B"]["id"])
        self.assertEqual(detail["score_stage"], "judge_adjusted_complete")
        self.assertTrue(detail["raw"])
        self.assertEqual(detail["metrics"]["FP"], 12)
        self.assertEqual(len(detail["predictions"]), 20)
        self.assertTrue(all((self.root / p).exists() for p in detail["sources"].values()))
        self.assertTrue(all(len(ref["annotation"]) for ref in detail["references"]))
        self.assertEqual(detail["references"][0]["status"], "FN")
        pred = next(r for r in detail["predictions"] if r["candidates"])
        self.assertIsNone(pred["ground_truth_id"])
        self.assertFalse(pred["candidates"][0]["equivalent"])
        self.assertEqual(pred["candidates"][0]["judge_assignment"], "not_equivalent")
        self.assertTrue(pred["candidates"][0]["reason"])
        self.assertIsInstance(pred["evidence"][0]["from_paper"], bool)
        quote = next(e for r in detail["predictions"] for e in r["evidence"] if e["from_paper"])
        section = detail["paper"]["sections"][quote["section_index"]]
        self.assertEqual(section["section_type"], quote["section_type"])
        self.assertIn(quote["evidence_sentence"].lower(), section["text"].lower())
        with self.assertRaises(KeyError):
            self.data.detail("0", tracks["B"]["id"])

    def test_exact_and_semantic_matches_point_to_the_assigned_reference(self):
        run = next(r for r in self.data.runs("21906946") if r["track"] == "A1")
        d = self.data.detail("21906946", run["id"])
        matches = [r for r in d["predictions"] if r["status"] == "TP"]
        self.assertEqual({r["review_status"] for r in matches}, {"exact_match", "semantic_match"})
        assigned = {r["ground_truth_id"]: r["prediction_id"] for r in d["references"] if r["status"] == "TP"}
        self.assertEqual({p["ground_truth_id"]: p["prediction_id"] for p in matches}, assigned)
        semantic = next(r for r in matches if r["review_status"] == "semantic_match")
        self.assertTrue(any(c["equivalent"] and c["judge_assignment"] == "accepted_one_to_one"
                            for c in semantic["candidates"]))
        self.assertEqual(d["exact_metrics"]["TP"], 1)
        self.assertEqual(d["exact_metrics"]["f1"], .1)
        self.assertEqual(d["metrics"]["f1"], .2)
        self.assertEqual(comparison_row(d)["exact_metrics"], d["exact_metrics"])

    def test_per_call_cap_survives_a_merged_total_above_the_limit(self):
        run = next(r for r in self.data.runs(self.pmid) if r["track"] == "A2")
        self.assertEqual(run["settings"]["max_new_tokens"], 2048)
        self.assertEqual(run["settings"]["prompt_version"], "task1-contract-v1.2")
        self.assertEqual(run["settings"]["section_mode"], "full")
        self.assertIs(run["settings"]["qwen_enable_thinking"], False)
        self.assertIsNone(run["judge_model"])  # Legacy bundle lacks a verified judge protocol.
        detail = self.data.detail(self.pmid, run["id"])
        summary = comparison_row(detail)
        self.assertEqual(summary["run"]["settings"], run["settings"])
        self.assertEqual(summary["output_tokens"], 4096)
        self.assertTrue(summary["hit_output_token_limit"])
        self.assertTrue(summary["parse_error"])
        self.assertFalse(summary["strict_valid"])
        self.assertEqual([c["output_tokens"] for c in detail["calls"]], [2048, 2048])
        self.assertTrue(all(c["hit_output_token_limit"] for c in detail["calls"]))
        self.assertNotIn("call_dir", str(detail["calls"]))

    def test_no_inferred_limit_or_private_manifest_fields(self):
        manifest = {"generation": {"output_tokens": 2048, "temperature": 0, "service_tier": "flex",
                                   "api_key": "secret", "endpoint": "private"},
                    "prompt_version": "old", "data": {"section_mode": "results_only"}}
        self.assertEqual(_manifest_settings(manifest), {
            "max_new_tokens": None, "temperature": 0, "service_tier": "flex",
            "prompt_version": "old", "section_mode": "results_only",
        })
        run = self.data.runs(self.pmid)[0]
        (self.root / run["run_dir"] / "manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "manifest changed"):
            self.data.detail(self.pmid, run["id"])
        self.data.refresh()
        self.assertNotIn(run["id"], {r["id"] for r in self.data.runs(self.pmid)})

    def test_judge_model_requires_a_matching_receipt_and_protocol(self):
        from curatebench.codex_pilot_review import _review_prompt
        from curatebench.review_provenance import judge_protocol_sha256
        task = "task1_fact_equivalence"
        settings = {"model": "fixture/judge", "provider": "test"}
        protocols = {task: judge_protocol_sha256(task, settings, _review_prompt(task, ["<case>"], "<article>"))}
        summary = {"judge_protocols": protocols, "evaluation_sha256": "e" * 64}
        receipt = {"status": "completed", "judge_settings": settings, "judge_model": settings["model"],
                   "judge_protocols": protocols, "judged": {"m_B": summary}, "states_sha256": {"m_B": "e" * 64}}
        folder = Path("review/m/B")
        self.assertEqual(_judge_model(folder, summary, receipt), "fixture/judge")
        self.assertIsNone(_judge_model(folder, summary, {**receipt, "judge_model": "other",
                                                        "judge_settings": {**settings, "model": "other"}}))
        self.assertIsNone(_judge_model(folder, summary, {**receipt, "states_sha256": {}}))

    def test_comparison_scope_uses_article_and_reference_content(self):
        run = next(r for r in self.data.runs("21906946") if r["track"] == "A1")
        detail = self.data.detail("21906946", run["id"])
        row = comparison_row(detail)
        self.assertEqual(row["metrics"]["TP"], 2)
        self.assertIsNone(row["fact_judge_protocol"])
        self.assertFalse(row["unusable"])
        for key in ("raw", "paper", "references", "predictions"):
            self.assertNotIn(key, row)
        refs = detail["references"]
        shared = {**detail, "references": [dict(r, ground_truth_id=str(i)) for i, r in enumerate(reversed(refs))]}
        del shared["fact_judge_protocol"]
        self.assertEqual(comparison_row(shared), row)
        for change in (
            {"quality": {**detail["quality"], "evaluation_status": "pending_annotation"}},
            {"paper": {"sections": [{"text": "Different article text."}]}},
            {"references": [dict(refs[0], annotation="Revised wording"), *refs[1:]]},
            {"references": [*refs, refs[0]]},
        ):
            self.assertNotEqual(comparison_row({**detail, **change})["scope_sha256"], row["scope_sha256"])

    def test_unparseable_extraction_has_native_misses_and_no_pairwise_judgment(self):
        run = next(r for r in self.data.runs("9606208") if r["track"] == "B")
        detail = self.data.detail("9606208", run["id"])
        self.assertFalse(detail["quality"]["content_evaluable"])
        self.assertTrue(comparison_row(detail)["unusable"])
        self.assertEqual(detail["predictions"], [])
        self.assertEqual(detail["metrics"]["FN"], len(detail["references"]))
        self.assertEqual(detail["metrics"]["FP"], 0)
        self.assertEqual(detail["fact_review"], {"requested": 0, "reviewed": 0, "remaining": 0})
        self.assertEqual(detail["score_stage"], "no_candidates_for_review")
        self.assertTrue(detail["warnings"])

    def test_revised_workbench_snapshot_is_independent_of_original(self):
        # A custom state directory outside the project is a supported launcher option.
        with TemporaryDirectory() as outside:
            jobs = Path(outside).resolve() / "jobs"
            folder = jobs / ("a" * 32)
            folder.mkdir(parents=True)
            dataset = folder / "paper.jsonl"
            base = self.data.record(self.pmid)
            dataset.write_text(json.dumps({**base, "facts": [], "annotation_status": "pending"}) + "\n")
            evaluation = folder / "evaluation"
            evaluate_tracked_run(self.bundle / "inference/B", dataset, evaluation, paper_ids=[self.pmid])
            (folder / "status.json").write_text(json.dumps({
                "status": "completed", "evaluation_dir": str(evaluation), "judged_dir": None,
            }))
            data = WorkbenchData(self.root, jobs)
            selected = data.runs(self.pmid)[0]
            self.assertEqual(selected["job_id"], folder.name)
            self.assertTrue(selected["evaluation_dir"].endswith(folder.name + "/evaluation"))
            detail = data.detail(self.pmid, selected["id"])
            self.assertEqual(detail["score_stage"], "not_evaluated")
            self.assertIsNone(detail["metrics"]["FP"])
            self.assertTrue(detail["predictions"])
            self.assertTrue(all(r["review_status"] == "unscored" for r in detail["predictions"]))
            self.assertEqual(data.record(self.pmid, selected["id"])["facts"], [])
            self.assertEqual(data.base_record(self.pmid), base)
            # A failed optional semantic stage still exposes the completed offline evaluation.
            (folder / "status.json").write_text(json.dumps({
                "status": "failed", "evaluation_dir": str(evaluation), "judged_dir": str(folder / "partial"),
            }))
            data.refresh()
            retained = next(r for r in data.runs(self.pmid) if r["job_id"] == folder.name)
            self.assertFalse(retained["has_review"])
            self.assertEqual(data.detail(self.pmid, retained["id"])["predictions"], detail["predictions"])

    def test_unbound_edited_snapshot_or_judge_decisions_rejected(self):
        selected = next(r for r in self.data.runs(self.pmid) if r["track"] == "B")
        decisions = self.bundle / "judged/B/decisions.jsonl"
        with decisions.open("a") as stream:
            stream.write("\n")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            self.data.detail(self.pmid, selected["id"])
        dataset = self.root / "data/samples/task1_gold8_budgeted_20261016.jsonl"
        with dataset.open("a") as stream:
            stream.write("\n")
        with self.assertRaisesRegex(ValueError, "fingerprints"):
            self.data.record(self.pmid)

    def test_external_evaluation_and_judge_appear_without_restart(self):
        output = self.root / "outputs/evaluation/notebook-result"
        dataset = self.root / "data/samples/task1_gold8_budgeted_20261016.jsonl"
        evaluate_tracked_run(self.bundle / "inference/B", dataset, output, paper_ids=[self.pmid])
        keys = self.data.refresh()
        self.assertEqual(len(keys), 1)
        key = keys[0]
        desc = next(r for r in self.data.runs(self.pmid) if r["id"] == key)
        self.assertIsInstance(desc["modified_ms"], int)
        self.assertFalse(desc["has_review"])
        self.assertEqual(self.data.refresh(), [])
        previous = self.data.detail(self.pmid, key)
        self.assertEqual(previous["score_stage"], "deterministic_pre_judge")
        review = output / "judged"
        review.mkdir()
        summary = review / "judge_summary.json"
        summary.write_text("{")
        self.data.refresh()
        self.assertTrue(self.data.warnings)
        self.assertEqual(self.data.detail(self.pmid, key)["metrics"], previous["metrics"])
        summary.unlink()
        state = json.loads((output / "evaluation_state.json").read_text())
        apply_judge_decisions(state, [], review_tasks=["task1_fact_equivalence"], output_dir=review,
                              judge_protocols={"task1_fact_equivalence": "b" * 64})
        self.assertEqual(self.data.refresh(), [key])
        self.assertFalse(self.data.warnings)
        row = comparison_row(self.data.detail(self.pmid, key))
        self.assertTrue(row["run"]["has_review"])
        self.assertEqual(row["fact_judge_protocol"], "b" * 64)
        self.assertEqual(row["score_stage"], "judge_adjusted_partial")
        self.assertEqual(row["scope_sha256"], comparison_row(previous)["scope_sha256"])
        self.assertEqual(self.data.refresh(), [])

    def test_verified_cumulative_review_takes_precedence_over_a_reused_pilot(self):
        from hashlib import sha256
        local = self.root / "outputs/evaluation"
        dataset = self.root / "data/samples/task1_gold8_budgeted_20261016.jsonl"
        output = local / "shared"
        state = evaluate_tracked_run(self.bundle / "inference/B", dataset, output, paper_ids=[self.pmid])
        for name in ("z_pilot", "a_cumulative"):
            folder = local / name
            review = folder / "reviews"
            apply_judge_decisions(state, [], review_tasks=["task1_fact_equivalence"],
                                  output_dir=review / "extractor/B",
                                  judge_protocols={"task1_fact_equivalence": "b" * 64})
            cohorts = {"first": {"evaluations": {"B": {"extractor": str(output)}},
                                 "review_directory": str(review)}}
            if name == "a_cumulative":
                cohorts["next"] = {"evaluations": {}}
            path = folder / "run_plan.json"
            path.write_text(json.dumps({"cohorts": cohorts, "models": {"extractor": {"label": "example"}}}))
            (folder / "verified.json").write_text(json.dumps({"run_plan.json": sha256(path.read_bytes()).hexdigest()}))
        self.data.refresh()
        runs = [r for r in self.data.runs(self.pmid) if r["evaluation_dir"] == "outputs/evaluation/shared"]
        self.assertEqual(len(runs), 1)
        key = runs[0]["id"]
        self.assertIn("a_cumulative", self.data.detail(self.pmid, key)["sources"]["judged_dir"])
        entry = {"sources": {"first:B:extractor": {
            "sha256": sha256((output / "evaluation_state.json").read_bytes()).hexdigest(),
            "decisions_sha256": "f" * 64,
        }}}
        (local / "a_cumulative/comparison_manifest.json").write_text(json.dumps(entry))
        self.data.refresh()
        with self.assertRaisesRegex(ValueError, "decisions differ"):
            self.data.detail(self.pmid, key)

    def test_incomplete_and_malformed_external_results_do_not_break_saved_papers(self):
        before = self.data.catalog()["papers"]
        local = self.root / "outputs/evaluation"
        plan = local / "broken"
        plan.mkdir(parents=True)
        (plan / "run_plan.json").write_text("[")
        bare = self.root / "outputs/inference/new-model"
        bare.mkdir(parents=True)
        (bare / "manifest.json").write_text('{"status":"completed"}')
        (bare / "raw.txt").write_text("private response")
        self.assertEqual(self.data.refresh(), [])
        self.assertEqual(self.data.catalog()["papers"], before)
        self.assertTrue(self.data.warnings)
        (plan / "run_plan.json").unlink()
        output = local / "rescore"
        dataset = self.root / "input.jsonl"
        copy2(self.root / "data/samples/task1_gold8_budgeted_20261016.jsonl", dataset)
        evaluate_tracked_run(self.bundle / "inference/B", dataset, output, paper_ids=[self.pmid])
        path = output / "evaluation_state.json"
        original = path.read_bytes()
        path.write_text("incomplete private response")
        self.assertEqual(self.data.refresh(), [])
        self.assertEqual(self.data.catalog()["papers"], before)
        self.assertNotIn("private response", str(self.data.warnings))
        path.write_bytes(original)
        dataset.unlink()
        self.assertEqual(self.data.refresh(), [])
        self.assertEqual(self.data.catalog()["papers"], before)
        self.assertTrue(self.data.warnings)
        copy2(self.root / "data/samples/task1_gold8_budgeted_20261016.jsonl", dataset)
        self.assertEqual(len(self.data.refresh()), 1)
        self.assertFalse(self.data.warnings)


if __name__ == "__main__":
    unittest.main()
