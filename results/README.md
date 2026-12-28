# Task 1 results

We compare facts extracted from each paper with curated gene annotations. We test **B** (no gene list supplied), **A1** (all target genes in one call) and **A2** (one call per target gene, merged by paper). A1 and A2 receive the same gene names from the title or abstract.

## Choose a report

**Fact judge for reports 1–3** · `deepseek-ai/DeepSeek-V4-Flash-0731` · **Review completed** 2026-12-14 UTC · **Methods** B, A1 and A2. Each linked table names the extraction models. Dates below refer to when the predictions were recorded.

| Report | Papers · models | What changes | What stays the same |
|---|---|---|---|
| [1. Gene hints](experiments/task1_gold24_reviewed_v2_20261214/README.md) · Oct–Nov 2026 | 24 · 8 | B, A1 or A2 for each model | Papers, 329 reference facts and scoring rules |
| [2. Output limits](experiments/task1_gold24_reviewed_v2_20261214/README.md#output-limits-on-the-same-24-papers) · Nov–Dec 2026 | 24 · 5 | 2,048 or 4,096 tokens per call | Same model, paper, method, prompt and scoring rules within each pair |
| [3. Larger sample](experiments/2026-12-14_gold40_core.md) · Dec 2026 | 40 · 5 | Repeat the method comparison with 16 more papers | The five models and 4,096-token setting from report 2 |

**Read across a row** to compare extraction methods. **Compare only the two rows of report 2** to study output limits. Report 3 reuses the 24 papers and their 4,096-token predictions from report 2. It is a cumulative result.

### Mean judge-reviewed fact F1

| Report | B · Blind | A1 · Gene list | A2 · Per gene |
|---|---:|---:|---:|
| 1. Gene hints · 8 models | 14.04% | 17.30% | 19.37% |
| 2. Output limit · 5 models · 2,048 | 13.98% | 18.19% | 20.42% |
| 2. Output limit · 5 models · 4,096 | 21.39% | 20.32% | 21.86% |
| 3. Larger sample · 5 models | 20.41% | 20.56% | 22.08% |

- **Exact** matches a normalized gene, category and term. **Reviewed** adds equivalent wording accepted by the judge. Each prediction and reference can match at most once. Evidence support is a separate question.
- **Fact F1** balances precision and recall. We pool counts across all annotated genes and papers for each model, then average the model F1 scores equally. Unusable responses leave the reference facts in the denominator. Higher is better.
- **Target-only** tables answer a narrower question about the supplied genes. Compare A1 and A2 within those tables. Use the all-gene tables above for comparisons with B.

[Scoring rules](../docs/PIPELINE.md#annotation-state-and-fact-matching) · [Extraction methods](../docs/EXPERIMENT_TRACKS.md) · [Compare in the workbench](../docs/WORKBENCH.md#compare-output-limits-across-papers) · [Notebook 04](../notebooks/04_compare.ipynb)

## Scoring history

The November and December reviews use the **same eight models and saved predictions** on 24 papers. The [offline replay](experiments/2026-12-13_gold24_exact_replay.md) reproduced all 576 paper-level exact scores. The judge changed from GPT-6.2-Astra to DeepSeek V4 Flash 0731 and the matching policy changed too. Differences between reviews cannot measure model improvement.

| Scoring stage · mean fact F1 | B | A1 | A2 |
|---|---:|---:|---:|
| [Exact](experiments/2026-12-13_gold24_exact_replay.md) | 10.00% | 12.35% | 13.56% |
| [November review · top_one_v1](experiments/task1_multimodel_gold24_20261117/three-track/README.md) | 12.70% | 16.08% | 17.68% |
| [December review · exact_first_all_pairs_v2](experiments/task1_gold24_reviewed_v2_20261214/README.md) | 14.04% | 17.30% | 19.37% |

All three current comparisons use the December policy. It reserves exact matches and reviews all remaining candidate pairs that share a gene and category.

## Recorded experiments

The November 2026 pilots used GPT-6.2-Astra for semantic review. The two October 2026 pilots used Qwen3.5-2B for extraction and recorded in-session Codex decisions. The early diagnostics below include exact-only runs.

| Purpose | Sample and methods | Report and data |
|---|---|---|
| Compare five models and inspect evidence | 24 papers for A1, 8 for all three methods | [November pilot](experiments/task1_multimodel_gold24_20261117/README.md) · [Scores](experiments/task1_multimodel_gold24_20261117/scores.csv) · [Per paper](experiments/task1_multimodel_gold24_20261117/per_paper.csv) |
| Compare Codex and Qwen | 8 papers · B, A1, A2 | [Exact and reviewed](experiments/task1_codex_vs_qwen_20261117/README.md) · [Scores](experiments/task1_codex_vs_qwen_20261117/scores.csv) · [Per paper](experiments/task1_codex_vs_qwen_20261117/per_paper.csv) |
| Trace a Qwen prediction from prompt to verdict | 8 papers · B, A1, A2 | [Pilot and files](experiments/task1_gold8_budgeted_20261016/README.md) · [Exact](experiments/task1_gold8_budgeted_20261016/bundle/comparison/exact/report.md) · [Reviewed](experiments/task1_gold8_budgeted_20261016/bundle/comparison/report.md) |
| Check the full workflow on a small sample | 2 papers · B, A1, A2 | [Pilot and files](experiments/task1_two_paper_pilot_20261016/README.md) · [Exact](experiments/task1_two_paper_pilot_20261016/bundle/comparison/exact/report.md) · [Reviewed](experiments/task1_two_paper_pilot_20261016/bundle/comparison/report.md) |

<details>
<summary>Early Qwen diagnostics and historical slide examples</summary>

- **September pilot** · 67 papers attempted. [Failures](experiments/2026-09-30_qwen35-2b_pilot.md) · [Exact evaluation](experiments/2026-10-15_qwen35-2b_evaluation.md) · [CSV](experiments/2026-10-15_qwen35-2b_evaluation.csv)
- **First A1/A2 test** · PMID 12847081. [Comparison](experiments/2026-10-15_qwen35-2b_a1-vs-a2_pmid12847081.md) · [CSV](experiments/2026-10-15_qwen35-2b_a1-vs-a2_pmid12847081.csv)
- **Prompt and decoding checks** · [October audit](experiments/2026-10-16_qwen35_task1_audit.md) · [CSV](experiments/2026-10-16_qwen35_task1_audit.csv)
- **Slide examples** · [GPT reference values](baselines/slide-reference.csv) use a different sample and protocol. Keep these separate from the comparisons above.

</details>

## Reproduce a comparison

Use [Notebook 03](../notebooks/03_evaluate.ipynb) for matching and judge review, then [Notebook 04](../notebooks/04_compare.ipynb) for comparison. The two- and eight-paper pilots include prompts, responses and decisions. A full replay of the original 24-paper runs requires the [study archive](../data/README.md#restore-the-gold24-study) and [run plan](experiments/task1_multimodel_gold24_20261117/three-track/run_plan.json).

Full runs stay in the Git-ignored `outputs/` directory. The [pipeline guide](../docs/PIPELINE.md) describes generated files. The [Gold study guide](../docs/GOLD_STUDY.md) covers larger batches and local reports.

## Add a study

Start each report with the extraction dates, paper and reference counts, methods run, model names and output limits. Record the review date, judge ID and matching policy separately. Mark exact-only results explicitly. Give each model a row, use B, A1 and A2 as columns and mark untested methods with a dash. Link the score tables and identify any papers or predictions reused from earlier studies.
