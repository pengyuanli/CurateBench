# Task 1 · Gene hints and output limits on 24 papers

[All results](../../README.md) · [1. Gene hints](#gene-hints-across-eight-models) · [2. Output limits](#output-limits-on-the-same-24-papers) · [3. Larger sample](../2026-12-14_gold40_core.md)

Both comparisons use **24 papers and 329 curated facts**. The main tables show **judge-reviewed fact F1** across all annotated genes. F1 balances precision and recall. The judge checks equivalent wording. Evidence support is assessed separately.

## Gene hints across eight models

**Question 1.** Does supplying gene names help, and does it help to ask about one gene at a time?

**Predictions recorded (UTC)** · 2026-10-17 and 2026-11-17 to 2026-11-18<br>
**Fact review** · 2026-12-14 UTC · `deepseek-ai/DeepSeek-V4-Flash-0731` · v2 matching

| Method | Input beyond the paper | Calls per model |
|---|---|---:|
| B · Blind | None. The model identifies the genes. | 24 |
| A1 · Gene list | All target genes together | 24 |
| A2 · Per gene | One target per call, with results merged by paper | 47 |

The gene lists come from titles and abstracts. Each model sees the same papers and uses the same scoring rules across methods. Seven models had a 2,048-token limit per call. The Codex CLI managed generation for GPT-6.2-Sol without recording a numeric limit.

**Read across a row** to compare methods for one model. Bold marks the highest score in that row.

| Model | B · Blind | A1 · Gene list | A2 · Per gene |
|---|---:|---:|---:|
| Qwen3.5-2B | 5.88% | 5.46% | **8.28%** |
| GPT-6.2-Sol (Codex) | 20.08% | 22.63% | **25.31%** |
| GLM-5.3 Flash | 18.94% | 19.67% | **21.10%** |
| DeepSeek V4.1 Flash | 17.70% | **20.73%** | 19.96% |
| GLM-5.3 | 11.86% | 18.74% | **19.92%** |
| Kimi K3.1 Pro | 4.53% | 13.07% | **22.94%** |
| Gemma 4 31B IT | 16.87% | **18.72%** | 18.18% |
| Qwen3.6-35B-A3B | 16.49% | **19.34%** | 19.27% |
| **Mean** | 14.04% | 17.30% | 19.37% |

**Finding.** A2 led for five models, and A1 led for three. A2 used nearly twice as many calls as A1. With a fixed limit per call, this also gives A2 more total output capacity on papers with multiple targets.

<details>
<summary>Exact F1, reviewed precision and recall, and output quality for all 24 model and method combinations</summary>

### Fact scores across all annotated genes

Exact F1 uses normalized matches before judge review. Usable, parse errors and limit hits count papers. An A2 paper can yield usable facts from one call and a parse error from another. A dash means the measurement was unavailable.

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

Mean exact F1 was 10.00% for B, 12.35% for A1 and 13.56% for A2.

</details>

<details>
<summary>A1 vs A2 on the 243 facts about supplied genes only</summary>

### Supplied genes only

This narrower comparison keeps the same supplied genes for A1 and A2. Predictions outside the list count as false positives. The main table uses all 329 facts.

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

</details>

[Scores](scores.csv) · [Per-paper counts](per_paper.csv) · [Categories](category_scores.csv) · [Blind gene discovery](gene_discovery.csv)

## Output limits on the same 24 papers

**Question 2.** Does a higher output limit help a model finish the extraction?

**Predictions recorded (UTC)** · 2026-11-17 at 2,048 tokens and 2026-12-14 at 4,096 tokens<br>
**Fact review** · 2026-12-14 UTC · `deepseek-ai/DeepSeek-V4-Flash-0731` · v2 matching

Each cell shows reviewed F1 at **2,048 → 4,096 tokens per call**. Compare the two values inside a cell. Only the five models tested at both limits enter these means. Each pair uses the same model, paper, extraction method, prompt and judge protocol.

| Model | B · Blind | A1 · Gene list | A2 · Per gene |
|---|---:|---:|---:|
| GLM-5.3 Flash | 18.94% → 20.94% | 19.67% → 24.35% | 21.10% → 21.77% |
| DeepSeek V4.1 Flash | 17.70% → 20.83% | 20.73% → 21.75% | 19.96% → 21.99% |
| GLM-5.3 | 11.86% → 24.34% | 18.74% → 15.14% | 19.92% → 21.40% |
| Gemma 4 31B IT | 16.87% → 18.42% | 18.72% → 18.14% | 18.18% → 18.63% |
| Kimi K3.1 Pro | 4.53% → 22.40% | 13.07% → 22.22% | 22.94% → 25.51% |
| **Mean** | 13.98% → 21.39% | 18.19% → 20.32% | 20.42% → 21.86% |

**Finding.** On B, all five models had fewer parse errors and higher reviewed F1 at 4,096 tokens. Kimi had the largest increase, with parse errors falling from 19 papers to 5. A1 was mixed, with lower F1 for GLM-5.3 and Gemma. The runs took place at different times, so sampling and model serving can also affect the differences.

<details>
<summary>Exact F1, changes in percentage points, parse errors and limit hits for each pair</summary>

The change in reviewed F1 uses unrounded scores. The two rightmost columns count affected papers and may overlap. A2 applies the limit to each call and counts an affected paper once. A limit hit alone cannot establish that text was lost.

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

</details>

[Open in the workbench](../../../docs/WORKBENCH.md#compare-output-limits-across-papers) · [Paired scores](completion_limits.json) · [Per-paper counts and run IDs](completion_limits_per_paper.csv) · [Table fingerprints](comparison_manifest.json)

## Reading these results

We pool counts across papers for each model and method, then give each model equal weight in the mean. Unusable answers leave all reference facts as misses. The [matching policy](../../../docs/PIPELINE.md#annotation-state-and-fact-matching) reserves exact matches and sends remaining same-gene, same-category pairs to a shared judge. Each prediction and reference can count toward at most one match.

The eight-model comparison reuses the [November study](../task1_multimodel_gold24_20261117/three-track/README.md) predictions. It covers the same 24 papers. The [offline replay](../2026-12-13_gold24_exact_replay.md) reproduced all 576 paper-level exact scores. Both the matching policy and the judge differ from November, so changes in reviewed scores cannot be attributed to either factor alone.

<details>
<summary>Judge identity and matching audit</summary>

The shared reviewer evaluated 2,708 distinct cases across 5,631 candidate pairs. It received no extractor labels. The provider returned the checkpoint ID `deepseek/deepseek-v4-flash-0731`. The DeepSeek V4.1 extractor is from the same family. These judgments measure fact equivalence. Evidence support requires separate review. See the [study design](../../../docs/GOLD_STUDY.md) and [scoring implementation](../../../curatebench_evaluation.py).

The [candidate decisions](judge_decisions.jsonl) record 301 equivalent pairs. One-to-one assignment added 289 true positives across all model and track combinations. The other 12 pairs shared a prediction or reference already assigned to a match. The assignment counts reproduce the change in true positives for each paper, model and track.

Both comparisons use `exact_first_all_pairs_v2` with judge `deepseek-ai/DeepSeek-V4-Flash-0731`. The [manifest](comparison_manifest.json) records the fact-review protocol and hashes.

</details>
