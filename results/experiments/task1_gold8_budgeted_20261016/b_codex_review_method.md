# B-track semantic review: eight-paper budgeted pilot

This is an **in-session Codex-assisted review of saved requests**, not an independent API-judge experiment. The complete decision set is [`b_codex_review_decisions.jsonl`](b_codex_review_decisions.jsonl). It covers every one of the 59 exported B requests: 16 Task 1 candidate fact pairs and 43 predicted-fact evidence sentences. Only PMIDs 21253570, 21906946, and 22822152 produced content-evaluable B outputs; the other five attempted papers generated no judgeable statements. No decisions or positive scores were invented for them.

## Inputs and provenance

- Evaluation: `outputs/evaluation/20261017_qwen35_gold8_b_v12/`; request file SHA-256 `16b378a00c2d8752f99ff195ba1f682b2ca6499c2fcb880d36a20c631a057770`.
- Prepared source text and annotations: `data/samples/task1_gold8_budgeted_20261016.jsonl`; full-sample SHA-256 `508ccda4f43dbeecea057588d920309e3ad026e73398545f7f78ca352a65772e` (as recorded in the evaluation manifest).
- Model raw and parsed outputs: `outputs/inference/Qwen_Qwen3.5-2B/runs/20261017_qwen35_gold8_b_v12/`.
- Decision file SHA-256 `675c86a8731437349c7867d20fb84926cc0c5850802fcc47250e726ad3d35434`.

The 13 decisions for PMID 22822152 were reused **unchanged** from the earlier two-paper B pilot. Before reuse, the full 13-request JSON subset was compared byte-for-byte (SHA-256 `0c0d46f35b882d08cf4c9d63e367e71aef25760ffe0c2b477557f7d497e978bb` in both evaluations); the prepared PMID record matched byte-for-byte (`adcea7147ef4cb79b4f9f1ce83a469c05958c570c16aa391422e0bd99c112a83`); and the old/new B raw and parsed files matched (`63313491448ba4bed54601084e4b97e6014496a699e141ad8887714e08e3667b` and `ad39fb218d4514baecc466c64dbfb39e6028a4849669d75897d8d6ee67ea6e73`). The copied decision lines were also diffed against the prior file with no changes. The remaining 46 decisions, for PMIDs 21253570 and 21906946, were newly reviewed against their prepared paper text, reference facts, parsed statements, and cited source sentences.

## Decision rules and checks

Task 1 equivalence required the same gene, scored category, and ontology concept, not merely a related biological theme. For PMID 21253570, broad osmoregulation, individual osmotic-stress phenotypes, and broad hypodermis expression were not treated as exact matches to *response to osmotic stress* or *hyp7 syncytium*. Four repeated hypodermis predictions received separate recorded decisions but no duplicate credit. For PMID 21906946, generic lipid metabolism, generic lipase activity, and generic involvement in autophagy were not treated as exact matches to *triglyceride catabolism*, *triacylglycerol lipase activity*, or *positive regulation of macroautophagy*. The previously reviewed LAAT-1 lysine-export molecular-function match is the sole accepted candidate pair in this set; the other judged true positive, LIPL-4 intestine expression, was already a deterministic match.

Evidence was judged for the **specific predicted statement**, including category meaning. A true quotation about an RNAi screen does not support a hypodermal-expression statement; coexpression/genetic suppression does not establish a direct physical interaction; a transcription-factor family label is not a protein interaction; and upstream regulation does not establish pathway membership. Experimental result statements were distinguished from background and author speculation. The altered word `osmosensitive` in PMID 21253570 where the source reads `osmoresponsive`, and the two previously noted near-verbatim LAAT-1 excerpts, fail exact-string provenance but preserve a real source claim; they are not classified as fabricated evidence. Consequently, the deterministic `hallucinated_evidence_rate` (a nonverbatim proxy) and the semantic `sentence_hallucinated_rate` measure different things.

The scored-false-positive queue was audited for missed semantic matches. Of 25 deterministic scored false positives, 16 had a candidate-equivalence request. The other nine had **no same-paper, same-gene, same-category reference fact at all** (four OSM-8 molecular-function claims, two PHA-4 molecular-function/expression claims, and three TOR biological-process/molecular-function/expression claims). Therefore no zero-lexical-overlap candidate was omitted from semantic review; no score was changed outside the recorded decisions. Interactions and pathways are retained for evidence review but are unscored because this supplied reference set lacks those annotation categories.

The saved decisions were applied using:

```bash
.venv/bin/python -m curatebench_evaluation apply-judge \
  --evaluation-dir outputs/evaluation/20261017_qwen35_gold8_b_v12 \
  --decisions results/experiments/task1_gold8_budgeted_20261016/b_codex_review_decisions.jsonl \
  --output-dir outputs/evaluation/20261017_qwen35_gold8_b_v12/judged
```

The application recognized all 59 decisions with zero unknown IDs and reported `score_stage=judge_adjusted_complete`. Across all eight attempted papers and 89 supplied ground-truth facts, B has Task 1 TP 2, FP 24, FN 87, precision 0.0769, recall 0.0225, F1 0.0348. Only three papers were content-evaluable and one was strictly format-valid; the all-eight denominator correctly includes missed facts from the five papers without usable output. This is a small, deliberately budgeted workflow check, not a model-wide performance estimate. The evidence review is diagnostic for predicted Task 1 statements, not a separate formal Task 2 retrieval experiment.
