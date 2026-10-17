# B semantic review method

This is an **in-session Codex-assisted review**, not an independent API-judge run. The same strict ontology-equivalence and source-evidence rubric used for A1 and A2 was applied to all 13 exported B requests: 5 nominated fact pairs and 8 evidence sentences. All requests concern PMID 22822152. The other pilot paper, PMID 18316409, hit the 2,048-token output limit and had no content-evaluable B predictions, so there were no judge requests for it. Every decision and reason is saved in [`b_codex_review_decisions.jsonl`](b_codex_review_decisions.jsonl).

Input provenance:

- Evaluation state: `outputs/evaluation/task1_b_two_paper_pilot_20261016/` (local generated artifact).
- Judge requests: `judge_requests.jsonl`, SHA-256 `a03cfd3c661ef271f98ce08cb8b8e514ca2638a86b0eccb27d3f394c25ee39bf`.
- Prepared two-paper source and annotations: `data/samples/task1_pilot_2papers_20261016.jsonl`, SHA-256 `676a323ecca6b2596de46b5b2bbcb4cb38ead952f65ae7196b0ffdcccd87b357`.
- Decision file SHA-256: `78284baa66ec50d7bc6e592c4177c35e5d755be6552e697695f36f181ff4679e`.

Fact matching required the same gene, scored category and ontology concept. The one semantic match is LAAT-1 lysosomal lysine export against the curated L-lysine transmembrane transporter activity. Broader physiological roles, specific expression descriptions against a generic anatomical-entity term, and being a cystinosis research model were not counted as identical reference facts. Evidence was assessed for the **specific predicted fact**. Four of eight sentences provide direct experimental support; LAAT-1/CTNS-1 colocalization does not prove interaction, human homology to PQLC2 does not prove interaction, and dependence on GCN-2-mediated amino-acid response does not make LAAT-1 an AAR pathway component. Judged `hallucination` means invented source content, distinct from exact-string `from_paper`; two near-verbatim quotations fail exact matching but are grounded in the source. Study-result paragraphs mislabeled `INTRO` in the prepared source were classified by their actual content.

All 13 IDs are unique, recognized and schema-valid. The applied evaluation reports `score_stage=judge_adjusted_complete` for exported requests, with TP 1, FP 4, FN 23 (all-ground-truth denominator) and mean evidence faithfulness 4.75/10. This is a two-paper workflow pilot, not an estimate of model-wide performance. Reapply decisions without model inference using:

```bash
python -m curatebench_evaluation apply-judge \
  --evaluation-dir outputs/evaluation/task1_b_two_paper_pilot_20261016 \
  --decisions results/experiments/task1_two_paper_pilot_20261016/b_codex_review_decisions.jsonl \
  --output-dir outputs/evaluation/task1_b_two_paper_pilot_20261016/judged
```

The queue-completeness audit checked every scored B false positive against all same-paper reference facts. All five scored false positives had a nominated fact-equivalence judge request, so there was no unqueued zero-lexical-overlap candidate to repair. No score was changed outside the recorded decisions. The saved review only assesses predicted Task 1 evidence; it is not the slides' standalone Task 2 retrieval experiment.
