"""Re-score a portable, three-track comparison without access to local inference runs."""

import csv
import json
import shutil
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path

from curatebench.experiment import sha256_file
from curatebench.replay_evaluations import replay_evaluations


class ReplayEvaluationsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        project = Path(__file__).resolve().parents[1]
        dataset = Path("data/samples/task1_gold8_budgeted_20261016.jsonl")
        selection = Path("data/selection/task1_gold8_budgeted_20261016.json")
        for name in (dataset, selection):
            (root / name.parent).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(project / name, root / name)
        shutil.copytree(project / "results/experiments/task1_gold8_budgeted_20261016/bundle", root / "bundle")
        self.enterContext(chdir(root))
        plan = {
            "dataset": str(dataset),
            "models": {"qwen": {"id": "Qwen/Qwen3.5-2B", "label": "Qwen"}},
            "cohorts": {"pilot": {
                "selection": str(selection),
                "evaluations": {t: {"qwen": f"bundle/evaluation/{t}"} for t in ("B", "A1", "A2")},
                "review_locations": {"B": {"qwen": "original-review"}},
            }},
            "score_gene_discovery": True,
        }
        Path("plan.json").write_text(json.dumps(plan))

    def test_replay_uses_bundled_predictions_and_fresh_review_locations(self):
        source = Path("bundle/evaluation/B/evaluation_state.json")
        before = sha256_file(source)
        receipt = replay_evaluations("plan.json", "replay")
        self.assertEqual(receipt["plan"], "replay/run_plan.json")
        self.assertEqual(sha256_file(source), before)
        self.assertEqual(sum(s["attempted"] for s in receipt["sources"].values()), 24)
        group = json.loads(Path(receipt["plan"]).read_text())["cohorts"]["pilot"]
        self.assertNotIn("review_locations", group)
        self.assertEqual(group["review_directory"], "replay/reviews/pilot")
        self.assertIn("exact_first_all_pairs_v2", Path("replay/report.md").read_text())
        with Path("replay/scores.csv").open() as file:
            rows = list(csv.DictReader(file))
        self.assertEqual({r["stage"] for r in rows}, {"exact"})
        self.assertEqual({r["track"] for r in rows}, {"B", "A1", "A2"})
        with self.assertRaises(FileExistsError):
            replay_evaluations("plan.json", "replay")

    def test_mismatched_source_pins_or_missing_paper_fail_closed(self):
        pin = Path("comparison_manifest.json")
        pin.write_text('{"sources": {}}')
        with self.assertRaisesRegex(ValueError, "disagrees with the archived comparison"):
            replay_evaluations("plan.json", "replay")
        self.assertFalse(Path("replay").exists())
        pin.unlink()
        Path("bundle/inference/A1/metadata/22822152.json").unlink()
        with self.assertRaisesRegex(ValueError, r"Missing or changed bundle file: inference/A1/metadata/22822152\.json"):
            replay_evaluations("plan.json", "replay")
        self.assertFalse(Path("replay").exists())


if __name__ == "__main__":
    unittest.main()
