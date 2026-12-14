# Research notebooks

Use the numbered notebooks for batch experiments. They call the same Python
modules as the command-line workflow. For one paper at a time, the
[review workbench](../docs/WORKBENCH.md) shows the source text, predictions
and judge decisions together.

| Notebook | Purpose | Optional operation |
| --- | --- | --- |
| [01_prepare_data.ipynb](01_prepare_data.ipynb) | Inspect frozen selections, sample annotations, and normalized facts | Export the current workbench annotations, rebuild `data/prepared/` or export a selected sample |
| [02_run_inference.ipynb](02_run_inference.ipynb) | Preview the shared prompt and inspect tracked model runs | Run A1, A2, or B with a configured Chat Completions model, Hugging Face, Sail, or Codex |
| [03_evaluate.ipynb](03_evaluate.ipynb) | Read evaluation tables and judge-request counts | Evaluate a run or run a shared semantic review |
| [04_compare.ipynb](04_compare.ipynb) | Display recorded experiments and A1/A2 or A1/A2/B comparisons | Compare tracks or models on shared PMIDs |

## First session

Run all four notebooks in order with the default switches set to `False`.
Notebook 03 shows the archived Gold8 exact and reviewed counts. Notebook 04
shows the November Gold24 F1 comparison. Use `SHOW_ALL_LOCAL` in 03 to see
other saved runs and `SHOW_ARCHIVED_TABLES` in 04 to inspect earlier pilots.
Model execution, data rebuilds and writes to experiment directories are opt-in.

Start in the repository root with Python 3.11 or newer. Create the environment
once, then activate it each time you start Jupyter.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m jupyter lab
```

Select the same environment as the notebook kernel. The numbered notebooks
locate the repository root automatically when opened from `notebooks/`.

## Use papers from the workbench

1. In [notebook 01](01_prepare_data.ipynb), run the setup cell, then set `WORKBENCH_PMIDS` in the final cell to your list of paper IDs. Choose an unused `WORKBENCH_OUTPUT` directory and run the cell. It writes `papers.jsonl`, `selection.json` and a manifest recording the annotation revisions and file hashes. Pending annotations stay pending.
2. Copy the printed `INPUT_DIR` line into [notebook 02](02_run_inference.ipynb). Set the model and track. The preview uses the first selected paper. With `PAPER_IDS = []`, setting `LIMIT = 0` includes every paper in the selection.
3. Use this same `papers.jsonl` when rescoring in notebook 03 or comparing in notebook 04. If annotations change, export a fresh directory to keep earlier results reproducible.

## Start a new run

All backends accept the same `INPUT_DIR` from notebook 01. For existing files with different names, set `DATASET` and `SELECTION` directly. Leaving the input settings empty uses the sample below.

| Backend in notebook 02 | Paper inputs | Model settings |
|---|---|---|
| `chat` | [Gold8](../data/samples/task1_gold8_budgeted_20261016.jsonl) | [Connect your model](../docs/WORKBENCH.md#connect-your-own-model). Set `CHAT_MODEL` to a configured ID or leave it empty for the first model. Set `CHAT_LABEL` to repeat a run in a fresh directory. |
| `hf` | `DATASET` and `SELECTION`, defaulting to the [two-paper sample](../data/samples/task1_pilot_2papers_20261016.jsonl) | Install `requirements-inference.txt` and set `MODEL`, `MODEL_REVISION`, `MODEL_KIND` and `DEVICE` as needed |
| `sail` | [Gold8](../data/samples/task1_gold8_budgeted_20261016.jsonl) | Set `SAIL_MODEL`, `SAIL_TIER` and a unique `SAIL_LABEL` for a new configuration |
| `codex` | Same replay inputs as Sail | Sign in to the Codex CLI and set `CODEX_MODEL` and `CODEX_LABEL` |

For Sail, copy `.env.example` to `.env` if needed and fill in `SAIL_API_KEY`.
In notebook 02, choose `BACKEND = "sail"` and `SAIL_MODEL`, then enable
`RUN_INFERENCE`. Use `SAIL_TIER = "flex"` for Flex-only models such as
`Qwen/Qwen3.6-35B-A3B`. Batch IDs are saved locally for resuming retrieval
with the same label and settings.

Start with the default one-paper A1 selection. For the entire chosen sample,
clear `PAPER_IDS`, set `LIMIT = 0`, and run each desired track. The
[data guide](../data/README.md#share-the-inputs-for-an-experiment) covers the
24-paper selection and larger local datasets.

## Carry the run into evaluation

1. Copy the printed run directory into `RUN_DIR` in notebook 03 and use the
   **same paper JSONL** as `GROUND_TRUTH`. For a new evaluation, choose a
   fresh `EVALUATION_DIR` and enable `RUN_EVALUATION`. Chat, Sail and Codex already
   produce an evaluation directory that you can inspect directly.
2. For semantic review, choose the tasks, judge and output location in
   notebook 03. For your configured judge, use `JUDGE_BACKEND = "chat"` and
   enable `RUN_JUDGE`. The one-request preview uses `judge_preview_1/`. Set `JUDGE_LIMIT = None`
   for all cases, then enable `APPLY_DECISIONS` to write `<evaluation>/judged/`.
   For shared review across extractors, use `SHARED_BACKEND = "chat"` with
   `SHARED_REVIEW_DATASET` and the per-model evaluation directories on one track.
   Use a fresh output location when changing the judge.
3. In notebook 04, set `THREE_PAPERS` or `COMPARISON_PAPERS` to that same
   JSONL. Supply the corresponding evaluation paths and enable the comparison.
   A multi-model comparison takes a run plan with paths to local evaluations.

A1 supplies all target genes in one call; A2 supplies one target gene per call;
B supplies no target-gene list. Notebook 04 offers both a targeted A1/A2
comparison and a three-track comparison on common papers. For A1 versus B it
uses the same all-ground-truth denominator; A1 versus A2 uses target-gene
scope. See [experiment tracks](../docs/EXPERIMENT_TRACKS.md) and the
[pipeline guide](../docs/PIPELINE.md).

For a new scored experiment, Notebook 03 uses the exact-first fact matching
policy and records each reviewed candidate's source fingerprint. Notebook 04
writes the matched-model comparison to `report.md` alongside its CSV tables.
The [pipeline guide](../docs/PIPELINE.md#annotation-state-and-fact-matching)
describes pending annotations, confirmed empty references and historical replay.

## Historical workflows

The [reference notebooks](reference/README.md) preserve the earlier preparation,
GPT and Claude runs. The [legacy notebooks](legacy/README.md) document the
Ollama runner and initial evaluation wrapper.
