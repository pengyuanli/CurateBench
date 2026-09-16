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

The GPT and Claude notebooks are the original inference workflows. The Qwen
and Llama notebooks use the same output layout through the shared local-model
runner, so their predictions can be evaluated alongside the API models.
