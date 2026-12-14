"""Run CurateBench Task 1 with a Hugging Face model and resumable outputs."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import time
from collections import Counter
from pathlib import Path

from .experiment import (
    EXPERIMENT_SCHEMA_VERSION,
    append_jsonl,
    atomic_json,
    atomic_text,
    git_snapshot,
    make_run_id,
    sha256_file,
    sha256_text,
    software_snapshot,
    source_snapshot,
    utc_now,
    validate_task1_response,
)
from .export_subset import _selection_pmids
from .prompts import (
    CATEGORIES,
    PROMPT_VERSION,
    PROMPT_VERSIONS,
    SYSTEM_PROMPT,
    build_task1_prompt,
    prompt_contract_sha256,
    select_sections,
)


def model_slug(model_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model_id).strip("_")


def prompt_transcript(user_prompt: str) -> str:
    """Human-readable record of the exact system and user messages."""
    return f"[SYSTEM]\n{SYSTEM_PROMPT}\n\n[USER]\n{user_prompt}"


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
    return set(_selection_pmids(Path(path)))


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
                if not isinstance(evidence, list):
                    evidence = []
                clean_facts.append(
                    {
                        "statement": str(fact.get("statement") or "").strip(),
                        "evidence_sentences": [
                            sentence.strip() for sentence in evidence
                            if isinstance(sentence, str) and sentence.strip()
                        ],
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


def validate_target_scope(record: dict) -> None:
    targets = record.get("target_genes")
    if (not isinstance(targets, list) or not targets
            or any(not isinstance(gene, str) or not gene.strip() for gene in targets)):
        raise ValueError(f"Targeted extraction requires labelled target genes for PMID {record['pmid']}")
    if len({gene.strip().casefold() for gene in targets}) != len(targets):
        raise ValueError(f"Duplicate target genes for PMID {record['pmid']}")


def bind_prompt_set(prompt_info: dict, transcripts, *, resume: bool) -> None:
    """Bind a run to the ordered, fully rendered calls, including unwritten calls."""
    previous = prompt_info.get("rendered_prompts_sha256")
    hashes = []
    for transcript, metadata_path in transcripts:
        digest = sha256_text(transcript)
        hashes.append(digest)
        if resume and previous is None and metadata_path.is_file():
            old = json.loads(metadata_path.read_text(encoding="utf-8"))
            if old.get("prompt_sha256") and old["prompt_sha256"] != digest:
                raise ValueError(f"Rendered prompt differs from the saved call: {metadata_path}")
    current = sha256_text("\n".join(hashes))
    if previous is not None and previous != current:
        raise ValueError("Rendered prompts have changed. Start a new run.")
    prompt_info["rendered_prompts_sha256"] = current


def reusable_call(metadata_path, prompt_path, raw_path, parsed_path, transcript, model_key, expected):
    """Check both provenance and the archived raw-to-parsed result before reuse."""
    if not all(path.is_file() for path in (metadata_path, prompt_path, raw_path, parsed_path)):
        return None
    try:
        meta = json.loads(metadata_path.read_text(encoding="utf-8"))
        parsed = json.loads(parsed_path.read_text(encoding="utf-8"))
        raw = raw_path.read_bytes()
        if (not isinstance(meta, dict) or meta.get("status") not in {"valid", "invalid"}
                or any(meta.get(key) != value for key, value in expected.items())
                or meta.get("prompt_sha256") != sha256_text(transcript)
                or prompt_path.read_bytes() != transcript.encode("utf-8")):
            return None
        raw_text = raw.decode("utf-8")
        if meta.get("raw_sha256") and meta["raw_sha256"] != sha256_text(raw_text):
            return None
        if meta.get("parsed_sha256") and meta["parsed_sha256"] != sha256_file(parsed_path):
            return None
        if parsed != {model_key: normalize_response(parse_json_response(raw_text))}:
            # Older HF writers added a newline to the archived response after parsing it.
            if (meta.get("raw_sha256") or not raw_text.endswith("\n")
                    or parsed != {model_key: normalize_response(parse_json_response(raw_text[:-1]))}):
                return None
    except (OSError, UnicodeError, ValueError):
        return None
    return meta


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
        no_repeat_ngram_size: int = 0,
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
        self.no_repeat_ngram_size = no_repeat_ngram_size
        self.seed = seed
        self.model = self.processor = self.tokenizer = self.torch = None
        self.device = self.dtype = None
        self.resolved_revision = None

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
        self.resolved_revision = getattr(self.model.config, "_commit_hash", None)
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
                )
            else:
                plain = f"System: {SYSTEM_PROMPT}\n\nUser: {prompt}\n\nAssistant:"
                inputs = self.tokenizer(
                    plain,
                    return_tensors="pt",
                )
            decoder = self.tokenizer

        input_tokens = int(inputs["input_ids"].shape[-1])
        if input_tokens > self.max_input_tokens:
            raise ValueError(
                f"Rendered prompt has {input_tokens} tokens, exceeding the configured "
                f"--max-input-tokens {self.max_input_tokens}. Select a narrower section mode "
                "or raise the limit; the runner will not silently truncate an experiment."
            )
        inputs = self._move_inputs(inputs)
        self.torch.manual_seed(self.seed)
        generation_kwargs = {
            "max_new_tokens": self.max_new_tokens,
            "do_sample": self.temperature > 0,
            "repetition_penalty": self.repetition_penalty,
            "pad_token_id": getattr(decoder, "pad_token_id", None)
            or getattr(decoder, "eos_token_id", None),
        }
        if self.no_repeat_ngram_size > 0:
            generation_kwargs["no_repeat_ngram_size"] = self.no_repeat_ngram_size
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
        output_tokens = int(generated.shape[-1])
        return text, {
            "input_tokens": input_tokens,
            "prompt_truncated": False,
            "output_tokens": output_tokens,
            "hit_output_token_limit": output_tokens >= self.max_new_tokens,
            "elapsed_seconds": round(time.time() - started, 3),
            "device": self.device,
            "dtype": str(self.dtype),
            "temperature": self.temperature,
            "top_p": self.top_p,
            "top_k": self.top_k,
            "repetition_penalty": self.repetition_penalty,
            "no_repeat_ngram_size": self.no_repeat_ngram_size,
            "seed": self.seed,
            "qwen_enable_thinking": False if self.model_kind == "multimodal" else None,
        }


def select_records(dataset: str | Path, selection: set[str] | None, paper_ids: set[str], limit: int | None):
    if selection is not None and paper_ids - selection:
        raise ValueError(f"Requested PMIDs outside the selection: {sorted(paper_ids - selection)}")
    if limit is not None and limit < 0:
        raise ValueError("Paper limit must be non-negative")
    wanted = paper_ids or selection
    seen = set()
    rows = []
    for record in iter_dataset(dataset):
        if not isinstance(record, dict):
            raise ValueError(f"Invalid paper record in {dataset}")
        pmid = str(record.get("pmid") or "")
        if not pmid or pmid != pmid.strip() or pmid in {".", ".."} or Path(pmid).name != pmid:
            raise ValueError(f"Missing or invalid PMID in {dataset}: {pmid!r}")
        if wanted is not None and pmid not in wanted:
            continue
        if pmid in seen:
            raise ValueError(f"Duplicate PMID in the dataset: {pmid}")
        seen.add(pmid)
        if not limit or len(rows) < limit:
            rows.append(record)
    if wanted and wanted - seen:
        raise ValueError(f"Requested PMIDs missing from the dataset: {sorted(wanted - seen)}")
    return rows


def archive_legacy_outputs(root: Path, test_dir: str) -> None:
    """Preserve pre-provenance outputs once before latest files are replaced."""
    legacy_dir = root / "runs" / "legacy-unversioned"
    archive_marker = root / "runs" / f".legacy-archive-{test_dir}-complete"
    if archive_marker.exists():
        return
    destination = legacy_dir / "parsed" / test_dir
    if destination.exists():
        atomic_text(archive_marker, utc_now() + "\n")
        return
    sources = {
        "parsed": root / test_dir,
        "raw": root / "_raw" / test_dir,
        "metadata": root / "_metadata" / test_dir,
    }
    if not any(path.exists() and any(path.iterdir()) for path in sources.values()):
        atomic_text(archive_marker, utc_now() + "\n")
        return
    imported = {}
    for kind, source in sources.items():
        target = legacy_dir / kind / test_dir
        target.mkdir(parents=True, exist_ok=True)
        files = []
        if source.exists():
            for path in sorted(item for item in source.iterdir() if item.is_file()):
                shutil.copy2(path, target / path.name)
                files.append(path.name)
        imported[kind] = files
    manifest_path = legacy_dir / "manifest.json"
    manifest = {
        "schema_version": EXPERIMENT_SCHEMA_VERSION,
        "run_id": "legacy-unversioned",
        "status": "imported_legacy",
        "imported_at": utc_now(),
        "prompt_version": "unknown-pre-tracking",
        "prompt_available": False,
        "notes": (
            "Imported outputs created before immutable experiment tracking was enabled. "
            "Raw responses and metadata are preserved, but exact rendered prompts were not saved."
        ),
        "imports": {},
    }
    if manifest_path.exists():
        manifest.update(json.loads(manifest_path.read_text(encoding="utf-8")))
    manifest.setdefault("imports", {})[test_dir] = imported
    atomic_json(manifest_path, manifest)
    atomic_text(archive_marker, utc_now() + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="data/prepared/papers.jsonl")
    parser.add_argument("--selection", default="data/prepared/gold.json")
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--prompt-version", choices=PROMPT_VERSIONS, default=PROMPT_VERSION,
        help="Versioned Task 1 prompt contract; the default preserves historical v1.1 runs",
    )
    parser.add_argument("--model-key")
    parser.add_argument("--model-kind", choices=("auto", "causal", "multimodal"), default="auto")
    parser.add_argument("--revision")
    parser.add_argument("--test", choices=("A", "B", "a", "b"), default="A")
    parser.add_argument(
        "--section-mode", choices=("full", "results_methods", "results_only"), default="full"
    )
    parser.add_argument("--output-root", default="outputs/inference")
    parser.add_argument("--device", choices=("auto", "mps", "cuda", "cpu"), default="auto")
    parser.add_argument("--dtype", choices=("auto", "float16", "bfloat16", "float32"), default="auto")
    parser.add_argument("--max-input-tokens", type=int, default=24_576)
    parser.add_argument("--max-new-tokens", type=int, default=2_048)
    parser.add_argument("--temperature", type=float, default=0.0, help="0 uses deterministic greedy decoding")
    parser.add_argument("--top-p", type=float, default=1.0)
    parser.add_argument("--top-k", type=int, default=20)
    parser.add_argument("--repetition-penalty", type=float, default=1.0)
    parser.add_argument(
        "--no-repeat-ngram-size",
        type=int,
        default=0,
        help="Prevent exact repetition of token n-grams; 0 disables the constraint",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--limit", type=int, default=1, help="Safe default is one paper; use 0 for all")
    parser.add_argument("--paper-id", action="append", default=[])
    parser.add_argument("--experiment-name", help="Short human-readable label included in the run ID")
    parser.add_argument("--run-id", help="Explicit immutable run ID; required when resuming a run")
    parser.add_argument("--resume", action="store_true", help="Resume an existing --run-id")
    parser.add_argument("--notes", default="", help="Purpose, hypothesis, or other experiment notes")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="When resuming, rerun papers already present in that run",
    )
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
    if test == "A":
        for record in records:
            validate_target_scope(record)
    test_dir = "test_A_targeted" if test == "A" else "test_B_open"
    root = Path(args.output_root) / model_slug(args.model)
    output_dir = root / test_dir
    raw_dir = root / "_raw" / test_dir
    metadata_dir = root / "_metadata" / test_dir
    model_key = args.model_key or args.model

    print(f"model={args.model}")
    print(f"records={len(records)} test={test} section_mode={args.section_mode}")
    print(
        f"prompt_version={args.prompt_version} "
        f"contract_sha256={prompt_contract_sha256(args.prompt_version)}"
    )
    first_prompt = build_task1_prompt(
        records[0], test=test, section_mode=args.section_mode,
        prompt_version=args.prompt_version,
    )
    print(f"first_pmid={records[0]['pmid']} prompt_chars={len(first_prompt):,}")
    if args.dry_run:
        print(first_prompt[:4000])
        print("\nDRY RUN: model was not loaded and no outputs were written.")
        return 0

    if args.resume and not args.run_id:
        raise SystemExit("--resume requires an explicit --run-id")
    if args.run_id and (Path(args.run_id).name != args.run_id or args.run_id in {".", ".."}):
        raise SystemExit("--run-id must be a single filename component")
    run_id = args.run_id or make_run_id(args.experiment_name)
    run_dir = root / "runs" / run_id
    manifest_path = run_dir / "manifest.json"
    print(f"run_id={run_id}")
    print(f"run_dir={run_dir}")
    if run_dir.exists() and not args.resume:
        raise SystemExit(f"Run directory already exists: {run_dir}. Use --resume or choose another --run-id.")
    if args.resume and not manifest_path.exists():
        raise SystemExit(f"Cannot resume because the run manifest is missing: {manifest_path}")

    started_at = utc_now()
    dataset_path = Path(args.dataset)
    selection_path = Path(args.selection) if args.selection else None
    dataset_sha256 = sha256_file(dataset_path)
    selection_sha256 = sha256_file(selection_path) if selection_path else None
    selected_pmids = [str(record["pmid"]) for record in records]
    requested_generation = {
        "max_input_tokens": args.max_input_tokens,
        "max_new_tokens": args.max_new_tokens,
        "temperature": args.temperature,
        "top_p": args.top_p,
        "top_k": args.top_k,
        "repetition_penalty": args.repetition_penalty,
        "no_repeat_ngram_size": args.no_repeat_ngram_size,
        "seed": args.seed,
        "requested_device": args.device,
        "requested_dtype": args.dtype,
        "qwen_enable_thinking": False if "qwen3.5" in args.model.casefold() else None,
    }
    if args.resume and manifest_path.exists():
        run_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if run_manifest.get("model", {}).get("id") != args.model:
            raise SystemExit("Existing run model does not match --model")
        if run_manifest.get("model", {}).get("model_key") != model_key:
            raise SystemExit("Existing run model key does not match --model-key")
        if run_manifest.get("model", {}).get("requested_revision") != args.revision:
            raise SystemExit("Existing run revision does not match --revision")
        if run_manifest.get("model", {}).get("requested_kind") != args.model_kind:
            raise SystemExit("Existing run model kind does not match --model-kind")
        if run_manifest.get("prompt", {}).get("version") != args.prompt_version:
            raise SystemExit("Existing run prompt version does not match the current prompt contract")
        if run_manifest.get("prompt", {}).get("contract_sha256") != prompt_contract_sha256(args.prompt_version):
            raise SystemExit("Existing run prompt hash does not match the current prompt contract")
        if run_manifest.get("test") != test:
            raise SystemExit("Existing run test does not match --test")
        if run_manifest.get("experiment_track", "B" if test == "B" else "A1") != ("B" if test == "B" else "A1"):
            raise SystemExit("Existing run belongs to a different extraction track")
        if run_manifest.get("data", {}).get("dataset_sha256") != dataset_sha256:
            raise SystemExit("Existing run dataset hash does not match the current dataset")
        if run_manifest.get("data", {}).get("selection_sha256") != selection_sha256:
            raise SystemExit("Existing run selection hash does not match the current selection")
        if run_manifest.get("data", {}).get("selected_pmids") != selected_pmids:
            raise SystemExit("Existing run PMID list does not match this invocation")
        if run_manifest.get("data", {}).get("section_mode") != args.section_mode:
            raise SystemExit("Existing run section mode does not match --section-mode")
        previous_generation = run_manifest.get("generation", {})
        mismatched_generation = [
            key for key, value in requested_generation.items()
            if previous_generation.get(key) != value
        ]
        if mismatched_generation:
            raise SystemExit(
                "Existing run generation configuration differs for: "
                + ", ".join(mismatched_generation)
            )
    else:
        run_manifest = {
            "schema_version": EXPERIMENT_SCHEMA_VERSION,
            "run_id": run_id,
            "experiment_name": args.experiment_name or "",
            "notes": args.notes,
            "status": "initializing",
            "started_at": started_at,
            "task": "task1",
            "test": test,
            "prompt": {
                "version": args.prompt_version,
                "contract_sha256": prompt_contract_sha256(args.prompt_version),
                "system_prompt": SYSTEM_PROMPT,
            },
            "model": {
                "id": args.model,
                "model_key": model_key,
                "requested_revision": args.revision,
                "requested_kind": args.model_kind,
            },
            "data": {
                "dataset": str(dataset_path),
                "dataset_sha256": dataset_sha256,
                "selection": str(selection_path) if selection_path else None,
                "selection_sha256": selection_sha256,
                "selected_pmids": selected_pmids,
                "record_count": len(records),
                "section_mode": args.section_mode,
            },
            "generation": requested_generation,
            "git": git_snapshot(),
            "source": source_snapshot(),
            "software": software_snapshot(),
        }
    def make_prompt(record):
        return build_task1_prompt(record, test=test, section_mode=args.section_mode, prompt_version=args.prompt_version)

    def is_reusable(pmid, transcript):
        name = f"{pmid}.json"
        expected = {"run_id": run_id, "pmid": pmid, "model": args.model, "model_key": model_key,
                    "test": test, "section_mode": args.section_mode, "prompt_version": args.prompt_version,
                    "prompt_contract_sha256": prompt_contract_sha256(args.prompt_version)}
        return reusable_call(run_dir/"metadata"/name, run_dir/"prompts"/f"{pmid}.txt",
                             run_dir/"raw"/f"{pmid}.txt", run_dir/"parsed"/name, transcript, model_key, expected)

    bind_prompt_set(run_manifest["prompt"], (
        (prompt_transcript(make_prompt(record)), run_dir / "metadata" / f"{record['pmid']}.json")
        for record in records
    ), resume=args.resume)
    if args.resume and not args.overwrite and run_manifest.get("status") == "completed":
        if all(is_reusable(str(r["pmid"]), prompt_transcript(make_prompt(r))) for r in records):
            print(f"Verified completed run {run_id}: {len(records)} papers")
            return 0
    archive_legacy_outputs(root, test_dir)
    if args.resume:
        run_manifest.setdefault("resume_events", []).append(started_at)
    run_manifest["status"] = "loading_model"
    atomic_json(manifest_path, run_manifest)

    load_revision = args.revision
    if args.resume:
        load_revision = run_manifest.get("model", {}).get("resolved_revision") or args.revision
    generator = HuggingFaceGenerator(
        args.model,
        model_kind=args.model_kind,
        device=args.device,
        dtype=args.dtype,
        revision=load_revision,
        max_input_tokens=args.max_input_tokens,
        max_new_tokens=args.max_new_tokens,
        temperature=args.temperature,
        top_p=args.top_p,
        top_k=args.top_k,
        repetition_penalty=args.repetition_penalty,
        no_repeat_ngram_size=args.no_repeat_ngram_size,
        seed=args.seed,
    )
    try:
        generator.load()
    except Exception as exc:
        run_manifest.update(
            status="failed_model_load",
            completed_at=utc_now(),
            fatal_error={"type": type(exc).__name__, "message": str(exc)},
        )
        atomic_json(manifest_path, run_manifest)
        append_jsonl(root / "run_history.jsonl", run_manifest)
        print(f"MODEL LOAD FAILED: {type(exc).__name__}: {exc}")
        return 1

    run_manifest["status"] = "running"
    run_manifest["model"].update(
        resolved_kind=generator.model_kind,
        resolved_revision=generator.resolved_revision,
    )
    run_manifest["generation"].update(
        actual_device=generator.device,
        actual_dtype=str(generator.dtype),
    )
    atomic_json(manifest_path, run_manifest)

    generated_count = valid = invalid = skipped = failed = 0
    for index, record in enumerate(records, 1):
        pmid = str(record["pmid"])
        output_path = output_dir / f"{pmid}.json"
        run_output_path = run_dir / "parsed" / f"{pmid}.json"
        run_metadata_path = run_dir / "metadata" / f"{pmid}.json"
        run_raw_path = run_dir / "raw" / f"{pmid}.txt"
        run_prompt_path = run_dir / "prompts" / f"{pmid}.txt"
        prompt = make_prompt(record)
        transcript = prompt_transcript(prompt)
        prompt_hash = sha256_text(transcript)
        if args.resume and not args.overwrite and is_reusable(pmid, transcript):
            skipped += 1
            print(f"[{index}/{len(records)}] {pmid}: skipped (already in run {run_id})")
            continue
        attempt_started = utc_now()
        atomic_text(run_prompt_path, transcript)
        raw_saved = False
        try:
            raw, generation = generator.generate(prompt)
            atomic_text(run_raw_path, raw)
            raw_saved = True
            parsed_raw = parse_json_response(raw)
            parsed = normalize_response(parsed_raw)
            visible_record = {
                **record,
                "sections": select_sections(record["sections"], args.section_mode),
            }
            validation = validate_task1_response(
                parsed_raw, visible_record, test=test, raw_text=raw
            )
            status = "valid" if validation["valid"] else "invalid"
            atomic_json(run_output_path, {model_key: parsed})
            metadata = {
                "schema_version": EXPERIMENT_SCHEMA_VERSION,
                "run_id": run_id,
                "status": status,
                "started_at": attempt_started,
                "completed_at": utc_now(),
                "pmid": pmid,
                "model": args.model,
                "model_key": model_key,
                "requested_revision": args.revision,
                "resolved_revision": generator.resolved_revision,
                "task": "task1",
                "test": test,
                "section_mode": args.section_mode,
                "prompt_version": args.prompt_version,
                "prompt_contract_sha256": prompt_contract_sha256(args.prompt_version),
                "prompt_sha256": prompt_hash,
                "prompt_file": str(run_prompt_path.relative_to(run_dir)),
                "raw_file": str(run_raw_path.relative_to(run_dir)),
                "raw_sha256": sha256_text(raw),
                "parsed_file": str(run_output_path.relative_to(run_dir)),
                "parsed_sha256": sha256_file(run_output_path),
                "max_input_tokens": args.max_input_tokens,
                "max_new_tokens": args.max_new_tokens,
                "target_genes": record.get("target_genes", []) if test == "A" else None,
                "parse_error": isinstance(parsed_raw, dict) and parsed_raw.get("_parse_error") is True,
                "validation": validation,
                **generation,
            }
            atomic_json(run_metadata_path, metadata)

            # Compatibility/latest view for the evaluator and quick inspection.
            atomic_text(raw_dir / f"{pmid}.txt", raw + "\n")
            atomic_json(output_path, {model_key: parsed})
            atomic_json(metadata_dir / f"{pmid}.json", metadata)
            generated_count += 1
            if validation["valid"]:
                valid += 1
            else:
                invalid += 1
            print(
                f"[{index}/{len(records)}] {pmid}: {status} "
                f"({generation['elapsed_seconds']}s, {len(validation['errors'])} validation errors)"
            )
        except Exception as exc:
            failed += 1
            run_output_path.unlink(missing_ok=True)
            error = {
                "timestamp": utc_now(),
                "run_id": run_id,
                "pmid": pmid,
                "model": args.model,
                "prompt_version": args.prompt_version,
                "prompt_contract_sha256": prompt_contract_sha256(args.prompt_version),
                "prompt_sha256": prompt_hash,
                "prompt_file": str(run_prompt_path.relative_to(run_dir)),
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
            if raw_saved:
                error.update(raw_file=str(run_raw_path.relative_to(run_dir)), raw_sha256=sha256_text(raw))
            atomic_json(
                run_metadata_path,
                {
                    "schema_version": EXPERIMENT_SCHEMA_VERSION,
                    "run_id": run_id,
                    "status": "failed",
                    "started_at": attempt_started,
                    "completed_at": utc_now(),
                    **error,
                },
            )
            append_jsonl(run_dir / "errors.jsonl", error)
            append_jsonl(root / "errors.jsonl", error)
            print(f"[{index}/{len(records)}] {pmid}: FAILED: {type(exc).__name__}: {exc}")

    invocation_counts = {
        "generated": generated_count,
        "valid": valid,
        "invalid": invalid,
        "skipped": skipped,
        "failed": failed,
    }
    cumulative_statuses = Counter()
    validation_records = 0
    validation_check_passes = Counter()
    validation_fact_count = 0
    validation_evidence_count = 0
    validation_exact_evidence_count = 0
    for record in records:
        paper_metadata = run_dir / "metadata" / f"{record['pmid']}.json"
        if not paper_metadata.exists():
            continue
        try:
            paper_result = json.loads(paper_metadata.read_text(encoding="utf-8"))
            cumulative_statuses[paper_result.get("status", "unknown")] += 1
            validation = paper_result.get("validation")
            if isinstance(validation, dict):
                validation_records += 1
                validation_fact_count += int(validation.get("fact_count") or 0)
                validation_evidence_count += int(validation.get("evidence_count") or 0)
                validation_exact_evidence_count += int(validation.get("exact_evidence_count") or 0)
                for check, passed in validation.get("checks", {}).items():
                    if passed is True:
                        validation_check_passes[check] += 1
        except json.JSONDecodeError:
            cumulative_statuses["corrupt_metadata"] += 1
    valid = cumulative_statuses["valid"]
    invalid = cumulative_statuses["invalid"]
    failed = cumulative_statuses["failed"]
    generated_count = valid + invalid
    validation_aggregate = {
        "records": validation_records,
        "check_pass_counts": dict(sorted(validation_check_passes.items())),
        "fact_count": validation_fact_count,
        "evidence_count": validation_evidence_count,
        "exact_evidence_count": validation_exact_evidence_count,
        "exact_evidence_rate": (
            round(validation_exact_evidence_count / validation_evidence_count, 4)
            if validation_evidence_count else 0.0
        ),
    }

    summary = {
        "schema_version": EXPERIMENT_SCHEMA_VERSION,
        "run_id": run_id,
        "timestamp": utc_now(),
        "model": args.model,
        "model_key": model_key,
        "requested_revision": args.revision,
        "resolved_revision": generator.resolved_revision,
        "model_kind": generator.model_kind,
        "device": generator.device,
        "dtype": str(generator.dtype),
        "prompt_version": args.prompt_version,
        "prompt_contract_sha256": prompt_contract_sha256(args.prompt_version),
        "dataset": args.dataset,
        "selection": args.selection,
        "test": test,
        "section_mode": args.section_mode,
        "requested": len(records),
        "generated": generated_count,
        "valid": valid,
        "invalid": invalid,
        "skipped": skipped,
        "failed": failed,
        "unrecorded": len(records) - sum(cumulative_statuses.values()),
        "status_counts": dict(sorted(cumulative_statuses.items())),
        "validation_aggregate": validation_aggregate,
        "this_invocation": invocation_counts,
        "run_dir": str(run_dir),
    }
    atomic_json(run_dir / "summary.json", summary)
    run_manifest.update(
        status="completed_with_failures" if failed else "completed",
        completed_at=utc_now(),
        summary=summary,
    )
    atomic_json(manifest_path, run_manifest)
    append_jsonl(root / "run_history.jsonl", summary)
    print(json.dumps(summary, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
