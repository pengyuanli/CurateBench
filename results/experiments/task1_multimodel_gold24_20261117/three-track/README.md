# Task 1 Gold blind and targeted extraction

The primary track is **B**, blind extraction from the paper alone. A1 supplies all target genes in one call. A2 supplies one target gene per call and merges the outputs. The three tracks use the same frozen selection of 24 Gold papers. Eight extractors are included.

## Blind extraction (B)

Fact scores use 329 curated facts. Gene discovery separately checks whether the model names the curated genes. A returned gene can count toward gene discovery even if its fact statements miss the curated annotations.

| Model | Fact precision | Fact recall | Exact fact F1 | Reviewed fact F1 | Gene discovery F1 | Strictly valid |
| --- | --- | --- | --- | --- | --- | --- |
| GPT-6.2-Sol (Codex) | 13.68% | 19.45% | 16.06% | 18.82% | 38.98% | 23/24 |
| GLM-5.3 Flash (Sail) | 29.81% | 9.42% | 14.32% | 16.63% | 50.43% | 7/24 |
| DeepSeek V4.1 Flash (Sail) | 19.75% | 9.42% | 12.76% | 16.87% | 64.29% | 11/24 |
| Gemma 4 31B IT (Sail) | 17.83% | 8.51% | 11.52% | 14.81% | 63.51% | 0/24 |
| GLM-5.3 (Sail) | 33.90% | 6.08% | 10.31% | 11.86% | 31.25% | 3/24 |
| Qwen3.6-35B-A3B (Sail) | 15.91% | 6.38% | 9.11% | 12.58% | 50.42% | 2/24 |
| Kimi K3.1 Pro (Sail) | 29.17% | 2.13% | 3.97% | 5.10% | 18.39% | 4/24 |
| Qwen3.5-2B | 5.06% | 1.22% | 1.96% | 4.90% | 24.18% | 3/24 |

Kimi hit the completion cap and failed JSON parsing on the same 19 papers. Sail reported a median 1,879.5 reasoning tokens per B call. Gemma returned scorable content on 21 papers and failed the strict raw-JSON check on all 24. The format and accuracy columns expose both effects.

## Targeting experiments (A1 and A2)

The exact F1 columns use the same 329 facts as B. The last column measures the change from A1 to A2 on the 243 target-gene facts. A1 and B each use 24 calls per model. A2 uses 47.

| Model | B exact F1 | A1 exact F1 | A2 exact F1 | A1 reviewed F1 | A2 reviewed F1 | A2 minus A1 target F1 |
| --- | --- | --- | --- | --- | --- | --- |
| Qwen3.5-2B | 1.96% | 1.49% | 2.48% | 4.96% | 7.04% | +1.13 pp |
| GPT-6.2-Sol (Codex) | 16.06% | 20.41% | 21.44% | 22.26% | 23.20% | +0.98 pp |
| GLM-5.3 Flash (Sail) | 14.32% | 13.11% | 15.01% | 18.03% | 19.07% | +2.26 pp |
| DeepSeek V4.1 Flash (Sail) | 12.76% | 14.25% | 13.16% | 18.14% | 16.99% | -1.41 pp |
| GLM-5.3 (Sail) | 10.31% | 14.52% | 13.41% | 18.27% | 19.11% | -1.92 pp |
| Kimi K3.1 Pro (Sail) | 3.97% | 11.56% | 19.05% | 12.56% | 21.65% | +8.66 pp |
| Gemma 4 31B IT (Sail) | 11.52% | 11.49% | 11.16% | 17.02% | 16.94% | -0.49 pp |
| Qwen3.6-35B-A3B (Sail) | 9.11% | 11.99% | 12.73% | 17.41% | 17.45% | +0.70 pp |

With each model weighted equally, mean reviewed fact F1 was 12.70% in B, 16.08% in A1, and 17.68% in A2. On the target-gene exact metric, A2 improved over A1 for five of eight models. Kimi had the largest gain at 8.66 percentage points.

## Historical Task 1 slide example

Slide 10 shows a judge-scored example for PMID 18316409. The precision and recall columns below use the rounded values shown on the slide. The F1 column is calculated from the displayed TP and FP counts and the 14 reference facts implied by the recall values. [Project slides, page 10](../../../../docs/reference/BioCurateBench_20260412.pptx)

| Model | TP | FP | Precision | Recall | Derived F1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| o1 | 4 | 7 | 36% | 29% | 32.00% |
| GPT-5 | 3 | 13 | 19% | 21% | 20.00% |
| GPT-4o | 2 | 6 | 25% | 14% | 18.18% |

The current 24-paper study includes PMID 18316409 with 12 scored reference facts. On that paper in B, GLM-5.3 Flash had the highest exact and reviewed fact F1 at 22.22%. The historical slide and current study have different reference counts for the example and different sample sizes for the headline results. A paired model ranking would require scoring both sets of predictions with the same reference facts and matching rules. [Current per-paper scores](per_paper.csv)

## Coverage and interpretation

- All eight models completed all 24 papers in B, A1, and A2.
- The sample combines the original eight papers with an additional 16 chosen by fixed hashes within four paper-length strata. The [sample and selection rules](../cohort.json) record the design.
- The parser preserves the raw output and scores recoverable facts from contract-invalid responses. An attempt with no recoverable content keeps its reference facts in the denominator. Strict validity measures adherence to the full output contract.
- Corresponding paper and track calls share the same prompt bytes, confirmed by the call audit. Qwen3.5-2B uses the pinned MPS checkpoint and a 2,048-token cap. Codex uses low reasoning with CLI-managed generation. Sail uses minimal reasoning and a 2,048-token cap, with temperature 0.2 and top-p 0.8 where supported. Kimi requires server-managed sampling with fixed top-p 0.95. Qwen3.6 uses Flex batch. [Sail model catalog](https://docs.sailresearch.com/models) · [Sail service tiers](https://docs.sailresearch.com/service-tiers)
- Exact metrics come from direct structured matching. Reviewed metrics apply a shared GPT-6.2-Astra equivalence rubric with extractor labels withheld. The judge adjudicates candidate pairs exported by the exact evaluator. The original A1 reviews are reused for the five original models. This extension reviews fact equivalence. The earlier A1 citation analysis is available in the [initial report](../README.md#semantic-review-and-cited-evidence).

## Artifacts and reproduction

Use the frozen samples from [Notebook 01](../../../../notebooks/01_prepare_data.ipynb), run a backend and track in [Notebook 02](../../../../notebooks/02_run_inference.ipynb), evaluate and review in [Notebook 03](../../../../notebooks/03_evaluate.ipynb), then compare using the run plan in [Notebook 04](../../../../notebooks/04_compare.ipynb). For a fresh 24-paper run, clear `PAPER_IDS`, set `LIMIT = 0`, and use the exported `gold24.jsonl` with [the frozen selection](../selection.json). For Qwen3.6 set `SAIL_TIER = "flex"`. The run plan points to the local evaluation states retained under `outputs/`.

- [Fact scores](scores.csv) · [Per-paper facts](per_paper.csv) · [Fact categories](category_scores.csv) · [Gene discovery](gene_discovery.csv)
- [Fact-equivalence decisions](judge_decisions.jsonl) · [Per-call audit](call_audit.csv) · [Usage audit](run_audit.json) · [Coverage](coverage.json) · [Run plan](run_plan.json) · [Source and artifact hashes](comparison_manifest.json)

The completion runs reported here include 423 additional Sail calls and an estimated $4.25 of token usage. [Sail pricing](https://docs.sailresearch.com/pricing)
