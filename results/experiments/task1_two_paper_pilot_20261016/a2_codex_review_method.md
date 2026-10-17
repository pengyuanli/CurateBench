# A2 semantic review method

This is an **in-session Codex-assisted semantic review**, not an independent API-judge run. It covers all 43 exported A2 requests from the two-paper pilot: 18 fact-equivalence pairs and 25 predicted-evidence sentences. The reviewer checked the nominated gene, category, ontology concept, evidence quotation and surrounding prepared article text for both PMIDs. Every decision and its reason is recorded in [`a2_codex_review_decisions.jsonl`](a2_codex_review_decisions.jsonl).

Input provenance:

- Saved evaluation: `outputs/evaluation/task1_a2_two_paper_pilot_20261016/` (local generated artifact).
- Request bundle: `judge_requests.jsonl`, SHA-256 `c706ded3ee2e3b6eb790176bf7080b303c97214470bfbb641d79bb2747a8ba61`.
- Fixed source and annotations: `data/samples/task1_pilot_2papers_20261016.jsonl`, SHA-256 `676a323ecca6b2596de46b5b2bbcb4cb38ead952f65ae7196b0ffdcccd87b357`.
- Decision file SHA-256: `049f83a4a6b78f9b3e527aff0a810a69174b7f896876da7117cc5b870f645241`.

The same rubric as A1 was used. A fact is credited only when it matches the **same gene, scored category and ontology concept**; merely related, broader or narrower statements are not treated as exact reference annotations. The two positive semantic matches are LAAT-1 transport of lysine out of lysosomes against lysine-transporter activity and LAAT-1 localization to the lysosomal membrane. In contrast, nphp-1-specific IFT-localization claims were rejected: the paper reports normal localization in the nphp-1 single mutant and abnormalities chiefly in nphp-4 or double mutants. Several ctns-1 predictions incorrectly use experiments on laat-1/qx42 mutants. Colocalization of LAAT-1 and CTNS-1 was not counted as a protein interaction.

Evidence support was judged for the **specific prediction**, rather than whether a real sentence appears somewhere in the paper. `hallucination` means materially invented source content; it is kept separate from deterministic `from_paper`, which tests exact-string quotation. Four evidence strings differ from the prepared text in figure punctuation or omitted clauses, yet describe source-grounded observations, so they fail exact-string matching but are not judged semantic hallucinations. The source labels most of PMID 22822152's experimental body paragraphs as `INTRO`; classification used the actual experiment/figure context rather than assuming every `INTRO` sentence is background. The A2 decisions were validated against the judge schema with 43 distinct recognized request IDs, no omissions and no unknown IDs.

The saved evaluation can be re-scored without repeating model inference:

```bash
python -m curatebench_evaluation apply-judge \
  --evaluation-dir outputs/evaluation/task1_a2_two_paper_pilot_20261016 \
  --decisions results/experiments/task1_two_paper_pilot_20261016/a2_codex_review_decisions.jsonl \
  --output-dir outputs/evaluation/task1_a2_two_paper_pilot_20261016/judged
```

The applied output has `score_stage=judge_adjusted_complete` for exported requests: TP 2, FP 17, FN 22 across these two papers (all-ground-truth denominator); mean judged evidence faithfulness is 4.0/10, with 8/25 sentences classified as direct experimental support. This small sample is a workflow demonstration, not a population estimate. A complete exported-request review does not eliminate limitations of the candidate generator or of the annotation set.

As a separate queue-completeness check, all 19 scored A2 false positives were inspected against the same-paper reference facts. Eighteen had a nominated semantic-judge pair. The only unqueued FP, `22822152:Qwen/Qwen3.5-2B:A:2`, asserts `ctns-1` expression across developmental stages, while the paper's corresponding expression observation is about `laat-1`; there is no `ctns-1` expression reference. Thus, no plausible zero-lexical-overlap same-gene match was omitted from this A2 queue. This audit made no untracked score correction.
