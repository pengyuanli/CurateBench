# Results

This directory contains small, versioned summaries and reference values. Raw
per-paper model responses and generated evaluation tables remain in the ignored
output directories because a complete benchmark run can be large.

## Current files

- `professor_baselines.csv`: exploratory GPT results transcribed from the
  project slides and labelled with their source.
- `qwen35_2b_pilot_20260930.md`: meeting-ready report for the interrupted
  67-paper Qwen3.5-2B Task 1 pilot, including failure analysis and proposed
  controlled follow-up experiments.
- `qwen35_2b_evaluation_prototype_20261015.md`: deterministic Task 1 metrics,
  evidence diagnostics, slide-aligned judge schema, and outstanding evaluation
  decisions for the same pilot.
- `qwen35_2b_evaluation_summary_20261015.csv`: compact, versioned pre-judge
  metrics generated from that evaluation prototype.

## Evaluation outputs

Running `notebooks/Bench_Alliance_Evaluate_Tasks1_2_step3.ipynb` produces:

```text
evaluation_outputs/
├── fact_level.csv
├── evidence_level.csv
├── model_summary.csv
├── judge_requests.jsonl
└── judge_prompt_bundle.jsonl
```

After judge responses are saved to `judge_decisions.jsonl`, the notebook writes
judge-adjusted summaries under `evaluation_outputs/judged/`.

Every reported benchmark should record the model identifier/version, prompt,
decoding settings, evaluated PMID list, raw responses, judge model/version, and
evaluation date.
