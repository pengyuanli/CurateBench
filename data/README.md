# Data

CurateBench keeps small schema examples in Git and the full research dataset
locally. The source data is preserved separately from the normalized input
used by every model.

## Included in Git

| Directory | Contents |
|---|---|
| `selection/` | Frozen Gold and Balanced PMID/file manifests |
| `samples/` | Selected source/ground-truth bundle and normalized pilot subsets with export hashes |
| `processed/` | Two representative disease-annotation/ground-truth files |
| `ontologies/` | Disease, expression, and evidence ontology JSON references |

`processed/` contains the original disease-specific exports retained in Git;
they are byte-identical to the corresponding local files under `raw/`. It is
**not** the normalized dataset read by the current inference pipeline; that
dataset is `prepared/` below.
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

Run `python -m curatebench.data_pipeline` or
[`notebooks/01_prepare_data.ipynb`](../notebooks/01_prepare_data.ipynb).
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

The local reorganization was checked on 2026-10-16:

- The original `pmc_papers/` corpus contains 4,322 paper JSON files; the selected
  subset contains 1,297. Unselected corpus papers are not missing benchmark data.
- `papers.jsonl` contains exactly 1,297 unique PMIDs. Every record has curated
  facts, target genes, a corresponding selected BioC paper, and a corresponding
  `raw/ground_truth/by_paper/Alliance_Groundtruth_wb_<PMID>.json` file.
- All 468 Gold and 812 Balanced PMIDs exist in the normalized dataset and have
  facts. These are overlapping selections from the same 1,297-paper dataset.
- macOS `._*` metadata files are excluded from paper counts and processing.

Full raw sources and `prepared/` are not included on GitHub. Historical local
manifests may name the former `prepared_data/` or root-level source locations;
their recorded paths and hashes are preserved as experiment provenance.

