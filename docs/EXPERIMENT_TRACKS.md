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

## Track A1 — Targeted, all genes in one call

The model receives the paper and the complete target-gene list, then returns
one combined response. This matches the recorded Test A pilot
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

The first controlled A2 prototype has now been run on PMID 12847081 and
compared with the existing A1 result for the same paper. The model revision,
paper text, prompt contract, decoding settings, and evaluator were held fixed;
the principal experimental variable was whether all three labelled genes were
requested together (A1) or in three separate calls (A2). This one-paper,
exact-matching, deterministic pre-judge result did **not** show an improvement:
both tracks had zero TP, while A2 produced more FP and used about three times
the tokens and runtime. Two A2 calls also ignored their requested gene and
returned `jac-1`/`JAC-1`. See the
[prototype report](../results/experiments/2026-10-15_qwen35-2b_a1-vs-a2_pmid12847081.md)
for the audited outputs and exact numbers.

## Current experiment status

The [24-paper Gold report](../results/experiments/task1_multimodel_gold24_20261117/three-track/README.md)
shows B gene discovery and fact scores together with the matched A1/A2
comparisons. Each model and track has an explicit coverage record.

The main planned comparison is B versus A1: no gene hints versus the supplied
target list. Both conditions use the shared task contract, source papers, model,
decoding settings, and evaluation policy; their scope instruction records
whether the target list is supplied. A2 is a complementary comparison of
multi-gene and per-gene orchestration, not a substitute for the open condition.

The completed 67-paper Qwen pilot is A1, and the earlier one-paper
decomposition prototype is A1/A2. A later
[fixed two-paper pilot](../results/experiments/task1_two_paper_pilot_20261016/README.md)
ran A1, A2, and B on the same papers with the same model revision, prompt
contract, and decoding configuration. It reports strict and reviewed fact
scores, format failures, per-category metrics, gene discovery, and cost. This
small pilot demonstrates the targeted-versus-open comparison interface; it is
not a full-Gold performance estimate. Use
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

