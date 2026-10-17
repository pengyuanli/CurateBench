# A2 semantic review: eight-paper budgeted pilot

This is a **direct, in-session Codex-assisted review of saved A2 outputs**, not an independent API-judge run. The complete [decision file](a2_codex_review_decisions.jsonl) covers all **79** exported requests: 32 same-gene/category Task 1 fact-equivalence pairs and 47 predicted-fact evidence sentences. The reviewer inspected the frozen normalized article sections, reference facts, A2 merged and per-gene outputs, and cited sentences. No annotation, prompt, inference output, or evaluator code was changed during this review. Two attempted papers (PMIDs 21253570 and 24625979) yielded no A2 judge requests; their reference facts still contribute to the eight-paper denominator.

## Inputs and decision provenance

- Evaluation: `outputs/evaluation/20261017_qwen35_gold8_a2_v12/`; complete request-file SHA-256 `f5570dcff755b7031fadca7e7c0efb85c5be298bf9873e9fe1774cf686aeeba0`.
- Frozen [sample](../../../data/samples/task1_gold8_budgeted_20261016.jsonl): SHA-256 `508ccda4f43dbeecea057588d920309e3ad026e73398545f7f78ca352a65772e`.
- A2 model outputs: `outputs/inference/Qwen_Qwen3.5-2B/runs/20261017_qwen35_gold8_a2_v12/` (merged `raw/` and `parsed/`, plus individual `calls/<PMID>/<gene>/` files).
- [Decision file](a2_codex_review_decisions.jsonl): SHA-256 `62618376fb9145968835edcb72be730bf41f158a914dffd101b9c87096f97a10`. Each request has exactly one schema-valid decision, a case-specific reason, and no unknown or missing ID.

The **43 decisions for anchor PMIDs 18316409 and 22822152 were reused unchanged** from the [earlier two-paper A2 review](../task1_two_paper_pilot_20261016/a2_codex_review_method.md). Reuse followed comparison of all 43 full request payloads (identical sorted-subset SHA-256 `897537b4f9f0ecffcce3e6f25af06d16c1dc824756f7f191018f61ce08bb1436`), the byte-identical normalized source lines (respectively `54bbd366a90f36ab36512f906a44d5af92d662a8e160f78bcf17c8a7ebbfa9ed` and `adcea7147ef4cb79b4f9f1ce83a469c05958c570c16aa391422e0bd99c112a83`), and the same per-call prompt/raw/parsed and merged raw/parsed contents. Per-call metadata differs in run IDs, timestamps, requested-revision field, and elapsed times; it was not treated as unchanged evidence. The **36 other decisions** were newly reviewed for PMIDs 9606208, 19323996, 19809494, and 21906946.

## Review policy and coverage

Task 1 credit required the same gene, scored category, and specific ontology/anatomy concept. A broad term or a particular phenotype was not automatically equated with a different curated concept. Thus, a BAG-neuron oxygen response is not itself *oxygen sensor activity* for gcy-31, and the right BAG neuron (`BAGR`) is more specific than the predicted bilateral `BAG` label. Generic lipid metabolism/lipase activity and general autophagy were not silently upgraded to triglyceride catabolism, triacylglycerol lipase activity, or positive regulation of **macro**autophagy. Conversely, the two crn-7 predictions both explicitly contain *body wall muscle* expression, matching the curated *body wall musculature* site; because both target the same one-to-one reference fact, only one receives TP credit and the duplicate remains FP.

Evidence was evaluated against each **specific prediction**, not simply for the presence of a true quotation. In particular, BAG-neuron activation without a gcy-31 experiment, a PHA-4 LGG-1-foci experiment cited for *gene-transcript induction*, and increased total lipase activity without LIPL-4 manipulation were not labeled direct proof of those exact predictions. Direct experimental result, prior-study background, author interpretation, and unsupported claims were separated. The one crn-7 quote with an added figure reference and a PHA-4 quote combining source-grounded adjacent sentences fail exact-string provenance but do **not** invent source results; they have `hallucination=false`. The same distinction applies to previously reviewed LAAT-1 near-verbatim quotes. This evidence review diagnoses evidence attached to Task 1 predictions; it is not the separate curated-fact-to-evidence retrieval experiment described as Task 2 in the slides.

All **38 scored deterministic false positives** were also checked for candidate-queue omissions. Thirty-two had exported same-gene/category equivalence requests. The six unqueued rows have no same-gene/same-category reference: two mei-1 process predictions in PMID 9606208 (whose supplied process references concern zyg-9), two pha-4 gene-expression and one pha-4 disease prediction in PMID 21906946, and a ctns-1 expression prediction in PMID 22822152 whose source statement actually concerns laat-1. No plausible zero-lexical-overlap match was omitted from this queue, and this audit made no unrecorded score changes. The exported-request coverage does not prove annotation completeness or validate every possible ontology relation.

Replay the decisions without rerunning inference:

```bash
.venv/bin/python -m curatebench_evaluation apply-judge \
  --evaluation-dir outputs/evaluation/20261017_qwen35_gold8_a2_v12 \
  --decisions results/experiments/task1_gold8_budgeted_20261016/a2_codex_review_decisions.jsonl \
  --output-dir outputs/evaluation/20261017_qwen35_gold8_a2_v12/judged
```

The replay recognized **79/79** decisions, zero unknown IDs, and reports `score_stage=judge_adjusted_complete` for the exported requests. Across all eight attempted papers and **89** supplied reference facts, A2 has Task 1 TP/FP/FN **4/35/85**, precision **0.1026**, recall **0.0449**, F1 **0.0625**. Only six papers have content-evaluable A2 outputs and one is strictly format-valid; failed/truncated attempts remain in the all-eight denominator. Of 47 evidence sentences, 18 were classified as direct experimental support for their specific prediction and none as semantically hallucinated. By contrast, the deterministic exact-string quotation-failure rate is 7/47; these are different measures. This deliberately selected eight-paper check establishes a traceable workflow, not a full-Gold performance estimate.
