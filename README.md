# CurateBench

**Evaluating language models on evidence-based, ontology-aligned biocuration tasks**

CurateBench is a benchmark for measuring how well language models support real
biocuration workflows. It combines Alliance of Genome Resources/WormBase
annotations, biomedical ontologies, and PMC full text to test whether models can
extract structured gene facts and locate the experimental evidence supporting
those facts.

The initial benchmark focuses on *C. elegans* and supports comparable,
transparent evaluation across model families.

## Motivation

Biocuration turns claims in primary literature into structured,
ontology-backed database records. A curator must read the paper, identify a
gene–concept relationship, find the supporting experiment, select an ontology
term and evidence code, and preserve publication provenance. CurateBench maps
that workflow into benchmark tasks with structured outputs and auditable
evidence.

```text
Alliance/WormBase annotations + ontologies + PMC BioC full text
                              │
                              ▼
                     Benchmark examples
                              │
                 ┌────────────┴────────────┐
                 ▼                         ▼
       Task 1: fact extraction   Task 2: evidence retrieval
                 │                         │
                 └────────────┬────────────┘
                              ▼
          Deterministic metrics + LLM/curator review
```

## Background and references

Relevant resources:

- [Virtual Biocuration Conference Series 2026 program](https://www.biocuration.org/events/biocuration2026-virtual/)
- [CurateBench presentation, Part 3](https://www.youtube.com/watch?v=jXHmHHLp9q0&t=1956s)
- [Project slides](docs/reference/BioCurateBench_20260412.pptx)
- [AI in biocuration: challenges, opportunities, and a roadmap for sustainable integration](https://doi.org/10.1093/bioadv/vbag102)

## Benchmark tasks

### Task 1 — ontology-aligned fact extraction

Given a full-text paper, extract structured gene annotations for biological
process, molecular function, cellular component, expression, disease relevance,
interactions, and pathways. Each prediction includes the gene, an
ontology-aligned statement, its category, and verbatim supporting sentences.

Primary metrics are precision, recall, F1, correct gene–term pairing, category
correctness, and ontology specificity.

### Task 2 — evidence retrieval and grounding

Given a curated gene–ontology fact and its source paper, retrieve the sentence
or sentences that support the fact. Evaluation distinguishes direct
experimental support from background statements and unsupported or hallucinated
evidence.

Primary metrics are evidence faithfulness (1–10), direct experimental-support
rate, background-only rate, and hallucinated-evidence rate.

Task 3, evidence-supported database-ready generation, remains part of the
broader roadmap but is outside the current Task 1/Task 2 workflow.

## Data

The complete local build aligns **1,297 papers** with curated annotations and
BioC full text. It preserves two frozen benchmark selections:

| Set | Papers | Use | Selection characteristics |
|---|---:|---|---|
| Gold | 468 | Task 1 fact extraction | ≥5 annotations, ≥3 categories, expression capped at 100 |
| Balanced | 812 | Task 2 evidence retrieval | 3–50 annotations, ≥2 categories, text ≤80k characters |

| Set | Disease | Biological process | Cellular component | Molecular function | Expression | Avg. annotations/paper |
|---|---:|---:|---:|---:|---:|---:|
| Gold | 34/468 | 444/468 | 427/468 | 305/468 | 409/468 | 20.1 |
| Balanced | 47/812 | 633/812 | 594/812 | 362/812 | 615/812 | 13.6 |

Each ground-truth record includes a gene identifier/name, relation, ontology ID
and label, evidence code, PMID, and aligned paper text. A repository-sized
source/annotation sample is available in
[`data/samples/Alliance_Groundtruth_wb_20260125_selected.json`](data/samples/Alliance_Groundtruth_wb_20260125_selected.json),
and [eight-paper](data/samples/task1_gold8_budgeted_20261016.jsonl) and
[two-paper](data/samples/task1_pilot_2papers_20261016.jsonl) normalized samples
support complete A1/A2/B reruns after cloning. Selection manifests are
under [`data/selection/`](data/selection/).

GitHub contains samples, selections, ontology references, and bounded
eight- and two-paper experiment bundles. The full raw corpus, complete
normalized dataset, and model weights remain local. For the full benchmark,
obtain the source data
and place it under `data/raw/` using the layout in
[`data/README.md`](data/README.md), then prepare `data/prepared/`. The
tracked normalized samples can be run without downloading the full corpus.

The source annotations come from the
[Alliance of Genome Resources downloads](https://www.alliancegenome.org/downloads)
and are aligned with Gene Ontology, Disease Ontology, WormBase Anatomy Ontology,
and Evidence & Conclusion Ontology.

## Reproducible workflow

Use the numbered research notebooks to configure runs, inspect examples, and
display result tables. Their Python modules provide the same workflow from the
command line, so there is one implementation to maintain.

| Stage | Research notebook | Implementation | Local output |
|---|---|---|---|
| Prepare normalized data | [01_prepare_data](notebooks/01_prepare_data.ipynb) | [`data_pipeline.py`](curatebench/data_pipeline.py) | `data/prepared/` |
| Run extraction | [02_run_inference](notebooks/02_run_inference.ipynb) | [`hf_inference.py`](curatebench/hf_inference.py), [`per_gene_inference.py`](curatebench/per_gene_inference.py) | `outputs/inference/` |
| Score and review | [03_evaluate](notebooks/03_evaluate.ipynb) | [`curatebench_evaluation.py`](curatebench_evaluation.py), [`judge_runner.py`](curatebench/judge_runner.py) | `outputs/evaluation/` |
| Compare runs | [04_compare](notebooks/04_compare.ipynb) | [`compare_tracks.py`](curatebench/compare_tracks.py), [`compare_experiments.py`](curatebench/compare_experiments.py) | `outputs/evaluation/` |

Build the normalized dataset once, then change the Hugging Face model identifier
for subsequent inference runs. The versioned task contract in
[`prompts.py`](curatebench/prompts.py) fixes the statement templates, output
schema, ontology requirements, and evidence rules. Each run saves its rendered
prompts, untouched raw responses, parsed outputs, validation, decoding settings,
timing, token counts, and data/code hashes.

```bash
python -m curatebench.data_pipeline

python -m curatebench.hf_inference \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --limit 1 \
  --dry-run
```

Setup, Apple Silicon commands, Llama authentication, resuming, and output
formats are documented in [`docs/PIPELINE.md`](docs/PIPELINE.md).

### Extraction conditions

| Track | Gene information supplied | Calls per paper | Purpose |
|---|---|---|---|
| B: open extraction | None | One | Discover genes and extract their facts |
| A1: targeted extraction | All target genes | One | Extract facts for a supplied gene list |
| A2: targeted per-gene extraction | One target gene at a time | One per target | Measure the effect of splitting the target list |

The main research comparison is targeted versus open extraction on the same
papers. A1/A2 is a separate decomposition experiment. Shared prompt content and
evaluation rules remain fixed; the gene-scope instruction records each condition.
See [`docs/EXPERIMENT_TRACKS.md`](docs/EXPERIMENT_TRACKS.md).

Earlier data, GPT, and Claude notebooks are preserved under
[`notebooks/reference/`](notebooks/reference/). Earlier Ollama and legacy
evaluation notebooks are under [`notebooks/legacy/`](notebooks/legacy/);
[`local_model_benchmark.py`](local_model_benchmark.py) supports that earlier
Ollama workflow. New experiments use the numbered notebooks and tracked runners.

### Task 1 Gold comparisons

The [24-paper three-track comparison](results/experiments/task1_multimodel_gold24_20261117/three-track/README.md)
reports blind gene discovery and fact extraction alongside A1 and A2. The
[initial five-model pilot](results/experiments/task1_multimodel_gold24_20261117/README.md)
also includes A1 citation review.

The [Codex–Qwen comparison](results/experiments/task1_codex_vs_qwen_20261117/README.md)
replays the same 33 Task 1 prompts with GPT-6.2-Sol through Codex. It reports
paired scores and documents the generation settings of each backend.

The [eight-paper report](results/experiments/task1_gold8_budgeted_20261016/README.md)
documents 33 Qwen3.5-2B calls on a frozen, purposively selected Gold subset:
A1 (all supplied genes), A2 (one supplied gene per call), and B (blind). It
separates exact matching from complete, recorded Codex-assisted semantic
review, and reports format failures, token caps, time, and gene discovery next
to Task 1 scores. The [exact-match comparison](results/experiments/task1_gold8_budgeted_20261016/bundle/comparison/exact/report.md)
and [reviewed comparison](results/experiments/task1_gold8_budgeted_20261016/bundle/comparison/report.md)
are available separately. The [artifact bundle](results/experiments/task1_gold8_budgeted_20261016/bundle/bundle_manifest.json)
contains the prompts, raw/parsed responses, run manifests, per-paper tables,
and review decisions. The sample is a reproducibility demonstration, **not**
a score for all 468 Gold papers. The [runbook](docs/BUDGETED_PILOT.md) shows
how to repeat the tracks with another model.

### Two-paper A1/A2/B pilot

The [auditable pilot report](results/experiments/task1_two_paper_pilot_20261016/README.md)
compares all three conditions on the same two PMC papers using Qwen3.5-2B,
full text, one versioned prompt contract, and one decoding configuration.
It includes a [prepared input sample](data/samples/task1_pilot_2papers_20261016.jsonl),
[strict comparison](results/experiments/task1_two_paper_pilot_20261016/bundle/comparison/exact/report.md),
[reviewed comparison](results/experiments/task1_two_paper_pilot_20261016/bundle/comparison/report.md),
and a [source-preserving artifact bundle](results/experiments/task1_two_paper_pilot_20261016/bundle/bundle_manifest.json)
with prompts, raw responses, per-call metadata, evaluation tables, and review
decisions. The exact-label score was 0 TP in all tracks; after recorded
semantic review, A1 found 0 facts, A2 found 2, and blind B found 1 (24 scored
reference facts across these two papers). All three conditions also had an
output-cap failure on the longer paper. These numbers demonstrate the workflow
and its failure modes, not a model ranking or full-Gold result.

## Evaluation

[`curatebench_evaluation.py`](curatebench_evaluation.py) provides deterministic
fact matching, evidence-in-document checks, section classification, aggregation,
and application of external judge decisions. The provider-neutral evaluation
notebook exports ambiguous fact pairs and evidence-support questions as JSONL,
allowing an independent model judge or recorded manual review to be used without
rerunning model inference.

The implemented deterministic Task 1 score currently matches gene, category,
and ontology term; relation-sensitive scoring remains a separate metric to
build. Its evidence-in-document checks are diagnostics on Task 1 predictions,
not yet the standalone curated-fact Task 2 evaluation described above. Test A
reports both target-gene-scope and historical all-ground-truth scores.

Database ground truth may be incomplete, so deterministic false positives and
semantic near-matches should be reviewed before publication. Deterministic and
judge-adjusted metrics are reported separately.

Completed Qwen pilots and machine-readable summaries are indexed in
[`results/README.md`](results/README.md). The 67-paper pilot and one-paper
A1/A2 comparison are deterministic pre-judge experiments. The two-paper
three-track pilot adds a complete Codex-assisted review of exported requests,
with individual reasons and strict/reviewed scores kept separate. The
eight-paper pilot extends that workflow to a larger but still nonrepresentative
sample. A three-request Qwen self-judge smoke test checked execution only; it is not an
independent benchmark result.

### Exploratory results from the project slides

Task 1 fact counts for PMID 18316409:

| Model | Biological processes | Molecular functions | Interactions | Pathways | Disease relevance | Expression | Total facts |
|---|---:|---:|---:|---:|---:|---:|---:|
| GPT-o1 | 2 | 0 | 0 | 2 | 3 | 4 | 11 |
| GPT-5 | 9 | 0 | 0 | 0 | 0 | 10 | 19 |
| GPT-4o | 2 | 0 | 2 | 0 | 2 | 2 | 8 |

Task 2 judge results shown in the slides:

| Model | Facts | Avg. best faithfulness | Any experimental evidence | Any hallucinated evidence |
|---|---:|---:|---:|---:|
| GPT-5 | 14 | 7.857 | 1.000 | 0.143 |
| GPT-4o | 14 | 8.071 | 0.929 | 0.286 |

These are exploratory examples from the project slides, not full benchmark
scores. The values and their source are recorded in
[`results/baselines/slide-reference.csv`](results/baselines/slide-reference.csv).

## Repository layout

```text
curatebench/   shared data, prompts, inference, logging, judge, and comparison code
notebooks/     numbered research workflow; reference/ and legacy/ notebooks
data/          tracked samples/selections/ontologies; local raw/ and prepared/
outputs/       local inference and evaluation artifacts (ignored)
results/       versioned experiment summaries and slide-reference metrics
docs/          pipeline/experiment documentation; background material in reference/
tests/         automated checks using small fixtures and simulated model responses
```

Large corpora and full generated outputs remain local and are excluded by
`.gitignore`; the bounded eight- and two-paper audit bundles are versioned in `results/`.
Existing local experiments are retained under `outputs/`. Compatibility links
at `prepared_data`, `local_outputs`, and `evaluation_outputs` keep historical
manifest paths usable on this machine; those links are not part of a Git clone.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
jupyter lab
```

Open `notebooks/01_prepare_data.ipynb`, then follow notebooks 02–04. Notebook
02 defaults to the committed two-paper sample and has model execution disabled;
change `MODEL` to test another compatible Hugging Face model (and adjust
`MODEL_KIND` or `DEVICE` when its architecture or hardware requires it), then
explicitly enable the run. Notebook 03 reads scores and review
requests; notebook 04 displays the three-track comparison. Install
`requirements-inference.txt` when running local Hugging Face models; it is
optional for browsing saved data and tables. Start with a dry run and one PMID
before scaling. API credentials, when needed, belong in
environment variables; `.env.example` lists example variable names.

## Reproducibility

For every comparison, preserve the exact model identifier and version, prompt,
decoding parameters, benchmark selection, raw per-PMID responses, evaluation
code version, judge model and prompt, and run date. All compared models should
receive the same source documents and task definition.
