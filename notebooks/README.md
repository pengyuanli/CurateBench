# Notebooks

Run Jupyter from the repository root so notebooks can resolve the existing
relative data paths and shared Python modules:

```bash
source .venv/bin/activate
jupyter lab
```

Suggested order:

1. `Bench_Alliance_GTdata_step1_0412.ipynb` — build aligned ground truth and benchmark selections.
2. `Bench_Alliance_FactExtract_*_step2_*.ipynb` — run Task 1 extraction models.
3. `Bench_Alliance_Evaluate_Tasks1_2_step3.ipynb` — evaluate facts/evidence and prepare LLM-judge requests.

For repeatable new runs, prefer `python -m curatebench.data_pipeline` followed
by `python -m curatebench.hf_inference`. The original notebooks remain as the
research provenance and exploratory reference implementation; the reusable
modules remove machine-specific paths and duplicated provider logic. The shared
prompt module preserves the statement templates used by the original GPT and
Claude experiments, while immutable run directories retain every prompt change,
raw response, and validation result. See
[`docs/PIPELINE.md`](../docs/PIPELINE.md).

The GPT and Claude notebooks are the original inference workflows. The Qwen
and Llama notebooks use the same output layout through the shared local-model
runner, so their predictions can be evaluated alongside the API models.
