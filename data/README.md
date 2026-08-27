# Data

This directory contains a small, repository-friendly subset of the CurateBench
data so that the schemas and benchmark construction can be inspected without
checking hundreds of megabytes of full text and annotations into Git.

## Contents

- `selection/`: PMID/file lists defining the Gold and Balanced benchmark sets.
- `samples/`: a small selected ground-truth bundle with paper text and curated annotations.
- `processed/`: representative processed WormBase disease annotations and disease ground truth.
- `ontologies/`: JSON representations of the disease, expression, and evidence ontologies.

The complete Alliance downloads, PMC/BioC full texts, per-paper ground truth,
and large BP/CC/MF/expression annotation files are intentionally excluded by
`.gitignore`. They remain local inputs to the data-preparation notebook.

