import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from curatebench.hf_inference import HuggingFaceGenerator
from curatebench.per_gene_inference import main as per_gene_main
from curatebench.prompts import (
    PROMPT_VERSION_V12,
    build_task1_prompt,
    build_task1_single_gene_prompt,
    prompt_contract_sha256,
)
from curatebench_evaluation import evaluate_tracked_run


def _properties(gene, term, evidence):
    return {
        "biological_processes": [
            {
                "statement": f"{gene} is involved in the {term}",
                "evidence_sentences": [evidence],
            }
        ],
        "molecular_functions": [],
        "interactions": [],
        "pathways": [],
        "modifiers": [],
        "gene_expression": [],
        "relevance_to_disease": [],
    }


class PerGeneInferenceTests(unittest.TestCase):
    def test_filtered_call_and_merge_reject_hidden_section_evidence(self):
        record = {
            "pmid": "12345",
            "target_genes": ["abc-1"],
            "sections": [
                {"section_type": "RESULTS", "text": "abc-1 changed in the experiment."},
                {"section_type": "METHODS", "text": "abc-1 supports cell division."},
            ],
        }
        raw = json.dumps([{
            "gene_name": "abc-1",
            "species": "Caenorhabditis elegans",
            "properties": _properties("abc-1", "cell division", "abc-1 supports cell division."),
        }])

        def fake_load(generator):
            generator.device = "cpu"
            generator.dtype = "float32"
            generator.resolved_revision = "test-revision"
            return generator

        def fake_generate(generator, prompt):
            self.assertNotIn("abc-1 supports cell division.", prompt)
            return raw, {
                "input_tokens": 100, "output_tokens": 50,
                "hit_output_token_limit": False, "prompt_truncated": False,
                "elapsed_seconds": 0.01,
            }

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "papers.jsonl"
            dataset.write_text(json.dumps(record) + "\n", encoding="utf-8")
            with mock.patch.object(HuggingFaceGenerator, "load", fake_load), mock.patch.object(
                HuggingFaceGenerator, "generate", fake_generate
            ):
                result = per_gene_main([
                    "--dataset", str(dataset), "--selection", "",
                    "--model", "example/test-model",
                    "--output-root", str(root / "outputs"),
                    "--run-id", "filtered-a2-run", "--section-mode", "results_only",
                ])
            self.assertEqual(result, 0)
            run_dir = root / "outputs" / "example_test-model" / "runs" / "filtered-a2-run"
            call_metadata = json.loads((
                run_dir / "calls" / "12345" / "001_abc-1" / "metadata.json"
            ).read_text(encoding="utf-8"))
            paper_metadata = json.loads((
                run_dir / "metadata" / "12345.json"
            ).read_text(encoding="utf-8"))
            for metadata in (call_metadata, paper_metadata):
                self.assertFalse(metadata["validation"]["checks"]["verbatim_evidence_valid"])
                self.assertEqual(metadata["validation"]["exact_evidence_count"], 0)

    def test_single_gene_prompt_is_only_a_target_projection(self):
        record = {
            "target_genes": ["abc-1", "def-2"],
            "sections": [{"section_type": "RESULTS", "text": "Both genes changed."}],
        }
        prompt = build_task1_single_gene_prompt(record, "def-2")
        scope = next(line for line in prompt.splitlines() if line.startswith("Focus only"))
        self.assertIn("def-2", scope)
        self.assertNotIn("abc-1", scope)
        self.assertIn("Both genes changed.", prompt)
        with self.assertRaises(ValueError):
            build_task1_single_gene_prompt(record, "not-labelled")

    def test_v12_a1_and_a2_use_the_same_contract_and_trailing_structure(self):
        record = {
            "target_genes": ["abc-1", "def-2"],
            "sections": [{"section_type": "RESULTS", "text": "Both genes changed."}],
        }
        all_genes = build_task1_prompt(record, test="A", prompt_version=PROMPT_VERSION_V12)
        one_gene = build_task1_single_gene_prompt(
            record, "abc-1", prompt_version=PROMPT_VERSION_V12
        )
        all_scope = "Focus only on these C. elegans genes: abc-1, def-2."
        one_scope = "Focus only on these C. elegans genes: abc-1."
        self.assertEqual(all_genes.replace(all_scope, one_scope), one_gene)
        self.assertEqual(all_genes.count(all_scope), 2)
        self.assertEqual(one_gene.count(one_scope), 2)

    def test_two_calls_are_preserved_merged_evaluated_and_resumable(self):
        record = {
            "schema_version": "1.0",
            "pmid": "12345",
            "target_genes": ["abc-1", "def-2"],
            "target_gene_source": "title_abstract",
            "sections": [
                {
                    "section_type": "RESULTS",
                    "text": (
                        "abc-1 controls cell cycle. "
                        "def-2 controls apoptotic process."
                    ),
                }
            ],
            "facts": [
                {
                    "category": "biological_processes",
                    "gene_name": "abc-1",
                    "ontology_id": "GO:0007049",
                    "ontology_label": "cell cycle",
                    "statement": "abc-1 is annotated to the biological process cell cycle",
                },
                {
                    "category": "biological_processes",
                    "gene_name": "def-2",
                    "ontology_id": "GO:0006915",
                    "ontology_label": "apoptotic process",
                    "statement": "def-2 is annotated to the biological process apoptotic process",
                },
            ],
        }
        generated_for = []

        def fake_load(generator):
            generator.device = "cpu"
            generator.dtype = "float32"
            generator.resolved_revision = "test-revision"
            return generator

        def fake_generate(generator, prompt):
            if "Focus only on these C. elegans genes: abc-1." in prompt:
                gene, term = "abc-1", "cell cycle"
                evidence = "abc-1 controls cell cycle."
            elif "Focus only on these C. elegans genes: def-2." in prompt:
                gene, term = "def-2", "apoptotic process"
                evidence = "def-2 controls apoptotic process."
            else:  # pragma: no cover - a clearer failure than an unbound local
                raise AssertionError("Prompt did not contain exactly one expected target")
            generated_for.append(gene)
            raw = json.dumps(
                [
                    {
                        "gene_name": gene,
                        "species": "Caenorhabditis elegans",
                        "properties": _properties(gene, term, evidence),
                    }
                ]
            )
            return raw, {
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
            output_root = root / "outputs"
            dataset.write_text(json.dumps(record) + "\n", encoding="utf-8")
            selection.write_text(json.dumps(["12345.json"]), encoding="utf-8")
            args = [
                "--dataset", str(dataset),
                "--selection", str(selection),
                "--model", "example/test-model",
                "--output-root", str(output_root),
                "--run-id", "a2-test-run",
                "--experiment-name", "a2-unit-test",
                "--prompt-version", PROMPT_VERSION_V12,
            ]
            with mock.patch.object(HuggingFaceGenerator, "load", fake_load), mock.patch.object(
                HuggingFaceGenerator, "generate", fake_generate
            ):
                code = per_gene_main(args)

            self.assertEqual(code, 0)
            self.assertEqual(generated_for, ["abc-1", "def-2"])
            run_dir = output_root / "example_test-model" / "runs" / "a2-test-run"
            first_call = run_dir / "calls" / "12345" / "001_abc-1"
            second_call = run_dir / "calls" / "12345" / "002_def-2"
            for call_dir in (first_call, second_call):
                self.assertTrue((call_dir / "prompt.txt").is_file())
                self.assertTrue((call_dir / "raw.txt").is_file())
                self.assertTrue((call_dir / "parsed.json").is_file())
                self.assertTrue((call_dir / "metadata.json").is_file())

            merged_payload = json.loads(
                (run_dir / "parsed" / "12345.json").read_text(encoding="utf-8")
            )["example/test-model"]
            self.assertEqual(
                [item["gene_name"] for item in merged_payload],
                ["abc-1", "def-2"],
            )
            metadata = json.loads(
                (run_dir / "metadata" / "12345.json").read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["experiment_track"], "A2")
            self.assertEqual(metadata["prompt_version"], PROMPT_VERSION_V12)
            self.assertEqual(
                metadata["prompt_contract_sha256"],
                prompt_contract_sha256(PROMPT_VERSION_V12),
            )
            self.assertEqual(metadata["extraction_unit"], "single_gene")
            self.assertEqual(metadata["call_counts"]["completed"], 2)
            self.assertEqual(metadata["call_counts"]["valid"], 2)
            self.assertTrue(metadata["validation"]["valid"])

            evaluation = evaluate_tracked_run(
                run_dir,
                dataset,
                root / "evaluation",
            )
            scores = evaluation["model_summary"][0]
            self.assertEqual((scores["TP"], scores["FP"], scores["FN"]), (2, 0, 0))

            def should_not_generate(generator, prompt):  # pragma: no cover
                raise AssertionError("A completed per-gene call was regenerated")

            before_resume = (run_dir / "manifest.json").read_bytes()
            with mock.patch.object(HuggingFaceGenerator, "load", fake_load), mock.patch.object(
                HuggingFaceGenerator, "generate", should_not_generate
            ):
                resume_code = per_gene_main(args + ["--resume"])
            self.assertEqual(resume_code, 0)
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["prompt"]["version"], PROMPT_VERSION_V12)
            self.assertEqual((run_dir / "manifest.json").read_bytes(), before_resume)
            with self.assertRaises(SystemExit):
                per_gene_main(args[:-2] + ["--resume"])


if __name__ == "__main__":
    unittest.main()
