# A1 semantic review method

This file records an **in-session Codex-assisted review**, not a separately hosted or independent model API run. It covers every judge request exported for the two-paper A1 pilot: 13 requests (6 fact-equivalence and 7 evidence-support). All 13 concern PMID 22822152; the other pilot paper, PMID 18316409, produced no A1 judge requests. The reviewer checked each request against the fixed prepared article text, including the surrounding source paragraph when judging evidence.

Input provenance:

- Run evaluation: `outputs/evaluation/task1_a1_two_paper_pilot_20261016/` (local generated artifact).
- Request source: `judge_requests.jsonl`, SHA-256 `898b36688b8fc91d9471bba34d316e9ce8474cd7eeead61a0fe4bb9200f5c671`.
- Prepared source and linked annotations: `data/samples/task1_pilot_2papers_20261016.jsonl`, SHA-256 `676a323ecca6b2596de46b5b2bbcb4cb38ead952f65ae7196b0ffdcccd87b357`.
- Recorded decisions: [`a1_codex_review_decisions.jsonl`](a1_codex_review_decisions.jsonl). Reasons are attached to every decision.

Fact equivalence was strict: same gene and category were prerequisites, but broader/narrower ontology concepts were not credited as the same annotation. Duplicate predictions could not both claim one reference fact. For evidence, a source sentence had to support the **specific predicted fact**; an author's summary of a result was not classed as direct experimental data. Judged `hallucination` means materially invented or unsupported **source content**, while the separate deterministic `from_paper` field measures exact quotation. Three source-grounded quotes omit or alter figure references and therefore fail exact-string validation but are **not** judged semantic hallucinations. Section labels were not treated as decisive: the prepared text tags study-result paragraphs as `INTRO`, so classification used the paragraph's content and cited figure instead.

The judge-adjusted A1 score can be reproduced from the saved evaluation state and decision file with:

```bash
python -m curatebench_evaluation apply-judge \
  --evaluation-dir outputs/evaluation/task1_a1_two_paper_pilot_20261016 \
  --decisions results/experiments/task1_two_paper_pilot_20261016/a1_codex_review_decisions.jsonl \
  --output-dir outputs/evaluation/task1_a1_two_paper_pilot_20261016/judged
```

Only the compact review and decisions are tracked in Git; full model and evaluation artifacts remain local by default. The fact judge compares an extracted fact against one nominated annotation, so a nonmatch means **not matched to that reference**, not necessarily that the biological statement is false. This Task 1 evidence review is not the slides' standalone Task 2 evidence-retrieval experiment.

As a queue-completeness check, the reviewer also inspected every scored A1 false positive against all same-paper reference facts. Six of seven false positives were already in the semantic-judge queue. The sole unqueued prediction, `22822152:Qwen/Qwen3.5-2B:A:2`, is attached to `ctns-1` but its statement describes `laat-1` expression; there is no `ctns-1` expression reference, and the gene identity must not be silently repaired. No unqueued A1 false positive was a plausible same-gene, same-category semantic match to a reference fact. This audit did not alter the metric.
