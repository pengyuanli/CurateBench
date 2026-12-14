# Task 1 · Gold24 · Eight extractors under the current matching policy

This comparison reuses the [November study](../task1_multimodel_gold24_20261117/three-track/README.md) predictions. It covers the same 24 papers. The [offline replay](../2026-12-13_gold24_exact_replay.md) reproduced all 576 paper-level exact scores. Both the matching policy and the judge differ from November, so changes in reviewed scores cannot be attributed to either factor alone.

The shared reviewer evaluated 2,708 distinct cases across 5,631 candidate pairs. It received no extractor labels. The provider returned the checkpoint ID `deepseek/deepseek-v4-flash-0731`. The DeepSeek V4.1 extractor is from the same family. These judgments measure fact equivalence. Evidence support requires separate review. See the [study design](../../../docs/GOLD_STUDY.md) and [scoring implementation](../../../curatebench_evaluation.py).

**Papers 24 · Extractors 8 · Reference facts 329**

B finds genes from the article alone. A1 receives all target genes together. A2 receives one target per call and merges the results by paper.

**Scored / selected papers** · B 24/24 · A1 24/24 · A2 24/24

**Mean reviewed fact F1** · B 14.04% · A1 17.30% · A2 19.37%. A2 required 47 calls per model, compared with 24 each for A1 and B.

The [candidate decisions](judge_decisions.jsonl) record 301 equivalent pairs. One-to-one assignment added 289 true positives across all model and track combinations. The other 12 pairs shared a prediction or reference already assigned to a match. The assignment counts reproduce the change in true positives for each paper, model and track.

All supplied target lists come from gene names in titles or abstracts.

## Fact scores across all annotated genes

Each score pools counts across papers. Unusable answers retain all reference facts as misses. A dash indicates an unavailable measurement.

| Model | Track | Exact F1 | Reviewed precision | Reviewed recall | Reviewed F1 | Usable | Parse errors | At limit |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3.5-2B | B | 1.96% | 15.19% | 3.65% | 5.88% | 9 | 15 | 16 |
| Qwen3.5-2B | A1 | 1.49% | 14.86% | 3.34% | 5.46% | 13 | 11 | 11 |
| Qwen3.5-2B | A2 | 2.48% | 12.99% | 6.08% | 8.28% | 19 | 10 | 10 |
| GPT-6.2-Sol (Codex) | B | 16.06% | 17.09% | 24.32% | 20.08% | 24 | 0 | — |
| GPT-6.2-Sol (Codex) | A1 | 20.41% | 29.05% | 18.54% | 22.63% | 23 | 1 | — |
| GPT-6.2-Sol (Codex) | A2 | 21.44% | 30.00% | 21.88% | 25.31% | 24 | 0 | — |
| GLM-5.3 Flash (Sail) | B | 14.32% | 39.42% | 12.46% | 18.94% | 15 | 9 | 9 |
| GLM-5.3 Flash (Sail) | A1 | 13.11% | 30.19% | 14.59% | 19.67% | 23 | 1 | 1 |
| GLM-5.3 Flash (Sail) | A2 | 15.01% | 31.71% | 15.81% | 21.10% | 24 | 0 | 0 |
| DeepSeek V4.1 Flash (Sail) | B | 12.76% | 27.39% | 13.07% | 17.70% | 21 | 3 | 3 |
| DeepSeek V4.1 Flash (Sail) | A1 | 14.25% | 35.82% | 14.59% | 20.73% | 24 | 0 | 0 |
| DeepSeek V4.1 Flash (Sail) | A2 | 13.16% | 33.10% | 14.29% | 19.96% | 24 | 0 | 0 |
| GLM-5.3 (Sail) | B | 10.31% | 38.98% | 6.99% | 11.86% | 9 | 15 | 12 |
| GLM-5.3 (Sail) | A1 | 14.52% | 40.82% | 12.16% | 18.74% | 16 | 8 | 0 |
| GLM-5.3 (Sail) | A2 | 13.41% | 30.06% | 14.89% | 19.92% | 24 | 3 | 0 |
| Kimi K3.1 Pro (Sail) | B | 3.97% | 33.33% | 2.43% | 4.53% | 5 | 19 | 19 |
| Kimi K3.1 Pro (Sail) | A1 | 11.56% | 37.68% | 7.90% | 13.07% | 15 | 9 | 11 |
| Kimi K3.1 Pro (Sail) | A2 | 19.05% | 39.85% | 16.11% | 22.94% | 23 | 3 | 3 |
| Gemma 4 31B IT (Sail) | B | 11.52% | 26.11% | 12.46% | 16.87% | 21 | 3 | 3 |
| Gemma 4 31B IT (Sail) | A1 | 11.49% | 31.21% | 13.37% | 18.72% | 24 | 0 | 0 |
| Gemma 4 31B IT (Sail) | A2 | 11.16% | 28.39% | 13.37% | 18.18% | 24 | 0 | 0 |
| Qwen3.6-35B-A3B (Sail) | B | 9.11% | 28.79% | 11.55% | 16.49% | 16 | 8 | 8 |
| Qwen3.6-35B-A3B (Sail) | A1 | 11.99% | 26.60% | 15.20% | 19.34% | 24 | 0 | 0 |
| Qwen3.6-35B-A3B (Sail) | A2 | 12.73% | 23.98% | 16.11% | 19.27% | 24 | 0 | 0 |

**Mean F1 with equal weight per model**

- Exact · B 10.00% · A1 12.35% · A2 13.56%
- Reviewed · B 14.04% · A1 17.30% · A2 19.37%

## Supplied genes only

A1 and A2 use the same target genes. Predictions outside the list count as false positives.

| Model | Exact A1 F1 | Exact A2 F1 | Reviewed A1 F1 | Reviewed A2 F1 |
| --- | ---: | ---: | ---: | ---: |
| Qwen3.5-2B | 1.89% | 3.02% | 6.94% | 10.08% |
| GPT-6.2-Sol (Codex) | 24.28% | 25.26% | 26.93% | 29.81% |
| GLM-5.3 Flash (Sail) | 15.92% | 18.18% | 23.88% | 25.55% |
| DeepSeek V4.1 Flash (Sail) | 17.51% | 16.10% | 25.46% | 24.42% |
| GLM-5.3 (Sail) | 18.18% | 16.26% | 23.46% | 24.14% |
| Kimi K3.1 Pro (Sail) | 14.74% | 23.40% | 16.67% | 28.19% |
| Gemma 4 31B IT (Sail) | 14.06% | 13.57% | 22.92% | 22.11% |
| Qwen3.6-35B-A3B (Sail) | 14.39% | 15.09% | 23.20% | 22.84% |

## Reading these results

**Output limit per call (tokens)** · 2,048

Usable counts papers with content the evaluator could score. Parse errors and limit hits also count papers. These columns can overlap when A2 recovers facts from some calls and others fail. Reaching a limit can cut off a response before it finishes.

Matching policy `exact_first_all_pairs_v2`. Exact scores use normalized gene, category and term matches.

**Judge** · deepseek-ai/DeepSeek-V4-Flash-0731 evaluated semantic equivalence. Reviewed tracks cover 5,631 candidate pairs before deduplication. Fact-review protocol `fda39f491045f166052c1bec2eeaaf63a54e83c6a5ea22896d65aaffae088e41`. Each prediction and reference can count toward at most one match. A semantic match alone does not verify the supporting passage.

[Scores](scores.csv) · [Per-paper counts](per_paper.csv) · [Categories](category_scores.csv) · [Blind gene discovery](gene_discovery.csv)

## Output limits on the same 24 papers

Would a larger allowance help a model finish its response? Five models ran on the same 24 papers at both limits. Each pair below reads from **2,048 → 4,096 output tokens per call**. Counts pool all 329 reference facts, including those on papers without usable output. Change is the difference in reviewed F1 in percentage points, computed before rounding.

All five models had fewer parse errors and higher reviewed F1 on B at 4,096. Kimi had the largest difference on B, with 19 → 5 parse errors and 4.53% → 22.40% reviewed F1. A1 showed mixed results. GLM-5.3 had zero A1 limit hits at both settings and its reviewed F1 fell from 18.74% to 15.14%.

| Model ID | Method | Exact F1 | Reviewed F1 | Change (pp) | Parse errors | Limit hits |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| GLM-5.3-Flash | B | 14.32% → 13.72% | 18.94% → 20.94% | +2.00 | 9 → 0 | 9 → 0 |
| DeepSeek-V4.1-Flash-1017 | B | 12.76% → 13.64% | 17.70% → 20.83% | +3.14 | 3 → 0 | 3 → 0 |
| GLM-5.3 | B | 10.31% → 18.66% | 11.86% → 24.34% | +12.49 | 15 → 3 | 12 → 3 |
| gemma-4-31B-it | B | 11.52% → 12.52% | 16.87% → 18.42% | +1.54 | 3 → 0 | 3 → 0 |
| Kimi-K3.1-Pro | B | 3.97% → 19.14% | 4.53% → 22.40% | +17.87 | 19 → 5 | 19 → 5 |
| GLM-5.3-Flash | A1 | 13.11% → 15.17% | 19.67% → 24.35% | +4.68 | 1 → 0 | 1 → 0 |
| DeepSeek-V4.1-Flash-1017 | A1 | 14.25% → 13.65% | 20.73% → 21.75% | +1.01 | 0 → 0 | 0 → 0 |
| GLM-5.3 | A1 | 14.52% → 11.47% | 18.74% → 15.14% | -3.60 | 8 → 6 | 0 → 0 |
| gemma-4-31B-it | A1 | 11.49% → 10.97% | 18.72% → 18.14% | -0.58 | 0 → 0 | 0 → 0 |
| Kimi-K3.1-Pro | A1 | 11.56% → 19.23% | 13.07% → 22.22% | +9.16 | 9 → 1 | 11 → 1 |
| GLM-5.3-Flash | A2 | 15.01% → 15.32% | 21.10% → 21.77% | +0.68 | 0 → 0 | 0 → 0 |
| DeepSeek-V4.1-Flash-1017 | A2 | 13.16% → 14.80% | 19.96% → 21.99% | +2.03 | 0 → 0 | 0 → 0 |
| GLM-5.3 | A2 | 13.41% → 16.05% | 19.92% → 21.40% | +1.48 | 3 → 1 | 0 → 0 |
| gemma-4-31B-it | A2 | 11.16% → 12.01% | 18.18% → 18.63% | +0.45 | 0 → 0 | 0 → 0 |
| Kimi-K3.1-Pro | A2 | 19.05% → 21.05% | 22.94% → 25.51% | +2.56 | 3 → 0 | 3 → 0 |

The two rightmost columns count papers and may overlap. For A2, each gene receives its own limit and any affected call flags the paper once. All methods use the same paper records, with the same prompt across limits within each method. Both evaluations use the same v2 matching policy, judge and fact protocol. Requests were made at different times, so sampling and model serving can also contribute to changes. A limit hit alone cannot establish that text was lost.

[Open in the workbench](../../../docs/WORKBENCH.md#compare-output-limits-across-papers) · [Paired scores](completion_limits.json) · [Per-paper counts and run IDs](completion_limits_per_paper.csv) · [Table fingerprints](comparison_manifest.json)
