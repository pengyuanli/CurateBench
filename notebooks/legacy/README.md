# Earlier local-model notebooks

These notebooks are retained as development history. Use the numbered notebooks
in `notebooks/` for current data preparation, tracked inference, and evaluation.

- [Bench_Alliance_FactExtract_Qwen2.5_7B_step2.ipynb](Bench_Alliance_FactExtract_Qwen2.5_7B_step2.ipynb)
  and [Bench_Alliance_FactExtract_Llama3.1_8B_step2.ipynb](Bench_Alliance_FactExtract_Llama3.1_8B_step2.ipynb)
  use the earlier `local_model_benchmark` Ollama runner and legacy data/output
  paths. They do not represent the current Qwen3.5 Hugging Face experiments.
- [Bench_Alliance_Evaluate_Tasks1_2_step3.ipynb](Bench_Alliance_Evaluate_Tasks1_2_step3.ipynb)
  is the first wrapper for unversioned provider outputs. Current runs use tracked
  run manifests and `03_evaluate.ipynb`.

If inspecting the original code interactively, set the working directory to the
repository root and ensure that directory is on the Python import path. These
historical notebooks do not include the root-location setup of the new entries.
