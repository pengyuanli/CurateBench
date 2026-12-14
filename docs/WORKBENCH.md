# Review a paper

The workbench puts a paper’s reference annotations next to the model’s statements. Read the evidence, decide whether the statements mean the same thing, and correct any mistakes.

Follow the [illustrated user manual (PDF)](CurateBench_User_Manual.pdf) alongside the workbench. Page 5 explains the review panel, page 14 explains the scores and pages 22–23 show how to share a review. Pages 26–31 cover output limits, per-gene usage, study reports and per-paper exports.

## Open the sample

With Python 3.11 or newer, open the repository or extracted project directory in a terminal and run

```bash
python3 -m curatebench.workbench
```

Open [CurateBench on this computer](http://127.0.0.1:8765). Leave the terminal open while reviewing and press Ctrl-C to stop. Viewing saved results and recording decisions work offline with the Python standard library.

## Find a paper or model in a large study

**Choose paper** lists each PMID once. Search across all pages by PMID or words from the title, in any order. Use **Previous** and **Next** to browse ten entries at a time. When the library contains both evaluated and newly imported papers, use **With results** or **No results yet**. The current paper is highlighted. Opening another paper keeps the same saved run if available.

Long model and version menus open a searchable list. Type a name or ID, then select a row or press Enter for a single match. Escape keeps the previous selection. After a batch finishes, reopen **Choose paper** for new papers or **Change result** for additional runs of the current paper.

## Start with your own papers

1. Select **More → Import paper or review** to add a paper. For several papers, use [folder sync](#sync-local-files). Supply target genes at import if you want to test A1 or A2. B works from article text alone.
2. Select **Add annotation** and save the reference facts. Choose **Mark annotations complete** when the reference set is ready. Until then the paper remains unscored.
3. [Connect a model](#connect-your-own-model) and open **More → Run a model**. Inspect predictions and supporting text. Use **Match** or **No match** to record your verdict.
4. For a batch experiment, [export the current annotations in notebook 01](../notebooks/README.md#use-papers-from-the-workbench). A reviewer’s verdict on a prediction stays separate from an edit to a reference fact.

The saved experiments are examples. A new paper can be imported and scored even when the sample data and historical results are absent.

## Review a fact

1. Use **Choose paper** to find PMID **21906946**. In **Change result**, choose **Qwen3.5-2B** and **Supplied gene list (A1)**. Look for **Includes judge review** and click **Open result**.
2. Search for `lipl-4` and select the “seam cell” row. Green marks the **Human annotation** and blue marks the **AI prediction**. **Show in article** highlights the passage in context. When the quoted words cannot be located, **Search article** lets you check a shorter phrase. Use **Back to review**, Escape or browser Back to return to the same fact.
3. Choose **Match** or **No match** to save your decision. Your verdict appears below the automatic result. Use **Edit review** to add a note, change the decision or remove it. **Next unreviewed** takes you to the next prediction awaiting your review.

![A selected reference and AI statement with evidence and two review choices](images/workbench-review.png)

**No annotation match** means the system could not pair the AI prediction with a human annotation. The prediction may still have support in the paper. Check the passage and use **Choose a match** if a suitable annotation exists.

**Missed by AI** means the system could not pair a human annotation with an AI prediction. When candidates are available, use **Review predictions** to inspect them one at a time. **Save match** links the selected prediction. Each annotation can be claimed once per review, within the same gene and category.

**Change result** lets you pick a **model**, **gene selection method** and **output limit per call**. Only saved combinations appear. A disabled limit means only one is available. **Not recorded** means the run did not record a limit. The picker keeps the limit across changes when possible and flags a fallback. Open **saved versions** or **Result details** for the review stage, policy, settings and run ID. Browsing never submits a model request.

To correct the reference itself, use **Edit** beside the annotation or **More → Edit annotations**. Saving a change creates a local revision and starts a new review for that revision. Previously saved results keep their original reference set.

## Edit annotations and check revisions

See the [annotation editor](images/workbench-annotations.png) with a 53-fact reference set.

Search by gene, term or ontology ID and optionally select a category. Select a row to edit or remove that fact. **Revision history** opens a read-only list, with the current version first. Expand a revision to see added and removed annotations, completion status changes and the full set. An edit appears as the old fact removed and the new fact added. Revision 0 shows the original set.

## Understand scores and compare results

See the [score summary for A2](images/workbench-scores.png) and [comparison filtered to blind extraction](images/workbench-comparison.png) for PMID 19809494 in the expanded study.

**More → Scores and run details** shows the saved system scores for the selected paper, model and method. Precision counts the share of scored predictions that matched. Recall counts the share of annotations recovered. F1 combines the two. **Your review** tracks decisions against the active annotation revision. Its scores appear once the revision is complete and all eligible predictions from a usable extraction have decisions. Expand **Run settings and saved files** for the source paths and fingerprints.

For a reviewed result, the **Exact** and **With judge** rows show how many matches the judge added. **Extraction settings and validation** lists recorded parameters and format checks. **Token usage by gene** breaks A2 down by call. For example, Kimi produced 1,244, 1,606 and 988 tokens for three genes on PMID 19809494. This totals 3,838 tokens, although no call reached its 2,048-token limit. A limit hit alone cannot establish why the model stopped or whether a fact was lost.

**More → Compare results → This paper** compares results for one paper. Choose a scoring group and filter by method, model and output limit. **More filters** appears when additional recorded parameters vary. Select a column header to sort. F1 starts highest first. Green and amber mark the highest and lowest values in each visible score column, including ties. A column with only one distinct value has no highlights. Select a model to inspect its result. Selecting a pre-judge score reconstructed from a reviewed run opens both scores in the details view.

The table checks article text and reference content, separates matching policies and keeps exact scores apart from judge-reviewed scores. Different recorded judge protocols appear in separate groups. Older results without protocol identifiers are marked as such. Unscored and partially judged fact results are excluded. Runs with no usable output still count as misses under the benchmark rules. The table uses saved system results, independent of your personal review.

## Compare output limits across papers

Open **More → Compare results → Study reports**. This works offline from a Git checkout.

1. Choose **Output limits · 24 matched papers**. Use **Method** to change between B, A1 and A2. **Scoring** switches between exact matching and judge-reviewed scores. The [paired comparison](../results/experiments/task1_gold24_reviewed_v2_20261214/README.md#output-limits-on-the-same-24-papers) covers the five models with both limits. The paper, prompt and reference set match within each method. A2 receives the limit separately for every gene.
2. Read each pair from 2,048 to 4,096. **Change** measures F1 in percentage points. **Parse errors** counts papers with an unreadable response. **Limit hits** counts papers where at least one response reached the cap. These counts can overlap. Use **Per-paper scores** to inspect one model's matched papers. The [paired counts](../results/experiments/task1_gold24_reviewed_v2_20261214/completion_limits_per_paper.csv) include both run IDs.
3. Choose a study under **Report** to compare all models and methods in that study. **Measure** offers all annotations, supplied genes only, B gene discovery, category scores, output quality and token usage when recorded. The historical A1 evidence review rates 806 cited sentences separately from the fact scores. Click a heading to sort and **Download CSV** to export the table. CSV scores are fractions from 0 to 1 and changes are percentage points.

Study reports use completed score tables. Reopen the tab to discover new local checkpoints. **Core · primary** reports are cumulative, so use the largest completed count for the latest results. The paired comparison stays at 24 papers even as the study grows. New batch comparisons can be generated with [notebook 04](../notebooks/04_compare.ipynb). Pilot snapshots with older formats remain in the [results index](../results/README.md#recorded-experiments).

Only machines with the matching inference and evaluation artifacts can open the full article and model output for each version. The published tables work without those private files. On a machine with both sets of runs, try **Choose paper → 19809494**, **Change result → Kimi K3.1 Pro → B** and switch between 2,048 and 4,096 under v2.

## Exchange a review

- **Send a paper.** Use **More → Export review** and choose the JSON review package. It includes the article, annotations, model output, evidence, automatic decisions and current human verdicts. Recorded settings, exact scores and per-gene token counts travel with the review. Include initials if helpful. For independent assessments, send the same package before adding human judgments.
- **Review a received file.** Use **More → Import paper or review**, choose the JSON input and open the file. A shared review appears alongside your own decisions. If the annotations differ, compare both under **More → Edit annotations**. Copying the received set creates a new revision after confirmation.
- **Return the review.** Export a new JSON package with your initials. Choose Markdown instead to send a readable report. Local edit history and cleared notes stay in the reviewer’s database.

## Other tasks

| Goal | Where to go |
|---|---|
| Look at a different extraction for the same paper | **Change result**. B discovers genes, A1 uses a supplied list, and A2 evaluates one gene per call. |
| See precision, recall, F1, the raw response and saved settings | **More → Scores and run details**. Human metrics appear when all eligible predictions from a usable result have been reviewed against a completed reference. |
| Compare compatible results for this paper | **More → Compare results** |
| Add a new paper | **More → Import paper or review** accepts plain text with a numeric PMID, a prepared record or one BioC document. Supply genes at import for A1 and A2. |
| Load papers from a folder | Place UTF-8 files in [data/inbox](../data/inbox/README.md), then select **More → Sync local files**. |
| Finish a reference set | **More → Edit annotations**. Mark the annotations complete when ready, including when the verified set is empty. |
| Score saved predictions against revised annotations | **More → Scores and run details → Re-evaluate saved extraction**. This uses the original inference files. With the semantic judge unchecked it works offline. |
| Start live extraction | **More → Run a model**. Choose the model, method and per-call output limit when supported. Changing any of these resets the confirmation. A submitted job runs independently of the browser tab. |

## Connect your own model

Reading saved results, annotating papers and reviewing predictions work offline. To run new predictions, use a server that accepts OpenAI-compatible Chat Completions requests. Each collaborator sets up their own connection on their machine.

1. Copy [`.env.example`](../.env.example) to `.env` in the project root. If `.env` exists, edit it in place. Keep it private.
2. Set the API root, your own key and the exact model IDs offered by your server. Replace the examples below. The judge is optional.

   ```dotenv
   CURATEBENCH_BASE_URL=https://inference.example.org/v1
   CURATEBENCH_API_KEY=your-own-key
   CURATEBENCH_MODELS=team/reader-small,team/reader-large
   CURATEBENCH_JUDGE_MODEL=team/reviewer
   ```

3. Reload the workbench. **Change result** browses saved experiments. **More → Run a model** lists the configured extraction models. Start with one paper and **Genes found by the model (B)**. To check matches and evidence, select the optional judge. Confirm only when the chosen service may receive the paper and process the requests. A2 makes one extraction call per gene. The judge may make several additional calls.
4. The result opens after scoring. Use **More → Scores and run details** to inspect the result, including whether the judge completed its review. To review an existing extraction with a new judge, choose **Re-evaluate saved extraction** there.

The client appends `/chat/completions` to the API root. It sends `model`, `messages` and `max_tokens` and expects a text response in `choices[0].message.content`. Use HTTPS for remote services. A local server such as `http://127.0.0.1:8000/v1` can run without a key. Use server-supported model IDs, including any namespace. A model appearing in the menu indicates local configuration, not a successful connection test.

Environment variables override `.env`. While these settings are active, the workbench uses only this connection. Leave the judge field empty to use exact matching and human review. With all four fields blank, existing integrations remain available on machines where they are configured. Credentials stay on the server and are excluded from the project archive. For a batch run, see [notebooks 02 and 03](../notebooks/README.md#start-a-new-run).

## Sync local files

1. Save a plain-text paper as `data/inbox/12345678.txt`, replacing the number with its PMID. Use the title as the first line. For structured input use one paper per JSON file, or one per line in JSONL. The limit is 12 MiB per file and 1,000 records per JSONL file. To supply a target list, use a prepared record with `target_genes`.
2. Choose **More → Sync local files**. Open a paper from the summary or find it under **Choose paper**. The summary lists skipped duplicates and identifies bad files or JSONL lines. Correct the flagged inputs and sync again. Existing local edits and original files are preserved.
3. Use **More → Run a model** to start extraction explicitly. A missing reference leaves the prediction unscored until the annotations are complete and the run is evaluated again.

The workbench shows the result when a job it started finishes. For notebook or command-line runs, finish [evaluation](../notebooks/03_evaluate.ipynb) and write the complete output under `outputs/evaluation/<run>/`. The catalog also reads comparison plans under `outputs/evaluation/<study>/run_plan.json`. Reload the page or reopen **Choose paper** or **Change result** to discover those results. **Sync local files** also checks these locations. A raw model response alone lacks the paper references and evaluation records required for comparison.

Validation checks structure and identity, including positive numeric PMIDs, duplicates, nonempty facts, known ontology ID formats and reviewer assignments. The reviewer still needs to verify the biological interpretation and the cited evidence.

Each reviewer runs a local copy. The working database is `outputs/workbench/curation.sqlite3`. Job receipts live under `outputs/workbench/jobs/`. The standard extraction and evaluation directories are `outputs/inference/` and `outputs/evaluation/`. Git ignores these local records.

The standard checkout includes eight sample papers. The full project handoff includes the 24-paper study and its offline replay. See [data transfer](../data/README.md#restore-the-gold24-study) for study files, [notebooks](../notebooks/README.md) for batch runs and [scoring rules](PIPELINE.md#annotation-state-and-fact-matching) for evaluation versions.
