import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from curatebench_evaluation import (
    apply_judge_decisions, flatten_predictions, judge_request_sha256, match_facts, normalize_term,
)


class FactReviewIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)

    def make_state(self, terms, references, *, run_id="run-a1"):
        predictions = flatten_predictions([{
            "gene_name": "abc-1",
            "properties": {"biological_processes": [
                {"statement": statement, "evidence_sentences": []} for statement in terms
            ]},
        }], "1", "model", "A")
        gt = [
            {"ground_truth_id": f"gt-{i}", "pmid": "1", "gene": "abc-1",
             "category": "biological_processes", "annotation": f"abc-1 is involved in {term}",
             "ontology_id": f"test:{i}", "term": term, "term_norm": normalize_term(term)}
            for i, term in enumerate(references)
        ]
        facts, requests = match_facts(predictions, gt, candidate_policy="exact_first_all_pairs_v2")
        for request in requests:
            request["run_id"] = run_id
            request["request_sha256"] = judge_request_sha256(request)
        return {"fact_rows": facts, "evidence_rows": [], "judge_requests": requests}

    @staticmethod
    def verdict(request, equivalent=True, confidence=0.8):
        return {"request_id": request["request_id"], "request_sha256": request["request_sha256"],
                "equivalent": equivalent, "relation": "exact" if equivalent else "related",
                "confidence": confidence, "reason": "Synthetic test verdict"}

    def test_exact_priority_ordered_terms_and_subject(self):
        state = self.make_state([
            "abc-1 is involved in y to x transfer",
            "other-2 is involved in rhythmic activity",
            "abc-1 is involved in x to y transfer",
        ], ["x to y transfer", "rhythmic activity"])
        rows = state["fact_rows"]
        self.assertEqual([row["status"] for row in rows], ["FP", "FP", "TP", "FN"])
        self.assertEqual(rows[1]["match_method"], "conflicting_statement_subject")
        self.assertEqual([(r["prediction_id"], r["ground_truth_id"]) for r in state["judge_requests"]],
                         [(rows[0]["prediction_id"], "gt-1")])
        self.assertEqual(rows[0]["ground_truth_id"], "")

    def test_all_pairs_and_maximum_cardinality_with_metadata(self):
        state = self.make_state(["abc-1 is involved in zzz", "abc-1 is involved in yyy"], ["abc", "def"])
        requests = state["judge_requests"]
        self.assertEqual(len({r["request_id"] for r in requests}), 4)
        scores = [0.99, 0.80, 0.90, 0.95]
        decisions = [self.verdict(r, equivalent=i != 3, confidence=scores[i])
                     for i, r in enumerate(requests)]
        result = apply_judge_decisions(state, reversed(decisions), output_dir=self.output)
        rows = result["fact_rows"]
        self.assertEqual([(r["status"], r["ground_truth_id"], r["ontology_id"], r["ground_truth_term"])
                          for r in rows[:2]], [("TP", "gt-1", "test:1", "def"), ("TP", "gt-0", "test:0", "abc")])
        self.assertEqual([r["status"] for r in rows[2:]], ["RESOLVED_BY_JUDGE"] * 2)
        audit = [json.loads(line) for line in (self.output/"candidate_decisions.jsonl").read_text().splitlines()]
        self.assertEqual([r["judge_assignment"] for r in audit],
                         ["prediction_already_matched", "accepted_one_to_one",
                          "accepted_one_to_one", "not_equivalent"])
        rerun = apply_judge_decisions(state, decisions, output_dir=self.output)
        self.assertEqual(result["fact_rows"], rerun["fact_rows"])

    def test_exact_label_preserves_internal_qualifiers_symbols_and_unicode(self):
        for term, gt in [("vitamin A metabolic process", "vitamin metabolic process"),
                         ("α-tubulin binding", "β-tubulin binding"),
                         ("Ca2+ transport", "Ca2 transport"), ("A band", "band"),
                         ("vitamin B12 synthesis", "vitamin B2 synthesis")]:
            with self.subTest(term=term, gt=gt):
                state = self.make_state([f"abc-1 is involved in {term}"], [gt])
                self.assertEqual([r["status"] for r in state["fact_rows"]], ["FP", "FN"])
                self.assertEqual(len(state["judge_requests"]), 1)

    def test_strict_import_and_binding(self):
        state = self.make_state(["abc-1 is involved in zzz"], ["abc"])
        other_run = self.make_state(["abc-1 is involved in zzz"], ["abc"], run_id="run-a2")
        req = state["judge_requests"][0]
        valid = self.verdict(req)
        for invalid in ([{"request_id": req["request_id"]}], [dict(valid, confidence=2)],
                        [dict(valid, request_id="missing")], [valid, valid],
                        [dict(valid, relation="unrelated")],
                        [self.verdict(other_run["judge_requests"][0])]):
            with self.subTest(decisions=invalid), self.assertRaises(ValueError):
                apply_judge_decisions(state, invalid, output_dir=self.output)
        with self.assertRaises(ValueError):
            apply_judge_decisions(state, [self.verdict(other_run["judge_requests"][0])],
                                  requests=other_run["judge_requests"], output_dir=self.output)
        with self.assertRaises(ValueError):
            apply_judge_decisions(state, [], requests=[], output_dir=self.output)
        self.assertEqual(apply_judge_decisions(state, [], output_dir=self.output)["judge_summary"]["score_stage"],
                         "judge_adjusted_partial")
        bare = {k:v for k,v in valid.items() if k != "request_sha256"}
        with self.assertRaises(ValueError):
            apply_judge_decisions(state, [bare], output_dir=self.output, allow_legacy_unbound=True)
        del req["request_sha256"]
        with self.assertRaises(ValueError):
            apply_judge_decisions(state, [bare], output_dir=self.output)
        self.assertEqual(apply_judge_decisions(state, [bare], output_dir=self.output/"legacy", allow_legacy_unbound=True)
                         ["judge_summary"]["score_stage"], "judge_adjusted_complete")

    def test_conflicting_repeat_import_uses_a_separate_directory(self):
        state = self.make_state(["abc-1 is involved in zzz"], ["abc"])
        verdict = self.verdict(state["judge_requests"][0])
        apply_judge_decisions(state, [verdict], output_dir=self.output)
        scores = (self.output/"fact_level_judged.csv").read_bytes()
        for changed in ([], [dict(verdict, equivalent=False, relation="related")]):
            with self.assertRaises(ValueError):
                apply_judge_decisions(state, changed, output_dir=self.output)
            self.assertEqual(scores, (self.output/"fact_level_judged.csv").read_bytes())

    def test_unannotated_model_has_no_reviewed_scores(self):
        state = {"fact_rows": [], "evidence_rows": [], "judge_requests": [],
                 "run_rows": [{"model": "model", "test": "A", "evaluation_status": "pending_annotation"}]}
        result = apply_judge_decisions(state, [], output_dir=self.output)
        self.assertEqual(result["judge_summary"]["score_stage"], "not_evaluated")
        self.assertIsNone(result["model_summary"][0]["f1"])
        state["run_rows"][0]["evaluation_status"] = "evaluated"
        empty = apply_judge_decisions(state, [], output_dir=self.output/"confirmed_empty")
        self.assertEqual(empty["model_summary"][0]["fact_score_stage"], "no_candidates_for_review")
        self.assertEqual(empty["model_summary"][0]["FP"], 0)

    def test_task_stage_and_protocol_fingerprint(self):
        state = self.make_state(["abc-1 is involved in zzz"], ["abc", "def"])
        only_evidence = apply_judge_decisions(
            state, [], review_tasks=("task2_evidence_support",), output_dir=self.output/"evidence",
        )
        summary = only_evidence["model_summary"][0]
        self.assertEqual(summary["score_stage"], "deterministic_pre_judge")
        self.assertEqual(summary["fact_score_stage"], "deterministic_pre_judge")
        self.assertEqual(summary["evidence_score_stage"], "no_candidates_for_review")
        task = "task1_fact_equivalence"
        digest = "c" * 64
        a, b = [dict(self.verdict(r), judge_protocol_sha256=digest) for r in state["judge_requests"]]
        for conflicting in (dict(b, judge_protocol_sha256="e"*64), self.verdict(state["judge_requests"][1])):
            with self.assertRaises(ValueError):
                apply_judge_decisions(state, [a, conflicting], output_dir=self.output/"mixed")
        judged = apply_judge_decisions(state, [a], review_tasks=(task,), judge_protocols={task:digest},
                                       output_dir=self.output/"recorded")
        self.assertEqual(judged["judge_summary"]["judge_protocols"], {task:digest})
        self.assertEqual(judged["model_summary"][0]["fact_score_stage"], "judge_adjusted_partial")
        resumed = apply_judge_decisions(state, [a,b], review_tasks=(task,), output_dir=self.output/"recorded")
        self.assertEqual(resumed["model_summary"][0]["fact_score_stage"], "judge_adjusted_complete")


if __name__ == "__main__":
    unittest.main()
