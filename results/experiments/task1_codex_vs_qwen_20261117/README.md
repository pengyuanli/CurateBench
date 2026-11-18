# Task 1: Codex and Qwen on the same eight Gold papers

## Exact-match results

Codex completed all 33 extraction calls across the same eight papers. It produced strictly valid output on seven papers in each track, compared with one per track for Qwen. In blind extraction (B), it matched 16 of 89 curated facts and returned 147 unmatched predictions. Providing target genes improved precision to about 25% for both targeted tracks.

| Track | Extractor | TP / FP / FN | Precision | Recall | F1 | Strictly valid papers |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| A1 | Qwen3.5-2B | 1 / 12 / 88 | 7.69% | 1.12% | 1.96% | 1/8 |
| A1 | GPT-6.2-Sol via Codex | 17 / 50 / 72 | 25.37% | 19.10% | 21.79% | 7/8 |
| A2 | Qwen3.5-2B | 1 / 38 / 88 | 2.56% | 1.12% | 1.56% | 1/8 |
| A2 | GPT-6.2-Sol via Codex | 21 / 64 / 68 | 24.71% | 23.60% | 24.14% | 7/8 |
| B | Qwen3.5-2B | 1 / 25 / 88 | 3.85% | 1.12% | 1.74% | 1/8 |
| B | GPT-6.2-Sol via Codex | 16 / 147 / 73 | 9.82% | 17.98% | 12.70% | 7/8 |

Using the 72 target-gene reference facts to isolate A1 versus A2, Codex F1 was 24.46% for A1 and 26.75% for A2. A2 used 17 calls compared with A1's eight and added four exact matches and 14 unmatched predictions.

In a separate gene-name diagnostic for B, Codex returned all 25 curated paper–gene pairs plus 66 additional pairs. Qwen returned four curated pairs plus one additional pair. Codex's 100% gene-name recall and 17.98% fact recall point to different bottlenecks: finding the gene name and assigning the reference ontology fact.

The exact-score gap also appeared on papers with scorable content from both systems. On those selected overlaps, Codex versus Qwen F1 was 11.76% versus 3.51% for A1 (three papers), 25.85% versus 1.71% for A2 (six), and 11.76% versus 3.51% for B (three). The main scores above include all eight attempts.

## Results after shared semantic review

The same GPT-6.2-Astra judge adjudicated all 654 requests across the two extractors, including 204 candidate fact matches and 450 evidence checks. The following table uses the same 89 reference facts as the exact-match table.

| Track | Extractor | TP / FP / FN | Precision | Recall | F1 | Review coverage |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| A1 | Qwen3.5-2B | 2 / 11 / 87 | 15.38% | 2.25% | 3.92% | 23/23 |
| A1 | GPT-6.2-Sol via Codex | 20 / 47 / 69 | 29.85% | 22.47% | 25.64% | 106/106 |
| A2 | Qwen3.5-2B | 2 / 37 / 87 | 5.13% | 2.25% | 3.12% | 79/79 |
| A2 | GPT-6.2-Sol via Codex | 23 / 62 / 66 | 27.06% | 25.84% | 26.44% | 136/136 |
| B | Qwen3.5-2B | 1 / 25 / 88 | 3.85% | 1.12% | 1.74% | 59/59 |
| B | GPT-6.2-Sol via Codex | 25 / 138 / 64 | 15.34% | 28.09% | 19.84% | 251/251 |

For the 72 supplied-gene facts, Codex's reviewed F1 was 28.78% in A1 and 29.30% in A2. A2's 17 calls yielded three more matches than A1's eight calls on this sample. In blind extraction Codex recovered the most facts on the all-gene denominator, with lower precision than either targeted track.

The earlier Qwen report used an in-session Codex review. Its historical A2 and B reviewed F1 values were 6.25% and 3.48%. The table above rejudges the saved outputs for both extractors with Astra and retains the exact scores as a separate reference. The different review scores show how semantic decisions affect the estimates on a small sample.

## Protocol

- **Inputs and scoring.** This replay uses the same eight full-text records, v1.2 Task 1 contract, target lists, strict validator, normalization, and exact matching as the Qwen pilot. Each archived prompt is checked against its recorded SHA-256 and independently rebuilt before submission. A1 gives the entire target list in one call, A2 makes one call per supplied gene and merges in the original order, and B supplies the paper without a target list. Each Codex call starts in a fresh, isolated session and receives the archived prompt transcript only. Ground truth is read by the scoring program after extraction. [Qwen baseline](../task1_gold8_budgeted_20261016/README.md) · [Frozen sample](../../../data/samples/task1_gold8_budgeted_20261016.jsonl)
- **Generation settings.** Qwen used temperature 0.2, top-p 0.8, top-k 20, seed 42, and a 2,048-token generation cap per call. Codex used GPT-6.2-Sol with low reasoning effort and CLI generation defaults. The CLI receives the same text as a single message containing the original system and user sections. The serving template, sampling, reasoning, tokenizer, and output budget differ across backends. Five Codex B calls reported more than 2,048 output tokens after subtracting reported reasoning tokens. All 25 A1 and A2 calls were within 2,048 on this diagnostic. Interpret this as a comparison of extractor configurations with matched prompt text and scoring. [Codex CLI mode](https://learn.chatgpt.com/docs/non-interactive-mode)
- **Score interpretation.** Exact matches use normalized gene, category, and term label. The 89-fact denominator includes attempted papers with invalid output. FP means unmatched against the supplied annotations under this matcher.

## Semantic review protocol

GPT-6.2-Astra reviews the saved candidate fact pairs and prediction evidence from both extractors. Each batch contains only model-blind cases from one article and one evaluation task. The runner reuses the existing judge criteria and adds the article text for evidence checks. Identical cases share a decision. The evaluator validates each decision and applies the existing one-to-one matching rule to compute the reviewed scores. Evidence review assesses citations attached to Task 1 predictions. [Review runner](../../../curatebench/codex_pilot_review.py)

## Reference point from the slides

Slide 10 reports judge-assessed precision and recall on PMID 18316409 of 36% and 29% for o1, 19% and 21% for GPT-5, and 25% and 14% for GPT-4o. On that same paper in this eight-paper replay, both extractors had zero exact matches in all three tracks. The slide example uses its own prompt run, judgment, and reference denominator. Its scores are contextual reference values. The earlier exploratory one-call Codex smoke test is a separate draw and is excluded from this report. [Original slides, page 10](../../../docs/reference/BioCurateBench_20260412.pptx)

## Files and replay

- [Score table](scores.csv) · [Per-paper scores](per_paper.csv) · [Codex raw responses and prompt references](codex_predictions.jsonl) · [Review decisions and reasons](review_decisions.jsonl) · [Run and file hashes](manifest.json)
- [Extraction runner](../../../curatebench/codex_pilot.py) uses the existing parser, A2 merge, validator, and evaluator. `python -m curatebench.codex_pilot` uses an authenticated Codex CLI and writes full artifacts under the local `outputs/` directory.
- `python -m curatebench.codex_pilot_review` replays the same review protocol against both saved evaluation states. For an audit, the archived case decisions preserve the verdict and reason that were applied to each request.

## Candidate cloud runs

- **Sail Research** provides hosted, per-token inference with OpenAI-compatible Responses and Chat Completions APIs. GLM-5.3-Flash and DeepSeek V4.1 Flash are low-cost candidates, and Gemma 4 31B IT offers a different model family. Use the `asap` tier for a time-limited pilot and check the exact model served by the account. [Models](https://docs.sailresearch.com/models) · [API parameters](https://docs.sailresearch.com/support) · [Pricing](https://docs.sailresearch.com/pricing)
- **Fireworks** offers hosted inference by the token, batch inference, and dedicated deployments. GLM-5.3 Flash is listed as serverless and suitable for long prompts. Fireworks can return a `length` finish reason when `max_tokens` is reached. [GLM-5.3 Flash](https://fireworks.ai/models/fireworks/glm-5p3-flash) · [Decoding settings](https://docs.fireworks.ai/guides/querying-text-models#max-tokens)
- **Modal** offers pay-per-second GPU jobs and hosted endpoints. For a tighter same-family comparison, run Qwen3.5-9B or 27B as a GPU job with the existing Transformers runner, pinned weights, and the same 2,048-token cap and sampling settings. Modal also lists a dedicated Qwen3.5-27B FP8 endpoint, which would introduce quantization and serving-stack differences. [GPU jobs](https://modal.com/docs/guide/gpu) · [Endpoint models](https://modal.com/docs/guide/supported-models)

A rough estimate for one 33-call GLM-5.3 Flash pilot is **$0.07 on Sail ASAP** or **$0.10 on Fireworks serverless**, using the Qwen pilot's 456k input tokens and at most 67.6k completion tokens (2,048 per call) as a proxy. Provider tokenization, hidden reasoning, discounts, and account credit terms affect the actual bill. One hosted model and a one-paper test give a useful check before increasing the budget.
