# Experiment logs and results

This directory contains small, auditable summaries. Large checkpoints, raw
predictions, and trainer logs live under the ignored `artifacts/` directory or
external experiment storage.

## Current files

- `professor_baselines.csv`: exploratory GPT results transcribed from the project
  slides and explicitly labelled by source.
- `experiment_status.csv`: registry for Qwen, Granite, and planned model families.

## Required evidence for a completed training run

A row may be marked `completed` only after the following are available:

1. exact base-model identifier and revision;
2. training configuration and random seed;
3. train/validation/test dataset manifest with PMID-level splitting;
4. hardware, runtime, optimizer steps, and effective batch size;
5. training and validation loss from `trainer_state.json`/`metrics.json`;
6. saved LoRA adapter or an external checkpoint link;
7. raw held-out predictions and baseline-versus-SFT evaluation output.

Recommended committed summary layout:

```text
results/<experiment-name>/
├── run_metadata.json
├── metrics.json
├── model_summary.csv
└── README.md
```

