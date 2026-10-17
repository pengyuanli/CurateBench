# Task 1 three-track comparison

Score stage: `judge_adjusted_complete`. Common papers: 2 (18316409, 22822152).

A1 extracts all supplied target genes in one call; A2 makes one call per supplied gene; B extracts without a supplied gene list. These are exploratory results on the common papers, not a full-benchmark score.

## Runs and protocol

| Track | Evaluated papers | Model revision | Prompt version | Temperature / top-p | Output cap | Article section mode |
| --- | ---: | --- | --- | ---: | ---: | --- |
| A1 | 2 | 15852e8c1636 | task1-contract-v1.2 | 0.2 / 0.8 | 2048 | full |
| A2 | 2 | 15852e8c1636 | task1-contract-v1.2 | 0.2 / 0.8 | 2048 | full |
| B | 2 | 15852e8c1636 | task1-contract-v1.2 | 0.2 / 0.8 | 2048 | full |

## Comparable Task 1 scores

Native scores below use **all annotated genes** in each common paper for every track. This gives A1 and B the same reference denominator, but A1 was instructed to extract only selected genes; interpret this as an operational policy comparison, not equal instructions. Each cell is TP/FP/FN, precision, recall, F1.

| Track | TP/FP/FN | Precision | Recall | F1 | Strict-valid papers | Output-cap papers |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A1 | 0/7/24 | 0.000 | 0.000 | 0.000 | 0/2 | 1/2 |
| A2 | 2/17/22 | 0.105 | 0.083 | 0.093 | 0/2 | 1/2 |
| B | 1/4/23 | 0.200 | 0.042 | 0.069 | 0/2 | 1/2 |

For the **A1-versus-A2** question only, the target-gene score restricts GT recall to supplied genes and counts every out-of-target scored prediction as FP:

| Track | TP/FP/FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| A1 | 0/7/23 | 0.000 | 0.000 | 0.000 |
| A2 | 2/17/21 | 0.105 | 0.087 | 0.095 |

A2 minus A1 target F1: +0.095. B minus A1 native F1: +0.069.

## Scores by annotated category

All three columns below use the native all-GT scope on the common papers. Each cell is `TP/FP/FN; precision/recall/F1`. Target-gene-scope category scores for A1/A2 are also in `category_scores.csv`.

| Category | A1 | A2 | B |
| --- | --- | --- | --- |
| biological_processes | 0/4/8; 0.000/0.000/0.000 | 0/11/8; 0.000/0.000/0.000 | 0/2/8; 0.000/0.000/0.000 |
| molecular_functions | 0/0/3; 0.000/0.000/0.000 | 1/0/2; 1.000/0.333/0.500 | 1/0/2; 1.000/0.333/0.500 |
| cellular_component | 0/0/5; 0.000/0.000/0.000 | 1/2/4; 0.333/0.200/0.250 | 0/0/5; 0.000/0.000/0.000 |
| gene_expression | 0/3/4; 0.000/0.000/0.000 | 0/3/4; 0.000/0.000/0.000 | 0/1/4; 0.000/0.000/0.000 |
| relevance_to_disease | 0/0/4; 0.000/0.000/0.000 | 0/1/4; 0.000/0.000/0.000 | 0/1/4; 0.000/0.000/0.000 |

The evaluator scores five Alliance-annotated categories. Interactions, pathways, and modifiers are retained but excluded from TP/FP/FN. Malformed outputs are **not dropped**: parsed content is scored if available; otherwise all corresponding GT remains FN. Precision is reported as 0 when no scored prediction exists.

## Gene discovery (separate from fact correctness)

The reference set is every distinct `facts[].gene_name` in each prepared paper. A discovered gene is any distinct `gene_name` in the saved parsed response, even if it has no extracted facts. Names are normalized and compared exactly; an unparsable or missing parsed response contributes no discovered genes and retains every curated gene as FN. B is the blind gene-discovery result; A1/A2 were given gene labels, so their rows are diagnostics only. Gene discovery does not indicate gene–term fact correctness.

| Track | TP/FP/FN | Precision | Recall | F1 | Parsed lists available |
| --- | ---: | ---: | ---: | ---: | ---: |
| A1 | 2/0/3 | 1.000 | 0.400 | 0.571 | 1/2 |
| A2 | 3/0/2 | 1.000 | 0.600 | 0.750 | 2/2 |
| B (blind) | 1/0/4 | 1.000 | 0.200 | 0.333 | 1/2 |

## Reviewed evidence attached to predictions

These diagnostics cover reviewed evidence only, not a separate curated-fact-to-article Task 2 experiment. The comparison script applies no judgment itself; inspect the saved decisions and per-track judged outputs for their provenance.

| Track | Reviewed sentences / supplied | Mean faithfulness (1–10) | Mean best per reviewed fact (1–10) | Any direct experiment / reviewed fact | Any hallucinated evidence / reviewed fact |
| --- | ---: | ---: | ---: | ---: | ---: |
| A1 | 7/7 | 5.143 | 5.143 | 0.429 | 0.000 |
| A2 | 25/25 | 4.000 | 4.000 | 0.320 | 0.000 |
| B | 8/8 | 4.750 | 4.750 | 0.500 | 0.000 |

## Reproduction and caveats

- A1: run `20261016T234338364512Z_task1-a1-two-paper-pilot`; evaluation `outputs/evaluation/task1_a1_two_paper_pilot_20261016/evaluation_state.json`; judged output `outputs/evaluation/task1_a1_two_paper_pilot_20261016/judged`.
- A2: run `20261016T235018454008Z_task1-a2-two-paper-pilot`; evaluation `outputs/evaluation/task1_a2_two_paper_pilot_20261016/evaluation_state.json`; judged output `outputs/evaluation/task1_a2_two_paper_pilot_20261016/judged`.
- B: run `20261017T000001242198Z_task1-b-two-paper-pilot`; evaluation `outputs/evaluation/task1_b_two_paper_pilot_20261016/evaluation_state.json`; judged output `outputs/evaluation/task1_b_two_paper_pilot_20261016/judged`.
- Prepared paper records: `data/samples/task1_pilot_2papers_20261016.jsonl`.
- Detailed paper-level metrics are in `per_paper.csv`; machine-readable scores, protocol hashes, and warnings are in `comparison.json`.

Warnings:

- A1 has strict-invalid output(s); they remain in the score denominator.
- A1 lacks a readable parsed gene list for 1 common paper(s); those contribute no discovered genes.
- A2 has strict-invalid output(s); they remain in the score denominator.
- B has strict-invalid output(s); they remain in the score denominator.
- B lacks a readable parsed gene list for 1 common paper(s); those contribute no discovered genes.
