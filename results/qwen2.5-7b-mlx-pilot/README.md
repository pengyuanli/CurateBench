# Qwen2.5-7B MLX LoRA pilot

This three-step run is a compact, reproducible sample of the CurateBench training
workflow on Apple Silicon. It loaded the 4-bit Qwen2.5-7B-Instruct model, attached
LoRA adapters, performed gradient updates on PMID-split CurateBench examples,
evaluated validation loss, and saved adapter weights.

The record captures data loading, memory use, optimization, validation,
checkpointing, and experiment logging in the same artifact layout used by the
broader experiment workflow.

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
