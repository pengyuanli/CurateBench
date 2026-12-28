# CurateBench

CurateBench evaluates how well language models turn biomedical papers into structured gene annotations. The first study pairs full-text *C. elegans* articles with curated Alliance and WormBase records. It asks two questions. Can a model identify the relevant genes on its own? How much does a supplied gene list help it recover the curated facts?

The **review workbench** lets a curator compare an annotation with a model prediction, locate the cited passage and record a verdict. The **research notebooks** run the same extraction and evaluation code across papers and models.

**[Experiment results](results/README.md)** · [Review a paper](docs/WORKBENCH.md#review-a-fact) · [User manual (PDF)](docs/CurateBench_User_Manual.pdf) · [Research guide](docs/README.md) · [Data and transfer instructions](data/README.md)

**Running a study?** Start with the [four research notebooks](notebooks/README.md#first-session). Their default cells use saved examples and require no model credentials. To inspect individual facts, use the workbench below.

## Review your first paper

With Python 3.11 or newer, run this command from the repository root or the extracted project folder. Browsing saved results requires only the Python standard library and works offline.

```bash
python3 -m curatebench.workbench
```

1. Open [CurateBench on this computer](http://127.0.0.1:8765). Use **Choose paper** to find PMID **21906946**.
2. In **Change result**, choose **Qwen3.5-2B**, **All supplied genes together (A1)** and **v1 · Judge review**. Open the result, search for `lipl-4` and select the “seam cell” row.
3. **Show in article** highlights the passage. **Back to review** returns to the same row. **Match** and **No match** save a local decision. Stop the server with Ctrl-C when finished.

The Git checkout includes **eight sample papers** with saved predictions and the **24-paper study reports**. To browse all 24 papers and eight models in the workbench, [restore the study archive](data/README.md#restore-the-gold24-study) or use the full project package. New studies can start from [your own papers and model connection](docs/WORKBENCH.md#start-with-your-own-papers).

To compare output limits offline, open **More → Compare results → Study reports → Output limits**. Choose B, A1 or A2 and switch between exact and judge-reviewed scores. Expand **Per-paper scores** for a model’s 24 paired results. The [guide](docs/WORKBENCH.md#compare-output-limits-across-papers) explains the filters and CSV exports.

![CurateBench showing the reference, prediction, judge rationale and source evidence for lipl-4](docs/images/workbench-review.png)

## Choose a workflow

| Goal | Start here |
|---|---|
| Review a collaborator’s prediction | **More → Import paper or review** in the [workbench](docs/WORKBENCH.md#exchange-a-review) |
| Start an independent study | [Add papers, save annotations and run your own model](docs/WORKBENCH.md#start-with-your-own-papers) |
| Load new papers or find a notebook result | **More → Sync local files** and the [folder guide](docs/WORKBENCH.md#sync-local-files) |
| Reproduce the full 24-paper study | [Restore the study archive](data/README.md#restore-the-gold24-study), then [replay the exact evaluation](docs/PIPELINE.md#replay-a-saved-comparison) |
| Test another model or dataset | [Numbered notebooks](notebooks/README.md) or [command-line workflow](docs/PIPELINE.md) |
| Understand how matches count | [Evaluation protocol](docs/PIPELINE.md#annotation-state-and-fact-matching) and [experiment tracks](docs/EXPERIMENT_TRACKS.md) |
| Change the interface or experiment logic | [Source files and checks](docs/README.md#modify-the-prototype) |
| Read past experiments | [Reports and artifacts](results/README.md) |

## What the benchmark measures

**Task 1 · Fact extraction.** For each gene, the model proposes ontology-aligned statements and supporting sentences. Five reference categories contribute to fact scores — biological process, molecular function, cellular component, gene expression and disease relevance. Interactions, pathways and modifiers are retained for inspection. The evaluator matches the gene, category and normalized term. Relation-sensitive scoring is a separate research question.

| Track | What the model receives | Calls per paper |
|---|---|---|
| B · Blind | Article only. The model discovers the genes. | One |
| A1 · Gene list | Article and all target genes together | One |
| A2 · Per gene | Article and one target gene at a time | One per target, merged per paper |

For a fair comparison, use the same PMIDs, input text, prompt contract, decoding settings and scoring policy. Report all-reference precision, recall and F1 for the three tracks. A1 and A2 also support a target-only comparison. The [prompt contract](curatebench/prompts.py) and [track definitions](docs/EXPERIMENT_TRACKS.md) document what changes across conditions.

**Task 2 · Evidence retrieval.** The research goal is to locate experimental evidence for a supplied curated fact. The current workflow checks model-proposed citations against the article and supports semantic evidence review. Standalone retrieval from supplied facts and database-ready generation remain research directions.

## Task 1 results

| Question | Comparison | Main finding |
|---|---|---|
| [1. Do gene hints help?](results/experiments/task1_gold24_reviewed_v2_20261214/README.md) | 24 papers · 8 models | Mean reviewed fact F1 was 14.04% for B, 17.30% for A1 and 19.37% for A2. |
| [2. Does a higher output limit help?](results/experiments/task1_gold24_reviewed_v2_20261214/README.md#output-limits-on-the-same-24-papers) | Same 24 papers · 5 models · 2,048 vs 4,096 tokens per call | On B, all five models had fewer parse errors and higher reviewed F1 at the larger limit. |
| [3. Does the pattern hold on more papers?](results/experiments/2026-12-14_gold40_core.md) | 40 papers · 5 models · 4,096 tokens per call | A2 had the highest mean reviewed F1 (22.08%). A1 led for two of the five models. |

The 40-paper sample includes the original 24. The [results index](results/README.md) shows which runs overlap, how to compare scores and where to find the earlier pilots.

## Data and project structure

The full local build aligns 1,297 papers with Alliance of Genome Resources and WormBase annotations and PMC BioC text. The two frozen selections overlap. Gold contains 468 papers for fact extraction, and Balanced contains 812 papers for evidence studies. [Data sources, samples and selection criteria](data/README.md)

| Path | Role |
|---|---|
| [data/](data/README.md) | Selections, normalized samples and ontology references |
| [curatebench/](curatebench/) | Preparation, prompts, runners, judge, comparisons and local workbench |
| [curatebench_evaluation.py](curatebench_evaluation.py) | Matching, evidence checks, scoring and judge application |
| [local_model_benchmark.py](local_model_benchmark.py) | Compatibility entry point for the [earlier Ollama notebooks](notebooks/legacy/README.md) |
| [notebooks/](notebooks/README.md) | Four maintained stages plus historical and reference notebooks |
| [results/](results/README.md) | Published studies, compact audit bundles and [slide reference values](results/baselines/slide-reference.csv) |
| [docs/](docs/README.md) | Protocol, setup, examples and research background |
| [tests/](tests/) | Offline unit and integration checks |
| `outputs/` | Local model runs, evaluation artifacts, review database and transfer packages. Git ignores this directory. |

The browser saves annotation revisions and human verdicts in `outputs/workbench/curation.sqlite3`. Use [Export review](docs/WORKBENCH.md#exchange-a-review) to exchange a paper and its decisions. Each collaborator keeps a private `.env` and a separate review database.

### Batch analysis

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
jupyter lab
```

Start with [01 Prepare data](notebooks/01_prepare_data.ipynb), then [02 Inference](notebooks/02_run_inference.ipynb), [03 Evaluation](notebooks/03_evaluate.ipynb) and [04 Comparison](notebooks/04_compare.ipynb). The default cells inspect saved examples. [Connect your own extraction and judge models](docs/WORKBENCH.md#connect-your-own-model) through a local `.env` file for both the workbench and notebooks. Local Hugging Face inference uses [additional dependencies](requirements-inference.txt).

Run the offline checks with `python3 -m unittest discover -s tests`.

## Research background

- [Project slides](docs/reference/BioCurateBench_20260412.pptx) and [Alliance annotation field guide](<docs/reference/Alliance data annotations explained.docx>)
- [Virtual Biocuration Conference program](https://www.biocuration.org/events/biocuration2026-virtual/) and [CurateBench presentation, Part 3](https://www.youtube.com/watch?v=jXHmHHLp9q0&t=1956s)
- [AI in biocuration, challenges, opportunities, and a roadmap for sustainable integration](https://doi.org/10.1093/bioadv/vbag102)
- [Alliance of Genome Resources downloads](https://www.alliancegenome.org/downloads)
