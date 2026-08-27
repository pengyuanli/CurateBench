"""Run and record the Apple-MLX Qwen LoRA pilot."""
import json, platform, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

CONFIG = "configs/qwen2.5-7b-mlx-lora-pilot.yaml"
OUT = Path("artifacts/checkpoints/qwen2.5-7b-mlx-pilot")
OUT.mkdir(parents=True, exist_ok=True)
command = [sys.executable, "-m", "mlx_lm", "lora", "--config", CONFIG]
started = datetime.now(timezone.utc).isoformat()
t0 = time.time()
result = subprocess.run(command, text=True, capture_output=True)
runtime = time.time() - t0
(OUT / "training_stdout.log").write_text(result.stdout)
(OUT / "training_stderr.log").write_text(result.stderr)
metadata = {
    "experiment": "qwen2.5-7b-mlx-lora-pilot",
    "status": "completed" if result.returncode == 0 else "failed",
    "started_utc": started,
    "runtime_seconds": round(runtime, 2),
    "platform": platform.platform(),
    "machine": platform.machine(),
    "config": CONFIG,
    "command": command,
    "return_code": result.returncode,
}
(OUT / "run_metadata.json").write_text(json.dumps(metadata, indent=2))
print(json.dumps(metadata, indent=2))
if result.returncode:
    raise SystemExit(result.returncode)
