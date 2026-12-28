# Extraction Experiment Tracks

CurateBench measures two questions separately. Can a model discover the
relevant genes in a paper? Once the genes are known, can it extract their
curated facts?

| Track | Gene hints | Calls per paper | Main comparison |
|---|---|---:|---|
| B | None | 1 | Gene discovery and all-reference fact scores |
| A1 | Entire target list | 1 | Compare with B on all reference facts |
| A2 | One target per call | Number of target genes | Compare with A1 on target-gene facts |

## Track B — Blind extraction

The model receives the paper but no target-gene list. It must identify the
experimentally studied *C. elegans* genes and extract their structured facts.
This tests the end-to-end automation goal.

Report gene-discovery precision/recall separately from fact-level metrics so a
missed gene can be distinguished from a failed fact extraction.

## Track A1 — Targeted, all genes in one call

The model receives the paper and the complete target-gene list, then returns
one combined response. This matches the recorded Test A pilot
and measures extraction without requiring open gene discovery.

The frozen 468-paper Gold set contains 440 papers whose targets were found from
title/abstract matching and 28 whose targets required a ground-truth fallback.
The fallback subset must be identified in reports because those target hints
would not be available for a genuinely new paper.

## Track A2 — Targeted, one gene per call

The model receives the same paper repeatedly, with one known target gene per
call. A deterministic program merges the resulting gene objects in the frozen
target-list order. This can isolate whether a model fails because it cannot
maintain a large multi-gene JSON response, rather than because it cannot find
the biological facts.

This branch must preserve the same prompt contract, decoding parameters, paper
text, and evaluation rules as A1 except for the extraction unit. It must never
use ground-truth facts to construct or repair predictions. Report calls,
runtime, input/output tokens, failures, and merged-output validation.

## Recorded comparisons

Start with the [December Gold24 review](../results/experiments/task1_gold24_reviewed_v2_20261214/README.md).
Notebook 04 shows these v2 scores by default. The [November report](../results/experiments/task1_multimodel_gold24_20261117/three-track/README.md)
uses the same predictions with a different judge and the v1 matching policy.
Use [all three comparisons](../results/README.md) to see the model sets, output limits and overlapping paper samples.

The [first A1/A2 comparison](../results/experiments/2026-10-15_qwen35-2b_a1-vs-a2_pmid12847081.md)
tested one paper with three target genes. Both tracks yielded zero exact
matches, and A2 used about three times the tokens and runtime. The
[two-paper study](../results/experiments/task1_two_paper_pilot_20261016/README.md)
added blind extraction and semantic review. Use
[`notebooks/02_run_inference.ipynb`](../notebooks/02_run_inference.ipynb) for
new runs and [`notebooks/04_compare.ipynb`](../notebooks/04_compare.ipynb) or
[`compare_experiments.py`](../curatebench/compare_experiments.py) for the
three-track comparison.

## Fair comparison rules

- Freeze the PMID subset before comparing tracks or models.
- Keep raw responses; never silently repair malformed output.
- Report native and repaired results separately if a repair stage is studied.
- Report structural validity separately from biological precision/recall.
- Score only categories with curated ground truth; label other categories as
  unscored until suitable annotations or manual review are available.
- Report strict deterministic scores and LLM-judge-adjusted scores separately.
- Do not present A1/A2 performance as open-extraction (Track B) performance.

