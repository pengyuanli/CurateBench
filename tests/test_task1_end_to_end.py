"""Offline integration of the extraction, shared judge, and reporting entry points."""

import csv
import io
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from curatebench import codex_pilot, codex_pilot_review
from curatebench.compare_experiments import compare_experiments
from curatebench.compare_models import compare_models
from curatebench.prompts import CATEGORIES


class Task1EndToEndTests(unittest.TestCase):
    def test_three_tracks_from_extractor_to_reviewed_reports(self):
        evidence = "The study examined abc-1 and xyz-2."
        paper = {
            "pmid": "777", "sections": [{"section_type": "RESULTS", "text": evidence}],
            "target_genes": ["abc-1", "xyz-2"], "annotation_status": "complete",
            "facts": [
                {"gene_name": gene, "category": "gene_expression", "ontology_label": term,
                 "statement": f"{gene} is expressed in {term}", "ontology_id": f"TEST:{i}"}
                for i, (gene, term) in enumerate([("abc-1", "muscle"), ("abc-1", "neuron"), ("xyz-2", "intestine")])
            ],
        }
        calls = []

        def extract(prompt, _model):
            calls.append(prompt)
            self.assertNotIn("TEST:", prompt)
            scope = re.search(r"Focus only on these C. elegans genes: ([^.]+)\.", prompt)
            genes = scope.group(1).split(", ") if scope else paper["target_genes"]
            answer = []
            for gene in genes:
                props = {name: [] for name in CATEGORIES}
                term = "muscle cell" if gene == "abc-1" else "intestine"
                props["gene_expression"] = [{"statement": f"{gene} is expressed in {term}",
                                             "evidence_sentences": [evidence]}]
                answer.append({"gene_name": gene, "species": "Caenorhabditis elegans", "properties": props})
            return json.dumps(answer), {"input_tokens": 100, "output_tokens": 60, "elapsed_seconds": 0.1}

        def judge(prompt, _model):
            self.assertNotIn("offline-extractor", prompt)
            decisions = []
            for index, case in enumerate(re.split(r"\nCase \d+\n", prompt)[1:], 1):
                equivalent = "Ground-truth term: muscle\n" in case
                decisions.append({"case_id": index, "equivalent": equivalent, "confidence": 1.0,
                                  "relation": "exact" if equivalent else "unrelated", "reason": "Fixture verdict."})
            self.assertEqual(len(decisions), 2)
            return json.dumps(decisions), {}

        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as temp:
            os.chdir(temp)
            try:
                data, selection = Path("papers.jsonl"), Path("selection.json")
                data.write_text(json.dumps(paper) + "\n")
                selection.write_text('["777"]')
                backend = codex_pilot.ReplayBackend("fixture", "fixture", extract, {}, "fixture", {})
                evaluations = {}
                for track in ("B", "A1", "A2"):
                    with redirect_stdout(io.StringIO()):
                        codex_pilot.run_track(track, "offline-extractor", "offline", 1, backend=backend,
                                              dataset=data, selection=selection)
                    evaluations[track] = {"fixture": f"outputs/evaluation/offline_{track.lower()}"}
                    run = Path("outputs/inference/fixture/runs") / f"offline_{track.lower()}"
                    manifest = json.loads((run / "manifest.json").read_text())
                    self.assertNotIn("baseline_run_id", manifest)
                    self.assertEqual(manifest["data"]["dataset"], str(data))
                    self.assertEqual(manifest["data"]["selected_pmids"], ["777"])
                self.assertEqual(len(calls), 4)

                states = {("fixture", t): Path(loc["fixture"]) / "evaluation_state.json"
                          for t, loc in evaluations.items()}
                reviewed = Path("reviews")
                with patch.object(codex_pilot_review, "_codex_extract", side_effect=judge) as mock_judge:
                    with redirect_stdout(io.StringIO()):
                        codex_pilot_review.review_states(states, data, reviewed, "offline-judge", 1,
                                                        tasks=("task1_fact_equivalence",))
                    self.assertEqual(mock_judge.call_count, 1)

                plan = {"models": {"fixture": {"id": "offline-extractor", "label": "Fixture"}},
                        "dataset": str(data), "score_gene_discovery": True,
                        "cohorts": {"pilot": {"selection": str(selection), "evaluations": evaluations,
                                              "review_directory": str(reviewed)}}}
                Path("plan.json").write_text(json.dumps(plan))
                compare_models("plan.json", "comparison")
                with Path("comparison/scores.csv").open() as handle:
                    rows = [r for r in csv.DictReader(handle) if r["scope"] == "all"]
                self.assertEqual(len(rows), 6)
                for r in rows:
                    expected = ("2", "0", "1") if r["stage"] == "fact_reviewed" else ("1", "1", "2")
                    self.assertEqual((r["TP"], r["FP"], r["FN"]), expected)
                self.assertIn("80.00%", Path("comparison/report.md").read_text())
                compare_experiments(
                    *(states["fixture", t].parent for t in ("A1", "A2", "B")), data, "tracks",
                    a1_judged=reviewed/"fixture"/"A1", a2_judged=reviewed/"fixture"/"A2",
                    b_judged=reviewed/"fixture"/"B",
                )
                self.assertTrue(Path("tracks/report.md").is_file())
            finally:
                os.chdir(previous)
