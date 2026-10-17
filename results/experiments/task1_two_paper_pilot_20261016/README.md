# Task 1: two-paper A1/A2/B pilot

This small, fixed-sample experiment exercises the complete **fact-extraction**
workflow: prepared paper → three inference conditions → format checks → exact
gene–term scoring → recorded semantic review → common-paper comparison. It is a
workflow pilot, **not** a score for the 468-paper Gold benchmark. The model
produced some biologically useful material, but its structured-output
reliability on these two papers was poor.

## Experiment design

The [frozen selection](../../../data/selection/task1_pilot_2papers_20261016.json)
contains PMID **18316409** and **22822152**. The
[prepared sample](../../../data/samples/task1_pilot_2papers_20261016.jsonl)
contains their cleaned paper sections, target-gene labels, and curated facts;
its [provenance manifest](../../../data/samples/task1_pilot_2papers_20261016.manifest.json)
records byte-identical source-line hashes from the full local prepared data.
Together the papers have 24 scored reference facts across five genes. A1/A2
were given two target genes per paper; those lists came from title/abstract
matching, not from annotation fallback. One reference fact belongs to a gene
outside those target lists, so targeted and all-ground-truth recall have
different denominators (23 versus 24). The prepared records contain reference
facts for evaluation, but the inference prompt builder renders paper sections
and (for A1/A2) target gene names only; it does not render those facts.

| Track | Input gene information | Calls | Purpose |
| --- | --- | ---: | --- |
| A1 | Both target genes together | 2 | Targeted extraction in one response per paper |
| A2 | One target gene at a time | 4 | Test whether splitting the response helps |
| B | No target list | 2 | Blind gene discovery plus extraction |

All calls used `Qwen/Qwen3.5-2B`, resolved revision
`15852e8c16360a2fea060d615a32b45270f8a8fc`, full paper sections,
`task1-contract-v1.2` (contract SHA-256
`d7393532ca7e32414b1163b79d32321deb5144260e55029972e8c5242f962abb`),
Qwen thinking disabled, MPS/float16, seed 42, temperature 0.2, top-p 0.8,
top-k 20, 50,000 input-token ceiling, and 2,048 output-token ceiling. A1/A2
share the same prompt builder; B changes only the gene-scope instruction. The
original runs used the full local `data/prepared/papers.jsonl`; the two
published sample records are byte-identical, so a clone can rerun them without
the large corpus. The whole-file dataset hashes differ by construction: when
comparing a new sample-file run with these historical full-file runs, check the
per-record hashes in the export manifest rather than silently treating the
two dataset paths as identical. The immutable manifests and per-call prompts
show the exact configuration rather than relying on this summary.

## Task 1 results

The first table uses **all reference genes in the same two papers** for each
track. `Exact` is normalized gene + category + term-label matching before
semantic review. `Reviewed` applies every exported Codex-assisted decision;
it does not edit or repair model outputs. All attempted papers remain in the
denominator, including unparsable and truncated responses.

| Track | Exact TP/FP/FN | Reviewed TP/FP/FN | Reviewed precision | Reviewed recall | Reviewed F1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A1 | 0/7/24 | 0/7/24 | 0.000 | 0.000 | 0.000 |
| A2 | 0/19/24 | 2/17/22 | 0.105 | 0.083 | 0.093 |
| B | 0/5/24 | 1/4/23 | 0.200 | 0.042 | 0.069 |

For the **A1 versus A2** question, the primary target-gene denominator is 23
reference facts: A1 reviewed `0/7/23` (F1 0.000), A2 reviewed `2/17/21`
(precision 0.105, recall 0.087, F1 0.095). The common all-reference denominator
above is used for the separate **A1 versus B** operational comparison. A1 and
B receive different gene-scope instructions, so neither comparison isolates
model ability from prompt scope. Per-paper and per-category TP/FP/FN,
precision, recall, and F1 are in the
[reviewed comparison](bundle/comparison/report.md) and its
[`category_scores.csv`](bundle/comparison/category_scores.csv); the
[pre-review comparison](bundle/comparison/exact/report.md) remains separate.

B identified one of five reference genes: gene-discovery TP/FP/FN = `1/0/4`
(precision 1.000, recall 0.200, F1 0.333). This is a **gene-name** metric,
not evidence of a correct gene–ontology fact. The long paper's B response was
unparsable, so it contributed no discovered genes and its reference genes
remained false negatives.

## Output quality and cost

| Track | Strict-valid papers | Output-cap papers | Parsed-content papers | Input tokens | Output tokens | Generation time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A1 | 0/2 | 1/2 | 1/2 | 24,186 | 2,863 | 210 s |
| A2 | 0/2 | 1/2 | 2/2 | 48,332 | 5,306 | 384 s |
| B | 0/2 | 1/2 | 1/2 | 24,158 | 2,969 | 212 s |

Each track hit the output cap on PMID 18316409. The shorter PMID 22822152
produced parseable content in all tracks, but still failed at least one
statement-template or verbatim-evidence check. A2 preserved valid JSON from
one gene call on the longer paper despite the other call truncating. It used
twice as many model calls and roughly twice as many input tokens as A1; the
small number of recovered semantic facts does not establish a general A2
advantage.

## Evidence review and interpretation

The review checked **evidence attached to Task 1 predictions** against source
text and nearby context. It is not the slides' separate Task 2 experiment that
starts from a curated fact and asks the model to retrieve evidence. The review
covered all exported requests: A1 `13/13`, A2 `43/43`, B `13/13`, with a reason
for each decision. All scored false positives were also checked for plausible
same-gene semantic matches missed by the candidate queue; none were found.

| Track | Reviewed evidence sentences | Mean faithfulness (1–10) | Direct experimental | Exact quotation match |
| --- | ---: | ---: | ---: | ---: |
| A1 | 7 | 5.14 | 3/7 | 4/7 |
| A2 | 25 | 4.00 | 8/25 | 21/25 |
| B | 8 | 4.75 | 4/8 | 6/8 |

The semantic reviewer marked no evidence sentence as *invented source text*;
that does **not** mean all evidence supported its claimed fact. Some quotes
were real but referred to a different gene, reported the opposite finding, or
were general background. Non-verbatim but source-grounded quotes failed the
deterministic exact-string check separately. Source section labels are also
imperfect: some study-result paragraphs are tagged `INTRO`, so a section-only
experimental-evidence rate is not a reliable substitute for contextual review.

The two A2 semantic matches are LAAT-1 lysine transport and lysosomal-membrane
localization; B recovered the lysine-transport match. By contrast, several
`ctns-1` claims cite `laat-1` experiments, and some `nphp-1` localization
claims cite sentences saying localization was normal in the single mutant.
Colocalization was not accepted as protein interaction. These concrete errors
and the complete explanations are in the [A1](a1_codex_review_method.md),
[A2](a2_codex_review_method.md), and [B](b_codex_review_method.md) review notes.

## Where to find and rerun everything

- [Published bundle](bundle/bundle_manifest.json): file hashes and paths for
  each run's manifest, prompt, raw response, parsed JSON, validation metadata,
  A2 individual calls, evaluation tables, requests, decisions, and comparison.
- Paths beginning with `outputs/` in the generated comparison reports are
  local run provenance, not GitHub links. Use the published
  [A1 evaluation](bundle/evaluation/A1/evaluation_state.json),
  [A2 evaluation](bundle/evaluation/A2/evaluation_state.json), and
  [B evaluation](bundle/evaluation/B/evaluation_state.json); the corresponding
  review files are linked below. The [exact comparison data](bundle/comparison/exact/comparison.json)
  and [reviewed comparison data](bundle/comparison/comparison.json) are also
  published.
- [A1 decisions](a1_codex_review_decisions.jsonl),
  [A2 decisions](a2_codex_review_decisions.jsonl), and
  [B decisions](b_codex_review_decisions.jsonl): one documented judgment per
  exported request. These are in-session Codex-assisted reviews, **not** an
  independent API model judge.
- [Inference notebook](../../../notebooks/02_run_inference.ipynb),
  [evaluation notebook](../../../notebooks/03_evaluate.ipynb), and
  [comparison notebook](../../../notebooks/04_compare.ipynb): interactive
  entry points; execution switches default to `False`.
- [Pipeline guide](../../../docs/PIPELINE.md#two-paper-a1a2b-pilot-and-model-substitution):
  exact sample commands and instructions for changing the Hugging Face model.

Local, ignored run directories have IDs
`20261016T234338364512Z_task1-a1-two-paper-pilot`,
`20261016T235018454008Z_task1-a2-two-paper-pilot`, and
`20261017T000001242198Z_task1-b-two-paper-pilot` (UTC timestamps). Their
shareable copies are under `bundle/inference/A1`, `A2`, and `B`. On a new
machine, use the committed normalized sample and selection, keep the three
track settings fixed, and generate new run IDs. A later model can be compared
with exactly the same evaluation and review interfaces.

The current Task 1 exact score is a **gene/category/term-label proxy**: it does
not yet enforce ontology ID and relation identity in the scoring key, and
three output categories lack curated reference annotations. Semantic review is
limited to this small set and its documented candidate policy. Neither the
two-paper results nor slide examples should be presented as a full-benchmark
model ranking. The run manifests record that the repository worktree contained
uncommitted organization changes during this exploratory pilot; their code
snapshots, prompt hashes, and raw responses are preserved in the bundle. Start
later benchmark-scale runs from a committed code revision.
