# Results

This directory contains small, versioned summaries and reference values. Raw
per-paper model responses and generated evaluation tables remain in the ignored
output directories because a complete benchmark run can be large.

## Current files

- `professor_baselines.csv`: exploratory GPT results transcribed from the
  project slides and labelled with their source.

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
