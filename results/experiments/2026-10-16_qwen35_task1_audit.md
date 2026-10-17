# Qwen3.5-2B Task 1 pipeline audit and controlled diagnostics

Date: 2026-10-16. These are development diagnostics, **not** a new Gold-set
benchmark result. Model revision `15852e8c16360a2fea060d615a32b45270f8a8fc`
and prepared-dataset SHA-256 `1825f99853dd31f9faf8d1e7ad147ec805bfe8f6e9dbd4ffbd30fc00bac1ec61`
match the historical local run. Full prompts, raw responses, manifests and
per-paper evaluations are preserved under local `outputs/` or its historical
`local_outputs/` compatibility path; they are intentionally not committed.
The machine's cached checkpoint was reused without downloading a new model.

## What the audit found

- The prepared-data → Task 1 A1/A2/B inference → tracked evaluation → optional
  semantic judge → A1/A2 comparison path is wired up. The seven-field JSON
  contract follows the slide/reference-notebook categories. A2 is a separate
  experimental branch; the original design compares Test A (gene hints) with
  Test B (no hints).
- The historical A1 Gold run stopped after 67 papers. Of these, 44 reached the
  2,048-token output cap and 44 had parse errors (43 of those overlap). The
  all-GT deterministic score was 10 TP / 202 FP / 1,050 FN. Test A requested
  only named target genes, however; 244 of those FN were for **unrequested**
  genes. The additional target-scoped, pre-judge score is 10 TP / 202 FP /
  806 FN (precision 0.0472, recall 0.0123, F1 0.0195). This is still poor.
  Among these 67 papers, six target lists came from a ground-truth fallback
  rather than title/abstract matching; that condition must be disclosed.
- The old A2 experiment on PMID 12847081 was not a reliable demonstration
  that single-gene curation is intrinsically worse. Two of its three calls
  answered `jac-1` although another gene was requested. In the long paper,
  the target instruction appeared only before the body. The inference runner
  itself did not show an obvious loading or token-slicing bug.
- Current exact Task 1 matching is **gene–category–ontology-term** matching.
  Prepared facts retain relation IDs, but the evaluator does not yet score
  relation correctness. The slides' formal Task 2 takes a *given curated fact*
  and retrieves support; the current evidence checks on Task 1 predictions
  are diagnostics, not that full Task 2 benchmark. Slide GPT/Claude fact counts
  are not same-subset precision/recall baselines for the Qwen runs.

## Frozen diagnostic cases

The cases were chosen *before* the new runs to cover three observed failure
modes: PMID 12847081 (A2 ignored targets), 9166416 (repetition/truncation),
and 11257122 (old run had nonzero exact TP, so a regression check). They are
not a random or held-out sample. The subsequent greedy-decoding check uses a
1,536-token cap to bound laptop runtime; all other rows use 2,048. Its output
is therefore **not** a clean temperature-only quality comparison.
TP/FP/FN below are Test A target-gene-scope, exact pre-judge counts; an
unparseable response receives no predictions and all target facts as FN.
The [machine-readable table](2026-10-16_qwen35_task1_audit.csv) includes run IDs.

| PMID / track | Change from historical v1.1 full-text, T=0.7/p=0.8 | JSON | Target genes obeyed | TP / FP / FN | Interpretation |
|---|---|---:|---:|---:|---|
| 12847081 / A1 | Historical | yes | no | 0 / 4 / 13 | Only `jac-1` returned |
| 12847081 / A2 | Historical | yes | no | 0 / 14 / 13 | Two calls ignored their target |
| 12847081 / A1 | `task1-contract-v1.2` trailing scope cue | yes | yes | 0 / 10 / 13 | Scope improved; facts did not |
| 12847081 / A2 | Same v1.2 cue, one gene per call | yes | yes | 0 / 12 / 13 | All three calls obeyed target; no exact TP |
| 12847081 / A1 | v1.2 plus Results/figures-only context | no | no | 0 / 0 / 13 | Hit output cap; zero FP is **not** success |
| 12847081 / A1 | v1.1, greedy T=0, 1,536-token cap | no | no | 0 / 0 / 13 | Hit cap mid-JSON; raw output had distinct facts, not an obvious repeated loop |
| 9166416 / A1 | Historical | no | no | 0 / 0 / 36 | Hit output cap |
| 9166416 / A1 | v1.1, text sampling T=1/p=1 | yes | yes | 0 / 8 / 36 | Completed JSON; no exact TP |
| 9166416 / A1 | v1.2, text sampling T=1/p=1 | yes | yes | 0 / 12 / 36 | Completed JSON; no exact TP |
| 11257122 / A1 | Historical | yes | yes | 5 / 18 / 24 | Existing nonzero-TP case |
| 11257122 / A1 | v1.2, text sampling T=1/p=1 | yes | yes | 1 / 3 / 28 | Precision rose, recall/F1 fell; evidence mostly non-verbatim |

`task1-professor-contract-v1.1` and `task1-contract-v1.2` are full version
identifiers; their contract SHA-256 values are `7406fa6c…` and `d7393532…`
respectively. The older prompt and its historical hash are unchanged. The
v1.2 cue is general and contains no gold facts. A1 and A2 use the same
category/schema rules and paper text; only target-list cardinality differs.

## Decisions and remaining work

The prompt-position fix is useful for **target adherence**, but these tests do
not show better biological extraction. Changing to the model card's
non-thinking text sampling helped one truncated response finish, not score
more correct facts. Shorter Results-only context failed on the tested paper.
Greedy T=0 also failed to complete this one paper under the deliberately
smaller 1,536-token cap. That result cannot isolate temperature from the cap
and does not justify claiming greedy decoding is generally better or worse.
None of these changes is justified as the new default official benchmark
configuration yet, and a 468-paper rerun would be premature.

The next experiment should pre-register a small common PMID set (including
cases not used above), compare one factor at a time, and report JSON
completion, target adherence, verbatim evidence, exact target-scoped score,
and independently reviewed semantic matches side by side. If Qwen3.5-2B
still fabricates ontology terms or copies one fact across categories, the
substantive change is likely a stronger model or a staged
evidence-extraction/ontology-linking design—not relaxing the scorer or
selecting only favorable papers. A relation-aware Task 1 metric and the
slides' standalone curated-fact Task 2 remain separate follow-up work.
