# Reproducible data and inference pipeline

The pipeline deliberately stops before evaluation. It has two stages:

1. prepare one deterministic, normalized dataset from Alliance annotations and
   BioC papers;
2. run any Hugging Face model against that frozen dataset using a shared,
   versioned prompt contract and immutable experiment records.

## 1. Prepare the data

Run from the repository root:

```bash
source .venv/bin/activate
python -m curatebench.data_pipeline --output-dir prepared_data
```

The default build reads the five root-level annotation files and
`pmc_papers_selected/`. It writes:

```text
prepared_data/
├── papers.jsonl
├── gold.json
├── balanced.json
├── generated_gold.json
├── generated_balanced.json
└── manifest.json
```

`papers.jsonl` contains one stable record per PMID: cleaned sections, targeted
gene candidates, raw annotation counts, and deduplicated canonical facts. Facts
are reconstructed from structured gene/ontology metadata rather than trusting
the pre-rendered annotation sentence. Raw source files are never modified.

By default, `gold.json` and `balanced.json` preserve the professor-provided
frozen benchmark manifests (468 and 812 papers). The threshold-generated lists
are saved separately, and their differences are recorded in `manifest.json`.
Use `--regenerate-selections` only when intentionally defining a new benchmark
version.

Useful development commands:

```bash
# Three-paper smoke build
python -m curatebench.data_pipeline \
  --output-dir /tmp/curatebench-smoke \
  --limit 3

# Also write the large legacy dictionary format used by the original notebooks
python -m curatebench.data_pipeline \
  --output-dir prepared_data \
  --write-legacy-json
```

## 2. Install local Hugging Face inference dependencies

The base notebook environment and model-inference environment are separated so
large PyTorch packages are optional:

```bash
source .venv/bin/activate
python -m pip install -r requirements-inference.txt
```

Qwen3.5 currently requires the latest Transformers code, which is why the
inference requirements install Transformers from its main branch.

### Llama access

`meta-llama/Llama-3.2-1B` is gated. In a browser, open its Hugging Face page,
accept the Llama 3.2 license/request access, and then authenticate locally:

```bash
hf auth login
hf auth whoami
```

Do not place a Hugging Face token in source code or commit it to Git.

## 3. Shared Task 1 contract

All models use `curatebench/prompts.py`, which reproduces the category
definitions and statement templates in the project slides and the original
GPT/Claude notebooks. The contract fixes:

- all seven output properties and the JSON structure;
- GO Biological Process and Molecular Function statement templates;
- physical-interaction, pathway, modifier, tissue-expression, cellular-location,
  and disease templates;
- GO, Disease Ontology, and WormBase Anatomy terminology requirements; and
- verbatim evidence requirements.

The prompt has a human-readable version and a SHA-256 contract hash. Both are
stored with every run. Provider-specific code may change model loading or chat
formatting, but must not redefine this task contract.

## 4. Preview without downloading a model

Always inspect a prompt first:

```bash
python -m curatebench.hf_inference \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --limit 1 \
  --dry-run
```

The dry run reads the prepared dataset and prints the first prompt, but does not
load or download model weights.

## 5. Run one-paper smoke inference

On Apple Silicon, enable CPU fallback for any unsupported MPS operation:

```bash
export PYTORCH_ENABLE_MPS_FALLBACK=1
```

Qwen3.5-2B:

```bash
python -m curatebench.hf_inference \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --device mps \
  --test A \
  --temperature 0.7 \
  --top-p 0.8 \
  --top-k 20 \
  --experiment-name qwen35-professor-prompt-pilot \
  --notes "One-paper validation of the professor-aligned Task 1 contract." \
  --limit 1
```

Qwen3.5-2B can enter repetitive generation loops. The sampling settings above,
together with the runner's fixed default seed, are recorded in each paper's
metadata file. `--no-repeat-ngram-size` is available for explicit decoding
ablations, but is not recommended for the official run: an anchor test showed
that the constraint could trade exact repetition for malformed text and JSON.

Llama-3.2-1B:

```bash
python -m curatebench.hf_inference \
  --model meta-llama/Llama-3.2-1B \
  --model-kind causal \
  --device mps \
  --test A \
  --limit 1
```

The exact Llama URL supplied for this project is the base model, not the Instruct
checkpoint. The runner therefore falls back to a plain `System/User/Assistant`
prompt when no chat template is available. If the intended checkpoint is later
confirmed to be `meta-llama/Llama-3.2-1B-Instruct`, only the `--model` value must
change.

First use downloads model weights into the Hugging Face cache. Later runs reuse
that cache. The runner refuses to silently truncate a paper: if a rendered
prompt exceeds `--max-input-tokens`, the failed attempt and exact prompt are
recorded. Raise the limit or intentionally restrict the paper sections:

```bash
python -m curatebench.hf_inference \
  --model meta-llama/Llama-3.2-1B \
  --model-kind causal \
  --device mps \
  --section-mode results_methods \
  --limit 1
```

## 6. Experiment provenance

Every non-dry run gets a unique immutable run directory. For every attempted
PMID the runner saves:

- the exact system/user prompt transcript and its SHA-256 hash;
- the untouched raw model response;
- the normalized parsed response;
- separate JSON, schema, target-gene, statement-template, and verbatim-evidence
  checks, plus per-category fact counts;
- token counts, timing, device, dtype, decoding parameters, and seed; and
- success, invalid-output, or runtime-failure status.

The run manifest additionally records the dataset and selection hashes, exact
selected PMIDs, prompt version and contract hash, requested and resolved model
revision, software/platform versions, Git commit and dirty status, timestamps,
experiment name, notes, and per-file hashes of the runnable Python package.
Invalid model responses are research results: they are preserved and counted
rather than silently repaired or discarded. A resumed run is pinned to the
model revision resolved by its first invocation.

Before a new official experiment, commit the code so the manifest records a
clean Git state. Use `--experiment-name` for a short label and `--notes` for the
hypothesis or reason for the run.

## 7. Resume and scale

The safe default is one paper. Use a small batch next:

```bash
python -m curatebench.hf_inference \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --device mps \
  --temperature 0.7 \
  --top-p 0.8 \
  --top-k 20 \
  --experiment-name qwen35-gold10-pilot \
  --notes "Measure format compliance and extraction quality on ten Gold papers." \
  --limit 10
```

Each invocation creates a new experiment, even for the same PMID, so prompt or
decoding changes never overwrite the historical record. To resume an interrupted
run, reuse its ID explicitly:

```bash
python -m curatebench.hf_inference \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --device mps \
  --temperature 0.7 \
  --top-p 0.8 \
  --top-k 20 \
  --run-id <existing-run-id> \
  --resume \
  --limit 10
```

Papers already present in that run are skipped. `--overwrite` reruns them only
inside the same resumed run; the earlier raw response in that run would then be
replaced, so prefer a new run for prompt or parameter comparisons. After
inspecting the ten-paper pilot, use `--limit 0` for the complete selected set.

For the current 468-paper Gold set, an exact tokenizer preflight found a maximum
rendered input length of 48,859 tokens. The longest record completed a local MPS
hardware smoke test without an out-of-memory error, so the full Qwen run should
use an explicit 50,000-token input ceiling:

```bash
caffeinate -i env \
  PYTORCH_ENABLE_MPS_FALLBACK=1 \
  HF_HUB_OFFLINE=1 \
  TRANSFORMERS_OFFLINE=1 \
  .venv/bin/python -m curatebench.hf_inference \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --device mps \
  --test A \
  --max-input-tokens 50000 \
  --max-new-tokens 2048 \
  --temperature 0.7 \
  --top-p 0.8 \
  --top-k 20 \
  --experiment-name qwen35-v1.1-gold468-mps \
  --notes "Official Qwen3.5-2B Task 1 Gold run with the frozen v1.1 contract." \
  --limit 0
```

The 2,048-token output ceiling is a deliberate resource-bounded baseline. Some
multi-gene papers may reach it; this is recorded as `hit_output_token_limit`
rather than hidden. Raising it to 4,096 may improve completion on long outputs,
but substantially increases worst-case runtime and does not itself fix repetitive
generation. The runner prints `run_id` and `run_dir` before model loading. If the
process stops, rerun the same configuration with `--run-id <printed-run-id>
--resume`.

Each model receives the same prepared records and prompt builder. Changing model
families only requires changing `--model` and, when necessary, `--model-kind`.

The benchmark's open, targeted-all-gene, and targeted-per-gene conditions are
defined separately in [`EXPERIMENT_TRACKS.md`](EXPERIMENT_TRACKS.md). Results
from these tracks must not be combined without preserving the test label.

## 8. Evaluate a tracked run

Run deterministic Task 1 scoring, evidence-location checks, and export the
provider-neutral LLM-judge bundle with:

```bash
python curatebench_evaluation.py tracked \
  --run-dir local_outputs/<model-slug>/runs/<run-id> \
  --ground-truth prepared_data/papers.jsonl \
  --output-dir evaluation_outputs/<run-id>
```

The evaluator reports run validity separately from fact accuracy. Only the five
categories represented in the supplied Alliance ground truth contribute to
Task 1 precision/recall; interactions, pathways, and modifiers are retained for
audit and evidence evaluation but labelled unscored. Exact deterministic and
future judge-adjusted metrics must be reported separately.

The tracked evaluator also saves `evaluation_state.json`, so judge decisions
can be applied without rerunning inference or reconstructing CSV types.

### Run an LLM judge

The judge runner supports a resumable local Hugging Face backend and the OpenAI
Responses API. For a small local wiring test:

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
python -m curatebench.judge_runner \
  --bundle evaluation_outputs/<run-id>/judge_prompt_bundle.jsonl \
  --output-dir evaluation_outputs/<judge-run-id> \
  --backend hf \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --device mps \
  --task task1_fact_equivalence \
  --limit 3
```

Apply completed decisions with:

```bash
python curatebench_evaluation.py apply-judge \
  --evaluation-dir evaluation_outputs/<run-id> \
  --decisions evaluation_outputs/<judge-run-id>/decisions.jsonl \
  --output-dir evaluation_outputs/<judge-run-id>/applied
```

A self-judge run is only a plumbing test. Benchmark metrics require an
independent judge model/version, a frozen semantic-equivalence policy, and a
small human-audited calibration sample. The current evidence requests diagnose
evidence attached to Task 1 predictions; the slides' formal curated-fact Task 2
remains a separate experiment.

## Output layout

```text
local_outputs/<model-slug>/
├── runs/<run-id>/
│   ├── manifest.json
│   ├── summary.json
│   ├── prompts/<PMID>.txt
│   ├── raw/<PMID>.txt
│   ├── parsed/<PMID>.json
│   ├── metadata/<PMID>.json
│   └── errors.jsonl
├── test_A_targeted/<PMID>.json          # latest/evaluator view
├── _raw/test_A_targeted/<PMID>.txt      # latest raw response
├── _metadata/test_A_targeted/<PMID>.json # latest validation and provenance
├── run_history.jsonl
└── errors.jsonl
```

The parsed `<PMID>.json` retains the same `{model: response}` layout used by the
original GPT and Claude notebooks. The top-level latest view makes downstream
evaluation convenient; the immutable `runs/<run-id>/` tree is the authoritative
research record. On the first tracked run, older pre-tracking outputs are copied
to `runs/legacy-unversioned/` so the existing Qwen pilot is not lost.
