# Notebooks

Run Jupyter from the repository root so the notebooks can resolve the existing
relative data paths and shared Python modules:

```bash
source .venv/bin/activate
jupyter lab
```

Suggested order:

1. `Bench_Alliance_GTdata_step1_0412.ipynb` — build aligned ground truth and benchmark selections.
2. `Bench_Alliance_FactExtract_*_step2_*.ipynb` — run Task 1 extraction models.
3. `Bench_Alliance_Evaluate_Tasks1_2_step3.ipynb` — evaluate facts/evidence and prepare LLM-judge requests.
4. `04_Qwen_Granite_QLoRA_SFT.ipynb` — build PMID-disjoint chat data and launch 7–8B QLoRA experiments.
