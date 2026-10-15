# Extraction Experiment Tracks

CurateBench keeps gene-discovery difficulty separate from fact-extraction
difficulty. Results from the following tracks must be labelled and reported
separately; they are not interchangeable benchmark conditions.

## Track B — Open extraction (long-term target)

The model receives the paper but no target-gene list. It must identify the
experimentally studied *C. elegans* genes and extract their structured facts.
This is the most realistic end-to-end automation goal and the hardest setting.

Report gene-discovery precision/recall separately from fact-level metrics so a
missed gene can be distinguished from a failed fact extraction.

## Track A1 — Targeted, all genes in one call (current baseline)

The model receives the paper and the complete target-gene list, then returns
one combined response. This matches the current professor-aligned Test A pilot
and measures extraction without requiring open gene discovery.

The frozen 468-paper Gold set contains 440 papers whose targets were found from
title/abstract matching and 28 whose targets required a ground-truth fallback.
The fallback subset must be identified in reports because those target hints
would not be available for a genuinely new paper.

## Track A2 — Targeted, one gene per call (research branch)

The model receives the same paper repeatedly, with one known target gene per
call. A deterministic program merges the resulting gene objects in the frozen
target-list order. This can isolate whether a model fails because it cannot
maintain a large multi-gene JSON response, rather than because it cannot find
the biological facts.

This branch must preserve the same prompt contract, decoding parameters, paper
text, and evaluation rules as A1 except for the extraction unit. It must never
use ground-truth facts to construct or repair predictions. Report calls,
runtime, input/output tokens, failures, and merged-output validation.

## Fair comparison rules

- Freeze the PMID subset before comparing tracks or models.
- Keep raw responses; never silently repair malformed output.
- Report native and repaired results separately if a repair stage is studied.
- Report structural validity separately from biological precision/recall.
- Score only categories with curated ground truth; label other categories as
  unscored until suitable annotations or manual review are available.
- Report strict deterministic scores and LLM-judge-adjusted scores separately.
- Do not present A1/A2 performance as open-extraction (Track B) performance.

