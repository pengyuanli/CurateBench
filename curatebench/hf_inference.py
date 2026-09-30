"""Run CurateBench Task 1 with a Hugging Face model and resumable outputs."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .prompts import CATEGORIES, SYSTEM_PROMPT, build_task1_prompt


def model_slug(model_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model_id).strip("_")


def iter_dataset(path: str | Path):
    with Path(path).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"Invalid JSONL at line {line_number}: {exc}") from exc


def load_selection(path: str | Path | None) -> set[str] | None:
    if not path:
        return None
    rows = json.load(Path(path).open(encoding="utf-8"))
    return {str(row).removesuffix(".json") for row in rows}


def strip_code_fence(text: str) -> str:
    text = text.strip()
    match = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else text


def parse_json_response(text: str):
    cleaned = strip_code_fence(text)
    candidates = [cleaned]
    array_start, array_end = cleaned.find("["), cleaned.rfind("]")
    object_start, object_end = cleaned.find("{"), cleaned.rfind("}")
    if array_start >= 0 and array_end > array_start:
        candidates.append(cleaned[array_start : array_end + 1])
    if object_start >= 0 and object_end > object_start:
        candidates.append(cleaned[object_start : object_end + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return {"_raw": text, "_parse_error": True}


def normalize_response(payload):
    if isinstance(payload, dict):
        for key in ("genes", "results", "annotations", "data"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
        else:
            if payload.get("_parse_error"):
                return payload
            payload = [payload]
    if not isinstance(payload, list):
        return {"_raw": payload, "_parse_error": True}

    normalized = []
    for gene in payload:
        if not isinstance(gene, dict):
            continue
        properties = gene.get("properties")
        if not isinstance(properties, dict):
            properties = {}
        clean_properties = {}
        for category in CATEGORIES:
            facts = properties.get(category, [])
            if isinstance(facts, (str, dict)):
                facts = [facts]
            clean_facts = []
            for fact in facts if isinstance(facts, list) else []:
                if isinstance(fact, str):
                    fact = {"statement": fact, "evidence_sentences": []}
                if not isinstance(fact, dict):
                    continue
                evidence = fact.get("evidence_sentences", [])
                if isinstance(evidence, str):
                    evidence = [evidence]
                clean_facts.append(
                    {
                        "statement": str(fact.get("statement") or "").strip(),
                        "evidence_sentences": [str(x).strip() for x in evidence if str(x).strip()],
                    }
                )
            clean_properties[category] = clean_facts
        normalized.append(
            {
                "gene_name": str(gene.get("gene_name") or "").strip(),
                "species": str(gene.get("species") or "Caenorhabditis elegans").strip(),
                "properties": clean_properties,
            }
        )
    return normalized


def atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        handle.write(text)
        temporary = Path(handle.name)
    temporary.replace(path)


def atomic_json(path: Path, payload) -> None:
    atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


class HuggingFaceGenerator:
    """Lazy Transformers loader supporting causal and Qwen3.5 multimodal models."""

    def __init__(
        self,
        model_id: str,
        *,
        model_kind: str = "auto",
        device: str = "auto",
        dtype: str = "auto",
        revision: str | None = None,
        max_input_tokens: int = 24_576,
        max_new_tokens: int = 2_048,
        temperature: float = 0.0,
        top_p: float = 1.0,
        top_k: int = 20,
        repetition_penalty: float = 1.0,
        seed: int = 42,
    ):
        self.model_id = model_id
        self.model_kind = (
            "multimodal" if model_kind == "auto" and "qwen3.5" in model_id.casefold()
            else "causal" if model_kind == "auto"
            else model_kind
        )
        self.requested_device = device
        self.requested_dtype = dtype
        self.revision = revision
        self.max_input_tokens = max_input_tokens
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.top_k = top_k
        self.repetition_penalty = repetition_penalty
        self.seed = seed
        self.model = self.processor = self.tokenizer = self.torch = None
        self.device = self.dtype = None

    def load(self):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:
            raise RuntimeError(
                "Hugging Face inference dependencies are missing. "
                "Install requirements-inference.txt first."
            ) from exc

        self.torch = torch
        if self.requested_device == "auto":
            self.device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
        else:
            self.device = self.requested_device
        if self.requested_dtype == "auto":
            self.dtype = torch.float16 if self.device in {"mps", "cuda"} else torch.float32
        else:
            self.dtype = getattr(torch, self.requested_dtype)

        common = {
            "revision": self.revision,
            "dtype": self.dtype,
            "low_cpu_mem_usage": True,
        }
        # Accelerate's direct ``device_map="mps"`` loading can crash inside
        # safetensors on Apple Silicon.  Load on CPU first, then make one
        # explicit transfer to MPS. CUDA can still use direct device loading.
        if self.device == "cuda":
            common["device_map"] = "cuda"
        common = {key: value for key, value in common.items() if value is not None}
        if self.model_kind == "multimodal":
            try:
                from transformers import AutoModelForMultimodalLM, AutoProcessor
            except ImportError as exc:
                raise RuntimeError(
                    "This Transformers build lacks Qwen3.5 support. Install the "
                    "latest Transformers main branch as documented in requirements-inference.txt."
                ) from exc
            self.processor = AutoProcessor.from_pretrained(self.model_id, revision=self.revision)
            self.model = AutoModelForMultimodalLM.from_pretrained(self.model_id, **common)
        else:
            self.tokenizer = AutoTokenizer.from_pretrained(self.model_id, revision=self.revision)
            self.model = AutoModelForCausalLM.from_pretrained(self.model_id, **common)
        if self.device == "mps":
            self.model.to("mps")
        self.model.eval()
        return self

    def _move_inputs(self, inputs):
        return {key: value.to(self.model.device) if hasattr(value, "to") else value for key, value in inputs.items()}

    def generate(self, prompt: str) -> tuple[str, dict]:
        if self.model is None:
            self.load()
        started = time.time()
        if self.model_kind == "multimodal":
            messages = [
                {"role": "system", "content": [{"type": "text", "text": SYSTEM_PROMPT}]},
                {"role": "user", "content": [{"type": "text", "text": prompt}]},
            ]
            inputs = self.processor.apply_chat_template(
                messages,
                add_generation_prompt=True,
                tokenize=True,
                return_dict=True,
                return_tensors="pt",
                # Qwen3.5's template otherwise permits a long hidden reasoning
                # trace, which can consume the whole output budget before JSON.
                enable_thinking=False,
                processor_kwargs={
                    "truncation": True,
                    "max_length": self.max_input_tokens,
                },
            )
            decoder = self.processor
        else:
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ]
            if getattr(self.tokenizer, "chat_template", None):
                inputs = self.tokenizer.apply_chat_template(
                    messages,
                    add_generation_prompt=True,
                    tokenize=True,
                    return_dict=True,
                    return_tensors="pt",
                    truncation=True,
                    max_length=self.max_input_tokens,
                )
            else:
                plain = f"System: {SYSTEM_PROMPT}\n\nUser: {prompt}\n\nAssistant:"
                inputs = self.tokenizer(
                    plain,
                    return_tensors="pt",
                    truncation=True,
                    max_length=self.max_input_tokens,
                )
            decoder = self.tokenizer

        inputs = self._move_inputs(inputs)
        input_tokens = int(inputs["input_ids"].shape[-1])
        self.torch.manual_seed(self.seed)
        generation_kwargs = {
            "max_new_tokens": self.max_new_tokens,
            "do_sample": self.temperature > 0,
            "repetition_penalty": self.repetition_penalty,
            "pad_token_id": getattr(decoder, "pad_token_id", None)
            or getattr(decoder, "eos_token_id", None),
        }
        if self.temperature > 0:
            generation_kwargs.update(
                temperature=self.temperature,
                top_p=self.top_p,
                top_k=self.top_k,
            )
        with self.torch.inference_mode():
            output = self.model.generate(**inputs, **generation_kwargs)
        generated = output[0][input_tokens:]
        text = decoder.decode(generated, skip_special_tokens=True).strip()
        return text, {
            "input_tokens": input_tokens,
            "output_tokens": int(generated.shape[-1]),
            "elapsed_seconds": round(time.time() - started, 3),
            "device": self.device,
            "dtype": str(self.dtype),
            "temperature": self.temperature,
            "top_p": self.top_p,
            "top_k": self.top_k,
            "repetition_penalty": self.repetition_penalty,
            "seed": self.seed,
        }


def select_records(dataset: str | Path, selection: set[str] | None, paper_ids: set[str], limit: int | None):
    rows = []
    for record in iter_dataset(dataset):
        pmid = str(record["pmid"])
        if selection is not None and pmid not in selection:
            continue
        if paper_ids and pmid not in paper_ids:
            continue
        rows.append(record)
        if limit is not None and len(rows) >= limit:
            break
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="prepared_data/papers.jsonl")
    parser.add_argument("--selection", default="prepared_data/gold.json")
    parser.add_argument("--model", required=True)
    parser.add_argument("--model-key")
    parser.add_argument("--model-kind", choices=("auto", "causal", "multimodal"), default="auto")
    parser.add_argument("--revision")
    parser.add_argument("--test", choices=("A", "B", "a", "b"), default="A")
    parser.add_argument("--section-mode", choices=("full", "results_methods"), default="full")
    parser.add_argument("--output-root", default="local_outputs")
    parser.add_argument("--device", choices=("auto", "mps", "cuda", "cpu"), default="auto")
    parser.add_argument("--dtype", choices=("auto", "float16", "bfloat16", "float32"), default="auto")
    parser.add_argument("--max-input-tokens", type=int, default=24_576)
    parser.add_argument("--max-new-tokens", type=int, default=2_048)
    parser.add_argument("--temperature", type=float, default=0.0, help="0 uses deterministic greedy decoding")
    parser.add_argument("--top-p", type=float, default=1.0)
    parser.add_argument("--top-k", type=int, default=20)
    parser.add_argument("--repetition-penalty", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--limit", type=int, default=1, help="Safe default is one paper; use 0 for all")
    parser.add_argument("--paper-id", action="append", default=[])
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    selection = load_selection(args.selection)
    paper_ids = {str(value).removesuffix(".json") for value in args.paper_id}
    limit = None if args.limit == 0 else args.limit
    records = select_records(args.dataset, selection, paper_ids, limit)
    if not records:
        raise SystemExit("No records matched the requested selection/paper IDs")

    test = args.test.upper()
    test_dir = "test_A_targeted" if test == "A" else "test_B_open"
    root = Path(args.output_root) / model_slug(args.model)
    output_dir = root / test_dir
    raw_dir = root / "_raw" / test_dir
    metadata_dir = root / "_metadata" / test_dir
    model_key = args.model_key or args.model

    print(f"model={args.model}")
    print(f"records={len(records)} test={test} section_mode={args.section_mode}")
    first_prompt = build_task1_prompt(records[0], test=test, section_mode=args.section_mode)
    print(f"first_pmid={records[0]['pmid']} prompt_chars={len(first_prompt):,}")
    if args.dry_run:
        print(first_prompt[:2000])
        print("\nDRY RUN: model was not loaded and no outputs were written.")
        return 0

    generator = HuggingFaceGenerator(
        args.model,
        model_kind=args.model_kind,
        device=args.device,
        dtype=args.dtype,
        revision=args.revision,
        max_input_tokens=args.max_input_tokens,
        max_new_tokens=args.max_new_tokens,
        temperature=args.temperature,
        top_p=args.top_p,
        top_k=args.top_k,
        repetition_penalty=args.repetition_penalty,
        seed=args.seed,
    ).load()

    completed = skipped = failed = 0
    for index, record in enumerate(records, 1):
        pmid = str(record["pmid"])
        output_path = output_dir / f"{pmid}.json"
        if output_path.exists() and not args.overwrite:
            skipped += 1
            print(f"[{index}/{len(records)}] {pmid}: skipped")
            continue
        prompt = build_task1_prompt(record, test=test, section_mode=args.section_mode)
        try:
            raw, generation = generator.generate(prompt)
            parsed = normalize_response(parse_json_response(raw))
            atomic_text(raw_dir / f"{pmid}.txt", raw + "\n")
            atomic_json(output_path, {model_key: parsed})
            atomic_json(
                metadata_dir / f"{pmid}.json",
                {
                    "pmid": pmid,
                    "model": args.model,
                    "model_key": model_key,
                    "revision": args.revision,
                    "test": test,
                    "section_mode": args.section_mode,
                    "max_input_tokens": args.max_input_tokens,
                    "max_new_tokens": args.max_new_tokens,
                    "target_genes": record.get("target_genes", []) if test == "A" else None,
                    "parse_error": isinstance(parsed, dict) and parsed.get("_parse_error") is True,
                    **generation,
                },
            )
            completed += 1
            print(f"[{index}/{len(records)}] {pmid}: saved ({generation['elapsed_seconds']}s)")
        except Exception as exc:
            failed += 1
            error = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "pmid": pmid,
                "model": args.model,
                "error": str(exc),
            }
            root.mkdir(parents=True, exist_ok=True)
            with (root / "errors.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(error, ensure_ascii=False) + "\n")
            print(f"[{index}/{len(records)}] {pmid}: FAILED: {exc}")

    run = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": args.model,
        "model_key": model_key,
        "revision": args.revision,
        "model_kind": generator.model_kind,
        "device": generator.device,
        "dtype": str(generator.dtype),
        "dataset": args.dataset,
        "selection": args.selection,
        "test": test,
        "section_mode": args.section_mode,
        "requested": len(records),
        "completed": completed,
        "skipped": skipped,
        "failed": failed,
    }
    root.mkdir(parents=True, exist_ok=True)
    with (root / "run_history.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(run, ensure_ascii=False) + "\n")
    print(json.dumps(run, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
