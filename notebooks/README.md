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

Open 01 through 04 in order and use **Run All** with the defaults. Each
notebook has its own settings. The examples use different paper sets and
require no API key, model downloads or full corpus.

| Notebook | Expected result on a fresh checkout |
|---|---|
| 01 | Selection sizes and normalized annotations. Missing local raw inputs are expected. |
| 02 | A prompt preview for one paper from the two-paper sample. Inference stays disabled. |
| 03 | Exact and reviewed counts for the archived eight-paper Qwen experiment. |
| 04 | Exact and reviewed F1 for eight models on 24 papers under the December v2 policy. |

For a new experiment, keep the **same paper JSONL, selected PMIDs and model settings** through 02–04. Pass the paths explicitly between notebooks. Use `SHOW_ALL_LOCAL` in 03 to inspect local evaluations and `SHOW_ARCHIVED_TABLES` in 04 for the November v1 results and other historical tables.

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

## Reproduce a comparison without a model

In [04 Compare](04_compare.ipynb), set `REPLAY_GOLD8 = True` in the A1/A2/B
comparison cell and use **Run All**. Keep the other execution switches off.
This recomputes the comparison from the saved Qwen outputs and historical
reviews shown in 03. Reset the switch before starting your own study.

The report at `outputs/evaluation/gold8_replay/report.md` should cover eight
shared PMIDs. Check it against the [published Gold8 report](../results/experiments/task1_gold8_budgeted_20261016/bundle/comparison/report.md).
Some responses failed format checks and still count toward the scores.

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

Start with `TRACK = "A1"` and `LIMIT = 1`. Check the preview before enabling
`RUN_INFERENCE`. Repeat 02 for `"A2"` and `"B"` to compare methods. Keep the
three run paths. For the entire chosen sample, clear `PAPER_IDS`, set
`LIMIT = 0`, and run each desired track. The
[data guide](../data/README.md#share-the-inputs-for-an-experiment) covers the
24-paper selection and larger local datasets.

## Carry the run into evaluation

1. Copy the printed run directory into `RUN_DIR` in notebook 03 and use the
   **same paper JSONL** as `GROUND_TRUTH`. For a new evaluation, choose a
   fresh `EVALUATION_DIR` and enable `RUN_EVALUATION`. Chat, Sail and Codex already
   produce an evaluation directory that you can inspect directly.
2. For semantic review, choose the tasks, judge and output location in
   notebook 03. For your configured judge, use `JUDGE_BACKEND = "chat"` and
   enable `RUN_JUDGE`. For Task 1 fact review alone, set
   `JUDGE_TASKS = ["task1_fact_equivalence"]`. The default task setting also
   checks evidence. The one-request preview uses `judge_preview_1/`. Set `JUDGE_LIMIT = None`
   for all cases, then enable `APPLY_DECISIONS` to write `<evaluation>/judged/`.
   For shared review across extractors, use `SHARED_BACKEND = "chat"` with
   `SHARED_REVIEW_DATASET` and the per-model evaluation directories on one track.
   Use a fresh output location when changing the judge.
3. In notebook 04, set `THREE_PAPERS` to the JSONL from 02. Fill in all three
   `THREE_*_EVALUATION` paths and set `RUN_THREE_TRACK = True`. Supply all three
   `THREE_*_JUDGED` paths for reviewed scores or leave all three empty for exact
   scores. For just A1 and A2, use `COMPARISON_PAPERS` and `RUN_COMPARISON`.
4. For multiple models, set `MODEL_COMPARISON_PLAN` and choose a fresh
   `MODEL_COMPARISON_OUTPUT` under `outputs/evaluation/`. Enable
   `RUN_MATCHED_MODELS` to write the tables and a copy of the plan. Reopen
   **More → Compare results → Study reports** to see the completed comparison.
   A single evaluated run is available under **Change result**.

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
