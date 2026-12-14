"""Exercise the study packer using one track from the repository-sized sample."""

import csv
import json
import shutil
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from zipfile import ZipFile

from curatebench.experiment import sha256_file
from curatebench.study_handoff import STUDY, pack, restore


class StudyHandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        project = Path(__file__).resolve().parents[1]
        bundle = project / "results/experiments/task1_gold8_budgeted_20261016/bundle"
        self.enterContext(chdir(temp.name))
        STUDY.mkdir(parents=True)
        self.archive = Path("transfer.zip")
        self.evaluation = Path("outputs/evaluation/original")
        shutil.copytree(bundle / "evaluation/B", self.evaluation)
        manifest = json.loads((self.evaluation / "evaluation_manifest.json").read_text())["source"]
        self.run = Path(manifest["run_dir"])
        shutil.copytree(bundle / "inference/B", self.run)
        dataset = Path(manifest["ground_truth"])
        selection = Path("data/selection/task1_gold8_budgeted_20261016.json")
        for source in (dataset, selection):
            source.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(project / source, source)
        review = Path("outputs/evaluation/semantic-review")
        shutil.copytree(bundle / "judged/B", review / "qwen/B")
        (review / "manifest.json").write_text("{}")
        plan = {
            "models": {"qwen": {"id": "Qwen/Qwen3.5-2B"}},
            "dataset": "outputs/benchmark_inputs/gold24.jsonl",
            "cohorts": {"anchor8": {
                "selection": str(selection),
                "evaluations": {"B": {"qwen": str(self.evaluation)}},
                "review_locations": {"B": {"qwen": str(review)}},
            }},
        }
        (STUDY / "run_plan.json").write_text(json.dumps(plan))
        with (STUDY / "call_audit.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["run_id", "pmid", "call_index", "prompt_sha256", "raw_sha256", "cohort", "model"])
            for name in json.loads(selection.read_text()):
                pmid = Path(name).stem
                writer.writerow([manifest["run_id"], pmid, 1, sha256_file(self.run / "prompts" / f"{pmid}.txt"),
                                 sha256_file(self.run / "raw" / f"{pmid}.txt"), "anchor8", "qwen"])
        receipt = {
            "published_tables": {name: sha256_file(STUDY / name) for name in ("run_plan.json", "call_audit.csv")},
            "sources": {"anchor8:B:qwen": {
                **manifest, "sha256": sha256_file(self.evaluation / "evaluation_state.json"),
                "decisions_sha256": sha256_file(review / "qwen/B/decisions.jsonl"),
            }},
        }
        (STUDY / "comparison_manifest.json").write_text(json.dumps(receipt))

    def test_private_metadata_removed_and_restore_is_repeatable(self):
        metadata = self.run / "metadata/22822152.json"
        row = json.loads(metadata.read_text())
        row.update(codex_thread_id="local-only", sail_batch_id="local-only", sail_response_id="local-only")
        metadata.write_text(json.dumps(row))
        (self.run / ".env").write_text("personal")
        count = pack(self.archive)
        with ZipFile(self.archive) as package:
            self.assertNotIn((self.run / ".env").as_posix(), package.namelist())
            self.assertNotIn(b"local-only", package.read(metadata.as_posix()))
        self.assertIn("local-only", metadata.read_text())
        shutil.move("outputs", "original-outputs")
        self.assertEqual(restore(self.archive), count)
        self.assertEqual(restore(self.archive), 0)
        self.assertEqual(json.loads(metadata.read_text())["pmid"], "22822152")
        metadata.write_text("{}", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            restore(self.archive)
        self.assertEqual(metadata.read_text(), "{}")

    def test_missing_or_extra_files_and_changed_transcripts_cannot_be_shared(self):
        pack(self.archive)
        with ZipFile(self.archive, mode="a") as package:
            package.writestr("../outside.txt", "unrelated")
        with self.assertRaisesRegex(ValueError, "transfer index"):
            restore(self.archive)
        (self.run / "raw/22822152.txt").write_text("different output")
        with self.assertRaisesRegex(ValueError, "Changed extraction transcript"):
            pack(Path("second.zip"))
        self.assertFalse(Path("second.zip").exists())
