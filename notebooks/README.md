# Research notebooks

The numbered notebooks are the main interactive workflow. They call the shared
Python modules rather than implementing a second pipeline, and display data,
prompts, and result tables directly in Jupyter.

| Notebook | Purpose | Optional operation |
| --- | --- | --- |
| [01_prepare_data.ipynb](01_prepare_data.ipynb) | Inspect frozen selections, sample annotations, and normalized facts | Rebuild `data/prepared/` or export a selected sample |
| [02_run_inference.ipynb](02_run_inference.ipynb) | Preview the shared prompt and inspect tracked model runs | Run A1, A2, or B with Hugging Face, Sail, or Codex |
| [03_evaluate.ipynb](03_evaluate.ipynb) | Read evaluation tables and judge-request counts | Evaluate a run or run a shared semantic review |
| [04_compare.ipynb](04_compare.ipynb) | Display recorded experiments and A1/A2 or A1/A2/B comparisons | Compare tracks or models on shared PMIDs |

All operation switches default to `False`. Running all default cells reads
existing files and previews prompts; it does not download/load a model, call an
API, rebuild datasets, or overwrite experiment results. A fresh clone can inspect
committed selections, the eight- and two-paper samples, and historical CSVs without the
large local corpus or generated output directories. Result tables are displayed
when the notebook cells are run; saved notebooks have no bulky execution output.

Start from the repository environment:

```bash
source .venv/bin/activate
pip install -r requirements.txt
python -m jupyter lab
```

Select the same environment as the notebook kernel. Each numbered notebook
locates the repository root from its working directory, so opening it from
`notebooks/` works. Hugging Face inference additionally needs
`requirements-inference.txt` and prepared records. The tracked
[`two-paper pilot sample`](../data/samples/task1_pilot_2papers_20261016.jsonl)
can be used after cloning without the full local corpus. `MODEL_KIND="auto"`
handles Qwen3.5 and standard causal text models; change `MODEL` and, if needed,
`MODEL_KIND` or `DEVICE` to reuse the same pipeline. Keep experimental settings
fixed when comparing conditions.

For Sail, copy `.env.example` to `.env` if needed and fill in `SAIL_API_KEY`.
In notebook 02, choose `BACKEND = "sail"` and `SAIL_MODEL`, then enable
`RUN_INFERENCE`. Use `SAIL_TIER = "flex"` for Flex-only models such as
`Qwen/Qwen3.6-35B-A3B`. Batch IDs are saved locally for resuming retrieval
with the same label and settings. The default A1 settings use one paper. Notebook 03 can open
the saved evaluation path immediately. For all eight papers, clear `PAPER_IDS`,
set `LIMIT = 0`, and run each desired track. Notebook 04 can compare the three
evaluation paths using the frozen eight-paper sample.

A1 supplies all target genes in one call; A2 supplies one target gene per call;
B supplies no target-gene list. Notebook 04 offers both a targeted A1/A2
comparison and a three-track comparison on common papers. For A1 versus B it
uses the same all-ground-truth denominator; A1 versus A2 uses target-gene
scope. See [experiment tracks](../docs/EXPERIMENT_TRACKS.md) and the
[pipeline guide](../docs/PIPELINE.md).

Historical notebooks are preserved under:

- [reference/](reference/README.md): earlier preparation, GPT, and Claude
  workflows, with their original cells and recorded outputs.
- [legacy/](legacy/README.md): earlier Ollama model notebooks and the first
  evaluation wrapper, retained for provenance.
