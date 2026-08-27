# CurateBench

**Training and evaluating 7–8B language models for evidence-grounded biomedical curation**

CurateBench adapts open-weight language models to workflows used by professional
biological database curators. It combines Alliance/WormBase annotations,
ontology metadata, and PMC full text to construct supervised fine-tuning (SFT)
data and evaluate whether generated facts are supported by experimental evidence.

The current training track targets
[Qwen2.5-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct)
(7.61B parameters) and
[Granite-3.3-8B-Instruct](https://huggingface.co/ibm-granite/granite-3.3-8b-instruct)
(8B parameters) with 4-bit QLoRA. This repository versions deterministic
PMID-level data splits, training configurations, trainer code, and evaluation
infrastructure. Checkpoints and full-text corpora are excluded because of size.

## Research tasks

**Task 1 — ontology-aligned fact extraction.** Given a paper, extract structured
gene annotations for biological process, molecular function, cellular component,
expression, and disease relevance.

**Task 2 — evidence retrieval and grounding.** Given a curated gene–ontology
fact, retrieve verbatim evidence and distinguish direct experiments from
background statements and hallucinated citations.

## Model adaptation

Each aligned paper is converted to a chat SFT example. Splits are assigned by
PMID (80/10/10), preventing material from the same paper from crossing train and
evaluation partitions. QLoRA freezes the 4-bit base model and trains rank-16
adapters over attention and MLP projection layers.

| Family | Model | Size | Adaptation | Status | Baseline P/R/F1 | Post-SFT P/R/F1 |
|---|---|---:|---|---|---|---|
| Qwen | Qwen2.5-7B-Instruct | 7.61B | 4-bit QLoRA | Configured / experiments ongoing | TBD | TBD |
| Granite | Granite-3.3-8B-Instruct | 8B | 4-bit QLoRA | Configured | TBD | TBD |
| Phi | TBD | ≥7B target | SFT | Not tested | — | — |
| Gemma | TBD | ≥7B target | SFT | Not tested | — | — |
| InternVL | TBD | ≥7B target | Multimodal SFT | Not tested | — | — |

`TBD` values are populated only from saved predictions and reproducible logs.
Status is tracked in [`results/experiment_status.csv`](results/experiment_status.csv).

## Evaluation

Task 1 reports TP, FP, FN, precision, recall, and F1. Task 2 reports evidence
faithfulness (1–10), direct experimental-support rate, background-only rate, and
hallucinated-evidence rate. Deterministic checks are followed by a
provider-neutral LLM-as-a-judge stage.

Professor-provided exploratory results from the project slides are retained with
provenance in [`results/professor_baselines.csv`](results/professor_baselines.csv).
They are reference baselines, not post-SFT results from this repository.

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

## Reproducibility policy

- Split by PMID rather than annotation to limit leakage.
- Evaluate base and adapted models on identical held-out papers.
- Preserve raw predictions and training logs outside Git.
- Audit unmatched predictions because database ground truth may be incomplete.
- Mark results completed only when corresponding logs and artifacts exist.
