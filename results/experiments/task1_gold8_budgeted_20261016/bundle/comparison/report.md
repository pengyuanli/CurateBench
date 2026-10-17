# Task 1 three-track comparison

Score stage: `judge_adjusted_complete`. Common attempted papers scored: 8. See `per_paper.csv` or `comparison.json` for the complete PMID list.

A1 extracts all supplied target genes in one call; A2 makes one call per supplied gene; B extracts without a supplied gene list. These are exploratory results on the common attempted papers.

## Selection coverage

All papers in the same selected PMID set were attempted by all three tracks and included in this comparison. This establishes coverage of that selection, not necessarily of the entire prepared corpus.

| Track | Selected | Attempted | Common scored | Attempted outside common | Selected not attempted |
| --- | ---: | ---: | ---: | ---: | ---: |
| A1 | 8 | 8 | 8 | 0 | 0 |
| A2 | 8 | 8 | 8 | 0 | 0 |
| B | 8 | 8 | 8 | 0 | 0 |

Every precision/recall/F1 value below is micro-aggregated over these common attempted PMIDs. Malformed attempted responses remain in the denominator; selected-but-unattempted papers do not. Ground-truth fact denominators are `TP + FN`, and predicted-fact denominators are `TP + FP`.

## Runs and protocol

| Track | Evaluated papers | Model revision | Prompt version | Temperature / top-p | Output cap | Article section mode |
| --- | ---: | --- | --- | ---: | ---: | --- |
| A1 | 8 | 15852e8c1636 | task1-contract-v1.2 | 0.2 / 0.8 | 2048 | full |
| A2 | 8 | 15852e8c1636 | task1-contract-v1.2 | 0.2 / 0.8 | 2048 | full |
| B | 8 | 15852e8c1636 | task1-contract-v1.2 | 0.2 / 0.8 | 2048 | full |

## Comparable Task 1 scores

Native scores below use **all annotated genes** in each common paper for every track. This gives A1 and B the same reference denominator, but A1 was instructed to extract only selected genes; interpret this as an operational policy comparison, not equal instructions. Each cell is TP/FP/FN, precision, recall, F1.

| Track | TP/FP/FN | Precision | Recall | F1 | Strict-valid papers | Output-cap papers |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A1 | 2/11/87 | 0.154 | 0.022 | 0.039 | 1/8 | 5/8 |
| A2 | 4/35/85 | 0.103 | 0.045 | 0.062 | 1/8 | 5/8 |
| B | 2/24/87 | 0.077 | 0.022 | 0.035 | 1/8 | 6/8 |

For the **A1-versus-A2** question only, the target-gene score restricts GT recall to supplied genes and counts every out-of-target scored prediction as FP:

| Track | TP/FP/FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| A1 | 2/11/70 | 0.154 | 0.028 | 0.047 |
| A2 | 4/35/68 | 0.103 | 0.056 | 0.072 |

A2 minus A1 target F1: +0.025. B minus A1 native F1: -0.004.

## Scores by annotated category

All three columns below use the native all-GT scope on the common papers. Each cell is `TP/FP/FN; precision/recall/F1`. Target-gene-scope category scores for A1/A2 are also in `category_scores.csv`.

| Category | A1 | A2 | B |
| --- | --- | --- | --- |
| biological_processes | 0/6/34; 0.000/0.000/0.000 | 0/22/34; 0.000/0.000/0.000 | 0/9/34; 0.000/0.000/0.000 |
| molecular_functions | 0/1/12; 0.000/0.000/0.000 | 1/2/11; 0.333/0.083/0.133 | 1/7/11; 0.125/0.083/0.100 |
| cellular_component | 0/0/13; 0.000/0.000/0.000 | 1/2/12; 0.333/0.077/0.125 | 0/0/13; 0.000/0.000/0.000 |
| gene_expression | 2/4/24; 0.333/0.077/0.125 | 2/7/24; 0.222/0.077/0.114 | 1/7/25; 0.125/0.038/0.059 |
| relevance_to_disease | 0/0/4; 0.000/0.000/0.000 | 0/2/4; 0.000/0.000/0.000 | 0/1/4; 0.000/0.000/0.000 |

The evaluator scores five Alliance-annotated categories. Interactions, pathways, and modifiers are retained but excluded from TP/FP/FN. Malformed outputs are **not dropped**: parsed content is scored if available; otherwise all corresponding GT remains FN. Precision is reported as 0 when no scored prediction exists.

## Gene discovery (separate from fact correctness)

The reference set is every distinct `facts[].gene_name` in each prepared paper. A discovered gene is any distinct `gene_name` in the saved parsed response, even if it has no extracted facts. Names are normalized and compared exactly; an unparsable or missing parsed response contributes no discovered genes and retains every curated gene as FN. B is the blind gene-discovery result; A1/A2 were given gene labels, so their rows are diagnostics only. Gene discovery does not indicate gene–term fact correctness.

| Track | TP/FP/FN | Precision | Recall | F1 | Parsed lists available |
| --- | ---: | ---: | ---: | ---: | ---: |
| A1 | 6/0/19 | 1.000 | 0.240 | 0.387 | 3/8 |
| A2 | 8/1/17 | 0.889 | 0.320 | 0.471 | 6/8 |
| B (blind) | 4/1/21 | 0.800 | 0.160 | 0.267 | 3/8 |

## Reviewed evidence attached to predictions

These diagnostics cover reviewed evidence only, not a separate curated-fact-to-article Task 2 experiment. The comparison script applies no judgment itself; inspect the saved decisions and per-track judged outputs for their provenance.

| Track | Reviewed sentences / supplied | Mean faithfulness (1–10) | Mean best per reviewed fact (1–10) | Any direct experiment / reviewed fact | Any hallucinated evidence / reviewed fact |
| --- | ---: | ---: | ---: | ---: | ---: |
| A1 | 13/13 | 6.154 | 6.154 | 0.462 | 0.000 |
| A2 | 47/47 | 4.957 | 4.957 | 0.383 | 0.000 |
| B | 43/43 | 3.209 | 3.209 | 0.233 | 0.000 |

## Reproduction and caveats

- A1: run `20261017_qwen35_gold8_a1_v12`; evaluation `outputs/evaluation/20261017_qwen35_gold8_a1_v12/evaluation_state.json`; judged output `outputs/evaluation/20261017_qwen35_gold8_a1_v12/judged`.
- A2: run `20261017_qwen35_gold8_a2_v12`; evaluation `outputs/evaluation/20261017_qwen35_gold8_a2_v12/evaluation_state.json`; judged output `outputs/evaluation/20261017_qwen35_gold8_a2_v12/judged`.
- B: run `20261017_qwen35_gold8_b_v12`; evaluation `outputs/evaluation/20261017_qwen35_gold8_b_v12/evaluation_state.json`; judged output `outputs/evaluation/20261017_qwen35_gold8_b_v12/judged`.
- Prepared paper records: `data/samples/task1_gold8_budgeted_20261016.jsonl`.
- Detailed paper-level metrics are in `per_paper.csv`; machine-readable scores, protocol hashes, and warnings are in `comparison.json`.

Warnings:

- A1 has strict-invalid output(s); they remain in the score denominator.
- A1 lacks a readable parsed gene list for 5 common paper(s); those contribute no discovered genes.
- A2 has strict-invalid output(s); they remain in the score denominator.
- A2 lacks a readable parsed gene list for 2 common paper(s); those contribute no discovered genes.
- B has strict-invalid output(s); they remain in the score denominator.
- B lacks a readable parsed gene list for 5 common paper(s); those contribute no discovered genes.
