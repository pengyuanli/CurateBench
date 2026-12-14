"""Study summaries are read from local score receipts and compact Git snapshots."""

import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from curatebench.workbench_reports import reports


class WorkbenchReportsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.local = self.root / "outputs/evaluation"
        self.archive = self.root / "results/experiments/task1_gold24_reviewed_v2_20261214"

    @staticmethod
    def write(folder, name, value):
        path = folder / name
        if name.endswith(".csv"):
            with path.open("w", newline="") as stream:
                out = csv.DictWriter(stream, fieldnames=value[0].keys())
                out.writeheader()
                out.writerows(value)
        else:
            path.write_text(value if isinstance(value, str) else json.dumps(value))
        return sha256(path.read_bytes()).hexdigest()

    def study(self, folder, groups, *, cap=4096, protocol="a", pair=None, label="Fixture (Sail)",
              tracks=("B",), change=None):
        folder.mkdir(parents=True)
        count = sum(map(len, groups.values()))
        manifest = {"papers": count, "coverage": {}, "sources": {}, "matching_policy": "exact_first_all_pairs_v2",
                    "judge_model": "judge/Reviewer", "published_tables": {}}
        pins = manifest["published_tables"]
        plan = {"models": {"model": {"label": label, "id": "org/Fixture", "completion_cap": cap}},
                "dataset": "/synthetic/hidden-user/path/private.jsonl", "cohorts": {}}
        scores, categories = [], []
        for cohort, paper_ids in {**groups, "pooled": [i for g in groups.values() for i in g]}.items():
            n = len(paper_ids)
            if cohort != "pooled":
                plan["cohorts"][cohort] = {}
                for track in tracks:
                    manifest["coverage"][f"{cohort}:{track}"] = dict(selected_papers=n, common_pmids=paper_ids)
                    review = dict(score_stage="judge_adjusted_complete", request_count=n, recognized_decision_count=n)
                    manifest["sources"][f"{cohort}:{track}:model"] = dict(
                        attempted=n, judge_coverage=review, fact_review_requests=n)
            # Only one of the 24 anchor papers is a match in the smaller-budget run.
            tp = len([x for x in paper_ids if x == 1 or x > 24 or cap == 4096])
            for track in tracks:
                for stage in ("exact", "fact_reviewed"):
                    row = dict(cohort=cohort, model=label, track=track, stage=stage, papers=n, TP=tp,
                               FP=n-tp, FN=n-tp, precision=tp/n, recall=tp/n, f1=tp/n)
                    scores.append(dict(**row, scope="all", completion_cap=cap, output_cap_papers=0, parse_errors=0,
                                       input_tokens=0, output_tokens=0, generation_seconds=0.0))
                    if track != "B":
                        # A target-only score of zero must never be summed into the all-gene counts.
                        scores.append(dict(scores[-1], scope="target", TP=0, FP=n, FN=n, precision=0, recall=0, f1=0))
                    categories.append(dict(**row, category="gene_expression"))
        if change:
            change(manifest, scores)
        pins["scores.csv"] = self.write(folder, "scores.csv", scores)
        pins["category_scores.csv"] = self.write(folder, "category_scores.csv", categories)
        pins["gene_discovery.csv"] = self.write(folder, "gene_discovery.csv", [
            dict(cohort="pooled", model=label, TP=count, FP=0, FN=0, precision=1, recall=1, f1=1, paper_count=count)])
        if pair is not None:
            pins["completion_limits.json"] = self.write(folder, "completion_limits.json", pair)
        marker = {"run_plan.json": self.write(folder, "run_plan.json", plan),
                  "README.md": self.write(folder, "README.md",
                       f"**Judge** · judge/Reviewer evaluated cases. Fact-review protocol `{protocol*64}`.")}
        marker["comparison_manifest.json"] = self.write(folder, "comparison_manifest.json", manifest)
        self.write(folder, "verified.json", {**marker, **pins})

    def test_pooled_only_and_no_local_paths(self):
        folder = self.local / "task1_gold26_core_primary_4"
        self.study(folder, {"pilot": [1], "screen": [2, 3, 4]})
        data = reports(self.root)
        self.assertEqual(data["skipped"], 0)
        self.assertEqual(len(data["studies"]), 1)
        s = data["studies"][0]
        self.assertEqual((s["judge_model"], s["policy"], s["papers"], s["models"]), ("Reviewer", "v2", 4, 1))
        self.assertEqual(s["genes"][0]["track"], "B")
        self.assertEqual(len(s["categories"]), 2)
        self.assertEqual([(r["stage"], r["completion_cap"]) for r in s["scores"]],
                         [("exact", 4096), ("fact_reviewed", 4096)])
        self.assertEqual([(r["input_tokens"], r["output_tokens"], r["generation_seconds"]) for r in s["scores"]],
                         [(0, 0, 0), (0, 0, 0)])
        for hidden in ("hidden-user", "Sail", "private.jsonl", "Reviewer evaluated", str(self.root)):
            self.assertNotIn(hidden, json.dumps(data))
        self.assertEqual(data, reports(self.root))

    def test_limit_counts_exclude_new_papers_and_pool_across_unequal_cohorts(self):
        tracks = ("B", "A1", "A2")
        self.study(self.local / self.archive.name, {"anchor8": [1], "extension16": list(range(2, 25))},
                   cap=2048, tracks=tracks)
        self.study(self.local / "task1_gold26_core_primary_28",
                   {"pilot": [25], "screen": [26, 27, 28], "anchor01": list(range(1, 18)),
                    "anchor02": list(range(18, 25))}, tracks=tracks)
        data = reports(self.root)
        self.assertEqual(data["studies"][0]["papers"], 28)
        self.assertEqual(data["limits"]["papers"], 24)
        row = data["limits"]["rows"][0]
        self.assertEqual(row["before"]["exact"], 1/24)
        self.assertEqual(row["after"]["reviewed"], 1)
        self.assertEqual(row["model"], "Fixture")
        self.assertEqual(data["limits"]["by_track"], {t: [row] for t in tracks})
        self.study(self.archive, {"all24": list(range(1, 25))}, cap=2048, tracks=tracks, pair=data["limits"])
        self.local.rename(self.local.with_name("hidden"))
        published = reports(self.root)["limits"]
        self.assertEqual(published["source"], "published")
        self.assertEqual(published["by_track"], data["limits"]["by_track"])

    def test_pair_rejects_unequal_coverage_duplicate_rows_or_missing_all_scope(self):
        def mixed_scope(manifest, scores):
            next(r for r in scores if r["track"] == "A2" and r["stage"] == "fact_reviewed")["scope"] = "target"

        def duplicate_id(manifest, scores):
            manifest["coverage"]["anchor:B"]["common_pmids"][-1] = "1"

        def incomplete_review(manifest, scores):
            manifest["sources"]["anchor:A1:model"]["judge_coverage"]["recognized_decision_count"] -= 1

        def different_coverage(manifest, scores):
            manifest["coverage"]["anchor:A2"]["common_pmids"] = list(range(2, 26))

        def duplicate_row(manifest, scores):
            scores.append(scores[0])

        tracks = ("B", "A1", "A2")
        self.study(self.local / self.archive.name, {"all": list(range(1, 25))}, cap=2048, tracks=tracks)
        folder = self.local / "task1_gold26_core_primary_28"
        for change in (mixed_scope, duplicate_id, incomplete_review, different_coverage, duplicate_row):
            with self.subTest(change=change.__name__):
                self.study(folder, {"anchor": list(range(1, 25))}, tracks=tracks, change=change)
                self.assertIsNone(reports(self.root)["limits"])
                folder.rename(folder.with_name(change.__name__))

    def test_published_pairs_reject_mixed_scope_and_inconsistent_primary_rows(self):
        value = dict(exact=.25, reviewed=.5, parse_errors=3, output_cap_papers=4)
        row = dict(model="Fixture", before=value, after=value)
        for index, invalid in enumerate(({"B": [row], "A2": [dict(row, scope="target")]},
                                         {"B": [dict(row, model="Other")]},
                                         {"B": [row], "A1": [row, row]})):
            with self.subTest(index=index):
                pair = dict(low=2048, high=4096, track="B", papers=24, rows=[row], by_track=invalid)
                self.study(self.archive, {"all24": list(range(1, 25))}, cap=2048, pair=pair)
                self.assertIsNone(reports(self.root)["limits"])
                self.archive.rename(self.archive.with_name(f"bad-{index}"))

    def test_incompatible_protocol_or_different_papers_have_no_comparison(self):
        self.study(self.local / self.archive.name, {"first": list(range(1, 25))}, cap=2048)
        folder = self.local / "task1_gold26_core_primary_28"
        self.study(folder, {"anchor": list(range(1, 25))}, protocol="b")
        self.assertIsNone(reports(self.root)["limits"])
        other = folder.with_name("moved")
        folder.rename(other)
        self.study(folder, {"anchor": list(range(2, 26))})
        self.assertIsNone(reports(self.root)["limits"])

    def test_fresh_checkout_validates_compact_snapshot_and_strips_unknown_fields(self):
        value = dict(exact=.25, reviewed=.5, parse_errors=3, output_cap_papers=4, unknown="HIDDEN")
        pair = dict(low=2048, high=4096, track="B", papers=24,
                    rows=[dict(model="Fixture", before=value, after=value, local="HIDDEN")])
        self.study(self.archive, {"all24": list(range(1, 25))}, cap=2048, pair=pair)
        for name in ("run_plan.json", "verified.json", "README.md"):
            (self.archive / name).unlink()
        data = reports(self.root)
        self.assertEqual(data["limits"]["source"], "published")
        self.assertNotIn("HIDDEN", json.dumps(data))
        self.assertEqual(data["studies"][0]["models"], 1)
        (self.archive / "completion_limits.json").write_text("{}")
        self.assertIsNone(reports(self.root)["limits"])

    def test_paired_papers_require_identical_local_and_published_results(self):
        groups = {"anchor": list(range(1, 25))}
        self.study(self.local / self.archive.name, groups, cap=2048)
        self.study(self.local / "task1_gold26_core_primary_28", groups)
        limits = reports(self.root)["limits"]
        self.study(self.archive, groups, cap=2048, pair=limits)
        manifest = json.loads((self.archive / "comparison_manifest.json").read_text())
        manifest["judge_protocols"] = {"task1_fact_equivalence": "a" * 64}
        name = "completion_limits_per_paper.csv"
        rows = []
        for i in range(1, 25):
            for stage in ("exact", "fact_reviewed"):
                rows.append(dict(track="B", model="Fixture", pmid=i, stage=stage,
                                 TP_2048=int(i == 1), FP_2048=int(i != 1), FN_2048=int(i != 1),
                                 parse_error_2048=False, output_cap_2048=False, run_id_2048="HIDDEN",
                                 TP_4096=1, FP_4096=0, FN_4096=0, parse_error_4096=False, output_cap_4096=False))
        manifest["published_tables"][name] = self.write(self.archive, name, rows)
        self.write(self.archive, "comparison_manifest.json", manifest)
        checked = reports(self.root)["limits"]
        self.assertEqual(checked["source"], "local")
        self.assertEqual(len(checked["paper_scores"]), 48)
        self.assertNotIn("HIDDEN", json.dumps(checked))
        # A consistent but different snapshot must stay separate from the local comparison.
        for row in rows:
            row.update(TP_4096=0, FP_4096=1, FN_4096=1)
        limits["rows"][0]["after"].update(exact=0, reviewed=0)
        manifest["published_tables"]["completion_limits.json"] = self.write(self.archive, "completion_limits.json", limits)
        manifest["published_tables"][name] = self.write(self.archive, name, rows)
        self.write(self.archive, "comparison_manifest.json", manifest)
        changed = reports(self.root)["limits"]
        self.assertEqual(changed["rows"][0]["after"]["exact"], 1)
        self.assertNotIn("paper_scores", changed)
        self.local.rename(self.local.with_name("hidden"))
        self.assertEqual(len(reports(self.root)["limits"]["paper_scores"]), 48)

    def test_published_paired_papers_verify_coverage_counts_and_receipts(self):
        name = "completion_limits_per_paper.csv"
        self.archive.mkdir(parents=True)
        source = Path(__file__).resolve().parents[1] / "results/experiments" / self.archive.name
        for file in ("scores.csv", "category_scores.csv", "gene_discovery.csv", "comparison_manifest.json",
                     "completion_limits.json", "per_paper.csv", name):
            shutil.copyfile(source / file, self.archive / file)
        manifest = json.loads((self.archive / "comparison_manifest.json").read_text())
        scores = reports(self.root)["limits"]["paper_scores"]
        self.assertEqual(len(scores), 24 * 3 * 5 * 2)
        self.assertTrue(all(isinstance(r["pmid"], str) and type(r["before"]["hit"]) is bool for r in scores))
        self.assertFalse(any("run_id" in key for row in scores for key in row))
        with (self.archive / name).open() as stream:
            rows = list(csv.DictReader(stream))
        (self.archive / name).write_text("tampered")
        self.assertIsNone(reports(self.root)["limits"])
        # Reject even a freshly signed file when the paired data contradict the published totals.
        for label, bad in (
            ("missing", rows[1:]),
            ("duplicate", [rows[1], *rows[1:]]),
            ("invalid flag", [dict(rows[0], output_cap_4096="maybe"), *rows[1:]]),
            ("changed baseline", [dict(rows[0], TP_2048=1), *rows[1:]]),
            ("changed F1", [dict(r, FP_4096=int(r["FP_4096"]) + 1) for r in rows]),
            ("changed errors", [dict(r, parse_error_4096="True") for r in rows]),
            ("changed hits", [dict(r, output_cap_4096="True") for r in rows]),
        ):
            with self.subTest(label=label):
                manifest["published_tables"][name] = self.write(self.archive, name, bad)
                self.write(self.archive, "comparison_manifest.json", manifest)
                self.assertIsNone(reports(self.root)["limits"])

    def test_historical_evidence_is_separate_and_covers_only_a1(self):
        folder = self.archive.with_name("task1_multimodel_gold24_20261117")
        folder.mkdir(parents=True)
        source = Path(__file__).resolve().parents[1] / "results/experiments" / folder.name
        for name in ("run_plan.json", "comparison_manifest.json", "scores.csv",
                     "category_scores.csv", "evidence_review.csv"):
            shutil.copyfile(source / name, folder / name)
        self.study(self.local / "new", {"temporary": [1]})
        study, other = reports(self.root)["studies"]
        self.assertEqual(study["policy"], "v1")
        self.assertEqual({row["track"] for row in study["scores"]}, {"A1"})
        self.assertEqual(len(study["evidence"]), 5)
        self.assertEqual(sum(r["reviewed_evidence_sentences"] for r in study["evidence"]), 806)
        self.assertEqual(other["evidence"], [])
        manifest = json.loads((folder / "comparison_manifest.json").read_text())
        with (folder / "evidence_review.csv").open() as stream:
            rows = [r for r in csv.DictReader(stream) if r["cohort"] == "pooled"]
        rows[0]["direct_experimental"] = 1000
        manifest["published_tables"]["evidence_review.csv"] = self.write(folder, "evidence_review.csv", rows)
        self.write(folder, "comparison_manifest.json", manifest)
        self.assertEqual(reports(self.root)["skipped"], 1)

    def test_corrupt_incomplete_and_symlinked_tables_do_not_poison_other_studies(self):
        for name in ("valid", "corrupt", "symlink", "incomplete", "plan_changed"):
            path = self.local / name
            self.study(path, {"single": [1]})
        (self.local / "corrupt/scores.csv").write_text("untrusted")
        linked = self.local / "symlink/category_scores.csv"
        linked.unlink()
        linked.symlink_to(self.local / "valid/category_scores.csv")
        (self.local / "incomplete/verified.json").unlink()
        (self.local / "incomplete/run_plan.json").write_text("{}")
        (self.local / "plan_changed/run_plan.json").write_text("{}")
        data = reports(self.root)
        self.assertEqual(len(data["studies"]), 1)
        self.assertEqual(data["skipped"], 4)
        self.assertNotIn("untrusted", json.dumps(data))

    def test_invalid_model_is_never_echoed(self):
        self.study(self.local / "unrelated", {"single": [1]}, label="/synthetic/secret/.env")
        self.assertEqual(reports(self.root), dict(studies=[], limits=None, skipped=1))


if __name__ == "__main__":
    unittest.main()
