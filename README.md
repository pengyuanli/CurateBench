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

## Research context

CurateBench is developed under the supervision of **Dr. Pengyuan Li**, in
collaboration with the **MIT–IBM Watson AI Lab** and **Caltech**. Dr. Li is a
Research Staff Member at the MIT–IBM Watson AI Lab, an adjunct faculty member at
the University of Delaware, and a member of the Alliance of Genome Resources.

Project resources:

- [Virtual Biocuration Conference Series 2026 program](https://www.biocuration.org/events/biocuration2026-virtual/)
- [CurateBench presentation, Part 3](https://www.youtube.com/watch?v=jXHmHHLp9q0&t=1956s)
- [Project slides](docs/BioCurateBench_20260412.pptx)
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
BioC full text. The data-preparation notebook produces two benchmark selections:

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
sample is available in
[`data/samples/Alliance_Groundtruth_wb_20260125_selected.json`](data/samples/Alliance_Groundtruth_wb_20260125_selected.json),
and selection manifests are under [`data/selection/`](data/selection/).

The source annotations come from the
[Alliance of Genome Resources downloads](https://www.alliancegenome.org/downloads)
and are aligned with Gene Ontology, Disease Ontology, WormBase Anatomy Ontology,
and Evidence & Conclusion Ontology.

## Model inference

The benchmark stores one JSON response per PMID using a common schema so API
and local models can be evaluated together.

| Workflow | Models | Output location |
|---|---|---|
| GPT notebook | OpenAI models | `gpt_outputs/` |
| Claude notebook | Claude models | `claude_outputs/` |
| Qwen notebook | local Qwen | `local_outputs/qwen2.5_7b/` |
| Llama notebook | local Llama | `local_outputs/llama3.1_8b/` |
| Dedicated Task 2 runs | provider-neutral | `task2_outputs/` |

The GPT and Claude notebooks originate from the supplied project. The local
model notebooks reuse [`local_model_benchmark.py`](local_model_benchmark.py) to
produce the same per-paper layout.

### Reproducible pipeline

The reusable command-line pipeline separates data preparation from model
inference. Build the normalized dataset once, then change only the Hugging Face
model identifier for subsequent runs. All models share the professor-aligned,
versioned statement-template contract, and each run preserves its exact prompt,
raw response, parsed output, validation report, parameters, and data/code hashes:

```bash
python -m curatebench.data_pipeline --output-dir prepared_data

python -m curatebench.hf_inference \
  --model Qwen/Qwen3.5-2B \
  --model-kind multimodal \
  --limit 1 \
  --dry-run
```

Setup, Apple Silicon commands, Llama authentication, resuming, and output
formats are documented in [`docs/PIPELINE.md`](docs/PIPELINE.md).

## Evaluation

[`curatebench_evaluation.py`](curatebench_evaluation.py) provides deterministic
fact matching, evidence-in-document checks, section classification, aggregation,
and application of external judge decisions. The provider-neutral evaluation
notebook exports ambiguous fact pairs and evidence-support questions as JSONL,
allowing GPT, Claude, a local judge, or manual annotation to be used without
rerunning model inference.

Database ground truth may be incomplete, so deterministic false positives and
semantic near-matches should be reviewed before publication. Deterministic and
judge-adjusted metrics are reported separately.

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

These are professor-provided exploratory reference values, not full benchmark
scores. Their provenance is retained in
[`results/professor_baselines.csv`](results/professor_baselines.csv).

## Repository layout

```text
notebooks/     data preparation, model inference, and Task 1/2 evaluation
data/          repository-sized selections, samples, and ontology files
results/       versioned reference results and result documentation
docs/          project slides and annotation documentation
```

Large corpora and generated outputs remain local and are excluded by
`.gitignore`.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
jupyter lab
```

Run Jupyter from the repository root. The intended workflow is:

1. `notebooks/Bench_Alliance_GTdata_step1_0412.ipynb`
2. one or more `notebooks/Bench_Alliance_FactExtract_*_step2_*.ipynb`
3. `notebooks/Bench_Alliance_Evaluate_Tasks1_2_step3.ipynb`

Before an API run, place credentials in environment variables such as
`OPENAI_API_KEY`; never commit secrets. Start with one or a few PMIDs, validate
the JSON schema, and then scale to the selected benchmark set.

## Reproducibility

For every comparison, preserve the exact model identifier and version, prompt,
decoding parameters, benchmark selection, raw per-PMID responses, evaluation
code version, judge model and prompt, and run date. All compared models should
receive the same source documents and task definition.
