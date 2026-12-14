# Results

## Choose a report

- The [paired output-limit comparison](experiments/task1_gold24_reviewed_v2_20261214/README.md#output-limits-on-the-same-24-papers) covers five models, B, A1 and A2 at 2,048 and 4,096 tokens on the same 24 papers. See the [paired counts](experiments/task1_gold24_reviewed_v2_20261214/completion_limits_per_paper.csv) or [open the interactive report](../docs/WORKBENCH.md#compare-output-limits-across-papers).

- The [December Gold24 review](experiments/task1_gold24_reviewed_v2_20261214/README.md) applies the current matching policy to the same saved predictions from eight models. See the [expanded study guide](../docs/GOLD_STUDY.md) for the separate 4,096-token runs.
- The [December offline replay](experiments/2026-12-13_gold24_exact_replay.md)
  checks the 576 paper-level exact results against the current evaluator.
- The [24-paper Gold comparison](experiments/task1_multimodel_gold24_20261117/three-track/README.md)
  covers eight models across blind extraction (B), a supplied gene list (A1)
  and a separate call for each supplied gene (A2). Its
  [score table](experiments/task1_multimodel_gold24_20261117/three-track/scores.csv)
  labels the sample, track, scoring stage and reference scope. Select
  `cohort=pooled` and `scope=all` to compare all three tracks on the same
  24 papers. `exact` contains direct matches and `fact_reviewed` includes
  accepted semantic matches.
- The [eight-paper pilot](experiments/task1_gold8_budgeted_20261016/README.md)
  and [two-paper pilot](experiments/task1_two_paper_pilot_20261016/README.md)
  include prompts, raw and parsed responses, per-paper scores, and individual
  judge decisions. Open either in the [workbench](../docs/WORKBENCH.md) to
  inspect the evidence behind a score.

The November comparison used the historical `top_one_v1` matching policy.
New evaluations use `exact_first_all_pairs_v2`, which submits all remaining
same-gene, same-category candidate pairs after exact matching. Compare reviewed
scores within one policy. See [matching and review](../docs/PIPELINE.md#annotation-state-and-fact-matching).

Full generated runs live in the Git-ignored `outputs/` directory. To reproduce
the 24-paper comparison on another machine, see the
[study archive transfer guide](../data/README.md#restore-the-gold24-study)
and the [archived run plan](experiments/task1_multimodel_gold24_20261117/three-track/run_plan.json).

## Reference values

[`baselines/slide-reference.csv`](baselines/slide-reference.csv) preserves
exploratory GPT examples transcribed from the project slides. These are
reference examples, not scores on the same Qwen pilot subset.

## Recorded experiments

| Experiment | Report | Compact metrics |
|---|---|---|
| 2026-12-14 Gold24 semantic review under v2 | [Report](experiments/task1_gold24_reviewed_v2_20261214/README.md) | [Scores](experiments/task1_gold24_reviewed_v2_20261214/scores.csv) · [Decisions](experiments/task1_gold24_reviewed_v2_20261214/judge_decisions.jsonl) |
| 2026-11-17 Task 1 Gold three-track comparison | [Report and reproduction](experiments/task1_multimodel_gold24_20261117/three-track/README.md) | [Fact scores](experiments/task1_multimodel_gold24_20261117/three-track/scores.csv) · [Gene discovery](experiments/task1_multimodel_gold24_20261117/three-track/gene_discovery.csv) |
| 2026-11-17 five-model Task 1 Gold pilot | [Initial report](experiments/task1_multimodel_gold24_20261117/README.md) | [Scores](experiments/task1_multimodel_gold24_20261117/scores.csv) · [Per-paper scores](experiments/task1_multimodel_gold24_20261117/per_paper.csv) |
| 2026-11-17 Codex and Qwen on the same eight Gold papers | [Task 1 comparison](experiments/task1_codex_vs_qwen_20261117/README.md) | [Scores](experiments/task1_codex_vs_qwen_20261117/scores.csv) · [Per-paper scores](experiments/task1_codex_vs_qwen_20261117/per_paper.csv) |
| 2026-10-16 eight-paper Gold A1/A2/B Task 1 pilot with Codex-assisted semantic review | [Report and reproducibility guide](experiments/task1_gold8_budgeted_20261016/README.md) | [Exact](experiments/task1_gold8_budgeted_20261016/bundle/comparison/exact/report.md) · [Reviewed](experiments/task1_gold8_budgeted_20261016/bundle/comparison/report.md) |
| 2026-10-16 two-paper A1/A2/B Task 1 pilot with Codex-assisted semantic review | [Report and reproducibility guide](experiments/task1_two_paper_pilot_20261016/README.md) | [Exact](experiments/task1_two_paper_pilot_20261016/bundle/comparison/exact/report.md) · [Reviewed](experiments/task1_two_paper_pilot_20261016/bundle/comparison/report.md) |
| 2026-09-30 Qwen3.5-2B targeted pilot, 67 attempted papers | [Inference and failure analysis](experiments/2026-09-30_qwen35-2b_pilot.md) | See evaluation below |
| 2026-10-15 deterministic evaluation of that pilot | [Evaluation report](experiments/2026-10-15_qwen35-2b_evaluation.md) | [CSV](experiments/2026-10-15_qwen35-2b_evaluation.csv) |
| 2026-10-15 A1/A2 decomposition prototype, PMID 12847081 | [Controlled comparison](experiments/2026-10-15_qwen35-2b_a1-vs-a2_pmid12847081.md) | [CSV](experiments/2026-10-15_qwen35-2b_a1-vs-a2_pmid12847081.csv) |
| 2026-10-16 Task 1 pipeline audit and Qwen prompt/decoding diagnostics | [Audit and pilot notes](experiments/2026-10-16_qwen35_task1_audit.md) | [CSV](experiments/2026-10-16_qwen35_task1_audit.csv) |

The September and early October pilots report deterministic scores. The
two- and eight-paper pilots include a separately recorded Codex-assisted
review. Each report identifies its own sample within the 468-paper Gold set.
See [experiment tracks](../docs/EXPERIMENT_TRACKS.md) for scoring denominators.

## Generated evaluation artifacts

`python curatebench_evaluation.py tracked ...` writes to
`outputs/evaluation/<evaluation-id>/`:

```text
fact_level.csv             # Prediction/ground-truth matching
evidence_level.csv         # Evidence-location diagnostics
model_summary.csv          # Aggregated deterministic scores
run_quality.csv            # Format validity, token limits, cost
summary.json
evaluation_manifest.json
judge_requests.jsonl
judge_prompt_bundle.jsonl
evaluation_state.json
```

`python -m curatebench.judge_runner ...` saves judge responses, validated
decisions, failures, usage, and provenance. Recorded external review can use
the same decision schema. `python curatebench_evaluation.py apply-judge ...`
then writes judge-adjusted scores without rerunning extraction.

Use [`notebooks/03_evaluate.ipynb`](../notebooks/03_evaluate.ipynb) to inspect
evaluation and [`notebooks/04_compare.ipynb`](../notebooks/04_compare.ipynb)
to display the A1/A2 or A1/A2/B comparison. Preserve model/version, prompt,
decoding settings, PMID selection, source run, evaluation policy, judge identity,
and run date with every reported result.
