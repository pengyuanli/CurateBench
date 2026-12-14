import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from curatebench.codex_pilot_review import review_states
from curatebench.compare_tracks import compare_tracks
from curatebench.compare_models import compare_models
from curatebench.compare_experiments import compare_experiments
from curatebench.judge_runner import run_judge_bundle
from curatebench.review_provenance import VerdictCache, verify_review
from curatebench_evaluation import apply_judge_decisions, bind_judge_requests, build_judge_prompt


VERDICT = {"equivalent": True, "relation": "exact", "confidence": 1, "reason": "Synonymous terms."}


def state_for(track, paper):
    model = "extractor"
    test = "B" if track == "B" else "A"
    row = {"model": model, "pmid": "1", "test": test, "gene": "abc",
           "category": "gene_expression", "ground_truth_id": "gt"}
    request = {"request_id": "request", "pmid": "1", "task": "task1_fact_equivalence",
               "model": model, "prediction_id": "pred", "ground_truth_id": "gt",
               "predicted_statement": "abc is expressed in muscles", "ground_truth_statement": "abc is expressed in muscle",
               "predicted_term": "muscles", "ground_truth_term": "muscle", "ontology_id": "ref:1"}
    bind_judge_requests([request], track, track, paper)
    return {
        "run_rows": [{"pmid":"1","model":model,"run_id":track,"test":test}],
        "fact_rows": [{**row,"status":"FP","prediction_id":"pred"}, {**row,"status":"FN","prediction_id":""}],
        "evidence_rows": [], "judge_requests": [request],
    }


class ReviewProvenanceTests(unittest.TestCase):
    def test_bound_cases_share_one_verdict_and_reject_stale_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache.sqlite3"
            article = {"pmid":"1", "sections":[], "facts":[]}
            papers = root/"papers.jsonl"
            papers.write_text(json.dumps(article)+"\n")
            decisions=[]
            for track in ("A1", "A2"):
                state=state_for(track,article)
                source=root/f"{track}.json"
                source.write_text(json.dumps(state))
                raw=json.dumps([{"case_id":1,**VERDICT}])
                with patch("curatebench.codex_pilot_review._codex_extract", return_value=(raw, {})) as generate:
                    review_states({("model",track):source},papers,root/track,"judge",1,
                                  case_cache=cache,tasks=("task1_fact_equivalence",))
                self.assertEqual(generate.call_count, int(track=="A1"))
                folder=root/track/"model"/track
                decisions.append(json.loads((folder/"decisions.jsonl").read_text()))
                summary=json.loads((folder/"judge_summary.json").read_text())
                verify_review(folder,state,source,summary)
                with self.assertRaisesRegex(ValueError,"summary disagrees"):
                    verify_review(folder,state,source,{**summary, "request_count": 42})
                with patch("curatebench.codex_pilot_review.EFFORT", "high"):
                    with self.assertRaisesRegex(ValueError, "settings differ"):
                        review_states({("model",track):source},papers,root/track,"judge",1,
                                      case_cache=cache,tasks=("task1_fact_equivalence",))
                altered={**state,"run_rows":[{**state["run_rows"][0],"run_id":"other"}]}
                with self.assertRaisesRegex(ValueError,"different evaluation"):
                    verify_review(folder,altered,source,summary)
                with (folder/"fact_level_judged.csv").open("a") as f:
                    f.write("altered\n")
                with self.assertRaisesRegex(ValueError,"table changed"):
                    verify_review(folder,state,source,summary)
            self.assertNotEqual(decisions[0]["request_sha256"],decisions[1]["request_sha256"])
            self.assertEqual(decisions[0]["reason"], decisions[1]["reason"])

    def test_changed_paper_or_bundle_prompt_fails_before_judging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            state=state_for("A1", {"pmid":"1","sections":[]})
            source=root/"state.json"
            source.write_text(json.dumps(state))
            papers=root/"papers.jsonl"
            papers.write_text(json.dumps({"pmid":"1","sections":[{"text":"revised"}]})+"\n")
            with self.assertRaisesRegex(ValueError,"Review paper differs"):
                review_states({("x","A1"):source},papers,root/"review","judge",1,case_cache=root/"cache")
            request=state["judge_requests"][0]
            bundle=root/"bundle.jsonl"
            bundle.write_text(json.dumps({**request,"prompt":build_judge_prompt(request)+"changed"})+"\n")
            with self.assertRaisesRegex(ValueError,"prompt or candidate changed"):
                run_judge_bundle(bundle,root/"out",None)

    def test_generic_evidence_runs_use_verified_article_and_cache(self):
        class Backend:
            def __init__(self):
                self.prompts = []

            def provenance(self):
                return {"provider": "test", "model": "evidence-judge"}

            def generate(self, prompt, task):
                self.prompts.append(prompt)
                return json.dumps({
                    "supports_fact": "Yes", "evidence_class": "direct_experimental",
                    "experimental_support": True, "experiment_type": "imaging",
                    "faithfulness_score": 9, "hallucination": False, "reason": "Source measurement.",
                }), {}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paper = {"pmid": "1", "sections": [{"section_type": "RESULTS", "text": "Unique full paper text."}]}
            papers = root / "papers.jsonl"
            papers.write_text(json.dumps(paper) + "\n")
            backend = Backend()
            bindings = []
            for track in ("A1", "A2"):
                request = {
                    "request_id": "e", "task": "task2_evidence_support", "pmid": "1",
                    "gene_statement": "abc is expressed in muscle", "evidence_sentence": "source",
                    "from_paper": False, "section_type": "",
                }
                bind_judge_requests([request], track, track, paper)
                bundle = root / f"{track}.jsonl"
                bundle.write_text(json.dumps({**request, "prompt": build_judge_prompt(request)}) + "\n")
                result = run_judge_bundle(bundle, root / track, backend, papers=papers, case_cache=root / "cache")
                bindings.append(result["decisions"][0]["request_sha256"])
            self.assertNotEqual(*bindings)
            self.assertEqual(len(backend.prompts), 1)
            self.assertIn("Unique full paper text.", backend.prompts[0])
            papers.write_text(json.dumps({**paper, "sections": []}) + "\n")
            with self.assertRaisesRegex(ValueError, "Article text or annotations changed"):
                run_judge_bundle(bundle, root / "new", backend, papers=papers, case_cache=root / "cache")

    def test_semantic_cache_keeps_the_first_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=VerdictCache(Path(tmp)/"cache")
            self.assertEqual(c.verdict("key","task1_fact_equivalence",VERDICT,origin={"case_id":1}),VERDICT)
            other={**VERDICT,"equivalent":False,"relation":"unrelated"}
            self.assertEqual(c.verdict("key","task1_fact_equivalence",other,origin={"case_id":2}),VERDICT)
            self.assertEqual(c.origin("key"),{"case_id":1})

    def test_mixed_fact_judge_protocols_cannot_be_compared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paper = {"pmid": "1", "target_genes": ["abc"], "facts": []}
            papers = root / "papers.jsonl"
            papers.write_text(json.dumps(paper) + "\n")
            for track in ("A1", "A2", "B"):
                directory = root / track
                directory.mkdir()
                state = state_for(track, paper)
                (directory / "evaluation_state.json").write_text(json.dumps(state))
                request = state["judge_requests"][0]
                protocol = ("a" if track == "B" else "b") * 64
                decision = {**VERDICT, "request_id":request["request_id"],
                            "request_sha256":request["request_sha256"], "judge_protocol_sha256":protocol}
                apply_judge_decisions(state, [decision], output_dir=directory / "judged",
                                      review_tasks=["task1_fact_equivalence"])
            with self.assertRaisesRegex(ValueError, "different fact-judge protocols"):
                compare_experiments(root/"A1", root/"A2", root/"B", papers, root/"out",
                                    a1_judged=root/"A1/judged", a2_judged=root/"A2/judged",
                                    b_judged=root/"B/judged")

    def test_recomputation_preserves_published_audit_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "comparison_manifest.json"
            existing = '{"published_tables":{"call_audit.csv":"frozen"}}'
            manifest.write_text(existing)
            with self.assertRaisesRegex(ValueError, "published experiment"):
                compare_models(root / "plan.json", root)
            self.assertEqual(manifest.read_text(), existing)

    def test_pair_report_excludes_pending_and_rejects_mixed_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            papers=root/"papers.jsonl"
            papers.write_text('{"pmid":"1","target_genes":["abc"]}\n{"pmid":"2","target_genes":[]}\n')
            for track in ("A1","A2"):
                p=root/track
                p.mkdir()
                state={"run_rows":[{"run_id":track,"pmid":"1","model":"m","test":"A"},
                                   {"run_id":track,"pmid":"2","model":"m","test":"A","evaluation_status":"pending_annotation"}],
                       "evidence_rows":[], "fact_rows":[]}
                (p/"evaluation_state.json").write_text(json.dumps(state))
            result=compare_tracks(root/"A1",root/"A2",papers,root/"out")
            self.assertEqual(result["overlap_pmids"],["1"])
            self.assertEqual(result["excluded_unannotated_pmids"],["2"])
            state["summary"]={"scoring_policy":{"matching":"another-policy"}}
            (root/"A2"/"evaluation_state.json").write_text(json.dumps(state))
            with self.assertRaisesRegex(ValueError,"different fact matching policies"):
                compare_tracks(root/"A1",root/"A2",papers,root/"out")
