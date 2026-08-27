# CurateBench

**Training and evaluating language models for evidence-grounded biomedical curation**

CurateBench adapts open-weight language models to workflows used by professional
biological database curators. It combines Alliance/WormBase annotations,
ontology metadata, and PMC full text to construct supervised fine-tuning (SFT)
data and evaluate whether generated facts are supported by experimental evidence.

The current pilot configurations use
[Qwen2.5-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct)
and
[Granite-3.3-8B-Instruct](https://huggingface.co/ibm-granite/granite-3.3-8b-instruct)
with 4-bit QLoRA. The pipeline is model-agnostic and is intended to extend to
additional model families and larger-scale models. This repository versions
deterministic PMID-level data splits, training configurations, trainer code, and
evaluation infrastructure. Checkpoints and full-text corpora are excluded
because of size.

## Motivation

Biocuration turns claims in primary literature into structured, ontology-backed
database records. A curator must read the full paper, identify a gene–concept
relationship, locate the supporting experiment, select the appropriate ontology
term and evidence code, and preserve publication provenance. CurateBench turns
that workflow into a reproducible model-training and evaluation problem:

```text
Alliance/WormBase annotations + GO/DO/WBbt/ECO + PMC BioC full text
                              │
                              ▼
              PMID-aligned supervised examples
                              │
                ┌─────────────┴─────────────┐
                ▼                           ▼
       Base-model evaluation        QLoRA / full SFT
                │                           │
                └─────────────┬─────────────┘
                              ▼
            Fact matching + evidence verification
                              │
                              ▼
                 LLM judge / curator review
```

The initial benchmark focuses on *C. elegans* annotations from the Alliance of
Genome Resources and WormBase, with expansion to other organisms and annotation
types planned.

## People, supervision, and research context

CurateBench is developed under the supervision of **Dr. Pengyuan Li**, in
collaboration with the **MIT–IBM Watson AI Lab** and **Caltech**. Dr. Li is a
Research Staff Member at the MIT–IBM
Watson AI Lab, an adjunct faculty member at the University of Delaware, and a
member of the Alliance of Genome Resources.

CurateBench was presented by Dr. Li as the third invited talk/demo in the
International Society for Biocuration's **February 9, 2026 AI in Biocuration
Workshop**:

- [Workshop program — Virtual Biocuration Conference Series 2026](https://www.biocuration.org/events/biocuration2026-virtual/)
- [Conference recording — CurateBench segment/Part 3](https://www.youtube.com/watch?v=jXHmHHLp9q0&t=1956s)
- [Project presentation slides](docs/BioCurateBench_20260412.pptx)

The workshop placed CurateBench alongside work on curator-in-the-loop agentic
AI, multi-agent literature curation, and ontology curation. The broader research
motivation is discussed in
[“AI in biocuration: challenges, opportunities, and a roadmap for sustainable integration”](https://doi.org/10.1093/bioadv/vbag102),
which includes Dr. Li as a co-author and emphasizes provenance, human validation,
domain-specific datasets, model quality, and hallucination control.

## Research tasks

**Task 1 — ontology-aligned fact extraction.** Given a paper, extract structured
gene annotations for biological process, molecular function, cellular component,
expression, and disease relevance.

**Task 2 — evidence retrieval and grounding.** Given a curated gene–ontology
fact, retrieve verbatim evidence and distinguish direct experiments from
background statements and hallucinated citations.

**Task 3 — evidence-supported structured generation (planned).** Generate a
database-ready record containing the gene, normalized ontology identifier,
relation, evidence code, evidence span, and publication provenance.

## Data and supervision

The complete local build aligns **1,297 papers** with curated annotations and
BioC full text. Two paper-disjoint benchmark selections are produced:

| Split | Papers | Intended use | Selection characteristics |
|---|---:|---|---|
| Gold | 468 | Task 1 fact extraction | ≥5 annotations, ≥3 categories, expression capped at 100 |
| Balanced | 812 | Task 2 evidence retrieval | 3–50 annotations, ≥2 categories, text ≤80k characters |

Coverage measured by the data-preparation notebook:

| Set | Disease | Biological process | Cellular component | Molecular function | Expression | Avg. annotations/paper |
|---|---:|---:|---:|---:|---:|---:|
| Gold | 34/468 | 444/468 | 427/468 | 305/468 | 409/468 | 20.1 |
| Balanced | 47/812 | 633/812 | 594/812 | 362/812 | 615/812 | 13.6 |

Each supervision record includes a gene identifier/name, relation, ontology ID
and label, evidence code, PMID, and the aligned paper text. A repository-sized
sample is available at
[`data/samples/Alliance_Groundtruth_wb_20260125_selected.json`](data/samples/Alliance_Groundtruth_wb_20260125_selected.json).
The Gold and Balanced paper lists are in [`data/selection/`](data/selection/).

Representative source papers include:

- [PMID 18316409](https://pubmed.ncbi.nlm.nih.gov/18316409/) — nephrocystin/cilium annotations used in the project slides.
- [PMID 21422230](https://pubmed.ncbi.nlm.nih.gov/21422230/) — MKS/NPHP transition-zone annotations used in pipeline tests.

Data originates from the [Alliance of Genome Resources downloads](https://www.alliancegenome.org/downloads),
with ontology alignment to Gene Ontology, Disease Ontology, WormBase Anatomy
Ontology, and Evidence & Conclusion Ontology.

## Model adaptation

Each aligned paper is converted to a chat SFT example. Splits are assigned by
PMID (80/10/10), preventing material from the same paper from crossing train and
evaluation partitions. QLoRA freezes the 4-bit base model and trains rank-16
adapters over attention and MLP projection layers.

The longer-run QLoRA configurations use NF4 double quantization, LoRA rank 16,
LoRA alpha 32, dropout 0.05, a learning rate of `2e-4`, two epochs, gradient
checkpointing, and an effective batch size of 16. Both configs target attention
(`q/k/v/o`) and MLP (`gate/up/down`) projections. These settings are separate
from the smaller Apple MLX pipeline-validation run reported below.

| Family | Current model/configuration | Adaptation | Status | Baseline P/R/F1 | Post-SFT P/R/F1 |
|---|---|---|---|---|---|
| Qwen | Qwen2.5-7B-Instruct | 4-bit LoRA/QLoRA | Pilot completed; longer experiments ongoing | TBD | TBD |
| Granite | Granite-3.3-8B-Instruct | 4-bit QLoRA | Configured | TBD | TBD |
| Phi | TBD | SFT | Not tested | — | — |
| Gemma | TBD | SFT | Not tested | — | — |
| InternVL | TBD | Multimodal SFT | Not tested | — | — |

`TBD` values are populated only from saved predictions and reproducible logs.
Status is tracked in [`results/experiment_status.csv`](results/experiment_status.csv).

The first end-to-end Apple MLX pilot has been completed and is documented in
[`results/qwen2.5-7b-mlx-pilot/`](results/qwen2.5-7b-mlx-pilot/). It performed
three optimizer steps over the PMID-split training corpus, saved a LoRA adapter,
and recorded train/validation loss and peak memory. This is a pipeline-validation
run rather than a converged post-SFT benchmark, so precision/recall/F1 remain
pending a longer training run and held-out generation.

### Completed training run

| Run | Training data | Optimization | Trainable parameters | Final train loss | Final validation loss | Peak memory | Saved artifact |
|---|---|---|---:|---:|---:|---:|---|
| Qwen2.5 MLX LoRA pilot | 1,049 train / 123 validation / 125 held-out papers | 3 steps, 1,533 tokens, LR `1e-5`, rank 8, 2 adapted layers | 1.442M | 2.486 | 2.454 | 5.428 GB | Local 5.5 MB adapter; SHA-256 recorded |

The data was produced from the complete 1,297-paper ground-truth collection
using deterministic PMID-level splitting. For this memory-constrained pilot,
paper inputs were capped at 5,000 characters and token sequences at 512 tokens.
The run used `mlx-lm 0.31.3` on Apple M4 unified memory. Iteration-level losses,
the adapter digest, runtime, and complete parameters are available in the
[`run record`](results/qwen2.5-7b-mlx-pilot/).

### Training implementation and artifacts

| Artifact | Link | Purpose |
|---|---|---|
| SFT dataset builder | [`src/build_sft_dataset.py`](src/build_sft_dataset.py) | Converts aligned papers into chat JSONL and assigns deterministic PMID splits |
| QLoRA trainer | [`src/train_qlora.py`](src/train_qlora.py) | Loads a 4-bit base model, attaches LoRA adapters, trains, evaluates, and saves metrics |
| Qwen configuration | [`configs/qwen2.5-7b-qlora.yaml`](configs/qwen2.5-7b-qlora.yaml) | Reproducible Qwen pilot hyperparameters |
| Granite configuration | [`configs/granite-3.3-8b-qlora.yaml`](configs/granite-3.3-8b-qlora.yaml) | Reproducible Granite pilot hyperparameters |
| Completed MLX pilot configuration | [`configs/qwen2.5-7b-mlx-lora-pilot.yaml`](configs/qwen2.5-7b-mlx-lora-pilot.yaml) | Exact configuration used for the completed local run |
| Completed MLX pilot metrics | [`results/qwen2.5-7b-mlx-pilot/`](results/qwen2.5-7b-mlx-pilot/) | Losses, dataset counts, runtime, memory, and adapter digest |
| Training notebook | [`notebooks/04_Qwen_Granite_QLoRA_SFT.ipynb`](notebooks/04_Qwen_Granite_QLoRA_SFT.ipynb) | End-to-end dataset build, training launch, and metrics inspection |
| Experiment registry | [`results/experiment_status.csv`](results/experiment_status.csv) | Tracks configured/completed runs and baseline/post-SFT scores |
| Run-log policy | [`results/README.md`](results/README.md) | Required metadata and log layout for completed experiments |

## Evaluation

Task 1 reports TP, FP, FN, precision, recall, and F1. Task 2 reports evidence
faithfulness (1–10), direct experimental-support rate, background-only rate, and
hallucinated-evidence rate. Deterministic checks are followed by a
provider-neutral LLM-as-a-judge stage.

Professor-provided exploratory results from the project slides are retained with
provenance in [`results/professor_baselines.csv`](results/professor_baselines.csv).
They are reference baselines, not post-SFT results from this repository.

### Professor-provided exploratory baselines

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

These values establish the comparison format. They do not substitute for
held-out baseline and post-SFT measurements for Qwen or Granite.

### Evaluation implementation

- [`curatebench_evaluation.py`](curatebench_evaluation.py) performs one-to-one
  fact matching, evidence location, section classification, aggregation, and
  judge-decision application.
- [`notebooks/Bench_Alliance_Evaluate_Tasks1_2_step3.ipynb`](notebooks/Bench_Alliance_Evaluate_Tasks1_2_step3.ipynb)
  generates `fact_level.csv`, `evidence_level.csv`, `model_summary.csv`, and
  provider-neutral judge requests.
- GPT, Claude, Qwen, and Llama inference notebooks are indexed in
  [`notebooks/README.md`](notebooks/README.md).

## Repository layout

```text
configs/       Qwen and Granite QLoRA configurations
src/           SFT dataset construction and training entry points
notebooks/     data preparation, inference, and evaluation workflows
data/          repository-sized selections, samples, and ontologies
results/       baseline provenance and experiment-status tables
docs/          project slides and annotation documentation
```

## Reproducing training

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

python src/build_sft_dataset.py \
  --ground-truth Alliance_Groundtruth_wb_20260125.json \
  --output-dir artifacts/sft

python src/train_qlora.py --config configs/qwen2.5-7b-qlora.yaml
python src/train_qlora.py --config configs/granite-3.3-8b-qlora.yaml
```

Training writes adapters, checkpoints, and `metrics.json` under ignored
`artifacts/`. Completed runs should record model ID, seed, LoRA parameters,
hardware, runtime, loss, and held-out metrics in `results/`.

A completed run is expected to produce:

```text
artifacts/checkpoints/<run>/
├── adapter_config.json
├── adapter_model.safetensors
├── tokenizer_config.json
├── trainer_state.json
└── metrics.json
```

## Reproducibility policy

- Split by PMID rather than annotation to limit leakage.
- Evaluate base and adapted models on identical held-out papers.
- Preserve raw predictions and training logs outside Git.
- Audit unmatched predictions because database ground truth may be incomplete.
- Mark results completed only when corresponding logs and artifacts exist.
