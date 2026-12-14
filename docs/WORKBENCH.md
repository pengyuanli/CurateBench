# Review a paper

The workbench puts a paper’s reference annotations next to the model’s statements. Read the evidence, decide whether the statements mean the same thing, and correct any mistakes.

Follow the [illustrated user manual (PDF)](CurateBench_User_Manual.pdf) alongside the workbench. Page 5 explains the review panel, page 14 explains the scores and pages 22–23 show how to share a review.

## Open the sample

With Python 3.11 or newer, open the repository or extracted project directory in a terminal and run

```bash
python3 -m curatebench.workbench
```

Open [CurateBench on this computer](http://127.0.0.1:8765). Leave the terminal open while reviewing and press Ctrl-C to stop. Viewing saved results and recording decisions work offline with the Python standard library.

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

**Change result** lists each model once and offers the extraction methods available for that paper and model. Expand **saved versions** to switch between runs, exact matching, judge review and shared copies. The selector shows the scoring policy and result ID. Find the original run ID in **More → Scores and run details → Run settings and saved files**.

To correct the reference itself, use **Edit** beside the annotation or **More → Edit annotations**. Saving a change creates a local revision and starts a new review for that revision. Previously saved results keep their original reference set.

## Edit annotations and check revisions

See the [annotation editor](images/workbench-annotations.png) with a 53-fact reference set.

Search by gene, term or ontology ID and optionally select a category. Select a row to edit or remove that fact. **Revision history** opens a read-only list, with the current version first. Expand a revision to see added and removed annotations, completion status changes and the full set. An edit appears as the old fact removed and the new fact added. Revision 0 shows the original set.

## Understand scores and compare results

See the [score summary](images/workbench-scores.png) and [comparison filtered to blind extraction](images/workbench-comparison.png) for PMID 22822152 in the Gold24 study.

**More → Scores and run details** shows the saved system scores for the selected paper, model and method. Precision counts the share of scored predictions that matched. Recall counts the share of annotations recovered. F1 combines the two. **Your review** tracks decisions against the active annotation revision. Its scores appear once the revision is complete and all eligible predictions from a usable extraction have decisions. Expand **Run settings and saved files** for the source paths and fingerprints.

**More → Compare results** compares one paper at a time. Choose a scoring group, filter by extraction method or model, then select a column heading to reverse or change the ranking. F1 starts highest first. Green and amber mark the highest and lowest values in each visible score column, including ties. A column with only one distinct value has no highlights. Select a model name to open the underlying predictions.

The table checks article text and reference content, separates matching policies and keeps exact scores apart from judge-reviewed scores. Different recorded judge protocols appear in separate groups. Older results without protocol identifiers are marked as such. Unscored and partially judged fact results are excluded. Runs with no usable output still count as misses under the benchmark rules. These comparisons use saved system results. For scores across papers, use [notebook 04](../notebooks/04_compare.ipynb).

## Exchange a review

- **Send a paper.** Use **More → Export review** and choose the JSON review package. It includes the article, annotations, model output, evidence, automatic decisions and current human verdicts. Include initials if helpful. For independent assessments, send the same package before adding human judgments.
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
| Start live extraction | **More → Run a model**. Choose a model and a gene selection method, then confirm the run. A submitted job runs independently of the browser tab. |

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
