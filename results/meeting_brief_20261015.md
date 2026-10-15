# CurateBench Meeting Brief — 2026-10-15

## What is complete

The project now has one reproducible path from normalized Alliance papers and
annotations, through provenance-tracked local inference, to deterministic Task
1 scores, evidence-location diagnostics, and a model-neutral LLM-judge queue.

For every attempted paper, the inference run preserves the exact prompt, raw
response, parsed response, validation failures, token counts, runtime, model
revision, and experiment metadata. The evaluation stage keeps output-format
failure separate from biological-content accuracy.

## Current pilot result

The first tracked Qwen3.5-2B Gold pilot was intentionally stopped after 67 of
468 selected papers once a systematic output failure was clear. Because it was
stopped with Ctrl-C, its source manifest still says `running`; the evaluator
uses the 67 completed per-paper metadata records and does not count the
prompt-only 68th paper.

| Metric | Result |
|---|---:|
| Completed paper attempts | 67 |
| JSON-valid responses | 22 |
| Content-evaluable responses | 23 |
| Responses reaching the 2,048-token ceiling | 44 |
| Task 1 TP / FP / FN | 10 / 202 / 1,050 |
| Task 1 precision / recall / F1 | 4.72% / 0.94% / 1.57% |

Task 1 scores cover only the five categories present in the supplied ground
truth. The 81 interaction, pathway, and modifier predictions are retained for
inspection but are not incorrectly counted as false positives.

The low end-to-end score is itself a pilot finding: the small model frequently
repeats material until it reaches the output ceiling, and even its parseable
facts rarely match the curated ontology term exactly. It does not indicate a
broken evaluator.

## Evaluation and judge status

Deterministic evaluation is complete for this pilot. It produced 411 judge
requests:

- 118 non-exact, same-gene/category Task 1 pairs for semantic-equivalence review;
- 293 evidence sentences for support, experimental-evidence, faithfulness, and
  hallucination review.

The request schema, prompts, unique IDs, validation/application logic, and
one-to-one score recomputation are implemented. A final independent judge has
not been selected or called, so the reported Task 1 numbers remain explicitly
`deterministic_pre_judge`.

Before treating judge-adjusted metrics as benchmark results, the project needs
to freeze:

1. the independent judge model and exact version, plus API access/budget;
2. whether synonyms only—or ontology ancestor/descendant relations—count as a
   Task 1 match;
3. whether the slides' formal Task 2 (curated fact + paper) should be run as a
   separate experiment from evidence attached to Task 1 predictions; and
4. what paper context the Task 2 judge should receive.

The complete judge plumbing was smoke-tested on three Task 1 requests with the
cached Qwen3.5-2B: all three produced schema-valid decisions on the first
attempt, and all three were successfully applied as a partial judge run. This
is execution evidence only, not an official result. The trial also demonstrated
why the same small model should not judge itself: at least one `relation` label
was inconsistent with its own written explanation.

## Extraction tracks

The experiments are kept separate rather than mixing their claims:

- **Open/blind extraction:** no target-gene list; this remains the ideal final
  use case.
- **Targeted all-gene extraction:** provide the known paper-level gene set in
  one call; this is the current baseline.
- **Targeted one-gene-per-call extraction:** run one known target at a time and
  merge deterministically; this is a separate research branch for testing
  whether smaller models perform better on a narrower task.

## Five-minute meeting walkthrough

1. Start with this page and explain the end-to-end pipeline in one sentence.
2. Show the six pilot numbers above, then open
   `local_outputs/Qwen_Qwen3.5-2B/runs/20260930T155658830111Z_qwen35-v1.1-gold468-mps/raw/9166416.txt`
   as a concrete repeated/truncated-output example.
3. Open the first few records in
   `evaluation_outputs/qwen35_2b_pilot_20260930/judge_prompt_bundle.jsonl` to
   show that ambiguous cases are already packaged for judging. Optionally show
   `evaluation_outputs/qwen35_2b_self_judge_smoke_20261015/manifest.json` to
   demonstrate that the execution and partial score-recomputation path ran.
4. Finish with `docs/EXPERIMENT_TRACKS.md` and ask the professor to choose the
   judge policy and the next controlled extraction track.

## Supporting artifacts

- Detailed evaluation report: `results/qwen35_2b_evaluation_prototype_20261015.md`
- Inference failure analysis: `results/qwen35_2b_pilot_20260930.md`
- Machine-readable headline row: `results/qwen35_2b_evaluation_summary_20261015.csv`
- Experimental-track definitions: `docs/EXPERIMENT_TRACKS.md`
- Evaluation implementation: `curatebench_evaluation.py`
- Judge execution implementation: `curatebench/judge_runner.py`
- Evaluation tests: `tests/test_evaluation.py`

The GPT/Claude numbers in the professor's slides are illustrative results for a
single paper, not a directly comparable leaderboard against this 67-paper Qwen
aggregate.
