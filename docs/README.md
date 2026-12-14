# CurateBench documentation

The [illustrated workbench manual (PDF)](CurateBench_User_Manual.pdf) walks through a saved paper, then shows how to add annotations, compare models and exchange reviews. Download the PDF to use its clickable contents and bookmarks.

## Start with a saved result

From the repository root, run `python3 -m curatebench.workbench` and open
[the local workbench](http://127.0.0.1:8765). Use **Choose paper** to find
**PMID 21906946**. Under **Change result**, choose **Qwen3.5-2B** and
**Supplied gene list (A1)**, then open the result with judge review. For `lipl-4`, compare
the exact match for “intestine” with the reviewed match between
“hypodermal seam cells” and “seam cell”. Both examples ship with the repository.

| Goal | Where to start |
|---|---|
| Check a prediction against the paper, add an annotation or record a verdict | [Paper review workbench](WORKBENCH.md) |
| Compare the same papers at 2,048 and 4,096 output tokens | [Study reports and per-paper scores](WORKBENCH.md#compare-output-limits-across-papers) |
| Read the eight-model comparison | [Gold24 v2 review](../results/experiments/task1_gold24_reviewed_v2_20261214/README.md) · [All reports](../results/README.md) |
| Transfer the November study to a new machine | [Pack and restore the 24-paper study](../data/README.md#restore-the-gold24-study) |
| Reproduce a small experiment | [Eight-paper pilot](BUDGETED_PILOT.md) · [Saved predictions and decisions](../results/experiments/task1_gold8_budgeted_20261016/README.md) |
| Prepare a new dataset or share an existing selection | [Data and handoff](../data/README.md) |
| Run extraction, scoring, review and comparisons | [Research notebooks](../notebooks/README.md) · [Command-line workflow](PIPELINE.md) |
| Monitor or resume the staged Gold study | [Study design, local reports and spending controls](GOLD_STUDY.md) |
| Choose a gene scope and scoring denominator | [Experiment tracks](EXPERIMENT_TRACKS.md) |

## Modify the prototype

The workbench runs locally with Python and plain HTML, CSS and JavaScript. Start with [your own paper](WORKBENCH.md#start-with-your-own-papers) or open a saved result.

| Change | Source |
|---|---|
| Page layout, styling and interactions | [HTML](../curatebench/workbench_static/index.html), [CSS](../curatebench/workbench_static/style.css), [JavaScript](../curatebench/workbench_static/app.js) |
| Saved experiments and study comparisons | [Paper snapshots](../curatebench/workbench_data.py), [verified comparison tables](../curatebench/workbench_reports.py), [study views and CSV export](../curatebench/workbench_static/studies.js) |
| Paper import, annotation revisions and review exports | [Inbox](../curatebench/workbench_inbox.py), [curation store](../curatebench/workbench_curation.py), [HTTP handlers](../curatebench/workbench.py) |
| Model connection and one-paper jobs | [Chat adapter](../curatebench/chat_endpoint.py), [workbench jobs](../curatebench/workbench_jobs.py) |
| Task instructions and extraction | [Prompt builders](../curatebench/prompts.py), [shared runner](../curatebench/codex_pilot.py), [local inference](../curatebench/hf_inference.py), [per-gene inference](../curatebench/per_gene_inference.py) |
| Matching, judge and reporting | [Evaluation](../curatebench_evaluation.py), [single-case judge](../curatebench/judge_runner.py), [shared judge](../curatebench/codex_pilot_review.py), [track comparison](../curatebench/compare_experiments.py) |

Refresh the browser after editing static files. Restart the server or notebook kernel after editing Python modules. Give new experimental conditions a fresh run label and output directory. Run `python3 -m unittest discover -s tests` from the repository root to check the changes offline.

## Reference material

- [BioCurateBench slides](reference/BioCurateBench_20260412.pptx)
- [Alliance annotation field guide](<reference/Alliance data annotations explained.docx>)

The numbered notebooks use the current evaluator. Dated reports record the
protocol used for each experiment. See [fact matching](PIPELINE.md#annotation-state-and-fact-matching)
for the difference between historical and current review policies.
