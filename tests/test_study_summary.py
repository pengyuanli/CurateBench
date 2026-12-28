import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from curatebench.experiment import sha256_file, sha256_text
from curatebench.study_summary import write_cap_comparison, write_summary


class StudySummaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "README.md"

    def comparison(self, *, pooled=False, reviewed=False):
        dataset = self.root / "papers.jsonl"
        plan = {"dataset": str(dataset), "models": {"small": {"id": "m1", "label": "Small"}}, "cohorts": {}}
        manifest = {"sources": {}, "coverage": {}}
        n = 2 if pooled else 1
        dataset.write_text("".join(json.dumps({"pmid": str(i), "target_gene_source":
                           "ground_truth_fallback" if i == 2 else "title_abstract"}) + "\n" for i in range(1, n+1)))
        rows = []
        for i in range(1, n+1):
            cohort = f"part{i}"
            review = self.root / cohort / "reviews"
            cfg = {"review_directory": str(review), "evaluations": {}}
            plan["cohorts"][cohort] = cfg
            if reviewed:
                review.mkdir(parents=True)
                (review / "manifest.json").write_text(json.dumps({
                    "judge_model": "test-judge", "status": "completed",
                    "judge_protocols": {"task1_fact_equivalence": "protocol-hash"},
                }))
            for track in ("B", "A1", "A2"):
                directory = self.root / cohort / track
                directory.mkdir(parents=True)
                (directory / "evaluation_manifest.json").write_text(json.dumps({
                    "candidate_policy": "exact_first_all_pairs_v2", "evaluation_state_sha256": "test",
                }))
                cfg["evaluations"][track] = {"small": str(directory)}
                manifest["coverage"][f"{cohort}:{track}"] = {"common_pmids": [str(i)], "selected_papers": 1}
                source = {"sha256": "test", "fact_review_requests": 1}
                if reviewed:
                    source["judge_coverage"] = {"score_stage": "judge_adjusted_complete"}
                manifest["sources"][f"{cohort}:{track}:small"] = source
                for stage in (["exact", "fact_reviewed"] if reviewed else ["exact"]):
                    for scope in (["all", "target"] if track != "B" else ["all"]):
                        tp = 2 if stage == "fact_reviewed" else 1
                        rows.append(dict(cohort=cohort, model="Small", track=track, stage=stage, scope=scope,
                                         papers=1, TP=tp, FP=2-tp, FN=2-tp, precision=tp/2, recall=tp/2, f1=tp/2,
                                         content_evaluable=1, parse_errors=0, completion_cap=4096, output_cap_papers=0))
        if pooled:
            rows += [dict(r, cohort="pooled", papers=n, TP=r["TP"]*n, FP=r["FP"]*n, FN=r["FN"]*n)
                     for r in rows if r["cohort"] == "part1"]
        with (self.root / "scores.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        for name in ("category_scores.csv", "per_paper.csv", "report.md"):
            (self.root / name).write_text("fixture")
        manifest["published_tables"] = {p.name: sha256_file(p) for p in self.root.iterdir()
                                        if p.suffix in {".csv", ".md"}}
        (self.root / "run_plan.json").write_text(json.dumps(plan))
        (self.root / "comparison_manifest.json").write_text(json.dumps(manifest))

    def test_exact_and_checked_links(self):
        self.comparison()
        report = write_summary(self.root, self.output, title="Test").read_text()
        self.assertIn("B 1/1", report)
        self.assertIn("Only exact scores", report)
        self.assertIn("| Small | B | 50.00% | —", report)
        self.assertIn("(scores.csv)", report)
        self.assertNotIn("(gene_discovery.csv)", report)
        other = self.root / "export"
        other.mkdir()
        shutil.copy(self.root / "per_paper.csv", other)
        (other / "scores.csv").write_text("different study")
        copied = write_summary(self.root, other / "README.md", title="Export").read_text()
        self.assertIn("(per_paper.csv)", copied)
        self.assertNotIn("(scores.csv)", copied)
        self.assertNotIn(str(self.root), copied)

    def test_summary_distinguishes_unknown_limits_from_known_limits(self):
        self.comparison()
        table = self.root / "scores.csv"
        with table.open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        with table.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
            writer.writerows(dict(row, model="Managed", completion_cap="", output_cap_papers="") for row in rows)
        plan = self.root / "run_plan.json"
        spec = json.loads(plan.read_text())
        spec["models"]["managed"] = {"id": "m2", "label": "Managed"}
        plan.write_text(json.dumps(spec))
        receipt = self.root / "comparison_manifest.json"
        manifest = json.loads(receipt.read_text())
        manifest["published_tables"]["scores.csv"] = sha256_file(table)
        receipt.write_text(json.dumps(manifest))
        report = write_summary(self.root, self.output, title="Test").read_text()
        self.assertIn("4,096. No limit recorded for Managed.", report)

    def test_pooled_scores_do_not_count_each_cohort_twice(self):
        self.comparison(pooled=True, reviewed=True)
        report = write_summary(self.root, self.output, title="Test").read_text()
        self.assertEqual(report.count("| Small | B |"), 1)
        self.assertIn("Reference facts 4", report)
        self.assertIn("B 2/2 · A1 2/2 · A2 2/2", report)
        self.assertIn("6 candidate pairs", report)
        self.assertIn("test-judge", report)
        self.assertIn("protocol-hash", report)
        self.assertIn("from the reference annotations", report)
        self.assertIn("| Small | B | 50.00% | 100.00% | 100.00% | 100.00%", report)
        self.assertIn("Supplied genes only", report)

    def test_tamper_or_output_collision_preserves_tables(self):
        self.comparison()
        with self.assertRaisesRegex(ValueError, "summary path"):
            write_summary(self.root, self.root / "report.md", title="Test")
        (self.root / "per_paper.csv").write_text("changed")
        with self.assertRaisesRegex(ValueError, "changed comparison table"):
            write_summary(self.root, self.output, title="Test")
        self.assertFalse(self.output.exists())

    def test_mixed_judge_protocols_are_rejected(self):
        self.comparison(pooled=True, reviewed=True)
        path = self.root / "part2/reviews/manifest.json"
        path.write_text(path.read_text().replace("protocol-hash", "other-protocol"))
        with self.assertRaisesRegex(ValueError, "single matching policy"):
            write_summary(self.root, self.output, title="Test")


class CompletionLimitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "limits.md"
        self.old = self.study(2048)

    def study(self, cap, changed=None, *, groups=None):
        folder = self.root / str(cap)
        folder.mkdir()
        prior = cap == 2048
        if groups is None:
            groups = {"anchor8": ["1"], "extension16": ["2"]} if prior else {"anchor": ["2", "1"]}
        alias = "baseline" if prior else "recent"
        label = "Old label" if prior else "New label"
        model = {"id": "team/model", "label": label, "completion_cap": cap}
        dataset = folder / "dataset.jsonl"
        papers = ["1", "2"] if prior else ["3", "2", "1"]
        dataset.write_text("".join(json.dumps({"pmid": p, "reference": changed == "facts"}) + "\n" for p in papers))
        plan = {"models": {alias: model, "extra": {**model, "id": "extra" + alias}},
                "cohorts": {}, "dataset": str(dataset)}
        manifest = {"sources": {}, "coverage": {}}
        rows = []
        for group, ids in groups.items():
            path = folder / group
            path.mkdir()
            selection = path / "selection.json"
            selection.write_text(json.dumps(ids))
            cfg = {"selection": str(selection), "evaluations": {}, "review_directory": str(path)}
            plan["cohorts"][group] = cfg
            protocol = "different" if changed == "judge" else "same"
            (path / "manifest.json").write_text(json.dumps({"judge_model": "reviewer", "status": "completed",
                    "judge_protocols": {"task1_fact_equivalence": protocol}}))
            for track in ("B", "A1", "A2"):
                run = path / track
                run.mkdir()
                cfg["evaluations"][track] = {alias: str(run)}
                manifest["coverage"][f"{group}:{track}"] = {"common_pmids": ids}
                run_file, state = run / "manifest.json", run / "evaluation_state.json"
                run_file.write_text(json.dumps({"generation": {"max_new_tokens": cap},
                                               "experiment_track": track, "model": model}))
                attempts = []
                for pmid in ids:
                    altered = changed == track or changed == (group, track)
                    text = f"{track} paper {pmid}" + (" modified" if altered else "")
                    row = dict(model=model["id"], pmid=pmid, run_id=group)
                    if prior and track == "B":
                        (run / "metadata").mkdir(exist_ok=True)
                        (run / f"{pmid}.txt").write_text(text)
                        meta = dict(row, prompt_sha256=sha256_text(text), prompt_file=f"{pmid}.txt")
                        (run / "metadata" / f"{pmid}.json").write_text(json.dumps(meta))
                    else:
                        row["input_prompt_sha256"] = sha256_text(text)
                    attempts.append(row)
                state.write_text(json.dumps({"run_rows": attempts}))
                source = {"run_dir": str(run), "run_manifest": str(run_file)}
                (run / "evaluation_manifest.json").write_text(json.dumps({
                    "source": source, "candidate_policy": "exact_first_all_pairs_v2"}))
                manifest["sources"][f"{group}:{track}:{alias}"] = {
                    "sha256": sha256_file(state), "run_manifest_sha256": sha256_file(run_file),
                    "judge_coverage": {"score_stage": "judge_adjusted_complete"},
                }
            for stage in ("exact", "fact_reviewed"):
                rows.append(dict(cohort=group, scope="all", track="B", model=label, stage=stage, papers=len(ids),
                                 completion_cap=cap, output_cap_papers=int(prior), parse_errors=int(prior),
                                 TP=0 if prior else 1, FP=0, FN=len(ids) if prior else 1))
        with (folder / "scores.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        for name in ("category_scores.csv", "per_paper.csv"):
            (folder / name).write_text("fixture")
        manifest["published_tables"] = {p.name: sha256_file(p) for p in folder.glob("*.csv")}
        (folder / "run_plan.json").write_text(json.dumps(plan))
        (folder / "comparison_manifest.json").write_text(json.dumps(manifest))
        return folder

    def test_id_intersection_scope_and_prompt_fallback(self):
        text = write_cap_comparison(self.old, self.study(4096), self.out).read_text()
        self.assertIn("team/model | 0.00% → 66.67% | +66.67 | 2 → 0 | 2 → 0 | 0.00% → 66.67%", text)
        self.assertIn("reviewer", text)
        self.assertNotIn("extra", text.split("| team/model")[1])

    def test_different_judges_preserve_exact_only(self):
        text = write_cap_comparison(self.old, self.study(4096, "judge"), self.out).read_text()
        self.assertIn("| +66.67 | 2 → 0 | 2 → 0 | — |", text)

    def test_split_anchor_pools_counts_and_excludes_new_papers(self):
        groups = {"pilot": ["3"], "anchor01": ["2"], "anchor02": ["1"]}
        folder = self.study(4096, ("pilot", "A1"), groups=groups)
        path = folder / "scores.csv"
        with path.open() as f:
            rows = list(csv.DictReader(f))
        # Exact F1 on the two blocks is 1 and 0. Pooled F1 is 2/3.
        for row in rows:
            if row["cohort"] == "anchor01":
                row.update(TP=1, FN=0)
            elif row["cohort"] == "anchor02":
                row.update(TP=0, FN=1)
        rows.append(dict(rows[0], cohort="pooled", papers=3, TP=100))
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        pin = folder / "comparison_manifest.json"
        manifest = json.loads(pin.read_text())
        manifest["published_tables"]["scores.csv"] = sha256_file(path)
        pin.write_text(json.dumps(manifest))
        report = write_cap_comparison(self.old, folder, self.out).read_text()
        self.assertIn("2 shared papers", report)
        self.assertIn("0.00% → 66.67% | +66.67 | 2 → 0 | 2 → 0 | 0.00% → 66.67%", report)

    def test_split_anchor_rejects_overlapping_selections(self):
        groups = {"anchor01": ["1", "2"], "anchor02": ["1"]}
        with self.assertRaisesRegex(ValueError, "Overlapping anchor"):
            write_cap_comparison(self.old, self.study(4096, groups=groups), self.out)

    def test_split_anchor_rejects_missing_block(self):
        groups = {"anchor01": ["2"], "screen": ["1"]}
        with self.assertRaisesRegex(ValueError, "anchor PMIDs"):
            write_cap_comparison(self.old, self.study(4096, groups=groups), self.out)

    def test_split_anchor_checks_targeted_prompt_in_every_block(self):
        groups = {"anchor01": ["2"], "anchor02": ["1"]}
        folder = self.study(4096, ("anchor02", "A2"), groups=groups)
        with self.assertRaisesRegex(ValueError, "prompts differ"):
            write_cap_comparison(self.old, folder, self.out)

    def test_changed_targeted_prompt_blocks_comparison(self):
        with self.assertRaisesRegex(ValueError, "prompts differ"):
            write_cap_comparison(self.old, self.study(4096, "A2"), self.out)
        self.assertFalse(self.out.exists())

    def test_changed_reference_blocks_comparison(self):
        with self.assertRaisesRegex(ValueError, "prepared records"):
            write_cap_comparison(self.old, self.study(4096, "facts"), self.out)
        self.assertFalse(self.out.exists())
