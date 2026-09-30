import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from curatebench.data_pipeline import (
    extract_bioc_document,
    normalize_facts,
    paper_stats,
)
from curatebench.experiment import validate_task1_response
from curatebench.hf_inference import (
    HuggingFaceGenerator,
    archive_legacy_outputs,
    main as inference_main,
    normalize_response,
    parse_json_response,
)
from curatebench.prompts import PROMPT_VERSION, build_task1_prompt, prompt_contract_sha256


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
        self.assertIn(PROMPT_VERSION, prompt)
        self.assertIn("[Gene] is involved in the [GO Biological Process term]", prompt)
        self.assertIn("[Gene] enables the [GO Molecular Function term]", prompt)
        self.assertIn("[Gene] is located in [subcellular location]", prompt)
        self.assertNotIn("exactly one evidence sentence", prompt)
        self.assertIn("normally exactly one strongest verbatim sentence", prompt)
        self.assertIn("RNA, DNA, siRNA, transcripts", prompt)
        self.assertIn("Never emit parallel enables/contributes", prompt)
        self.assertEqual(len(prompt_contract_sha256()), 64)

    def test_professor_contract_output_validates(self):
        properties = {
            "biological_processes": [
                {
                    "statement": "abc-1 is involved in the test process",
                    "evidence_sentences": ["abc-1 changed in the experiment."],
                }
            ],
            "molecular_functions": [],
            "interactions": [],
            "pathways": [],
            "modifiers": [],
            "gene_expression": [],
            "relevance_to_disease": [],
        }
        payload = [
            {
                "gene_name": "abc-1",
                "species": "Caenorhabditis elegans",
                "properties": properties,
            }
        ]
        record = {
            "target_genes": ["abc-1"],
            "sections": [{"section_type": "RESULTS", "text": "abc-1 changed in the experiment."}],
        }
        validation = validate_task1_response(payload, record, test="A")
        self.assertTrue(validation["valid"])
        self.assertTrue(all(validation["checks"].values()))
        self.assertEqual(validation["fact_count"], 1)
        self.assertEqual(validation["fact_counts_by_category"]["biological_processes"], 1)
        self.assertEqual(validation["exact_evidence_rate"], 1.0)

    def test_freeform_statement_and_nonverbatim_evidence_are_recorded(self):
        properties = {category: [] for category in (
            "biological_processes", "molecular_functions", "interactions",
            "pathways", "modifiers", "gene_expression", "relevance_to_disease",
        )}
        properties["molecular_functions"] = [
            {
                "statement": "abc-1 has an important molecular activity",
                "evidence_sentences": ["This sentence was invented."],
            }
        ]
        payload = [
            {
                "gene_name": "abc-1",
                "species": "Caenorhabditis elegans",
                "properties": properties,
            }
        ]
        record = {
            "target_genes": ["abc-1"],
            "sections": [{"section_type": "RESULTS", "text": "abc-1 changed in the experiment."}],
        }
        validation = validate_task1_response(payload, record, test="A")
        self.assertFalse(validation["valid"])
        self.assertFalse(validation["checks"]["statement_templates_valid"])
        self.assertFalse(validation["checks"]["verbatim_evidence_valid"])
        self.assertTrue(validation["checks"]["json_valid"])
        self.assertTrue(any("allowed template" in error for error in validation["errors"]))
        self.assertTrue(any("not found verbatim" in error for error in validation["errors"]))

    def test_parser_recovery_does_not_hide_non_json_output(self):
        raw = """```json
        [{"gene_name":"abc-1","species":"Caenorhabditis elegans","properties":{
          "biological_processes":[],"molecular_functions":[],"interactions":[],
          "pathways":[],"modifiers":[],"gene_expression":[],"relevance_to_disease":[]}}]
        ```"""
        payload = parse_json_response(raw)
        record = {
            "target_genes": ["abc-1"],
            "sections": [{"section_type": "RESULTS", "text": "A result."}],
        }
        validation = validate_task1_response(payload, record, test="A", raw_text=raw)
        self.assertFalse(validation["valid"])
        self.assertFalse(validation["checks"]["json_valid"])
        self.assertTrue(validation["checks"]["schema_valid"])
        self.assertIn(
            "raw_response_must_contain_only_valid_json_without_fences_or_commentary",
            validation["errors"],
        )

    def test_inference_run_preserves_prompt_output_and_provenance(self):
        record = {
            "pmid": "12345",
            "target_genes": ["abc-1"],
            "sections": [{"section_type": "RESULTS", "text": "abc-1 changed in the experiment."}],
        }
        response = json.dumps(
            [
                {
                    "gene_name": "abc-1",
                    "species": "Caenorhabditis elegans",
                    "properties": {
                        "biological_processes": [
                            {
                                "statement": "abc-1 is involved in the test process",
                                "evidence_sentences": ["abc-1 changed in the experiment."],
                            }
                        ],
                        "molecular_functions": [],
                        "interactions": [],
                        "pathways": [],
                        "modifiers": [],
                        "gene_expression": [],
                        "relevance_to_disease": [],
                    },
                }
            ]
        )

        def fake_load(generator):
            generator.device = "cpu"
            generator.dtype = "float32"
            generator.resolved_revision = "test-revision"
            return generator

        def fake_generate(generator, prompt):
            return response, {
                "input_tokens": 100,
                "output_tokens": 50,
                "hit_output_token_limit": False,
                "prompt_truncated": False,
                "elapsed_seconds": 0.01,
                "device": "cpu",
                "dtype": "float32",
                "temperature": generator.temperature,
                "top_p": generator.top_p,
                "top_k": generator.top_k,
                "repetition_penalty": generator.repetition_penalty,
                "no_repeat_ngram_size": generator.no_repeat_ngram_size,
                "seed": generator.seed,
            }

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "papers.jsonl"
            selection = root / "gold.json"
            dataset.write_text(json.dumps(record) + "\n", encoding="utf-8")
            selection.write_text(json.dumps(["12345.json"]), encoding="utf-8")
            with mock.patch.object(HuggingFaceGenerator, "load", fake_load), mock.patch.object(
                HuggingFaceGenerator, "generate", fake_generate
            ):
                return_code = inference_main(
                    [
                        "--dataset", str(dataset),
                        "--selection", str(selection),
                        "--model", "example/test-model",
                        "--output-root", str(root / "outputs"),
                        "--run-id", "test-run",
                        "--experiment-name", "unit-test",
                        "--notes", "Verify immutable experiment artifacts.",
                    ]
                )
            run_dir = root / "outputs" / "example_test-model" / "runs" / "test-run"
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            metadata = json.loads((run_dir / "metadata" / "12345.json").read_text(encoding="utf-8"))
            self.assertEqual(return_code, 0)
            self.assertEqual(manifest["prompt"]["version"], PROMPT_VERSION)
            self.assertEqual(manifest["summary"]["valid"], 1)
            self.assertEqual(
                manifest["summary"]["validation_aggregate"]["check_pass_counts"]["json_valid"],
                1,
            )
            self.assertEqual(len(manifest["source"]["package_sha256"]), 64)
            self.assertIn("curatebench/prompts.py", manifest["source"]["files"])
            self.assertEqual(metadata["status"], "valid")
            self.assertTrue((run_dir / "prompts" / "12345.txt").is_file())
            self.assertTrue((run_dir / "raw" / "12345.txt").is_file())
            self.assertTrue((run_dir / "parsed" / "12345.json").is_file())

            with mock.patch.object(HuggingFaceGenerator, "load", fake_load), mock.patch.object(
                HuggingFaceGenerator, "generate", fake_generate
            ):
                resume_code = inference_main(
                    [
                        "--dataset", str(dataset),
                        "--selection", str(selection),
                        "--model", "example/test-model",
                        "--output-root", str(root / "outputs"),
                        "--run-id", "test-run",
                        "--resume",
                    ]
                )
            resumed_manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(resume_code, 0)
            self.assertEqual(resumed_manifest["summary"]["generated"], 1)
            self.assertEqual(resumed_manifest["summary"]["valid"], 1)
            self.assertEqual(resumed_manifest["summary"]["this_invocation"]["skipped"], 1)
            self.assertFalse((run_dir.parent / "legacy-unversioned").exists())

    def test_legacy_outputs_are_archived_before_tracked_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "model"
            (root / "test_A_targeted").mkdir(parents=True)
            (root / "_raw" / "test_A_targeted").mkdir(parents=True)
            (root / "_metadata" / "test_A_targeted").mkdir(parents=True)
            (root / "test_A_targeted" / "12345.json").write_text("{}\n", encoding="utf-8")
            (root / "_raw" / "test_A_targeted" / "12345.txt").write_text("raw\n", encoding="utf-8")
            (root / "_metadata" / "test_A_targeted" / "12345.json").write_text("{}\n", encoding="utf-8")
            archive_legacy_outputs(root, "test_A_targeted")
            legacy = root / "runs" / "legacy-unversioned"
            self.assertTrue((legacy / "parsed" / "test_A_targeted" / "12345.json").is_file())
            self.assertTrue((legacy / "raw" / "test_A_targeted" / "12345.txt").is_file())
            manifest = json.loads((legacy / "manifest.json").read_text(encoding="utf-8"))
            self.assertFalse(manifest["prompt_available"])


if __name__ == "__main__":
    unittest.main()
