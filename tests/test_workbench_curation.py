"""Persistence, revision isolation and export through the local curator API."""

import json
import tempfile
import unittest
from pathlib import Path

from curatebench.workbench_curation import ConflictError, CurationStore


def fact(term, gene="abc-1", category="gene_expression"):
    return {"gene_name": gene, "category": category, "ontology_label": term, "ontology_id": "WB:1"}


class CurationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "workbench.sqlite"
        self.store = CurationStore(self.path)
        self.paper = {"pmid": "17", "title": "Paper | title", "text": "Article text", "target_genes": ["abc-1"]}
        self.base = self.store.import_paper(self.paper)
        self.view = self.store.save_annotations("17", facts=[fact("muscle"), fact("head")],
                                                annotation_status="complete", expected_revision=0)
        self.detail = {"pmid": "17", "run_id": "run1", "model": "test-model", "track": "B",
                       "quality": {"content_evaluable": True}, "metrics": {"TP": 0, "FP": 2, "FN": 2},
                       "references": self.view["references"], "predictions": [
                           {"prediction_id": "p1", "status": "FP", "gene": "abc-1", "statement": "p | claim",
                            "category": "gene_expression", "term": "muscle", "evidence": [{"evidence_sentence": "Article text"}]},
                           {"prediction_id": "p2", "status": "FP", "gene": "abc-1", "statement": "p2 claim",
                            "category": "gene_expression", "term": "muscle", "evidence": []},
                           {"prediction_id": "p3", "status": "unscored", "gene": "abc-1", "statement": "interaction",
                            "category": "interactions", "term": "other gene", "evidence": []},
                       ]}
        self.ref = self.view["references"][0]["ground_truth_id"]

    def save(self, pred="p1", verdict="match", gt=None, version=0, view=None):
        return self.store.save_verdict(view or self.view, self.detail, prediction_id=pred, verdict=verdict,
                                       ground_truth_id=gt, expected_version=version, reason="I compared the terms.")

    def test_import_and_conflicts(self):
        self.assertEqual(self.base["annotation_status"], "pending")
        self.assertEqual(self.base["record"]["target_gene_source"], "manual")
        self.assertEqual(self.store.list_papers()[0]["sections"][0]["text"], self.paper["text"])
        with self.assertRaises(ConflictError):
            self.store.import_paper(self.paper)
        with self.assertRaises(ConflictError):
            self.store.import_paper({**self.paper, "pmid": "PMID: 91"}, existing_pmid=lambda p: p == "91")
        for malformed in ({**self.paper, "text": ""}, {"pmid": "abc", "text": "a"},
                          {**self.paper, "annotation_status": "complete"}, [self.paper, self.paper],
                          {**self.paper, "target_genes": "abc"}):
            with self.subTest(invalid=malformed), self.assertRaises(ValueError):
                self.store.import_paper(malformed)
        complete = self.store.import_paper({**self.paper, "pmid": "91", "facts": [], "annotation_status": "complete"})
        self.assertEqual(complete["annotation_status"], "complete")
        old_fact = {"gene_name": "abc-1", "category": "gene_expression", "statement": "abc-1 is expressed in muscle"}
        older = self.store.import_paper({**self.paper, "pmid": "92", "facts": [old_fact]})
        self.assertEqual(older["references"][0]["term"], "muscle")

    def test_bioc_import_uses_pipeline_exclusions_and_rejects_multiple_documents(self):
        doc = {"id": "PMC1", "passages": [
            {"infons": {"article-id_pmid": "42", "section_type": "TITLE", "type": "front"}, "text": "Paper"},
            {"infons": {"section_type": "RESULTS"}, "text": "results"},
            {"infons": {"section_type": "REF"}, "text": "References"},
        ]}
        collection = {"collection": {"documents": [doc]}}
        view = self.store.import_paper(json.dumps([collection]))
        self.assertEqual(view["pmid"], "42")
        self.assertEqual([r["text"] for r in view["record"]["sections"]], ["Paper", "results"])
        with self.assertRaisesRegex(ValueError, "disagrees"):
            self.store.import_paper({"bioc": collection, "pmid": "22"})
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.store.import_paper({"documents": [doc, doc]})
        with self.assertRaisesRegex(ValueError, "numeric PMID"):
            self.store.import_paper({"documents": [{"id": "42", "passages": [{"text": "Paper"}]}]})
        no_id = {"documents": [{"id": "PMC87", "passages": [{"text": "Results", "infons": {}}]}]}
        bound = self.store.import_paper({"pmid": "87", "bioc": json.dumps([no_id]), "target_genes": ["abc-1"]})
        self.assertEqual(bound["record"]["target_genes"], ["abc-1"])

    def test_source_provenance_and_revision_persistence(self):
        base = {**self.view["record"], "pmid": "42"}
        base["facts"] = [dict(base["facts"][0], source_refs=["PMID:42"], relation="expressed_in")]
        original = json.dumps(base)
        revision = self.store.save_annotations("42", base, facts=base["facts"] + [fact("head")],
                                               annotation_status="complete", expected_revision=0)
        self.assertEqual(json.dumps(base), original)
        self.assertEqual(revision["record"]["facts"][0], base["facts"][0])
        self.assertEqual(CurationStore(self.path).paper("42", base), revision)
        self.assertEqual(CurationStore(self.path).paper("42"), revision)
        self.assertEqual([r["fact_count"] for r in revision["history"]], [1, 2])
        self.assertEqual(self.store.paper("42", {**base, "title": "Different snapshot"})["revision"], 0)
        with self.assertRaises(ConflictError):
            self.store.save_annotations("42", base, facts=[], annotation_status="complete", expected_revision=0)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.store.save_annotations("42", base, facts=[fact("head"), fact("head")], annotation_status="complete",
                                        expected_revision=1)

    def test_invalid_paper_ids_and_bioc_fields_leave_library_untouched(self):
        for pmid in ("0", "0017", -7, False, 17.5, "１２", "abc123", "PMID: "):
            with self.subTest(pmid=pmid), self.assertRaisesRegex(ValueError, "numeric PMID"):
                self.store.import_paper({**self.paper, "pmid": pmid})
        invalid = [
            {"source_file": "9999.json"},
            {"text": " \t \n "},
            {"text": "null\x00character"},
            {"target_genes": ["abc-1", " ABC-1 "]},
            {"target_genes": ["---"]},
            {"documents": [{"passages": [{"text": ["a"]}]}]},
            {"documents": [{"passages": [{"text": "a", "infons": {"article-id_pmid": "18"}},
                                         {"text": "b", "infons": {"article-id_pmid": "19"}}]}]},
        ]
        for piece in invalid:
            with self.subTest(fields=list(piece)), self.assertRaises(ValueError):
                self.store.import_paper({**self.paper, "pmid": "18", **piece})
        self.assertEqual(self.store.list_papers(), [self.base["record"]])

    def test_ontology_validation_and_normalized_duplicates_preserve_prior_revision(self):
        for ontology_id, category in [
            ("GO:12", "biological_processes"), ("GO:12345AB", "cellular_component"),
            ("DOID:123", "gene_expression"), ("WBbt:0005753", "molecular_functions"),
            ("GO:0000001", "relevance_to_disease"), ("not an ID", "gene_expression"),
        ]:
            with self.subTest(identifier=ontology_id), self.assertRaises(ValueError):
                self.store.save_annotations("17", facts=[{**fact("term", category=category),
                                                          "ontology_id": ontology_id}],
                                            annotation_status="complete", expected_revision=1)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.store.save_annotations("17", facts=[fact("Cell body"), fact(" cell  BODY ")],
                                        annotation_status="complete", expected_revision=1)
        self.assertEqual(self.store.paper("17"), self.view)
        rows = [{**fact("cell body"), "ontology_id": "GO:0044297"},
                {**fact("seam cell"), "ontology_id": "WBbt:0005753"},
                {**fact("head"), "ontology_id": " "}]
        saved = self.store.save_annotations("17", facts=rows, annotation_status="complete", expected_revision=1)
        self.assertEqual([r["ontology_id"] for r in saved["references"]], ["GO:0044297", "WBbt:0005753", ""])

    def test_retyping_the_same_visible_fact_cannot_bypass_duplicate_checks(self):
        original = {**fact("lifespan", category="biological_processes"), "ontology_id": "GO:0008340",
                    "gene_id": "WB:WBGene00006959", "relation": "RO:0002331"}
        manual = {"gene_name": "ABC-1", "category": "biological_processes", "ontology_label": "lifespan"}
        for pair in ([original, manual], [manual, original]):
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                self.store.save_annotations("17", facts=pair, annotation_status="complete", expected_revision=1)
        distinct = [original, {**original, "relation": "RO:0004035"}]
        revised = self.store.save_annotations("17", facts=distinct, annotation_status="complete", expected_revision=1)
        self.assertEqual(len(revised["references"]), 2)

    def test_one_to_one_manual_metrics_reversible_and_persisted(self):
        review = self.save(gt=self.ref)
        self.assertFalse(review["references_changed"])
        self.assertEqual(review["counts"], {"matched": 1, "no_match": 0, "unreviewed": 1, "scorable": 2, "references": 2})
        self.assertFalse(review["decisions"][0]["agrees_with_pipeline"])
        self.assertIsNone(review["metrics"])
        with self.assertRaisesRegex(ConflictError, "already assigned"):
            self.save(pred="p2", gt=self.ref, version=1)
        with self.assertRaises(ConflictError):
            self.save(pred="p2", verdict="no_match")
        full = self.save(pred="p2", verdict="no_match", version=1)
        self.assertTrue(full["completed"])
        self.assertEqual(full["metrics"], {"TP": 1, "FP": 1, "FN": 1, "precision": .5, "recall": .5, "f1": .5})
        self.assertTrue(full["decisions"][1]["agrees_with_pipeline"])
        reopened = CurationStore(self.path).human_review(self.view, self.detail)
        self.assertEqual(full, reopened)
        machine = self.detail["predictions"][0]
        self.assertEqual(machine["status"], "FP")
        self.assertNotIn("verdict", machine)
        export = self.store.export(self.view, self.detail)
        self.assertEqual(json.loads(json.dumps(export))["human_review"], full)
        self.assertEqual(export["run"]["metrics"]["TP"], 0)
        report = self.store.export_markdown(self.view, self.detail)
        self.assertIn("Human (active reference) | 1 | 1 | 1", report)
        self.assertIn(r"p \| claim", report)
        self.assertNotIn("Human (active reference)", self.store.export_markdown(self.view))
        reopened = self.save(verdict="clear", version=2)
        self.assertIsNone(reopened["metrics"])
        self.assertEqual([r["verdict"] for r in reopened["history"]], ["match", "no_match", "clear"])
        self.save(pred="p2", gt=self.ref, version=3)
        with self.assertRaisesRegex(ValueError, "scored Task"):
            self.save(pred="p3", gt=self.ref, version=4)

    def test_incomplete_annotations_and_changed_runs_are_isolated(self):
        self.save(gt=self.ref)
        new_run = {**self.detail, "run_id": "new"}
        self.assertEqual(self.store.human_review(self.view, new_run)["version"], 0)
        changed = {**self.detail, "predictions": [{**self.detail["predictions"][0], "statement": "updated"}]}
        self.assertEqual(self.store.human_review(self.view, changed)["version"], 0)
        pending = self.store.save_annotations("17", facts=[fact("another term")], annotation_status="pending",
                                              expected_revision=1)
        self.assertEqual(pending["references"][0]["term"], "another term")
        with self.assertRaisesRegex(ValueError, "Complete"):
            self.save(gt=self.ref, view=pending)
        with self.assertRaisesRegex(ConflictError, "Annotation revision"):
            self.save(gt=self.ref, version=1)
        revised = self.store.save_annotations("17", facts=[fact("another term")], annotation_status="complete",
                                              expected_revision=2)
        new_review = self.store.human_review(revised, self.detail)
        self.assertTrue(new_review["references_changed"])
        self.assertEqual(new_review["version"], 0)
        decision = self.save(gt=self.ref, view=revised)
        self.assertIsNone(decision["decisions"][0]["agrees_with_pipeline"])
        markdown = self.store.export_markdown(revised, self.detail)
        self.assertIn("Saved run reference", markdown)
        self.assertIn("another term", markdown)
        self.assertIn("muscle", markdown)
        failed = {**self.detail, "predictions": [], "quality": {"content_evaluable": False}}
        self.assertIsNone(self.store.human_review(revised, failed)["metrics"])

    def test_same_gene_category_and_exported_judge_rationales(self):
        pred = self.detail["predictions"][0]
        for k, v in (("gene", "other"), ("category", "biological_processes")):
            run = {**self.detail, "predictions": [{**pred, k: v}]}
            with self.subTest(wrong=k), self.assertRaisesRegex(ValueError, "same gene and category"):
                self.store.save_verdict(self.view, run, prediction_id="p1", ground_truth_id=self.ref,
                                        verdict="match", expected_version=0)
        candidate = {"ground_truth_id": self.ref, "ground_truth_term": "muscle", "equivalent": False,
                     "judge_assignment": "not_equivalent", "reason": "Different <term>."}
        run = {**self.detail, "run": {"run_id": "extraction-42"},
               "predictions": [{**pred, "candidates": [candidate]}]}
        report = self.store.export_markdown(self.view, run)
        self.assertIn("extraction-42", report)
        self.assertIn("Semantic judge comparisons", report)
        self.assertIn("Different &lt;term&gt;.", report)

    def test_review_handoff_keeps_verdict_histories_independent(self):
        self.save(gt=self.ref)
        other = CurationStore(self.path.with_name("other.sqlite"))
        snapshot = self.store.export(self.view, self.detail, reviewer="A")
        result = other.import_review(snapshot)
        self.assertFalse(result["existing"])
        self.assertTrue(other.import_review(self.store.export(self.view, self.detail, reviewer="A"))["existing"])
        papers = [{"pmid": "17", "runs": []}]
        other.add_received_runs(papers)
        self.assertEqual(len(papers[0]["runs"]), 1)
        self.assertEqual(result["run_id"], papers[0]["runs"][0]["id"])
        detail = other.received_detail("17", result["run_id"])
        self.assertIsNone(detail["sources"]["run_dir"])
        self.assertEqual(detail["received"]["decisions"][0]["verdict"], "match")
        self.assertEqual(detail["received"]["reviewer"], "A")
        view = other.paper("17")
        self.assertEqual(other.human_review(view, detail)["version"], 0)
        other.save_verdict(view, detail, prediction_id="p1", verdict="no_match", expected_version=0)
        reopened = CurationStore(other.path)
        self.assertEqual(reopened.human_review(view, detail)["counts"]["no_match"], 1)
        self.assertEqual(self.store.human_review(self.view, self.detail)["counts"]["matched"], 1)
        outgoing = reopened.export(view, detail, reviewer="B")
        returned = self.store.import_review(outgoing)
        self.assertEqual(self.store.received_detail("17", returned["run_id"])["received"]["reviewer"], "B")
        markdown = reopened.export_markdown(view, detail, reviewer="B")
        self.assertIn("Received review", markdown)
        self.assertIn("reviewer B", markdown)
        self.assertIn("I compared the terms", markdown)
        with self.assertRaises(KeyError):
            other.received_detail("18", result["run_id"])

    def test_same_pmid_does_not_overwrite_local_edits_or_another_article(self):
        other = CurationStore(self.path.with_name("other.sqlite"))
        archived = self.base["record"]
        before = other.save_annotations("17", archived, facts=[fact("local")],
                                        annotation_status="complete", expected_revision=0)
        incoming = self.store.export(self.view, self.detail)
        result = other.import_review(incoming, base=lambda pmid: archived)
        restored = other.received_detail("17", result["run_id"])
        self.assertEqual(other.paper("17"), before)
        self.assertEqual(restored["received"]["references"][0]["term"], "muscle")
        with self.assertRaises(ConflictError):
            other.import_review(self.store.export(self.view))
        unrelated = CurationStore(self.path.with_name("other-article.sqlite"))
        unrelated.import_paper({**self.paper, "text": "Different article."})
        with self.assertRaisesRegex(ConflictError, "different article"):
            unrelated.import_review(incoming)
        self.assertEqual(unrelated.paper("17")["record"]["sections"][0]["text"], "Different article.")
        self.assertFalse(other.import_review(self.store.export(
            self.store.import_paper({**self.paper, "pmid": "19"})))["existing"])

    def test_shared_review_keeps_only_visible_verdicts_and_portable_run_fields(self):
        self.save(gt=self.ref)
        self.save(verdict="clear", version=1)
        self.store.save_verdict(self.view, self.detail, prediction_id="p1", verdict="no_match",
                                reason="Final assessment", expected_version=2)
        run = {**self.detail, "run": {"run_id": "run1", "run_dir": "/local/private"},
               "quality": {"metadata_file": "/local/private/metadata", "content_evaluable": True},
               "sources": {"raw": "/local/private/raw"}}
        package = self.store.export(self.view, run, for_sharing=True, reviewer="A")
        self.assertNotIn("I compared the terms", json.dumps(package))
        self.assertNotIn("/local/private", json.dumps(package))
        self.assertNotIn("history", package["human_review"])
        self.assertNotIn("history", package["paper"])
        self.assertEqual(len(self.store.human_review(self.view, run)["history"]), 3)
        self.assertEqual(run["run"]["run_dir"], "/local/private")
        other = CurationStore(self.path.with_name("other.sqlite"))
        result = other.import_review(package)
        received = other.received_detail("17", result["run_id"])
        other.save_verdict(other.paper("17"), received, prediction_id="p2", verdict="no_match",
                           expected_version=0, reason="Separate verdict")
        returned = other.export(other.paper("17"), received, reviewer="B", for_sharing=True)
        self.assertEqual(returned["run"]["received"]["decisions"][0]["reason"], "Final assessment")
        self.assertEqual(returned["human_review"]["decisions"][0]["reason"], "Separate verdict")
        self.assertNotIn("history", returned["run"]["received"])

    def test_settings_call_breakdown_and_scores_survive_sharing(self):
        source = {"run_id": "run1", "settings": {"max_new_tokens": 2048, "temperature": 0,
                  "qwen_enable_thinking": False, "api_key": "private"}, "has_review": True,
                  "judge_model": "fixture/judge"}
        calls = [{"target_gene": f"abc-{i}", "call_index": i, "output_tokens": 1500,
                  "hit_output_token_limit": False, "call_dir": "/private", "status": "valid"} for i in (1,2)]
        exact = {"TP": 0, "FP": 2, "FN": 2, "precision": 0, "recall": 0, "f1": 0}
        pred, *others = self.detail["predictions"]
        match = {**pred, "status": "TP", "match_method": "llm_judge", "ground_truth_id": self.ref,
                 "candidates": [{"ground_truth_id": self.ref, "equivalent": True,
                                 "judge_assignment": "accepted_one_to_one"}]}
        detail = {**self.detail, "run": source, "track": "A2", "calls": calls, "exact_metrics": exact,
                  "predictions": [match, *others], "metrics": {"TP": 1, "FP": 1, "FN": 1},
                  "quality": {"output_tokens": 3000}, "fact_judge_protocol": "a" * 64}
        package = self.store.export(self.view, detail, for_sharing=True)
        self.assertNotIn("private", json.dumps(package))
        target = CurationStore(self.path.with_name("shared.sqlite"))
        received = target.received_detail("17", target.import_review(package)["run_id"])
        self.assertEqual(received["run"]["settings"], {"max_new_tokens": 2048, "temperature": 0,
                                                      "qwen_enable_thinking": False})
        self.assertEqual(received["run"]["judge_model"], "fixture/judge")
        self.assertIsNone(received.get("fact_judge_protocol"))
        self.assertEqual(received["exact_metrics"], exact)
        self.assertEqual(received["calls"][1]["output_tokens"], 1500)
        report = target.export_markdown(target.paper("17"), received)
        for expected in ("2,048 tokens per call", "3,000", "Reported judge", "fixture/judge",
                         "Exact (before judge)", "abc-2", "Thinking False"):
            self.assertIn(expected, report)

    def test_malformed_shared_settings_and_inconsistent_counts_are_rejected(self):
        target = CurationStore(self.path.with_name("other.sqlite"))
        package = self.store.export(self.view, self.detail)
        package.pop("snapshot_sha256")
        invalid = [{"run": {"settings": {"max_new_tokens": cap}}} for cap in (True, 0, -1, "4096")]
        invalid += [{"calls": [{"call_index": 1, "target_gene": "a", "status": "valid"}]},
                    {"exact_metrics": {"TP": 2, "FP": 0, "FN": 0}}]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                target.import_review({**package, "run": {**self.detail, **change}})
        self.assertEqual(target.list_papers(), [])

    def test_shared_reference_adoption_preserves_evidence_and_local_revision(self):
        shared_facts = [{**fact("body"), "gene_id": "WB:2", "evidence_codes": ["IDA"],
                         "source_refs": ["PMID:17"], "relation": "expressed_in"}]
        shared = self.store.save_annotations("17", facts=shared_facts, annotation_status="complete",
                                             expected_revision=1)
        other = CurationStore(self.path.with_name("other.sqlite"))
        local = other.import_paper(self.view["record"])
        result = other.import_review(self.store.export(shared, self.detail, for_sharing=True))
        detail = other.received_detail("17", result["run_id"])
        review = other.human_review(local, detail)
        self.assertFalse(review["references_changed"])
        self.assertTrue(review["received_references_changed"])
        peer = detail["received"]
        revised = other.save_annotations("17", facts=peer["facts"], annotation_status=peer["annotation_status"],
                                         expected_revision=local["revision"])
        self.assertEqual(revised["revision"], local["revision"] + 1)
        self.assertEqual(revised["record"]["facts"], shared["record"]["facts"])
        self.assertFalse(other.human_review(revised, detail)["received_references_changed"])
        self.assertTrue(other.human_review(revised, detail)["references_changed"])
        self.assertEqual(other.list_papers()[0]["facts"], local["record"]["facts"])

    def test_review_stage_survives_a_paper_without_candidates(self):
        other = CurationStore(self.path.with_name("other.sqlite"))
        for flag in (True, False):
            run = {**self.detail, "run": {"run_id": "run1", "has_review": flag},
                   "score_stage": "no_candidates_for_review" if flag else "deterministic_pre_judge"}
            result = other.import_review(self.store.export(self.view, run, for_sharing=True))
            detail = other.received_detail("17", result["run_id"])
            self.assertIs(detail["run"]["has_review"], flag)

    def test_malformed_review_cannot_attach_verdict_or_executable_path(self):
        other = CurationStore(self.path.with_name("other.sqlite"))
        self.save(gt=self.ref)
        snapshot = self.store.export(self.view, self.detail)
        snapshot["run"]["sources"] = {"run_dir": "../other-run"}
        with self.assertRaisesRegex(ValueError, "checksum"):
            other.import_review(snapshot)
        self.assertEqual(other.list_papers(), [])
        # Prior exports use the same format without a snapshot checksum.
        del snapshot["snapshot_sha256"]
        for key, value in (("fingerprint", "a\r\nName"), ("track", "../A1"), ("run_id", "../run"),
                           ("pmid", "42"), ("run", [])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                other.import_review({**snapshot, "run": {**snapshot["run"], key: value}})
        with self.assertRaisesRegex(ValueError, "Invalid prediction_id"):
            bad_id = {**snapshot["run"]["predictions"][0], "prediction_id": "<script>"}
            other.import_review({**snapshot, "run": {**snapshot["run"], "predictions": [bad_id]}})
        snapshot["human_review"]["decisions"][0]["ground_truth_id"] = "17:gt:42"
        with self.assertRaisesRegex(ValueError, "same gene"):
            other.import_review(snapshot)
        self.assertEqual(other.list_papers(), [])
        snapshot["human_review"]["decisions"][0]["ground_truth_id"] = self.ref
        result = other.import_review(snapshot)
        detail = other.received_detail("17", result["run_id"])
        self.assertIsNone(detail["sources"]["run_dir"])
        self.assertIsNone(detail["run"]["run_dir"])

    def test_invalid_shared_predictions_are_rejected_before_writing(self):
        target = CurationStore(self.path.with_name("other.sqlite"))
        snapshot = self.store.export(self.view, self.detail, for_sharing=True)
        del snapshot["snapshot_sha256"]  # Legacy exports still require content validation.
        detail = snapshot["run"]
        pred, *others = detail["predictions"]
        pair = {"ground_truth_id": self.ref, "equivalent": False}
        for bad in [
            {"status": "UNKNOWN"}, {"statement": " "}, {"category": "unknown"},
            {"candidates": [pair, pair]}, {"candidates": [{"ground_truth_id": []}]},
            {"status": "TP", "ground_truth_id": []}, {"evidence": [{"evidence_sentence": {}}]},
        ]:
            with self.subTest(prediction=bad), self.assertRaises(ValueError):
                target.import_review({**snapshot, "run": {**detail, "predictions": [{**pred, **bad}, *others]}})
        self.assertEqual(target.list_papers(), [])


if __name__ == "__main__":
    unittest.main()
