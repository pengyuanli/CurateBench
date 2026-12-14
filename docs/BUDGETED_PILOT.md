# Task 1 pilot on eight Gold papers

This fixed subset is an intermediate reproducibility check between the
[two-paper pilot](../results/experiments/task1_two_paper_pilot_20261016/README.md)
and the 468-paper Gold benchmark. The
[selection](../data/selection/task1_gold8_budgeted_20261016.json),
[prepared records](../data/samples/task1_gold8_budgeted_20261016.jsonl), and
[export manifest](../data/samples/task1_gold8_budgeted_20261016.manifest.json)
are versioned together. There are eight PMIDs and 17 listed target genes.
The extraction prompt includes paper text and, for A1/A2, target gene names.
The evaluator reads the reference facts from the same prepared records.

To inspect the existing outputs, open the [paper review workbench](WORKBENCH.md)
or [saved experiment](../results/experiments/task1_gold8_budgeted_20261016/README.md).
The commands below generate a new experiment. Each run ID identifies one
set of inputs and settings. Use a fresh ID for a new configuration and carry
it through the inference and scoring commands.

| Condition | Input gene scope | Model calls |
| --- | --- | ---: |
| A1 | All listed targets, one call per paper | 8 |
| B | No supplied targets, one call per paper | 8 |
| A2 | One listed target per call, merged per paper | 17 |

Run A1, then B, then A2. A1 versus B is the targeted-versus-blind comparison;
A2 tests whether splitting the target list helps. All tracks use the same
paper records, Task 1 contract, model revision, and decoding settings. On the
local MPS setup, **one to two hours for inference is a rough budget, not a
guarantee**: paper lengths and generated-token counts vary. A1/B provide a
checkpoint if time runs out before A2. Scoring and especially semantic review
take additional time. Keep the Mac powered and monitor progress and disk use.

## Run inference

Run from the repository root after installing
[`requirements-inference.txt`](../requirements-inference.txt). The commands
below pin the same Qwen checkpoint as the two-paper pilot, while the requirements
file pins the tested Transformers implementation. If the weights are not cached,
remove `HF_HUB_OFFLINE` and `TRANSFORMERS_OFFLINE` before running; a download
may use several gigabytes. The explicit run IDs prevent output mixing, and
existing runs cannot be silently overwritten.

```bash
source .venv/bin/activate
export PYTORCH_ENABLE_MPS_FALLBACK=1
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

python -m curatebench.hf_inference \
  --dataset data/samples/task1_gold8_budgeted_20261016.jsonl \
  --selection data/selection/task1_gold8_budgeted_20261016.json \
  --model Qwen/Qwen3.5-2B \
  --revision 15852e8c16360a2fea060d615a32b45270f8a8fc \
  --model-kind multimodal --device mps --test A \
  --prompt-version task1-contract-v1.2 --section-mode full \
  --max-input-tokens 50000 --max-new-tokens 2048 \
  --temperature 0.2 --top-p 0.8 --top-k 20 --seed 42 \
  --run-id 20261017_qwen35_gold8_a1_v12 --limit 0

python -m curatebench.hf_inference \
  --dataset data/samples/task1_gold8_budgeted_20261016.jsonl \
  --selection data/selection/task1_gold8_budgeted_20261016.json \
  --model Qwen/Qwen3.5-2B \
  --revision 15852e8c16360a2fea060d615a32b45270f8a8fc \
  --model-kind multimodal --device mps --test B \
  --prompt-version task1-contract-v1.2 --section-mode full \
  --max-input-tokens 50000 --max-new-tokens 2048 \
  --temperature 0.2 --top-p 0.8 --top-k 20 --seed 42 \
  --run-id 20261017_qwen35_gold8_b_v12 --limit 0

python -m curatebench.per_gene_inference \
  --dataset data/samples/task1_gold8_budgeted_20261016.jsonl \
  --selection data/selection/task1_gold8_budgeted_20261016.json \
  --model Qwen/Qwen3.5-2B \
  --revision 15852e8c16360a2fea060d615a32b45270f8a8fc \
  --model-kind multimodal --device mps --test A \
  --prompt-version task1-contract-v1.2 --section-mode full \
  --max-input-tokens 50000 --max-new-tokens 2048 \
  --temperature 0.2 --top-p 0.8 --top-k 20 --seed 42 \
  --run-id 20261017_qwen35_gold8_a2_v12 --limit 0
```

The runners write manifests, exact prompts, raw responses, parsed JSON,
validation metadata, and timings under
`outputs/inference/Qwen_Qwen3.5-2B/runs/<run-id>/`. A2 also preserves each
gene call. Invalid and output-capped responses remain in the record; they
are not edited for scoring. `outputs/` is ignored by Git.

To resume an interrupted track, rerun **its identical command** with
`--resume` added. Keep the same run ID, sample, revision, prompt, and
generation flags. Completed PMIDs are skipped. Do not use `--overwrite`
for a new hypothesis; choose a new run ID instead.

## Score and compare

After each run, score it against those same eight prepared records:

```bash
python curatebench_evaluation.py tracked \
  --run-dir outputs/inference/Qwen_Qwen3.5-2B/runs/20261017_qwen35_gold8_a1_v12 \
  --ground-truth data/samples/task1_gold8_budgeted_20261016.jsonl \
  --output-dir outputs/evaluation/20261017_qwen35_gold8_a1_v12

python curatebench_evaluation.py tracked \
  --run-dir outputs/inference/Qwen_Qwen3.5-2B/runs/20261017_qwen35_gold8_b_v12 \
  --ground-truth data/samples/task1_gold8_budgeted_20261016.jsonl \
  --output-dir outputs/evaluation/20261017_qwen35_gold8_b_v12

python curatebench_evaluation.py tracked \
  --run-dir outputs/inference/Qwen_Qwen3.5-2B/runs/20261017_qwen35_gold8_a2_v12 \
  --ground-truth data/samples/task1_gold8_budgeted_20261016.jsonl \
  --output-dir outputs/evaluation/20261017_qwen35_gold8_a2_v12

python -m curatebench.compare_experiments \
  --a1-evaluation outputs/evaluation/20261017_qwen35_gold8_a1_v12 \
  --a2-evaluation outputs/evaluation/20261017_qwen35_gold8_a2_v12 \
  --b-evaluation outputs/evaluation/20261017_qwen35_gold8_b_v12 \
  --papers data/samples/task1_gold8_budgeted_20261016.jsonl \
  --output-dir outputs/evaluation/20261017_qwen35_gold8_exact_comparison
```

The comparison's `report.md`, `per_paper.csv`, and `category_scores.csv`
are **deterministic** results. The exact matcher compares normalized gene,
category, and term label—not full ontology-ID/relation identity. Report
format validity and output caps alongside precision, recall, and F1. If A2
has not completed, retain the A1/B evaluations; do not silently compare
different PMID sets as though they were the full three-track pilot.

The current evaluator uses `exact_first_all_pairs_v2`. Historical pilot
decisions belong to their original candidate list. For a new evaluation,
use its own `judge_requests.jsonl` queue and save each semantic verdict with
its reason. Follow the
[judge workflow](PIPELINE.md#run-an-llm-judge), then use `apply-judge` and
pass all three `--*-judged` paths to `compare_experiments`. Keep exact and
reviewed scores separate and record the judge model and review method.

For a shareable GitHub artifact, use
[`curatebench.publish_experiment`](../curatebench/publish_experiment.py) to
copy bounded run, evaluation, and comparison artifacts into a dated
`results/experiments/` directory. The local `outputs/` tree stays ignored.
Do not publish a report as complete until actual manifests, raw responses,
metrics, and any claimed review decisions exist.

## Run from notebooks or change model

The workflow is also available in
[`02_run_inference.ipynb`](../notebooks/02_run_inference.ipynb),
[`03_evaluate.ipynb`](../notebooks/03_evaluate.ipynb), and
[`04_compare.ipynb`](../notebooks/04_compare.ipynb). In notebook 02, point
`DATASET` and `SELECTION` to this sample, clear `PAPER_IDS`, set `LIMIT=0`,
and choose `TRACK` A1, B, then A2. Set `MODEL_REVISION` to the hash above,
`DEVICE="mps"`, and enable `RUN_INFERENCE` when ready. In notebooks 03/04,
set each run/evaluation path to its printed directory, change notebook 03's
`GROUND_TRUTH` and notebook 04's `THREE_PAPERS` (and `COMPARISON_PAPERS` if
using the A1/A2-only cell) to
`data/samples/task1_gold8_budgeted_20261016.jsonl`, and enable the relevant
action switch. Those switches default to `False`; the notebooks otherwise
default to the older two-paper sample.

For another Hugging Face model, keep the sample, prompt version, section
mode, and comparison design fixed; change `--model`, compatible
`--model-kind`, `--revision`, and `--device`. Record decoding changes as
new experiments. Use new run IDs, inspect a dry-run prompt, and test one real
paper before all eight.

## Run the same sample on Sail Research

Copy `.env.example` to `.env` if needed, then fill in `SAIL_API_KEY` in `.env`.
The runner reads it automatically. A `SAIL_API_KEY` already exported in the
shell takes precedence. `.env` is excluded by Git.

In [notebook 02](../notebooks/02_run_inference.ipynb), set `BACKEND = "sail"`
and `RUN_INFERENCE = True` to run the default one-paper A1 test. The runner
prints an evaluation directory you can open in notebook 03. To run all eight
papers with notebooks, set `PAPER_IDS = []` and `LIMIT = 0`, then run each track.
Alternatively, run the same entry point from the repository root:

```bash
source .venv/bin/activate
python -m curatebench.sail_inference --list-models
python -m curatebench.sail_inference --tracks A1 --paper-id 22822152 --execute
python -m curatebench.sail_inference --execute
```

The first extraction command makes one request. The second makes 33 requests
on the full eight-paper sample and uses a separate run ID. The default model
is `zai-org/GLM-5.3-Flash`. To run another model, add `--model` with its Sail
model ID. Repeat an identical command to resume an interrupted run.

Sail receives the archived system and user text in separate roles, with
temperature 0.2, top-p 0.8, and a maximum of 2,048 completion tokens. The CLI
requests `reasoning_effort=minimal` by default, the lowest setting Sail
accepts for GLM-5.3 Flash. For a model that rejects that option, use
`--reasoning-effort default` with a new `--label` and record the change.
`top_k` and `seed` remain unset for Sail. See the
[API support matrix](https://docs.sailresearch.com/support#chat-completions-api).

The command prints exact scores and writes the same review queue as a local
run. Its output path is printed after each track. A command without
`--execute` previews the request count and requires no key.
