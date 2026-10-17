# Qwen3.5-2B Evaluation Prototype

This report preserves the evaluation performed on 2026-10-15. Its compact
metrics are versioned in [the accompanying CSV](2026-10-15_qwen35-2b_evaluation.csv).
Detailed inference and evaluation artifacts are local-only under `outputs/`
and are excluded from Git.

**Date:** 2026-10-15  
**Source run:** `20260930T155658830111Z_qwen35-v1.1-gold468-mps`  
**Evaluation stage:** deterministic pre-judge prototype  
**Attempted papers:** 67 of 468 selected Gold papers

## Evaluation contract recovered from the project slides

The slides define two related but distinct tasks:

- **Task 1 — ontology-aligned fact extraction:** compare predicted facts with
  curated facts and report precision and recall. A match must preserve the gene,
  category/relation, and ontology term.
- **Task 2 — evidence retrieval:** given a curated fact, judge its retrieved
  evidence for direct experimental support, background-only support,
  interpretive/speculative support, hallucination, and faithfulness from 1–10.

The slides describe Task 1 as exact matching but also show a GPT judge accepting
some semantic or ontology-level near matches. This prototype therefore reports
an exact deterministic score first and exports non-exact same-gene/category
candidates for a separate LLM judge. Judge-adjusted scores must be reported
separately and must never overwrite the deterministic result.

## Run quality

| Metric | Result |
|---|---:|
| Attempted papers | 67 |
| Content-evaluable responses | 23 |
| Strict JSON-valid responses | 22 |
| Strictly contract-valid responses | 1 |
| Invalid responses | 66 |
| Raw-response parse errors | 44 |
| Responses reaching the 2,048-token ceiling | 44 |
| Input-truncated papers | 0 |

One additional contract-invalid response had deterministically recoverable
content, which is why 23 responses are content-evaluable while 22 are strictly
JSON-valid. Structural validity and biological accuracy remain separate metrics.

## Task 1 — deterministic pre-judge result

Only the five categories covered by the supplied Alliance annotations are
scored: biological process, molecular function, cellular component, gene
expression, and disease relevance.

| Scope | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| End-to-end across all 67 attempts | 10 | 202 | 1,050 | 4.72% | 0.94% | 1.57% |
| Conditional on 23 content-evaluable papers | 10 | 202 | 336 | 4.72% | 2.89% | 3.58% |

There are 81 predictions in interactions, pathways, or modifiers. The supplied
ground truth has no annotations for these categories, so the prototype retains
them as `UNSCORED_NO_GROUND_TRUTH` rather than incorrectly counting them as
false positives.

The end-to-end score treats a malformed or truncated response with no usable
content as making no predictions; its curated facts remain false negatives.
This measures the usable output of the native inference protocol, not only the
quality of the minority of responses that completed successfully.

## Evidence checks attached to Task 1 predictions

The current outputs contain 293 evidence strings. After whitespace
normalization:

| Deterministic evidence metric | Result |
|---|---:|
| Evidence found in the supplied paper | 64.51% |
| Evidence not found in the supplied paper | 35.49% |
| Evidence located in Results/Figure sections | 22.18% |
| Evidence located in Introduction/Background | 7.85% |

These are deterministic location checks, not completed Task 2 judge scores.
In particular, appearing in a Results section does not prove that a sentence
directly supports the predicted fact.

The formal Task 2 in the slides starts from **curated facts**. The evidence
numbers above instead evaluate evidence attached to Task 1 model predictions,
so they should be described as an end-to-end grounding diagnostic. A separate
curated-fact Task 2 run is still required for a direct reproduction of the
slides.

## LLM-as-a-judge status

The prototype generated 411 provider-neutral judge requests:

| Judge task | Requests |
|---|---:|
| Task 1 semantic/ontology fact equivalence | 118 |
| Evidence support and faithfulness | 293 |

Each evidence request asks for:

- whether the sentence supports the fact: Yes, Partial/Weak, or No;
- direct experimental, background-only, interpretive/speculative, or other;
- experiment type;
- faithfulness from 1–10; and
- hallucination plus a short reason.

No external judge or API has been called. The exported requests and prompt
bundle are ready for a selected GPT, Claude, local model, or manual audit.

The execution layer was separately smoke-tested on three Task 1 requests with
the same cached Qwen3.5-2B model. All three returned schema-valid JSON and were
successfully applied to the saved evaluation state. Because this is circular
self-judging with the small model under test, it is labelled a plumbing test and
does not change the official deterministic metrics. The sample also produced a
`relation` label that conflicted with its own explanation, supporting the need
for an independent stronger judge and a manually audited calibration sample.

## Reproducible command

```bash
.venv/bin/python curatebench_evaluation.py tracked \
  --run-dir outputs/inference/Qwen_Qwen3.5-2B/runs/20260930T155658830111Z_qwen35-v1.1-gold468-mps \
  --ground-truth data/prepared/papers.jsonl \
  --output-dir outputs/evaluation/qwen35_2b_pilot_20260930
```

The local output directory contains:

```text
fact_level.csv
evidence_level.csv
model_summary.csv
run_quality.csv
summary.json
evaluation_manifest.json
judge_requests.jsonl
judge_prompt_bundle.jsonl
evaluation_state.json
```

## Evaluation policy questions recorded at this stage

1. Which model and version should serve as the LLM judge?
2. Should judge equivalence accept ontology ancestors/descendants, or only true
   synonyms of the curated term?
3. Should native malformed outputs receive the end-to-end zero shown here, and
   should any repair-stage score be reported only as a separate condition?
4. How should interactions, pathways, and modifiers be evaluated when the
   supplied annotations do not contain ground truth for those categories?
5. Should the formal Task 2 curated-fact experiment be run independently from
   this Task 1 end-to-end evidence diagnostic?
6. Which extraction tracks should be prioritized next: open extraction,
   targeted all-gene extraction, or the separate targeted per-gene branch?

