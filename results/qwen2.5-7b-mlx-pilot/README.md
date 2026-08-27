# Qwen2.5-7B MLX LoRA pilot

This is a completed three-step pilot used to validate the CurateBench training
path on Apple Silicon. It loaded the 4-bit Qwen2.5-7B-Instruct model, attached
LoRA adapters, performed gradient updates on PMID-split CurateBench examples,
evaluated validation loss, and saved adapter weights.

The run is intentionally small and is not presented as a converged benchmark
result. Its purpose is to verify data loading, memory use, optimization,
checkpointing, and experiment logging before longer runs.

| Field | Value |
|---|---:|
| Training examples available | 1,049 |
| Validation examples available | 123 |
| Test examples held out | 125 |
| Optimizer steps | 3 |
| Trained tokens | 1,533 |
| Trainable parameters | 1.442M |
| Final train loss | 2.486 |
| Final validation loss | 2.454 |
| Peak unified memory | 5.428 GB |

See [`run_metadata.json`](run_metadata.json), [`metrics.json`](metrics.json), and
the versioned training configuration in
[`configs/qwen2.5-7b-mlx-lora-pilot.yaml`](../../configs/qwen2.5-7b-mlx-lora-pilot.yaml).
The adapter is retained locally under the ignored `artifacts/` directory; its
SHA-256 digest is recorded in the metadata.

