# A1 semantic review: eight-paper budgeted pilot

This is a direct, in-session Codex-assisted review, **not** an independent or separately hosted API-judge experiment. It adjudicates all 23 requests exported by the saved A1 evaluation: 10 fact-equivalence candidates and 13 evidence-support checks. Requests occurred only for PMIDs 21906946 and 22822152; the other six attempted papers produced no A1 semantic-judge requests. The reviewer inspected the corresponding normalized article sections, reference facts, model predictions, and cited evidence; no model output or annotation was edited.

## Inputs and reuse provenance

- New request file: `outputs/evaluation/20261017_qwen35_gold8_a1_v12/judge_requests.jsonl`, SHA-256 `305b208f8983646ebbb9f46e33380a8b350d4d1a7674d5b050c3c7f17d43daeb`.
- Frozen article/annotation sample: [`data/samples/task1_gold8_budgeted_20261016.jsonl`](../../../data/samples/task1_gold8_budgeted_20261016.jsonl), SHA-256 `508ccda4f43dbeecea057588d920309e3ad026e73398545f7f78ca352a65772e`.
- Full decisions: [`a1_codex_review_decisions.jsonl`](a1_codex_review_decisions.jsonl), SHA-256 `ea977bc1f74c8b6bd5892c93928d28333a26ed6fbb4cf5b72eaa9e0f30475c58`. Every request has one schema-valid decision and a case-specific reason; no IDs are missing or extra.
- Thirteen decisions for the anchor PMID 22822152 are reproduced verbatim from the [previous A1 review](../task1_two_paper_pilot_20261016/a1_codex_review_method.md). Reuse was allowed only after comparing all 13 full request payloads, and SHA-256 hashes of its raw and parsed model outputs and the complete normalized JSONL source line, between old and new runs. All matched. PMID 18316409 also has byte-identical raw/parsed outputs and source line in the two runs, but has no A1 judge requests. The previous review's input-request hash was `898b36688b8fc91d9471bba34d316e9ce8474cd7eeead61a0fe4bb9200f5c671`.

## Review policy and coverage

Fact credit requires the same gene, scored category, and specific biological/anatomical concept; a broader or merely related claim is not made equivalent simply because its article context is relevant. One reference fact can be claimed only once. For PMID 21906946, *hypodermal seam cells* and the curated *seam cell* location are the one additional semantic match; generic lipase activity does not identify *triacylglycerol lipase activity*, and generic autophagy induction or autophagy-gene transcription is not identical to the curated *positive regulation of macroautophagy* term. Those conservative ontology-boundary calls are recorded individually and can be re-adjudicated later.

For evidence, a source-grounded quotation is distinct from direct support for its associated claim. The reviewer checked quoted text and surrounding article context. A correlation between increased lipase activity and LIPL-4 expression is weak support for LIPL-4's causal contribution; the nearby LIPL-4 RNAi experiment was not silently substituted for the submitted quote. Likewise, PHA-4 RNAi and LGG-1 foci directly support an autophagy effect, but are only indirect support for the separate autophagy-gene transcription claim. `hallucination=false` indicates the submitted biological/source content is grounded in the article; exact-string `from_paper=false` still applies to three older quotes with altered or omitted figure references. The standalone slide Task 2, which starts from a curated fact and retrieves evidence, is not run by this diagnostic review of Task 1 output evidence.

As a queue-coverage audit, all **12 scored A1 false positives** were inspected against same-paper reference facts. Ten entered the exported fact-equivalence queue. The two unqueued cases were `21906946:Qwen/Qwen3.5-2B:A:5`, which incorrectly places an autophagy-gene regulation statement under *gene_expression* and has no same-gene expression reference, and `22822152:Qwen/Qwen3.5-2B:A:2`, which is tagged `ctns-1` while its statement concerns `laat-1` expression; the gene must not be silently repaired. Neither is a plausible unreviewed same-gene/same-category match. This audit did not change metrics.

Replay the recorded decisions from the saved evaluation state:

```bash
python -m curatebench_evaluation apply-judge \
  --evaluation-dir outputs/evaluation/20261017_qwen35_gold8_a1_v12 \
  --decisions results/experiments/task1_gold8_budgeted_20261016/a1_codex_review_decisions.jsonl \
  --output-dir outputs/evaluation/20261017_qwen35_gold8_a1_v12/judged
```

The replay reports `judge_adjusted_complete` with 23/23 recognized decisions, zero unknown decisions, and all-reference Task 1 TP/FP/FN **2/11/87** (precision 0.1538, recall 0.0225, F1 0.0392). These are eight-paper denominators, including failed and truncated attempts; only one additional semantic TP was found beyond the exact matcher. The judged evidence-hallucination rate is 0/13, while the unadjusted exact-string quotation-failure rate remains 3/13 and measures something different.
