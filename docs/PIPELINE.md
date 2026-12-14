# Reproducible benchmark pipeline

The maintained workflow prepares a frozen dataset, runs extraction, scores the
outputs, records judge decisions, and compares experimental conditions. Start
with the numbered notebooks in [`notebooks/`](../notebooks/README.md):

1. [`01_prepare_data.ipynb`](../notebooks/01_prepare_data.ipynb) — source inputs,
   normalization, benchmark selections, and example records.
2. [`02_run_inference.ipynb`](../notebooks/02_run_inference.ipynb) — model and
   extraction condition, prompt preview, run execution, and output inspection.
3. [`03_evaluate.ipynb`](../notebooks/03_evaluate.ipynb) — deterministic scores,
   evidence diagnostics, judge export, and decision application.
4. [`04_compare.ipynb`](../notebooks/04_compare.ipynb) — A1/A2 and A1/A2/B
   comparisons on shared PMIDs, with score and cost tables.

The notebooks and command-line tools use the same Python modules. To work with
new articles, [export selected workbench annotations](../notebooks/README.md#use-papers-from-the-workbench)
or provide a prepared JSONL file and a PMID selection. The full source-data
build below is optional. See the [data guide](../data/README.md) for the files
included in Git and the larger collections stored separately.

## 1. Prepare the data

Run from the repository root:

```bash
source .venv/bin/activate
python -m curatebench.data_pipeline
```

The default build reads `data/raw/annotations/`, selected full texts under
`data/raw/full_text/pmc_papers_selected/`, the gene catalogue under
`data/raw/downloads/alliance_curations/`, and frozen selections under
`data/selection/`. It writes:

```text
data/prepared/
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

By default, `gold.json` and `balanced.json` preserve the frozen benchmark
manifests (468 and 812 papers). The threshold-generated lists
are saved separately, and their differences are recorded in `manifest.json`.
Use `--regenerate-selections` only when intentionally defining a new benchmark
version.

Useful development commands:

```bash
# Three-paper smoke build
python -m curatebench.data_pipeline \
  --output-dir /tmp/curatebench-smoke \
  --limit 3

# Also write the large legacy dictionary format used by the reference notebooks
python -m curatebench.data_pipeline \
  --output-dir data/prepared \
  --write-legacy-json
```

## 2. Install local Hugging Face inference dependencies

The base notebook environment and model-inference environment are separated so
large PyTorch packages are optional:

```bash
source .venv/bin/activate
python -m pip install -r requirements-inference.txt
```

The inference requirements pin the Transformers commit used for the recorded
Qwen3.5 pilot, so later changes on the development branch do not silently
change this implementation. Other model families may require a separately
tested dependency update.

### Llama access

`meta-llama/Llama-3.2-1B` is gated. In a browser, open its Hugging Face page,
accept the Llama 3.2 license/request access, and then authenticate locally:

```bash
hf auth login
hf auth whoami
```

Do not place a Hugging Face token in source code or commit it to Git.

## 3. Shared Task 1 contract

The maintained inference runners use `curatebench/prompts.py`, which follows
the category definitions and statement templates in the project slides and the
reference GPT/Claude notebooks. The current prompt adds stricter evidence and
deduplication rules, so historical provider outputs are not a same-prompt
baseline. The contract fixes:

- all seven output properties and the JSON structure;
- GO Biological Process and Molecular Function statement templates;
- physical-interaction, pathway, modifier, tissue-expression, cellular-location,
  and disease templates;
- GO, Disease Ontology, and WormBase Anatomy terminology requirements; and
- verbatim evidence requirements.

The prompt has a human-readable version and a SHA-256 contract hash. Both are
stored with every run. The historical `task1-professor-contract-v1.1` remains
selectable for replication. The experimental `task1-contract-v1.2` repeats the
target scope and compact-output constraints after the paper; A1 and A2 share
this builder, changing only the number of named target genes. Select a version
with `--prompt-version` and keep it fixed in a comparison. A prompt change is
a new experiment, not a continuation of an old run.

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
  --experiment-name qwen35-task1-smoke \
  --notes "One-paper validation of the frozen Task 1 contract." \
  --limit 1
```

Qwen3.5-2B can enter repetitive generation loops. The command above preserves
the historical visual-language sampling settings for replication. The
[Qwen3.5-2B model card](https://huggingface.co/Qwen/Qwen3.5-2B) recommends
`--temperature 1.0 --top-p 1.0 --top-k 20` for non-thinking text tasks; test
those settings as a separately named run before scaling. The card also
recommends a presence penalty, which this Transformers runner does not
currently implement. Every actual decoding setting and seed is recorded.
`--no-repeat-ngram-size` is available for explicit ablations but is not a
validated fix: one anchor test traded exact repetition for malformed JSON.

Llama-3.2-1B:

```bash
python -m curatebench.hf_inference \
  --model meta-llama/Llama-3.2-1B \
  --model-kind causal \
  --device mps \
  --test A \
  --limit 1
```

The Llama checkpoint shown here is the base model, not the Instruct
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

`--section-mode results_only` is a separate ablation that supplies title,
abstract, results and figure captions but omits methods and discussion. The
verbatim-evidence validator uses only sections actually supplied to the model.
Neither shortened mode should be silently mixed with a full-text run.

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

For the historical 468-paper Gold configuration, a tokenizer preflight found a
maximum rendered input length of 48,859 tokens. That run used a 50,000-token
input ceiling and a 2,048-token output ceiling. The command below reproduces
its settings; hardware cost and output validity should be checked on a small
subset before starting a complete selection:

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
  --run-dir outputs/inference/<model-slug>/runs/<run-id> \
  --ground-truth data/prepared/papers.jsonl \
  --output-dir outputs/evaluation/<run-id>
```

The evaluator reports run validity separately from fact accuracy. Only the five
categories represented in the available Alliance ground truth contribute to
Task 1 precision/recall; interactions, pathways, and modifiers are retained for
audit and evidence evaluation but labelled unscored. Exact deterministic and
future judge-adjusted metrics must be reported separately.

For Test A, `model_summary.csv` additionally reports `target_scoped_*` metrics:
only requested genes' ground-truth facts count toward recall, while predictions
for other genes still count as false positives. The original all-ground-truth
TP/FP/FN columns remain as a secondary historical view. These are
gene–category–ontology-term matches; relation type is retained in prepared
data but is not yet part of the deterministic match, so the score is not a
complete relation-sensitive Task 1 score. Test B has no target-scoped score.

The tracked evaluator also saves `evaluation_state.json`, so judge decisions
can be applied without rerunning inference or reconstructing CSV types.

### Annotation state and fact matching

Use `annotation_status: "pending"` for a paper awaiting curation, including a
partially annotated paper. Its predictions are retained and its fact scores are
blank. A reviewed paper with zero reference facts uses `annotation_status: "complete"`
and `facts: []`. For existing records without an explicit status, usable
reference facts imply a scored paper and an empty reference implies pending.
Duplicate PMIDs are rejected. Use a new evaluation directory for a changed
reference or scoring policy.

The current evaluator uses `exact_first_all_pairs_v2`. It reserves exact
gene/category/ordered-term matches, then exports every remaining candidate
pair within the same gene and category. The judge determines equivalence for
each pair. Maximum-cardinality one-to-one assignment determines which accepted
pairs count as TP. A reference and a prediction can each contribute at most
one TP. See `candidate_decisions.jsonl` for individual verdicts and assignments.
The November Gold report used `top_one_v1`. Its published scores and decisions
belong to that protocol. Notebook 03 and the tracked evaluator's
`--candidate-policy` option can reproduce the historical matching policy in a
separate output directory.

New decisions include `request_id` and `request_sha256`. The latter binds the
candidate to its run, track, paper and annotations. Each applied review records
its task scope and source/table hashes. Notebook 03's shared review uses
a persistent case cache across tracks and runs for identical judge cases with
the same rubric and model configuration. The stored verdict is a model
assessment. Human adjudication can be recorded as a separate review.

Notebook 03 can re-evaluate an existing extraction in a fresh directory.
Resuming a completed extraction first verifies the rendered prompts and
archived responses. A verified, intact run can be reused without loading
model weights or regenerating replies. Notebook 04's matched-model cell
writes `report.md` with the fact scores, scoring policy, sample coverage and
links to the CSV tables. Point the output at a new local directory when using
a published run plan.

### Replay a saved comparison

The [Gold24 offline check](../results/experiments/2026-12-13_gold24_exact_replay.md)
uses the saved model outputs. First [restore the study inputs and runs](../data/README.md#restore-the-gold24-study)
if they are absent. From the repository root, choose a fresh local destination.

```bash
python3 -m curatebench.replay_evaluations \
  --plan results/experiments/task1_multimodel_gold24_20261117/three-track/run_plan.json \
  --output-dir outputs/evaluation/gold24_replay
```

The command verifies archived source fingerprints, selected PMIDs and prediction
statements. It writes a new run plan, exact scores, per-paper tables, judge
requests and `report.md`. Reload the workbench or choose **More → Sync local files**
to discover the new plan. Compare the exact scores with the published exact rows. The new
candidate set requires a separate review under the current policy.

### Preview a SAIL completion-budget comparison

Use [notebook 02](../notebooks/02_run_inference.ipynb) or the command below after
restoring Gold24. It previews 24 B calls and sends zero model requests.

```bash
python3 -m curatebench.sail_inference \
  --tracks B --model moonshotai/Kimi-K3.1-Pro \
  --dataset outputs/benchmark_inputs/task1_multimodel_gold24_20261117/gold24.jsonl \
  --selection results/experiments/task1_multimodel_gold24_20261117/selection.json \
  --tier asap --reasoning-effort minimal --max-completion-tokens 4096
```

Repeat with `zai-org/GLM-5.3-Flash`. The reference runs used 2,048 completion
tokens per call. Keep the sample, prompt, service tier and reasoning effort
fixed. The runner uses a new default run label for the changed budget. Check
the call count before enabling `--execute` or `RUN_INFERENCE`. Report the
fraction hitting the cap, parse failures and all-paper F1 at each budget.

### Run an LLM judge

The judge runner supports local Hugging Face models, the OpenAI Responses API
and [a configured Chat Completions model](WORKBENCH.md#connect-your-own-model).
For the last option, set `JUDGE_BACKEND = "chat"` in notebook 03. The CLI
example below uses a local model on Apple Silicon. Replace the example
evaluation directory with the path printed by notebook 02 or 03.

```bash
EVALUATION_DIR=outputs/evaluation/my_study_a1
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
python -m curatebench.judge_runner \
  --bundle "$EVALUATION_DIR/judge_prompt_bundle.jsonl" \
  --output-dir "$EVALUATION_DIR/judge_preview_3" \
  --backend hf \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --device mps \
  --task task1_fact_equivalence \
  --limit 3
```

To apply the preview decisions to this evaluation, use the same terminal.
The workbench reads `judged/` alongside the exact scores. A three-case preview
may leave other candidates pending. For a full run, omit `--limit` and use
a new judge output directory such as `judge_run/` for both commands.

```bash
python curatebench_evaluation.py apply-judge \
  --evaluation-dir "$EVALUATION_DIR" \
  --decisions "$EVALUATION_DIR/judge_preview_3/decisions.jsonl" \
  --review-task task1_fact_equivalence \
  --output-dir "$EVALUATION_DIR/judged"
```

A self-judge run checks execution; label it separately from independent review.
Record the judge identity/version, semantic-equivalence policy, individual
decisions with reasons, and a human-audited calibration sample. Review performed
outside the API runner can be saved in the same decisions JSONL format and
applied with the command above. The current evidence requests diagnose
evidence attached to Task 1 predictions; the slides' formal curated-fact Task 2
remains a separate experiment.

## 9. Per-gene extraction and A1/A2 comparison

The A2 runner reads the same prepared papers as A1 and makes one call per
`target_genes` entry. Its prompt builder projects that list to a single gene
and reuses the shared Task 1 contract. It saves every per-gene call and merges
native predictions in target-list order without ground-truth repair:

```bash
python -m curatebench.per_gene_inference \
  --model Qwen/Qwen3.5-2B --model-kind multimodal --device mps \
  --test A --paper-id 12847081 --max-input-tokens 50000 \
  --temperature 0.7 --top-p 0.8 --top-k 20 \
  --experiment-name qwen35-a2-per-gene-pilot \
  --dry-run
```

Remove `--dry-run` to run inference. Evaluate the resulting merged run with
the tracked evaluator, then compare A1/A2 evaluation states:

```bash
python -m curatebench.compare_tracks \
  --a1-evaluation outputs/evaluation/<a1-evaluation-id> \
  --a2-evaluation outputs/evaluation/<a2-evaluation-id> \
  --papers data/prepared/papers.jsonl \
  --output-dir outputs/evaluation/<comparison-id>
```

The comparator uses common PMIDs and reports target-scope and native all-GT
scores, format validity, runtime, token costs, and out-of-target predictions.
In target scope, an out-of-target prediction is a false positive even if it
happens to match a ground-truth fact for that unrequested gene.
This compares two targeted conditions. The main targeted-versus-open study
requires a separate `--test B` inference run on the same frozen subset; the
existing A1/A2 result must not be relabelled as that study.

## Output layout

```text
outputs/inference/<model-slug>/
├── runs/<run-id>/
│   ├── manifest.json
│   ├── summary.json
│   ├── prompts/<PMID>.txt
│   ├── raw/<PMID>.txt
│   ├── parsed/<PMID>.json
│   ├── metadata/<PMID>.json
│   ├── calls/<PMID>/<gene>/            # A2 per-call artifacts only
│   └── errors.jsonl
├── test_A_targeted/<PMID>.json          # latest/evaluator view
├── _raw/test_A_targeted/<PMID>.txt      # latest raw response
├── _metadata/test_A_targeted/<PMID>.json # latest validation and provenance
├── run_history.jsonl
└── errors.jsonl
```

The parsed `<PMID>.json` retains the same `{model: response}` layout used by the
reference GPT and Claude notebooks. The top-level latest view makes downstream
evaluation convenient; the immutable `runs/<run-id>/` tree is the authoritative
research record. On the first tracked run, older pre-tracking outputs are copied
to `runs/legacy-unversioned/` so the existing Qwen pilot is not lost.

The full raw corpus, `data/prepared/`, and `outputs/` are excluded from Git.
The fixed [two-paper prepared sample](../data/samples/task1_pilot_2papers_20261016.jsonl)
is included so the published pilot can be rerun without obtaining the full
corpus. Compact reports, reviewed decisions, and bounded source-preserving run
bundles are versioned under [`results/experiments/`](../results/experiments/).
The reference notebooks and project slides remain under `notebooks/reference/`
and `docs/reference/`.
Local compatibility links (`prepared_data`, `local_outputs`,
`evaluation_outputs`, `artifacts`) preserve historical paths; manifests retain
their original paths and hashes rather than being rewritten during cleanup.

## Two-paper A1/A2/B pilot and model substitution

The fixed sample contains PMID 18316409 and PMID 22822152, with the exact
standardized records used for the [two-paper report](../results/experiments/task1_two_paper_pilot_20261016/README.md).
Its [export manifest](../data/samples/task1_pilot_2papers_20261016.manifest.json)
records source-line and file hashes. After installing inference dependencies,
run the three conditions sequentially from the repository root. The example
uses the pilot's resolved Qwen3.5-2B revision on Apple Silicon; set `--model`,
`--revision`, `--model-kind`, and `--device` for another compatible Hugging Face
model, while holding the sample, prompt version, and decoding configuration
fixed across tracks. The revision pin below reproduces this Qwen checkpoint;
remove or replace it when changing models.

```bash
export PYTORCH_ENABLE_MPS_FALLBACK=1
PILOT_DATA=data/samples/task1_pilot_2papers_20261016.jsonl
PILOT_SELECTION=data/selection/task1_pilot_2papers_20261016.json

python -m curatebench.hf_inference \
  --dataset "$PILOT_DATA" --selection "$PILOT_SELECTION" \
  --model Qwen/Qwen3.5-2B --revision 15852e8c16360a2fea060d615a32b45270f8a8fc \
  --model-kind multimodal --device mps \
  --test A --prompt-version task1-contract-v1.2 --section-mode full \
  --max-input-tokens 50000 --max-new-tokens 2048 \
  --temperature 0.2 --top-p 0.8 --top-k 20 --seed 42 \
  --experiment-name task1-a1-two-paper --limit 0

python -m curatebench.per_gene_inference \
  --dataset "$PILOT_DATA" --selection "$PILOT_SELECTION" \
  --model Qwen/Qwen3.5-2B --revision 15852e8c16360a2fea060d615a32b45270f8a8fc \
  --model-kind multimodal --device mps \
  --test A --prompt-version task1-contract-v1.2 --section-mode full \
  --max-input-tokens 50000 --max-new-tokens 2048 \
  --temperature 0.2 --top-p 0.8 --top-k 20 --seed 42 \
  --experiment-name task1-a2-two-paper --limit 0

python -m curatebench.hf_inference \
  --dataset "$PILOT_DATA" --selection "$PILOT_SELECTION" \
  --model Qwen/Qwen3.5-2B --revision 15852e8c16360a2fea060d615a32b45270f8a8fc \
  --model-kind multimodal --device mps \
  --test B --prompt-version task1-contract-v1.2 --section-mode full \
  --max-input-tokens 50000 --max-new-tokens 2048 \
  --temperature 0.2 --top-p 0.8 --top-k 20 --seed 42 \
  --experiment-name task1-b-two-paper --limit 0
```

Each command prints a unique `run_dir`. Use the three printed paths with
`curatebench_evaluation.py tracked`, setting `--ground-truth "$PILOT_DATA"`
and a distinct evaluation directory per track. Review
`judge_requests.jsonl` against the paper text, save one decision and rationale
per request, then use `apply-judge` to obtain a separate adjusted score. The
saved review in the report is an in-session Codex-assisted review, not an
independent API judge. Verbatim-quote validity and semantic evidence
hallucination are different judgments and are reported separately.

For the final common-paper tables:

```bash
python -m curatebench.compare_experiments \
  --a1-evaluation outputs/evaluation/<a1> \
  --a2-evaluation outputs/evaluation/<a2> \
  --b-evaluation outputs/evaluation/<b> \
  --papers "$PILOT_DATA" \
  --output-dir outputs/evaluation/<comparison>
```

Add `--a1-judged`, `--a2-judged`, and `--b-judged` together for the
judge-adjusted version. A1 versus B uses all ground-truth genes in the same
two papers, while A1 versus A2 uses the supplied target-gene scope. The
published report and its bounded artifact bundle show the exact run paths,
prompts, raw responses, checks, decisions, and comparison output from this
pilot. The `curatebench.publish_experiment` command creates the same kind of
shareable bundle for a later model run, without copying model weights or a
large corpus.

For a larger but still bounded reproducibility check before committing to all
468 Gold papers, see the [fixed eight-paper Gold pilot](BUDGETED_PILOT.md).
