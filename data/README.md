# Data

CurateBench keeps small schema examples in Git and the full research dataset
locally. The source data is preserved separately from the normalized input
used by every model.

To add new papers to the local workbench, put text, JSON or JSONL files in
[inbox/](inbox/README.md) and select **More → Sync local files**. Input files
in that folder and local workbench edits are excluded from Git.

## Share the inputs for an experiment

| Goal | Files needed on the receiving machine |
|---|---|
| Inspect a paper and its saved predictions | Clone the repository and open the [workbench](../docs/WORKBENCH.md). The two- and eight-paper pilots include the paper text, annotations, model outputs and judge decisions. |
| Review all eight models from the November study | Restore the [Gold24 study archive](#restore-the-gold24-study) into the same repository revision. |
| Run the same 24 papers with a new model | Pair the tracked [PMID selection](../results/experiments/task1_multimodel_gold24_20261117/selection.json) with the matching `gold24.jsonl` described below. |
| Run a new selection from the 1,297 papers | Request the [prepared dataset](#transfer-the-prepared-dataset) through the team's shared storage. The frozen Gold and Balanced selections are in Git. |
| Rebuild normalized facts from source | Stage the [raw inputs](#full-local-dataset) and set `REBUILD_DATA = True` in [notebook 01](../notebooks/01_prepare_data.ipynb). |

### Transfer the prepared dataset

For new experiments on the existing corpus, share the six files in
`data/prepared/` through an access-controlled project folder. Keep the
directory structure in the ZIP. Share its SHA-256 with the recipient.
This dataset includes article text and reference facts. The Git checkout
already contains the examples needed for the offline walkthrough.

On the receiving machine, verify the archive checksum and extract it into a
fresh checkout. Confirm that `data/prepared/papers.jsonl` and
`data/prepared/manifest.json` sit together. Open notebook 01 with
`REBUILD_DATA = False`. The prepared summary should show 1,297 papers,
468 Gold and 812 Balanced, with zero build errors.

For a one-paper Gold preview in [notebook 02](../notebooks/02_run_inference.ipynb),
leave `INPUT_DIR = None` and set these values in its configuration cell.

```python
DATASET = Path("data/prepared/papers.jsonl")
SELECTION = Path("data/prepared/gold.json")
LIMIT = 1
RUN_INFERENCE = False
```

Use the same JSONL in 03 and 04. The prepared dataset contains no model
predictions or judge decisions. Historical Gold24 runs use the separate
archive below. Keep credentials, review databases and usage ledgers private.

### Restore the Gold24 study

On the machine holding the original runs, create the transfer ZIP from the
repository root.

```bash
python3 -m curatebench.study_handoff pack
```

Share `outputs/handoff/task1_gold24_20261117.zip` (about 24 MB) and the printed
SHA-256 through the project's shared storage. The ZIP contains the paper inputs,
prediction artifacts, evaluations and judge records identified by the
[study plan](../results/experiments/task1_multimodel_gold24_20261117/three-track/run_plan.json).
Each collaborator keeps their own environment and workbench database.

On the receiving machine, open a checkout of the same revision and run the
following from its root. Replace the example path with the downloaded ZIP.

```bash
python3 -m curatebench.study_handoff restore /path/to/task1_gold24_20261117.zip
python3 -m curatebench.workbench
```

Restore checks the archive and the expected study inputs before adding missing
files under `outputs/`. A different local file at a required path stops the
restore. Open the [workbench](../docs/WORKBENCH.md) to browse the paper-level
results. Notebook 04 can use the study plan to regenerate the original score
tables in a fresh output directory.

### Transfer only the paper inputs

For the [24-paper study](../results/experiments/task1_multimodel_gold24_20261117/three-track/README.md),
the repository includes the reports, selection and [dataset hashes](../results/experiments/task1_multimodel_gold24_20261117/dataset_provenance.json).
The prepared subset is about 1.2 MB. A collaborator with the normalized dataset
can generate it from the repository root.

```bash
python3 -m curatebench.export_subset \
  --selection results/experiments/task1_multimodel_gold24_20261117/selection.json \
  --output outputs/benchmark_inputs/task1_multimodel_gold24_20261117/gold24.jsonl
```

Transfer `gold24.jsonl` and the adjacent `gold24.manifest.json` together through
the project's shared storage. Check the JSONL SHA-256 against
`gold24.output.dataset_sha256` in the tracked dataset hashes. Use the same
relative paths on both machines. Notebook 02 reads these inputs for a new
run. Reconstructing the original model comparison also requires the saved
evaluation states and reviews named in its [run plan](../results/experiments/task1_multimodel_gold24_20261117/three-track/run_plan.json).

## Included in Git

| Directory | Contents |
|---|---|
| `selection/` | Frozen Gold and Balanced PMID/file manifests |
| `samples/` | Selected source/ground-truth bundle and normalized pilot subsets with export hashes |
| `processed/` | Two representative disease-annotation/ground-truth files |
| `ontologies/` | Disease, expression, and evidence ontology JSON references |

`processed/` contains the original disease-specific exports retained in Git.
The current inference pipeline reads normalized JSONL from `samples/` or
`prepared/`.
The sample bundle can be used to inspect the original schema after cloning.
The normalized [two-paper pilot JSONL](samples/task1_pilot_2papers_20261016.jsonl)
can also be passed directly to the current inference and evaluation runners,
using [its fixed selection](selection/task1_pilot_2papers_20261016.json).
The [export manifest](samples/task1_pilot_2papers_20261016.manifest.json)
records the byte-identical source lines and SHA-256 hashes from the full
prepared dataset. This allows the [published pilot](../results/experiments/task1_two_paper_pilot_20261016/README.md)
to be rerun after cloning without the large local corpus.

The budgeted [eight-paper Gold selection](selection/task1_gold8_budgeted_20261016.json)
and [normalized JSONL sample](samples/task1_gold8_budgeted_20261016.jsonl)
support an A1/A2/B extension of that workflow. Its
[export manifest](samples/task1_gold8_budgeted_20261016.manifest.json)
records each exact source-line hash; the
[experiment report](../results/experiments/task1_gold8_budgeted_20261016/README.md)
defines the deterministic selection rule and reports the completed three-track
pilot. These eight papers do not constitute a full-Gold run.

## Full local dataset

The directories below are ignored by Git. After cloning, obtain the source
files separately and place them in this layout before building the dataset:

```text
data/
├── raw/
│   ├── annotations/
│   │   ├── biological_process_annotations_wb_20260125.json
│   │   ├── cellular_component_annotations_wb_20260125.json
│   │   ├── molecular_function_annotations_wb_20260125.json
│   │   ├── expression_annotations_wb_20260125.json
│   │   └── disease_annotations_wb_20260125.json
│   ├── downloads/alliance_curations/
│   │   └── GENE-DESCRIPTION-JSON_WB.json
│   ├── full_text/
│   │   ├── pmc_papers/                 # Original full-text corpus
│   │   └── pmc_papers_selected/        # Benchmark-aligned BioC JSON
│   └── ground_truth/
│       ├── Alliance_Groundtruth_wb_20260125.json
│       ├── Disease_Groundtruth_wb_20260125.json
│       └── by_paper/                  # Alliance_Groundtruth_wb_<PMID>.json
└── prepared/
    ├── papers.jsonl
    ├── gold.json
    ├── balanced.json
    ├── generated_gold.json
    ├── generated_balanced.json
    └── manifest.json
```

To rebuild from raw inputs, set `REBUILD_DATA = True` in
[notebook 01](../notebooks/01_prepare_data.ipynb) and run it, or run
`python -m curatebench.data_pipeline`. Leave the switch off when inspecting
an existing dataset.
The build reads the five annotation files, selected BioC full texts, gene-name
catalogue, and frozen selections. It normalizes publication IDs, section text,
gene/ontology fields, and duplicate facts. It does not change the raw inputs.

`papers.jsonl` contains both the cleaned source sections and curated `facts`
for each PMID. Inference receives source text and, for targeted conditions,
`target_genes`; evaluation reads `facts` as ground truth. Target labels include
their provenance so title/abstract matches can be distinguished from annotation
fallbacks. `gold.json` and `balanced.json` preserve the frozen selections;
`generated_*.json` record threshold-based selections for comparison.

## Correspondence audit

The local data audit on 2026-12-28 found 4,322 download files in `pmc_papers/`.
Of these, 3,008 contain a “No result can be found” response and 17 contain only
a title and abstract. The remaining 1,297 contain article body text. Each has a
byte-identical copy in `pmc_papers_selected/`, the input to notebook 01.

- `papers.jsonl` contains exactly 1,297 unique PMIDs. Every record has curated
  facts, target genes, a corresponding selected BioC paper, and a corresponding
  `raw/ground_truth/by_paper/Alliance_Groundtruth_wb_<PMID>.json` file.
- The frozen Gold and Balanced selections contain 468 and 812 papers respectively.
  They share 416 papers, covering 864 distinct PMIDs in the normalized dataset.
- macOS `._*` metadata files are excluded from paper counts and processing.

Full raw sources and `prepared/` are not included on GitHub. Historical local
manifests may name the former `prepared_data/` or root-level source locations;
their recorded paths and hashes are preserved as experiment provenance.

