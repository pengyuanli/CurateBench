# Task 1: budgeted eight-paper A1/A2/B pilot

This fixed-subset experiment is designed to exercise extraction, validation,
evaluation, and comparison on more than the [two-paper workflow pilot](../task1_two_paper_pilot_20261016/README.md),
while keeping local inference within a practical time budget. All eight papers
were attempted in all three tracks, and the actual prompts, model responses,
validation, metrics, and review decisions are preserved in an
[auditable bundle](bundle/bundle_manifest.json).
Eight papers are a pipeline demonstration, not a performance estimate for all
468 Gold papers or a ranking against results produced with different prompts.

## Frozen sample and provenance

The [selection](../../../data/selection/task1_gold8_budgeted_20261016.json)
contains eight Gold PMIDs. The [normalized JSONL sample](../../../data/samples/task1_gold8_budgeted_20261016.jsonl)
copies their records byte-for-byte from local `data/prepared/papers.jsonl`.
Its [export manifest](../../../data/samples/task1_gold8_budgeted_20261016.manifest.json)
records the source-dataset and selection SHA-256 hashes, the source line
number, and the SHA-256 hash of each copied JSONL line. The sample-file SHA-256
is `508ccda4f43dbeecea057588d920309e3ad026e73398545f7f78ca352a65772e`.
The sample can be versioned with the experiment so it can be rerun without the
larger local corpus. Curated `facts` in these records are reference data for scoring;
the inference prompt receives paper sections and, in A1/A2 only, target-gene
names. It does not receive the reference facts.

Two PMIDs, **18316409** and **22822152**, are carried forward as anchors from
the earlier pilot. Six additional papers were selected deterministically from
the 468-paper Gold set, considering only source-text length and the number of
target genes found in the title/abstract. For each stratum below, in the shown
order, the candidate with the smallest SHA-256 hex digest of
`task1-budgeted-eight-paper-v1:{stratum}:{pmid}` was chosen from as-yet-unused
eligible papers. Length means `sum(len(section.text))` in the normalized record;
stratum intervals are half-open. Target counts came from title/abstract
gene-name matches to the fixed gene lexicon; no per-paper reference-fact labels
or model outputs were used to choose the additional PMIDs. This purposive,
partly anchored sample is **not random or representative** of the Gold set.

| Role / stratum | Eligibility: text characters; targets | PMID | Text characters | Targets | All reference facts | Target-scoped facts |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Prior anchor | — | 18316409 | 56,648 | 2 | 12 | 11 |
| Prior anchor | — | 22822152 | 13,301 | 2 | 12 | 12 |
| `short` | [20,000, 35,000); 1–2 | 21906946 | 33,702 | 2 | 14 | 9 |
| `mid_a` | [35,000, 45,000); 1–2 | 9606208 | 40,830 | 2 | 11 | 11 |
| `mid_b` | [45,000, 55,000); 1–2 | 19323996 | 50,559 | 2 | 18 | 7 |
| `three_gene` | [50,000, 60,000); 3 | 19809494 | 59,760 | 3 | 11 | 11 |
| `long` | [60,000, 70,000); 1–2 | 21253570 | 63,024 | 2 | 5 | 5 |
| `mid_c` | [35,000, 50,000); 2 | 24625979 | 40,515 | 2 | 6 | 6 |
| **Total** | | **8 papers** | | **17 target genes** | **89** | **72** |

All eight target lists have `target_gene_source=title_abstract`; none uses
annotation fallback. The target-scoped denominator is smaller than the
all-reference denominator because some curated facts involve other genes.

## Fixed inference conditions

| Track | Gene information supplied | Model calls | Comparison question |
| --- | --- | ---: | --- |
| A1 | All known target genes together | 8 | Targeted, one response per paper |
| A2 | One known target gene per call | 17 | Does splitting targeted output help? |
| B | No target list | 8 | Blind gene discovery and fact extraction |
| **Total** | | **33** | Same eight papers in all tracks |

The recorded configuration is `Qwen/Qwen3.5-2B`, pinned model revision
`15852e8c16360a2fea060d615a32b45270f8a8fc`,
`task1-contract-v1.2`, full paper sections, Qwen thinking disabled, MPS/float16,
seed 42, temperature 0.2, top-p 0.8, top-k 20, a 50,000 input-token ceiling,
and a 2,048 output-token ceiling **per model call**. A1/A2 share the prompt builder; A2 only
changes the number of target genes requested per call. B uses the same Task 1
contract with the blind-gene scope instruction. The shared prompt contract
SHA-256 is `d7393532ca7e32414b1163b79d32321deb5144260e55029972e8c5242f962abb`.
The run manifests record the actual model revision, device, settings, source
dataset hashes, and attempted-PMID lists. A changed prompt or decoding
configuration is a new experiment, not an extension of this one.
The directory name uses the local experiment date, 2026-10-16 Eastern Time;
the immutable run IDs use the corresponding 2026-10-17 UTC date.

## Results

All eight selected PMIDs were attempted by A1, A2, and B, with no selected
paper omitted. The shared all-gene reference denominator is **89 curated facts**;
the A1/A2 target-gene denominator is **72 facts**. Malformed or output-capped
attempts remain in both denominators: when no usable prediction is parsed,
their reference facts count as false negatives. “Exact” below is the
deterministic gene/category/term-label proxy. “Reviewed” adds recorded
same-gene/category semantic decisions without changing model output. These are
micro-aggregated Task 1 scores, not a result on the full 468-paper Gold set.

### Fact extraction

| Track | Attempted / strictly valid papers | Exact TP / FP / FN, all 89 GT | Reviewed TP / FP / FN, all 89 GT | Reviewed precision / recall / F1 |
| --- | ---: | ---: | ---: | ---: |
| A1: supplied gene list | 8 / 1 | 1 / 12 / 88 | 2 / 11 / 87 | 0.1538 / 0.0225 / 0.0392 |
| A2: one supplied gene per call | 8 / 1 | 1 / 38 / 88 | 4 / 35 / 85 | 0.1026 / 0.0449 / 0.0625 |
| B: blind | 8 / 1 | 1 / 25 / 88 | 2 / 24 / 87 | 0.0769 / 0.0225 / 0.0348 |

The machine-readable comparison retains four decimal places; its generated
Markdown report displays rounded three-decimal values.

The A1-versus-A2 comparison uses only **the 72 reference facts associated with
supplied target genes** for recall; scored out-of-target predictions would
still count as false positives. All 89 reference facts above are used for the
A1-versus-B operational comparison, although those tracks have different
gene-scope instructions.

| Targeted track | Exact TP / FP / FN, 72 target GT | Reviewed TP / FP / FN, 72 target GT | Reviewed precision / recall / F1 |
| --- | ---: | ---: | ---: |
| A1 | 1 / 12 / 71 | 2 / 11 / 70 | 0.1538 / 0.0278 / 0.0471 |
| A2 | 1 / 38 / 71 | 4 / 35 / 68 | 0.1026 / 0.0556 / 0.0721 |

After review, A2 has two more target true positives than A1 (4 versus 2),
but produced 24 more false positives and required 17 rather than 8 calls. Its target-scope
F1 is only **0.025 higher** on this selected sample. This does not establish
that splitting genes generally improves curation. Blind B's *separate* gene
discovery diagnostic is **TP 4 / FP 1 / FN 21** (precision 0.800, recall 0.160,
F1 0.267); it only checks gene names, not whether any gene–term fact is right.

### Format, budget, and evidence

| Track | Content-evaluable papers | Strictly valid papers | Parse-error papers | Output-cap papers | Input tokens | Output tokens | Recorded generation time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A1, 8 calls | 3/8 | 1/8 | 5/8 | 5/8 | 109,241 | 12,036 | 14m 38s |
| A2, 17 calls | 6/8 | 1/8 | 5/8 | 5/8 | 237,312 | 22,450 | 28m 17s |
| B, 8 calls | 3/8 | 1/8 | 5/8 | 6/8 | 109,121 | 14,668 | 16m 57s |
| **Total, 33 calls** | — | — | — | — | **455,674** | **49,154** | **59m 52s** |

Generation time sums recorded per-paper elapsed times; it excludes model
loading, evaluation, Codex-assisted review, and human work. A2's token totals
aggregate its per-gene calls: the 2,048-token ceiling applies to **each call**,
not the merged paper. There was no input-prompt truncation in any track, but
output caps and invalid JSON/statement formats sharply limited scoreable
content. A2 could have recoverable per-gene content even when the merged paper
failed strict JSON validation. See the bundled
[per-paper table](bundle/comparison/per_paper.csv),
[category scores](bundle/comparison/category_scores.csv), and per-track
[A1](bundle/evaluation/A1/run_quality.csv),
[A2](bundle/evaluation/A2/run_quality.csv), and
[B](bundle/evaluation/B/run_quality.csv) quality tables.

The Codex-assisted review adjudicated **23/23 A1**, **79/79 A2**, and **59/59 B**
exported requests, with zero unknown decisions. The decision files contain a
reason for each semantic fact-pair or evidence-support judgment; the
[A1](a1_codex_review_method.md), [A2](a2_codex_review_method.md), and
[B](b_codex_review_method.md) method notes describe the policy and provenance.
This was a direct, in-session review of saved artifacts, **not an independent
or separately hosted API judge**. The source-grounding/experimental-support
review covers evidence attached to Task 1 predictions, not the separate slide
Task 2 design of retrieving evidence from a given curated fact. Reviewed
direct-experiment support occurred for 6/13 A1, 18/47 A2, and 10/43 B
evidence sentences. The reviewed semantic hallucination count was zero in
these limited, actually produced sentences; this does **not** mean the factual
claims were correct. Several non-verbatim quotations were source-grounded,
which is why the strict exact-string provenance check and semantic
hallucination judgment must be read separately.

### What to conclude—and not conclude

The end-to-end pipeline ran on the same frozen sample across all three tracks,
including evaluation and a complete logged review queue. For this small model
under this fixed output budget, long papers often exhausted output tokens
before yielding usable structured JSON. The dominant observed issue is output
completion/format compliance; the biological-fact scores are also low. The
selection was purposive and partly anchored, so these scores cannot be
extrapolated to the 468-paper Gold set or used to rank against slide GPT/Claude
examples produced under a different protocol.

The exact matcher does not yet require ontology-ID and relation identity in
its matching key. It scores only five annotated categories; interactions,
pathways, and modifiers have no corresponding supplied reference annotations
and remain unscored. The frozen v1.2 prompt also contains a generic
“requested gene” phrase in a shared rule that is awkward for blind B, despite
B's opening and closing scope instructions asking for discovery of all
experimentally studied genes. The saved B run must remain unchanged; a future
prompt revision can make that rule scope-neutral and be tested under a new
version/hash. None of these limits should be hidden by the single reviewed F1.

### Audit files

The [bundle manifest](bundle/bundle_manifest.json) lists every copied file,
its local source, size, and SHA-256. It includes the exact
[comparison](bundle/comparison/exact/report.md) and the
[reviewed comparison](bundle/comparison/report.md), per-paper and category
tables, all three run manifests
([A1](bundle/inference/A1/manifest.json),
[A2](bundle/inference/A2/manifest.json),
[B](bundle/inference/B/manifest.json)), rendered prompts, untouched raw and
parsed outputs, A2's individual per-gene calls, evaluation request queues,
and complete review decisions
([A1](bundle/judged/A1/decisions.jsonl),
[A2](bundle/judged/A2/decisions.jsonl),
[B](bundle/judged/B/decisions.jsonl)). For example, the
[A1 raw response for PMID 21906946](bundle/inference/A1/raw/21906946.txt)
can be compared with its [parsed JSON](bundle/inference/A1/parsed/21906946.json),
[fact-level scoring](bundle/evaluation/A1/fact_level.csv), and saved review
decisions. The unchanged normalized [paper/ground-truth sample](../../../data/samples/task1_gold8_budgeted_20261016.jsonl)
is tracked separately from the bundle. Full local `outputs/` trees and model
weights remain ignored by Git. Paths beginning with `outputs/` inside the
machine-generated comparison are local run provenance, not GitHub links. Use
the GitHub-visible copies below instead:

| Track | Inference record | Evaluation record | Review decisions |
| --- | --- | --- | --- |
| A1 | [run manifest](bundle/inference/A1/manifest.json) | [evaluation state](bundle/evaluation/A1/evaluation_state.json) | [decisions](bundle/judged/A1/decisions.jsonl) |
| A2 | [run manifest](bundle/inference/A2/manifest.json) | [evaluation state](bundle/evaluation/A2/evaluation_state.json) | [decisions](bundle/judged/A2/decisions.jsonl) |
| B | [run manifest](bundle/inference/B/manifest.json) | [evaluation state](bundle/evaluation/B/evaluation_state.json) | [decisions](bundle/judged/B/decisions.jsonl) |

The [exact per-paper metrics](bundle/comparison/exact/per_paper.csv) and
[exact machine-readable comparison](bundle/comparison/exact/comparison.json)
are separate from the [reviewed per-paper metrics](bundle/comparison/per_paper.csv)
and [reviewed machine-readable comparison](bundle/comparison/comparison.json).

## Reproduction entry points

Use the frozen [selection](../../../data/selection/task1_gold8_budgeted_20261016.json)
and [sample](../../../data/samples/task1_gold8_budgeted_20261016.jsonl)
with [inference](../../../notebooks/02_run_inference.ipynb),
[evaluation](../../../notebooks/03_evaluate.ipynb), and
[comparison](../../../notebooks/04_compare.ipynb) notebooks. The same logic is
available through [`hf_inference.py`](../../../curatebench/hf_inference.py),
[`per_gene_inference.py`](../../../curatebench/per_gene_inference.py),
[`curatebench_evaluation.py`](../../../curatebench_evaluation.py), and
[`compare_experiments.py`](../../../curatebench/compare_experiments.py).
For the complete command sequence and output layout, see the
[eight-paper runbook](../../../docs/BUDGETED_PILOT.md) and the general
[pipeline guide](../../../docs/PIPELINE.md). From a clone, the tracked sample
is sufficient to rerun this exact subset without the larger local corpus.
Choose a fresh run ID and do a one-paper smoke check before repeating all
three tracks on another model. The present bundled model responses should
never be edited or silently reused under a different model identifier.

To audit without loading model weights, run `curatebench_evaluation.py tracked`
on each `bundle/inference/<track>/` directory against the tracked eight-paper
sample, then `curatebench_evaluation.py apply-judge` on each new evaluation
with `bundle/judged/<track>/decisions.jsonl`. Finally run
`curatebench.compare_experiments` on the three evaluations and judged outputs.
This replay was checked for all eight papers: all **161** saved review requests
were recognized, and the rebuilt exact/reviewed fact scores, coverage, and
gene-discovery counts matched the bundle.
