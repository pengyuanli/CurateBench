# Task 1: matched five-model Gold pilot

The [expanded three-track report](three-track/README.md) compares blind extraction, all-target extraction, and per-gene extraction on the frozen 24-paper selection.

This experiment compares Qwen3.5-2B, GPT-6.2-Sol via Codex, and three Sail models: GLM-5.3 Flash, DeepSeek V4.1 Flash 1017, and GLM-5.3. The design uses A1 on 24 papers and A1/A2/B on the original eight. A1 supplies all target genes together, A2 supplies one gene per call, and B supplies no target-gene list.

## Main result: 24 papers, A1

All five models attempted all 24 papers. The main table uses the same 329 curated facts across models and includes the eight historical papers and 16 additional papers. The two parts are also reported separately in [the score table](scores.csv).

| Model | Exact P / R | Exact F1 | Reviewed P / R | Reviewed F1 | Strictly valid | At output cap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3.5-2B | 4.05% / 0.91% | 1.49% | 13.51% / 3.04% | 4.96% | 3/24 | 11/24 |
| GPT-6.2-Sol (Codex) | 26.19% / 16.72% | 20.41% | 28.57% / 18.24% | 22.26% | 22/24 | — |
| GLM-5.3 Flash (Sail) | 20.13% / 9.73% | 13.11% | 27.67% / 13.37% | 18.03% | 17/24 | 1/24 |
| DeepSeek V4.1 Flash (Sail) | 24.63% / 10.03% | 14.25% | 31.34% / 12.77% | 18.14% | 15/24 | 0/24 |
| GLM-5.3 (Sail) | 31.63% / 9.42% | 14.52% | 39.80% / 11.85% | 18.27% | 11/24 | 0/24 |

Codex has the highest exact and reviewed F1 in A1. The three Sail models are within 0.24 percentage points on reviewed F1. Full GLM has the highest reviewed precision at 39.80% and retrieves 39 of the 329 reference facts.

The exact A1 ranking also holds on the 243 target-gene reference facts. Each of the four other models beats Qwen in exact F1 on 13–16 papers and trails it on zero or one paper. Qwen returned scorable content for 13 papers. All 11 outputs that hit its cap had parse errors.

On the nine papers where all five models returned scorable content, exact F1 was 3.70% for Qwen, 12.27% for Codex, 13.16% for GLM-5.3 Flash, 10.37% for DeepSeek, and 14.77% for GLM-5.3. This outcome-selected subset helps diagnose the impact of parsing failures. The main comparison retains every attempted paper.

## Sample and controls

The [24-paper selection](selection.json) combines eight historical anchor papers and [16 additional Gold papers](extension_selection.json). For the extension, four papers were selected from each of four text-length bands by sorting a fixed hash of the PMID. Eligibility required one to three target genes from title/abstract matching. The selection used no extraction results or annotated fact counts. [Selection rules and strata](cohort.json)

Qwen and Codex reuse their archived anchor predictions and run the additional 16 in A1. The three Sail models each run all 33 anchor calls and the 16 additional A1 calls. All runs use the frozen Task 1 v1.2 prompt text, source articles, parser, validator, and evaluator. Qwen uses its archived pinned checkpoint and MPS decoding settings. Sail uses ASAP service, `minimal` reasoning, temperature 0.2, top-p 0.8, and a 2,048-token completion cap. Codex uses low reasoning effort through its CLI, with backend-specific generation behavior. Comparisons among the Sail models hold these API settings fixed. The [call audit](call_audit.csv) verifies that all 245 saved calls share the same prompt hash within each corresponding paper and track call across models.

All 24 Codex A1 calls reported at most 2,048 visible output tokens after subtracting reported reasoning tokens. The CLI manages its own generation settings, and the 2,048-token cap applies to Qwen and Sail.

Metrics are micro-aggregated over PMIDs shared by the model group. Strict validity checks the whole output contract, including the JSON schema, statement templates, target scope, and evidence quotations. Invalid and truncated attempts contribute any recoverable parsed content and otherwise retain their reference facts as false negatives. Unmatched predictions count as false positives relative to the curated annotations. The all-gene scope is comparable across A1/A2/B. The target scope is supplied separately for A1 and A2.

The tables report fact-level precision, recall, and F1. The historical slide figures include example fact counts and evidence ratings under their own protocol. This pilot uses one set of denominators and evaluation rules for all five extractors. [Historical slide reference](../../baselines/slide-reference.csv)

## Eight-paper track comparison

The table uses exact matching against all 89 curated facts on the same eight historical papers. Each row covers eight attempted papers per track.

| Model | A1 exact F1 | A2 exact F1 | B exact F1 | A1 reviewed F1 | Strictly valid A1 / A2 / B |
| --- | ---: | ---: | ---: | ---: | --- |
| Qwen3.5-2B | 1.96% | 1.56% | 1.74% | 3.92% | 1 / 1 / 1 |
| GPT-6.2-Sol (Codex) | 21.79% | 24.14% | 12.70% | 25.64% | 7 / 7 / 7 |
| GLM-5.3 Flash (Sail) | 16.99% | 20.65% | 21.88% | 24.84% | 6 / 7 / 4 |
| DeepSeek V4.1 Flash (Sail) | 16.92% | 17.39% | 14.08% | 20.00% | 6 / 1 / 2 |
| GLM-5.3 (Sail) | 14.40% | 14.67% | 7.48% | 22.40% | 3 / 4 / 1 |

Codex has the highest exact F1 in A1 and A2. GLM-5.3 Flash has the highest exact F1 in B on this eight-paper set. Its B outputs hit the cap on two papers. The Flash and full GLM checkpoints differ in model design and Sail's listed deployment precision. [Sail model catalog](https://docs.sailresearch.com/models)

On the 72 target-gene facts, A2 changed exact F1 relative to A1 by **−0.55, +2.29, +4.07, +0.36, and −0.13 percentage points** in the table's model order. The effect varies by model. A2 used 17 calls per model, compared with eight for A1, and strict validity for a merged A2 paper depends on its individual gene calls.

## Semantic review and cited evidence

GPT-6.2-Astra through Codex reviewed all 1,165 A1 requests across the 24 papers. This includes 359 candidate fact equivalences and 806 citation checks. The judge used the same rubric across extractors, with model labels withheld and source article text supplied for evidence checks. Exact scores come from direct matching. Reviewed fact scores apply accepted equivalents to the original predictions and recompute precision, recall, and F1. The extraction and judging models used by Codex come from the same model family, so the exact scores provide a separate reference.

| Model | Citation checks | Direct experimental | Mean faithfulness / 10 |
| --- | ---: | ---: | ---: |
| Qwen3.5-2B | 99 | 61 | 6.76 |
| GPT-6.2-Sol (Codex) | 243 | 213 | 9.52 |
| GLM-5.3 Flash (Sail) | 192 | 133 | 8.65 |
| DeepSeek V4.1 Flash (Sail) | 158 | 135 | 9.35 |
| GLM-5.3 (Sail) | 114 | 92 | 8.83 |

Citation counts depend on the model's A1 output. These ratings describe the evidence the model supplied with its Task 1 predictions. [Evidence breakdown](evidence_review.csv) · [Individual judge decisions](judge_decisions.jsonl)

## Hosted inference usage

The 147 Sail calls used approximately $0.87 at the listed ASAP token rates, computed from recorded input, cached-input, and output tokens. Model estimates were $0.09 for GLM-5.3 Flash, $0.06 for DeepSeek V4.1 Flash 1017, and $0.72 for GLM-5.3. The [usage audit](run_audit.json) contains the counted tokens and formula inputs. [Sail pricing](https://docs.sailresearch.com/pricing)

## Reproduction and artifacts

- See the [score table](scores.csv), [per-paper table](per_paper.csv), [category scores](category_scores.csv), [per-call audit](call_audit.csv), and [coverage and source hashes](comparison_manifest.json). The [run plan](run_plan.json) records local evaluation paths.
- The 16 new prepared records are kept in the local data build. The [dataset provenance](dataset_provenance.json) records the source and per-record SHA-256 hashes. Regenerate inputs from `data/prepared/papers.jsonl` using the frozen-export section of [Notebook 01](../../../notebooks/01_prepare_data.ipynb) or the commands below. Use the resulting sample and its selection together.
- In [Notebook 02](../../../notebooks/02_run_inference.ipynb), choose `BACKEND`, set the selected sample and model ID, clear `PAPER_IDS`, and set `LIMIT = 0`. Run A1, A2, and B on the eight-paper anchor selection and A1 on the 16-paper extension. For Sail and Codex, set `REPLAY_DATASET` and `REPLAY_SELECTION` together. For Hugging Face, set `DATASET` and `SELECTION`.
- [Notebook 03](../../../notebooks/03_evaluate.ipynb) evaluates saved runs and provides the shared-review cell. Use the same `GROUND_TRUTH` file for all models in a group. [Notebook 04](../../../notebooks/04_compare.ipynb) displays the recorded scores and can recompute them from a run plan with the paths to the new evaluations.
- The raw output, prompt text, per-call settings and validation, exact evaluation rows, and judge responses are retained under the local `outputs/` tree.

The reproducibility check replayed all 20 exact evaluations from saved artifacts, reproduced the judge-request lists, and regenerated the final score tables byte for byte.

```bash
python -m curatebench.export_subset \
  --selection results/experiments/task1_multimodel_gold24_20261117/selection.json \
  --output outputs/benchmark_inputs/task1_multimodel_gold24_20261117/gold24.jsonl

python -m curatebench.export_subset \
  --selection results/experiments/task1_multimodel_gold24_20261117/extension_selection.json \
  --output outputs/benchmark_inputs/task1_multimodel_gold24_20261117/extension16.jsonl
```
