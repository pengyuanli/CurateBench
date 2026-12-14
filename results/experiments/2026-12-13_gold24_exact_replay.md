# Gold24 · Offline evaluation replay

**13 December 2026** · Task 1 · 24 Gold papers · 8 models · 3 extraction tracks

We replayed the [November study](task1_multimodel_gold24_20261117/three-track/README.md) from its saved extractions using `exact_first_all_pairs_v2`. All **576 paper-level exact results** and all **120 aggregate exact rows** matched the historical tables field for field. This verifies that the new matching code reproduces deterministic scores on these inputs.

## Exact fact F1

Each model’s F1 pools TP, FP and FN across the same 24 papers and 329 reference facts. B receives the article, A1 receives the article and a list of genes, and A2 receives the article once per target gene. The last row weights the eight models equally.

| Extractor | B | A1 | A2 |
|---|---:|---:|---:|
| Qwen3.5-2B | 1.96% | 1.49% | 2.48% |
| GPT-6.2-Sol | 16.06% | 20.41% | 21.44% |
| GLM-5.3 Flash | 14.32% | 13.11% | 15.01% |
| DeepSeek V4.1 Flash | 12.76% | 14.25% | 13.16% |
| GLM-5.3 | 10.31% | 14.52% | 13.41% |
| Kimi K3.1 Pro | 3.97% | 11.56% | 19.05% |
| Gemma 4 31B IT | 11.52% | 11.49% | 11.16% |
| Qwen3.6-35B-A3B | 9.11% | 11.99% | 12.73% |
| **Mean** | **10.00%** | **12.35%** | **13.56%** |

A2 used 47 model calls per extractor across the 24 papers. A1 and B each used 24. Kimi hit the 2,048-token completion limit on 19 blind extractions and GLM-5.3 Flash on nine. That leaves five and 15 parseable blind outputs respectively. A controlled follow-up can hold papers, prompts and decoding settings fixed and change only the completion budget. Report parseability, cap hits and all-paper F1 together.

## Semantic review status

The historical judge saw 1,926 candidate pairs under `top_one_v1`. The v2 evaluator reserves exact matches first, then emits every remaining same-gene, same-category pairing. It produced **5,631** candidate pairs. This replay stopped before model review. The [historical reviewed scores](task1_multimodel_gold24_20261117/three-track/scores.csv) remain specific to v1.

## Reproduce the check

[Restore the private study archive](../../data/README.md#restore-the-gold24-study) and follow the [offline replay instructions](../../docs/PIPELINE.md#replay-a-saved-comparison). The driver validates extraction fingerprints, selected PMIDs and prediction statements for both cohorts. Compare each output table to the rows with `stage=exact` in the published [paper-level table](task1_multimodel_gold24_20261117/three-track/per_paper.csv) and [aggregate table](task1_multimodel_gold24_20261117/three-track/scores.csv). Use `cohort=pooled` and `scope=all` for the table above.

[Original run plan](task1_multimodel_gold24_20261117/three-track/run_plan.json) · [760-call audit](task1_multimodel_gold24_20261117/three-track/call_audit.csv) · [Replay implementation](../../curatebench/replay_evaluations.py)
