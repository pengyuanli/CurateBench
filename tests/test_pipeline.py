import json
import tempfile
import unittest
from pathlib import Path

from curatebench.data_pipeline import (
    extract_bioc_document,
    normalize_facts,
    paper_stats,
)
from curatebench.hf_inference import normalize_response, parse_json_response
from curatebench.prompts import build_task1_prompt


class DataPipelineTests(unittest.TestCase):
    def test_bioc_extraction_filters_references(self):
        payload = {
            "documents": [
                {
                    "id": "PMC1",
                    "passages": [
                        {
                            "infons": {
                                "section_type": "TITLE",
                                "type": "front",
                                "article-id_pmid": "12345",
                            },
                            "text": "A title",
                        },
                        {"infons": {"section_type": "RESULTS"}, "text": "A result."},
                        {"infons": {"section_type": "REF"}, "text": "A reference."},
                    ],
                }
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "12345.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            result = extract_bioc_document(path)
        self.assertEqual(result["pmid"], "12345")
        self.assertEqual(result["title"], "A title")
        self.assertEqual([x["section_type"] for x in result["sections"]], ["TITLE", "RESULTS"])

    def test_cc_statement_is_rebuilt_from_ontology_metadata(self):
        item = {
            "annotation": "lgg-1 is annotated to the cellular component cell-cell adhesion",
            "cc_meta": {
                "subject": {"id": "WB:1", "label": "lgg-1"},
                "object": {"id": "GO:0005776"},
                "relation": {"id": "RO:0001025"},
                "evidence": {"type": "IDA"},
            },
            "ontology_meta": {
                "id": "http://purl.obolibrary.org/obo/GO_0005776",
                "label": "autophagosome",
            },
            "refs": ["PMID:1"],
        }
        facts, report = normalize_facts({"cc": [item]})
        self.assertEqual(facts[0]["ontology_id"], "GO:0005776")
        self.assertEqual(
            facts[0]["statement"],
            "lgg-1 is annotated to the cellular component autophagosome",
        )
        self.assertEqual(report["statement_mismatch_cc"], 1)

    def test_category_count_does_not_include_total_as_a_category(self):
        record = {
            "raw_annotation_counts": {
                "disease": 0,
                "bp": 1,
                "cc": 0,
                "mf": 0,
                "expression": 8,
            },
            "facts": [],
            "sections": [{"text": "paper"}],
        }
        stats = paper_stats(record)
        self.assertEqual(stats["total"], 9)
        self.assertEqual(stats["num_cats"], 2)


class InferencePipelineTests(unittest.TestCase):
    def test_json_fence_and_wrapped_gene_list_are_normalized(self):
        raw = """```json
        {"genes": [{"gene_name": "abc-1", "properties": {
          "biological_processes": {"statement": "abc-1 is involved in test", "evidence_sentences": "Exact."}
        }}]}
        ```"""
        result = normalize_response(parse_json_response(raw))
        self.assertEqual(result[0]["gene_name"], "abc-1")
        self.assertEqual(
            result[0]["properties"]["biological_processes"][0]["evidence_sentences"],
            ["Exact."],
        )
        self.assertEqual(result[0]["properties"]["molecular_functions"], [])

    def test_prompt_uses_prepared_record(self):
        record = {
            "target_genes": ["abc-1"],
            "sections": [{"section_type": "RESULTS", "text": "abc-1 changed."}],
        }
        prompt = build_task1_prompt(record, test="A")
        self.assertIn("abc-1", prompt)
        self.assertIn("[RESULTS]", prompt)
        self.assertIn("verbatim", prompt)


if __name__ == "__main__":
    unittest.main()
