# Reproducible data and inference pipeline

The pipeline deliberately stops before evaluation. It has two stages:

1. prepare one deterministic, normalized dataset from Alliance annotations and
   BioC papers;
2. run any Hugging Face model against that frozen dataset using a shared prompt,
   parser, output schema, and resumable directory layout.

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

## 3. Preview without downloading a model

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

## 4. Run one-paper smoke inference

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
  --limit 1
```

Qwen3.5-2B can enter repetitive generation loops under greedy decoding. The
sampling settings above, together with the runner's fixed default seed, are the
verified local configuration. Generation parameters and the seed are written
to each paper's metadata file.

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
that cache. If unified memory is tight, reduce the input window or restrict the
paper sections:

```bash
python -m curatebench.hf_inference \
  --model meta-llama/Llama-3.2-1B \
  --model-kind causal \
  --device mps \
  --max-input-tokens 8192 \
  --section-mode results_methods \
  --limit 1
```

## 5. Resume and scale

The safe default is one paper. Use a small batch next:

```bash
python -m curatebench.hf_inference \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --device mps \
  --temperature 0.7 \
  --top-p 0.8 \
  --top-k 20 \
  --limit 10
```

Existing PMID outputs are skipped, so rerunning the same command resumes the
job. After inspecting the first ten outputs, use `--limit 0` for the complete
selected set. Use `--overwrite` only when intentionally replacing results.

Each model receives the same prepared records and prompt builder. Changing model
families only requires changing `--model` and, when necessary, `--model-kind`.

## Output layout

```text
local_outputs/<model-slug>/
├── test_A_targeted/<PMID>.json
├── _raw/test_A_targeted/<PMID>.txt
├── _metadata/test_A_targeted/<PMID>.json
├── run_history.jsonl
└── errors.jsonl
```

The parsed `<PMID>.json` retains the same `{model: response}` layout used by the
original GPT and Claude notebooks. Raw generations and per-paper metadata are
kept separately for auditing and debugging.
