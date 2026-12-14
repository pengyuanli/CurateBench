# Task 1 Gold study

This optional study uses the same extraction, evaluation and comparison functions as notebooks 02–04. It adds a frozen sample order, spending checks and resumable batches for the full local dataset. To explore published results offline, start with the [workbench](WORKBENCH.md#compare-output-limits-across-papers). For experiments with other papers or models, use the [research notebooks](../notebooks/README.md).

## Follow a run

Check the local study from the repository root. This command works offline.

```bash
python3 -m curatebench.gold_study --status
```

The status shows the latest cumulative report, saved and expected extraction calls, session limits, last recorded stage and cumulative usage. A2 counts one call per target gene. A completed extraction can still be awaiting review. A terminal run writes to standard output unless redirected. After an interruption, check the process and timestamps before assuming that a saved status is current.

- The local report index is `outputs/studies/gold_20261214/README.md`. It lists completed comparisons only. A block can appear again in a cumulative report. Never sum those reports.
- Open **Choose paper** in the [workbench](WORKBENCH.md) and search for PMID `28847365` to see the first workflow check. Each paper has one library entry. Open **Change result** for different runs. **More → Compare results** separates exact from reviewed scores. Reopen the picker after a batch or use **More → Sync local files**.
- Under **More → Compare results → Study reports**, the largest **Core · primary** count is the latest completed primary comparison. Reopen the tab to refresh. **Output limits** always compares the same 24 papers, even when the cumulative study is larger. Expand **Per-paper scores** to check individual results or download a CSV. [Instructions](WORKBENCH.md#compare-output-limits-across-papers)
- Inference responses and prompts are under `outputs/inference/Sail/runs/gold26_*`. The evaluator publishes an exact result after a track finishes. The comparison plan links the reviewed result after verification. A live run can have more exact results than reviewed ones.

## What counts as a result

[Gold24](../results/experiments/2026-12-13_gold24_exact_replay.md) supplies archived predictions from eight models. The new study checks the exact tables against this replay and reviews the remaining fact pairs under `exact_first_all_pairs_v2`. The November reports keep their original matching policy. A new output limit is tested on the same 24 article records with matching prompt hashes.

New extraction uses the frozen 468-paper Gold selection. The primary analysis includes 440 papers with target genes identified in titles or abstracts. The other 28 have hints derived from the reference annotations and appear in a separate sensitivity analysis. B reads article text alone in both groups. A1 receives the full hint list, and A2 receives one hint per call. All tracks retain unusable outputs in the recall denominator. Each model needs 2,283 extraction calls for these 468 papers.

The driver orders PMIDs by SHA-256 of `curatebench-gold-20261214:<PMID>`. It takes one two-target workflow check and three further papers first. The next six groups of four repeat the 24 historical papers, so the library can show more versions with the same paper count. The comparison at 28 papers includes a separate `completion_limits.md` on those 24 papers only. Subsequent primary groups also contain four papers. The frozen files and hashes live in `outputs/benchmark_inputs/gold_20261214/`.

The checkpoint Markdown covers B. The [paired report](../results/experiments/task1_gold24_reviewed_v2_20261214/README.md#output-limits-on-the-same-24-papers) and workbench cover B, A1 and A2. They use both historical cohorts and only the six numbered anchor cohorts from the expansion, matching model IDs, prompts by method, paper records and the v2 judge protocol. Rates are recomputed from summed counts over all annotated genes. Each A2 call has its own output budget. The archived 24-paper study and new 4,096-token runs have separate source files.

| Group | Models | Reporting scope |
| --- | --- | --- |
| Core | GLM-5.3 Flash, DeepSeek V4.1 Flash, GLM-5.3, Gemma 4 31B IT, Kimi K3.1 Pro | First complete primary and sensitivity comparisons |
| Extension | Inkling 2 Mini, Gemma 4 31B IT NVFP4 | Additional checkpoint and quantization comparison |
| Flex | Qwen3.6-35B-A3B | Asynchronous batch extraction |
| Kimi K3 | Kimi K3 | Additional checkpoint if the budget permits |

Each group runs B, A1 and A2 with the [v1.2 prompt contract](../curatebench/prompts.py), a 4,096-token completion limit and minimal reasoning effort. Kimi uses its provider sampling defaults. Other models use temperature 0.2 and top-p 0.8. The historical calls retained for replay can have other decoding settings. Service tier, model and generation metadata are saved per run. Check the [provider model list](https://docs.sailresearch.com/models) and [service tiers](https://docs.sailresearch.com/service-tiers) before a new study.

The shared judge uses DeepSeek V4 Flash 0731 with up to 8,192 completion tokens per batch. It receives cases without extractor labels. The DeepSeek V4.1 extractor belongs to the same family, so interpret that comparison with care. The requested ID is `deepseek-ai/DeepSeek-V4-Flash-0731`. The observed provider slug `deepseek/deepseek-v4-flash-0731` is recorded in batch metadata. The judge reviews fact equivalence only. Evidence-location checks are deterministic. Independent semantic review of evidence is a separate experiment.

## Prepare the study offline

Reproducing this study requires `data/prepared/papers.jsonl`, `data/prepared/gold.json` and the [archived Gold24 inputs and extractions](../data/README.md#restore-the-gold24-study). The [driver](../curatebench/gold_study.py) reads a specific replay directory. If it is absent, run the [offline replay](PIPELINE.md#replay-a-saved-comparison) once with the destination below. Reuse an existing verified replay.

```bash
python3 -m curatebench.replay_evaluations \
  --plan results/experiments/task1_multimodel_gold24_20261117/three-track/run_plan.json \
  --output-dir outputs/evaluation/task1_gold24_exact_v2_20261213
```

Prepare the frozen inputs and inspect the study settings without sending requests.

```bash
python3 -m curatebench.gold_study
```

## Run a bounded experiment

**Adding `--execute` sends paper data to SAIL and can incur charges.** Use only authorized papers and your own `SAIL_API_KEY` in the private `.env`. The examples below are previews. Add `--execute` to one command at a time after checking the limits.

For a fresh study, start with the one-paper pilot. Inspect its results before expanding.

```bash
python3 -m curatebench.gold_study --stage pilot --spend-limit 1
```

After a successful live pilot, this example targets four primary papers in total. The first expansion also reviews archived Gold24 predictions. The spending limit includes previous sessions and the safety margin.

```bash
python3 -m curatebench.gold_study --stage full --through-core 4 --spend-limit 5
```

For later sessions choose a cumulative target in multiples of four from 4 through 440. Keep the same study folder, model settings, account and paper files. Omitting `--through-core` in a live full run requests all remaining groups and model panels. The default full-run spending limit is $450. Set an explicit limit appropriate for your account.

Each group completes extraction, fact review, a comparison and a workbench check. Through 40 papers, the driver saves a cumulative report every four papers. Thereafter it saves cumulative reports every 20 papers and at the requested endpoint.

## Pause or resume

For a timed session, combine `--through-core` with `--finish-by` and a future ISO 8601 timestamp including its UTC offset. Allow more than an hour for a new group to start.

The driver stops opening new groups one hour before the finish target and stops submitting requests 20 minutes before it. A partially completed group remains on disk if the deadline arrives during processing. A timed run can retry two isolated chat timeouts with their original idempotency keys. An expired response confirmed by HTTP 404 on replay permits one replacement with a new reservation. The original allowance stays on the ledger. Its actual charge may be unknown.

Before disconnecting, check that the process has exited, the status is `checkpoint_complete` or `completed`, and `reserved_calls` is zero. If the status is `paused`, inspect the last error and any pending receipts. Keep the project folder intact. The next invocation verifies saved checkpoints and reuses completed work.

To pause new submissions from this study, create the stop file. Requests already accepted by the service can still finish and incur charges.

```bash
touch outputs/studies/gold_20261214/STOP
```

After resolving the stop reason, remove the `STOP` file if present. Resume a verified pilot with the bounded full-run command above, increasing the cumulative target and spending limit as needed.

The [budget ledger](../curatebench/sail_budget.py) reserves input bytes plus overhead and the output cap before submission. It counts a 25% margin over uncached list prices, checks the account balance about once per minute during dispatch, and retains holds for unresolved work. It uses the larger of conservative settled cost and the highest observed account balance drop. Check [prices](https://docs.sailresearch.com/pricing) and [usage reporting](https://docs.sailresearch.com/usage-endpoints) before reuse. Actual provider charges can differ. The ledger covers this driver only. Separate workbench jobs or other account activity can spend credits independently.

The initial pilot and first expansion have cumulative limits of $1 and $5. The larger run has a cumulative $450 guard and a $30 account reserve. These are local controls. Keep the SQLite ledger and the original balance file together. A lock prevents a second copy of this driver from starting in the same checkout.

The driver pauses on unexpected model IDs, unresolved service errors, exhausted budgets, incomplete judge batches after a retry, inconsistent comparisons or failed workbench checks. Low F1 alone does not halt the run. A usable output rate below 10% for a model and track triggers inspection across the most recent groups of at least ten papers. The first four papers also need at least one usable response per model across tracks. Replays require the same payload and unexpired [idempotency key](https://docs.sailresearch.com/idempotency). Inspect any quarantined response before deciding how to proceed.

## Share a completed comparison

Each verified folder contains a concise `README.md`, detailed `report.md`, four CSVs, a run plan, a comparison manifest, a workbench check and file hashes. For a compact shareable report, use the concise README and the CSVs it links to. Keep local credentials, the usage ledger and personal review state out of Git. For the underlying article and decisions, use [Export review](WORKBENCH.md#exchange-a-review) in the workbench. The historical Gold24 transfer archive covers its original scope only.
