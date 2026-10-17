import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from curatebench.export_subset import export_subset


class ExportSubsetTests(unittest.TestCase):
    def test_selected_records_are_byte_identical_and_traceable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "papers.jsonl"
            selection = root / "selection.json"
            output = root / "sample.jsonl"
            lines = [
                b'{"pmid":"1","source_file":"1.json","sections":[],"facts":[]}\n',
                b'{"pmid":"2","source_file":"2.json","sections":[],"facts":[]}\n',
                b'{"pmid":"3","source_file":"3.json","sections":[],"facts":[]}\n',
            ]
            dataset.write_bytes(b"".join(lines))
            selection.write_text(json.dumps(["3.json", "1.json"]), encoding="utf-8")

            manifest = export_subset(dataset=dataset, selection=selection, output=output)

            self.assertEqual(output.read_bytes(), lines[2] + lines[0])
            self.assertEqual([row["pmid"] for row in manifest["records"]], ["3", "1"])
            self.assertEqual(manifest["records"][0]["source_line"], 3)
            self.assertEqual(
                manifest["records"][0]["jsonl_line_sha256"],
                hashlib.sha256(lines[2]).hexdigest(),
            )
            self.assertEqual(manifest["output"]["dataset_sha256"], hashlib.sha256(output.read_bytes()).hexdigest())
            self.assertEqual(export_subset(dataset=dataset, selection=selection, output=output), manifest)
            self.assertEqual(
                json.loads(output.with_suffix(".manifest.json").read_text(encoding="utf-8")),
                manifest,
            )

    def test_missing_record_does_not_create_partial_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "papers.jsonl"
            selection = root / "selection.json"
            output = root / "sample.jsonl"
            dataset.write_bytes(b'{"pmid":"1","source_file":"1.json"}\n')
            selection.write_text('["1.json", "2.json"]', encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "missing from source dataset: 2"):
                export_subset(dataset=dataset, selection=selection, output=output)
            self.assertFalse(output.exists())
            self.assertFalse(output.with_suffix(".manifest.json").exists())

    def test_duplicate_selection_and_source_collision_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "papers.jsonl"
            selection = root / "selection.json"
            dataset.write_bytes(b'{"pmid":"1","source_file":"1.json"}\n')
            selection.write_text('["1.json", "1"]', encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "duplicate PMIDs"):
                export_subset(dataset=dataset, selection=selection, output=root / "sample.jsonl")
            selection.write_text('["1.json"]', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "distinct files"):
                export_subset(dataset=dataset, selection=selection, output=dataset)

    def test_existing_different_output_is_protected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "papers.jsonl"
            selection = root / "selection.json"
            output = root / "sample.jsonl"
            dataset.write_bytes(b'{"pmid":"1","source_file":"1.json"}\n')
            selection.write_text('["1.json"]', encoding="utf-8")
            output.write_bytes(b"user data\n")

            with self.assertRaises(FileExistsError):
                export_subset(dataset=dataset, selection=selection, output=output)
            self.assertEqual(output.read_bytes(), b"user data\n")
            self.assertFalse(output.with_suffix(".manifest.json").exists())
