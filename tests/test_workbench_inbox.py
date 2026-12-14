"""The workbench inbox imports only explicit, validated paper snapshots."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from curatebench.workbench_curation import CurationStore
from curatebench.workbench_inbox import sync_inbox


class InboxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = CurationStore(self.root / "curation.sqlite3")
        self.folder = self.root / "data/inbox"

    def test_text_import_is_repeatable_and_preserves_revisions_and_sources(self):
        self.assertEqual(sync_inbox(self.root, self.store)["imported"], [])
        self.assertFalse(self.folder.exists())
        self.folder.mkdir(parents=True)
        article = self.folder / "123.txt"
        source = "Article title\nThe article text."
        article.write_text(source, encoding="utf-8-sig")
        initial = sync_inbox(self.root, self.store)
        self.assertEqual(initial["imported"], ["123"])
        view = self.store.paper("123")
        self.assertEqual(view["record"]["title"], "Article title")
        self.assertEqual(view["record"]["sections"][0]["text"], source)
        self.assertEqual(view["annotation_status"], "pending")
        revised = self.store.save_annotations("123", facts=[], annotation_status="complete", expected_revision=0)
        self.assertEqual(sync_inbox(self.root, self.store)["skipped"], ["123"])
        self.assertEqual(article.read_text(encoding="utf-8-sig"), source)
        article.write_text("Replacement paper", encoding="utf-8")
        conflict = sync_inbox(self.root, self.store)
        self.assertIn("already has different data", conflict["errors"][0]["message"])
        self.assertEqual(self.store.paper("123"), revised)
        self.assertFalse((self.root / "outputs").exists())

    def test_json_bioc_and_jsonl_preserve_line_numbers_and_archived_papers(self):
        self.folder.mkdir(parents=True)
        bioc = {"documents": [{"id": "PMC42", "passages": [
            {"infons": {"article-id_pmid": "42", "section_type": "TITLE", "type": "front"}, "text": "Title"},
            {"infons": {"section_type": "RESULTS"}, "text": "Results"},
        ]}]}
        (self.folder / "a.json").write_text(json.dumps(bioc))
        archive = {"pmid": "20", "title": "Existing paper", "text": "Text"}
        prepared = {"pmid": "21", "sections": [{"section_type": "RESULTS", "text": "New results"}],
                    "target_genes": ["abc-1"], "facts": [
                        {"gene_name": "abc-1", "category": "gene_expression", "ontology_label": "muscle"}]}
        records = ["", json.dumps(archive), "{broken", json.dumps({**archive, "text": "Another paper"}),
                   json.dumps({"pmid": "33", "text": []}), json.dumps(prepared), json.dumps(prepared)]
        (self.folder / "b.jsonl").write_text("\n".join(records))
        base = {"20": archive}.__getitem__
        result = sync_inbox(self.root, self.store, base=base)
        self.assertEqual(result["imported"], ["42", "21"])
        self.assertEqual(result["skipped"], ["20", "21"])
        self.assertEqual([(e["file"], e["line"]) for e in result["errors"]],
                         [("b.jsonl", 3), ("b.jsonl", 4), ("b.jsonl", 5)])
        self.assertEqual(self.store.paper("42")["record"]["title"], "Title")
        self.assertEqual(self.store.paper("21")["annotation_status"], "complete")
        self.assertEqual(self.store.paper("21")["record"]["target_genes"], ["abc-1"])
        with self.assertRaises(KeyError):
            self.store.paper("20")

    def test_rejects_inappropriate_files_oversize_batches_and_symlinks(self):
        self.folder.mkdir(parents=True)
        target = self.root / "private.txt"
        target.write_text("Must never be imported")
        (self.folder / "32.txt").symlink_to(target)
        (self.folder / "valid-name.txt").write_text("No PMID")
        (self.folder / ".DS_Store").write_bytes(b"\xff")
        (self.folder / "README.md").write_text("Drop papers here")
        (self.folder / "11.txt").write_bytes(b"\xff")
        (self.folder / "nested").mkdir()
        (self.folder / "nested/1.txt").write_text("Nested")
        (self.folder / "2.pdf").write_text("Unsupported")
        (self.folder / "3.txt").write_text("x" * 201)
        (self.folder / "4.jsonl").write_text('{"pmid":"4","text":"Paper"}\n' * 3)
        (self.folder / "5.json").write_text('{"format":"curatebench.paper-review.v1"}')
        with patch("curatebench.workbench_inbox.MAX_BYTES", 200), patch("curatebench.workbench_inbox.MAX_RECORDS", 2):
            result = sync_inbox(self.root, self.store)
        self.assertEqual(len(result["errors"]), 8)
        self.assertEqual(self.store.list_papers(), [])
        self.assertNotIn("Must never be imported", str(result))
        self.folder.rename(self.root / "elsewhere")
        self.folder.symlink_to(self.root / "elsewhere", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symbolic links"):
            sync_inbox(self.root, self.store)
