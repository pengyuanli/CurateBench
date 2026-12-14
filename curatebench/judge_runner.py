"""Execute CurateBench LLM-as-a-judge bundles with auditable outputs.

The evaluation pipeline deliberately separates request construction from model
execution.  This module supplies the execution layer without importing the
Task 1 extraction prompt: a judge receives only the provider-neutral prompt in
``judge_prompt_bundle.jsonl`` plus the judge-specific system instruction below.

Every request is written independently so an interrupted run can resume
without repeating completed calls.  Raw responses are never replaced by a
parsed or repaired version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .review_provenance import VerdictCache, canonical_sha256, judge_protocol_sha256


JUDGE_RUN_SCHEMA_VERSION = "1.0"
SUPPORTED_TASKS = ("task1_fact_equivalence", "task2_evidence_support")
JUDGE_SYSTEM_PROMPT = (
    "You are an independent evaluator for a biomedical information-extraction "
    "benchmark. Apply only the criteria in the user prompt. Be conservative: "
    "related concepts are not automatically equivalent, and evidence is not "
    "direct experimental support unless the supplied text warrants that label. "
    "Return exactly one JSON object matching the requested schema, with no "
    "Markdown or commentary."
)


TASK_JSON_SCHEMAS: dict[str, dict[str, Any]] = {
    "task1_fact_equivalence": {
        "type": "object",
        "properties": {
            "equivalent": {"type": "boolean"},
            "relation": {
                "type": "string",
                "enum": ["exact", "broader", "narrower", "related", "unrelated"],
            },
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "reason": {"type": "string"},
        },
        "required": ["equivalent", "relation", "confidence", "reason"],
        "additionalProperties": False,
    },
    "task2_evidence_support": {
        "type": "object",
        "properties": {
            "supports_fact": {
                "type": "string",
                "enum": ["Yes", "Partial/Weak", "No"],
            },
            "evidence_class": {
                "type": "string",
                "enum": [
                    "direct_experimental",
                    "background_only",
                    "interpretive_or_speculative",
                    "other",
                ],
            },
            "experimental_support": {"type": "boolean"},
            "experiment_type": {"type": ["string", "null"]},
            "faithfulness_score": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10,
            },
            "hallucination": {"type": "boolean"},
            "reason": {"type": "string"},
        },
        "required": [
            "supports_fact",
            "evidence_class",
            "experimental_support",
            "experiment_type",
            "faithfulness_score",
            "hallucination",
            "reason",
        ],
        "additionalProperties": False,
    },
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_text(path: str | Path, value: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
        handle.write(value)
        temporary = Path(handle.name)
    temporary.replace(path)


def atomic_json(path: str | Path, value: Any) -> None:
    atomic_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    atomic_text(path, text)


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows = []
    with Path(path).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at line {line_number}: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"JSONL line {line_number} must contain an object")
            rows.append(row)
    return rows


def request_key(request_id: str) -> str:
    """Return a filesystem-safe, collision-resistant request identifier."""
    label = re.sub(r"[^A-Za-z0-9._-]+", "-", request_id).strip("-._")[:72]
    return f"{sha256_text(request_id)[:12]}_{label or 'request'}"


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if hasattr(value, "model_dump"):
        return _json_safe(value.model_dump())
    return str(value)


def _strip_code_fence(text: str) -> tuple[str, bool]:
    match = re.fullmatch(
        r"\s*```(?:json)?\s*(.*?)\s*```\s*",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    return (match.group(1).strip(), True) if match else (text.strip(), False)


def parse_json_object(raw_text: str) -> tuple[dict[str, Any] | None, str, list[str]]:
    """Parse one JSON object while recording whether recovery was required."""
    cleaned, fenced = _strip_code_fence(raw_text)
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError as strict_error:
        decoder = json.JSONDecoder()
        for match in re.finditer(r"\{", cleaned):
            try:
                value, _ = decoder.raw_decode(cleaned[match.start() :])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value, "embedded_object", []
        return None, "failed", [f"invalid_json: {strict_error.msg}"]
    if not isinstance(value, dict):
        return None, "failed", ["response_must_be_a_json_object"]
    return value, "code_fence" if fenced else "strict", []


def validate_judge_payload(task: str, payload: Any) -> list[str]:
    """Validate a judge decision without requiring a third-party validator."""
    if task not in SUPPORTED_TASKS:
        return [f"unsupported_task: {task}"]
    if not isinstance(payload, dict):
        return ["response_must_be_a_json_object"]

    schema = TASK_JSON_SCHEMAS[task]
    required = set(schema["required"])
    allowed = set(schema["properties"])
    errors = [f"missing_field: {key}" for key in sorted(required - payload.keys())]
    errors.extend(f"unexpected_field: {key}" for key in sorted(payload.keys() - allowed))

    def require_bool(key: str) -> None:
        if key in payload and not isinstance(payload[key], bool):
            errors.append(f"{key}_must_be_boolean")

    def require_string(key: str) -> None:
        if key in payload and not isinstance(payload[key], str):
            errors.append(f"{key}_must_be_string")

    if isinstance(payload.get("reason"), str) and not payload["reason"].strip():
        errors.append("reason_must_be_nonempty")
    if task == "task1_fact_equivalence":
        require_bool("equivalent")
        require_string("relation")
        require_string("reason")
        relation = payload.get("relation")
        if isinstance(relation, str) and relation not in {
            "exact",
            "broader",
            "narrower",
            "related",
            "unrelated",
        }:
            errors.append("relation_has_invalid_value")
        if isinstance(payload.get("equivalent"), bool) and isinstance(relation, str):
            if payload["equivalent"] != (relation == "exact"):
                errors.append("equivalent_and_relation_disagree")
        confidence = payload.get("confidence")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            if "confidence" in payload:
                errors.append("confidence_must_be_number")
        elif not 0.0 <= confidence <= 1.0:
            errors.append("confidence_must_be_between_0_and_1")
    else:
        require_string("supports_fact")
        require_string("evidence_class")
        require_bool("experimental_support")
        require_bool("hallucination")
        require_string("reason")
        if payload.get("supports_fact") not in ("Yes", "Partial/Weak", "No"):
            if "supports_fact" in payload:
                errors.append("supports_fact_has_invalid_value")
        if payload.get("evidence_class") not in (
            "direct_experimental",
            "background_only",
            "interpretive_or_speculative",
            "other",
        ):
            if "evidence_class" in payload:
                errors.append("evidence_class_has_invalid_value")
        experiment_type = payload.get("experiment_type")
        if "experiment_type" in payload and not (
            experiment_type is None or isinstance(experiment_type, str)
        ):
            errors.append("experiment_type_must_be_string_or_null")
        score = payload.get("faithfulness_score")
        if isinstance(score, bool) or not isinstance(score, int):
            if "faithfulness_score" in payload:
                errors.append("faithfulness_score_must_be_integer")
        elif not 1 <= score <= 10:
            errors.append("faithfulness_score_must_be_between_1_and_10")
    return errors


def parse_and_validate_decision(
    request: dict[str, Any], raw_text: str
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    payload, parse_method, errors = parse_json_object(raw_text)
    if payload is not None:
        returned_request_id = payload.pop("request_id", None)
        if returned_request_id not in (None, request["request_id"]):
            errors.append("returned_request_id_does_not_match")
        errors.extend(validate_judge_payload(request["task"], payload))
    validation = {
        "valid": not errors,
        "parse_method": parse_method,
        "errors": errors,
    }
    if errors or payload is None:
        return None, validation
    from curatebench_evaluation import judge_request_sha256

    return {"request_id": request["request_id"], "request_sha256": judge_request_sha256(request),
            **payload}, validation


def _openai_output_text(response: Any) -> str:
    output_text = getattr(response, "output_text", None)
    if isinstance(response, dict):
        output_text = response.get("output_text", output_text)
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    output = response.get("output", []) if isinstance(response, dict) else getattr(response, "output", [])
    pieces = []
    for item in output or []:
        content = item.get("content", []) if isinstance(item, dict) else getattr(item, "content", [])
        for part in content or []:
            text = part.get("text") if isinstance(part, dict) else getattr(part, "text", None)
            if isinstance(text, str):
                pieces.append(text)
    if not pieces:
        raise ValueError("OpenAI response contained no output text")
    return "\n".join(pieces).strip()


class ChatJudgeBackend:
    """Use the same locally configured connection as the extraction workbench."""

    def __init__(self, model: str):
        from .chat_endpoint import load_endpoint
        self.endpoint = load_endpoint()
        if not model or self.endpoint is None or model != self.endpoint.judge_model:
            raise ValueError("Choose the judge model configured in .env.")

    def provenance(self):
        return {**self.endpoint.judge_settings(), "instruction_sha256": sha256_text(JUDGE_SYSTEM_PROMPT)}

    def generate(self, prompt: str, task: str):
        return self.endpoint.judge(JUDGE_SYSTEM_PROMPT + "\n\n" + prompt, self.endpoint.judge_model)


class OpenAIResponsesBackend:
    """OpenAI Responses API backend with optional strict structured output."""

    provider = "openai_responses"

    def __init__(
        self,
        model: str,
        *,
        api_key: str | None = None,
        api_key_env: str = "OPENAI_API_KEY",
        base_url: str | None = None,
        max_output_tokens: int = 256,
        temperature: float | None = 0.0,
        structured_output: bool = True,
        client: Any = None,
    ):
        self.model = model
        self.api_key_env = api_key_env
        self.base_url = base_url
        self.max_output_tokens = max_output_tokens
        self.temperature = temperature
        self.structured_output = structured_output
        self._api_key = api_key
        self.client = client

    def _client(self):
        if self.client is not None:
            return self.client
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError("Install the `openai` package to use this backend") from exc
        api_key = self._api_key or os.environ.get(self.api_key_env)
        if not api_key:
            raise RuntimeError(f"Missing API credential in {self.api_key_env}")
        kwargs = {"api_key": api_key}
        if self.base_url:
            kwargs["base_url"] = self.base_url
        self.client = OpenAI(**kwargs)
        return self.client

    def provenance(self) -> dict[str, Any]:
        try:
            import openai

            sdk_version = getattr(openai, "__version__", "unknown")
        except ImportError:  # pragma: no cover - environment dependent
            sdk_version = "unavailable"
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "api_key_env": self.api_key_env,
            "sdk_version": sdk_version,
            "max_output_tokens": self.max_output_tokens,
            "temperature": self.temperature,
            "structured_output": self.structured_output,
        }

    def generate(self, prompt: str, task: str) -> tuple[str, dict[str, Any]]:
        arguments: dict[str, Any] = {
            "model": self.model,
            "instructions": JUDGE_SYSTEM_PROMPT,
            "input": prompt,
            "max_output_tokens": self.max_output_tokens,
            "store": False,
        }
        if self.temperature is not None:
            arguments["temperature"] = self.temperature
        if self.structured_output:
            arguments["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": task,
                    "strict": True,
                    "schema": TASK_JSON_SCHEMAS[task],
                }
            }
        started = time.monotonic()
        response = self._client().responses.create(**arguments)
        elapsed = round(time.monotonic() - started, 3)
        response_id = response.get("id") if isinstance(response, dict) else getattr(response, "id", None)
        usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)
        return _openai_output_text(response), {
            "response_id": response_id,
            "usage": _json_safe(usage),
            "elapsed_seconds": elapsed,
        }


class HuggingFaceJudgeBackend:
    """Self-contained Transformers judge; it never uses the Task 1 system prompt."""

    provider = "huggingface"

    def __init__(
        self,
        model: str,
        *,
        model_kind: str = "auto",
        device: str = "auto",
        dtype: str = "auto",
        revision: str | None = None,
        max_input_tokens: int = 4096,
        max_output_tokens: int = 256,
        temperature: float = 0.0,
        top_p: float = 1.0,
        seed: int = 42,
    ):
        self.model_id = model
        self.model_kind = (
            "multimodal"
            if model_kind == "auto" and "qwen3.5" in model.casefold()
            else "causal"
            if model_kind == "auto"
            else model_kind
        )
        self.requested_device = device
        self.requested_dtype = dtype
        self.revision = revision
        self.max_input_tokens = max_input_tokens
        self.max_output_tokens = max_output_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.seed = seed
        self.model = self.processor = self.tokenizer = self.torch = None
        self.device = self.dtype = self.resolved_revision = None

    def build_messages(self, prompt: str) -> list[dict[str, Any]]:
        if self.model_kind == "multimodal":
            return [
                {
                    "role": "system",
                    "content": [{"type": "text", "text": JUDGE_SYSTEM_PROMPT}],
                },
                {"role": "user", "content": [{"type": "text", "text": prompt}]},
            ]
        return [
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]

    def load(self):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "Install requirements-inference.txt to use the Hugging Face judge"
            ) from exc
        self.torch = torch
        if self.requested_device == "auto":
            self.device = (
                "cuda"
                if torch.cuda.is_available()
                else "mps"
                if torch.backends.mps.is_available()
                else "cpu"
            )
        else:
            self.device = self.requested_device
        self.dtype = (
            torch.float16
            if self.requested_dtype == "auto" and self.device in {"mps", "cuda"}
            else torch.float32
            if self.requested_dtype == "auto"
            else getattr(torch, self.requested_dtype)
        )
        common: dict[str, Any] = {
            "revision": self.revision,
            "dtype": self.dtype,
            "low_cpu_mem_usage": True,
        }
        if self.device == "cuda":
            common["device_map"] = "cuda"
        common = {key: value for key, value in common.items() if value is not None}
        if self.model_kind == "multimodal":
            try:
                from transformers import AutoModelForMultimodalLM, AutoProcessor
            except ImportError as exc:  # pragma: no cover - environment dependent
                raise RuntimeError(
                    "This Transformers build does not support the requested multimodal model"
                ) from exc
            self.processor = AutoProcessor.from_pretrained(
                self.model_id, revision=self.revision
            )
            self.model = AutoModelForMultimodalLM.from_pretrained(
                self.model_id, **common
            )
        else:
            self.tokenizer = AutoTokenizer.from_pretrained(
                self.model_id, revision=self.revision
            )
            self.model = AutoModelForCausalLM.from_pretrained(self.model_id, **common)
        if self.device == "mps":
            self.model.to("mps")
        self.model.eval()
        self.resolved_revision = getattr(self.model.config, "_commit_hash", None)
        return self

    def provenance(self) -> dict[str, Any]:
        versions = {}
        for name in ("torch", "transformers"):
            try:
                module = __import__(name)
                versions[name] = getattr(module, "__version__", "unknown")
            except ImportError:
                versions[name] = "unavailable"
        return {
            "provider": self.provider,
            "model": self.model_id,
            "model_kind": self.model_kind,
            "requested_revision": self.revision,
            "resolved_revision": self.resolved_revision,
            "requested_device": self.requested_device,
            "resolved_device": self.device,
            "requested_dtype": self.requested_dtype,
            "resolved_dtype": str(self.dtype) if self.dtype is not None else None,
            "max_input_tokens": self.max_input_tokens,
            "max_output_tokens": self.max_output_tokens,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "seed": self.seed,
            "packages": versions,
        }

    def _move_inputs(self, inputs):
        return {
            key: value.to(self.model.device) if hasattr(value, "to") else value
            for key, value in inputs.items()
        }

    def generate(self, prompt: str, task: str) -> tuple[str, dict[str, Any]]:
        del task  # The task-specific return contract is already in the user prompt.
        if self.model is None:
            self.load()
        started = time.monotonic()
        messages = self.build_messages(prompt)
        if self.model_kind == "multimodal":
            inputs = self.processor.apply_chat_template(
                messages,
                add_generation_prompt=True,
                tokenize=True,
                return_dict=True,
                return_tensors="pt",
                enable_thinking=False,
            )
            decoder = self.processor
        elif getattr(self.tokenizer, "chat_template", None):
            inputs = self.tokenizer.apply_chat_template(
                messages,
                add_generation_prompt=True,
                tokenize=True,
                return_dict=True,
                return_tensors="pt",
            )
            decoder = self.tokenizer
        else:
            rendered = f"System: {JUDGE_SYSTEM_PROMPT}\n\nUser: {prompt}\n\nAssistant:"
            inputs = self.tokenizer(rendered, return_tensors="pt")
            decoder = self.tokenizer

        input_tokens = int(inputs["input_ids"].shape[-1])
        if input_tokens > self.max_input_tokens:
            raise ValueError(
                f"Judge prompt has {input_tokens} tokens, exceeding "
                f"max_input_tokens={self.max_input_tokens}; it was not truncated"
            )
        inputs = self._move_inputs(inputs)
        self.torch.manual_seed(self.seed)
        generation = {
            "max_new_tokens": self.max_output_tokens,
            "do_sample": self.temperature > 0,
            "pad_token_id": getattr(decoder, "pad_token_id", None)
            or getattr(decoder, "eos_token_id", None),
        }
        if self.temperature > 0:
            generation.update(temperature=self.temperature, top_p=self.top_p)
        with self.torch.inference_mode():
            output = self.model.generate(**inputs, **generation)
        generated = output[0][input_tokens:]
        raw_text = decoder.decode(generated, skip_special_tokens=True).strip()
        output_tokens = int(generated.shape[-1])
        return raw_text, {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "hit_output_token_limit": output_tokens >= self.max_output_tokens,
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "device": self.device,
            "dtype": str(self.dtype),
            "seed": self.seed,
            "thinking_enabled": False if self.model_kind == "multimodal" else None,
        }


def _validate_requests(rows: list[dict[str, Any]]) -> None:
    seen = set()
    for index, row in enumerate(rows, 1):
        request_id = row.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            raise ValueError(f"Bundle row {index} has no non-empty request_id")
        if request_id in seen:
            raise ValueError(f"Duplicate request_id in bundle: {request_id}")
        seen.add(request_id)
        scoped = any(field in row for field in ("paper_sha256", "experiment_track", "run_id"))
        if scoped and "request_sha256" not in row:
            raise ValueError(f"Judge bundle is missing its candidate binding: {request_id}")
        if "request_sha256" in row or row.get("required_output"):
            from curatebench_evaluation import build_judge_prompt, judge_request_sha256
            if "rubric_sha256" in row:
                from curatebench_evaluation import judge_rubric_sha256
                if row["rubric_sha256"] != judge_rubric_sha256(row):
                    raise ValueError(f"Judge rubric changed since evaluation: {request_id}")
            if (("request_sha256" in row and row["request_sha256"] != judge_request_sha256(row))
                    or row.get("prompt") != build_judge_prompt(row)):
                raise ValueError(f"Judge bundle prompt or candidate changed: {request_id}")
        if row.get("task") not in SUPPORTED_TASKS:
            raise ValueError(f"Bundle row {index} has unsupported task: {row.get('task')}")
        if not isinstance(row.get("prompt"), str) or not row["prompt"].strip():
            raise ValueError(f"Bundle row {index} has no judge prompt")


def _retry_prompt(original_prompt: str, errors: list[str]) -> str:
    return (
        original_prompt
        + "\n\nYour previous response failed machine validation. Return a corrected JSON "
        + "object only. Validation errors: "
        + "; ".join(errors)
    )


def _terminal_metadata(
    output_dir: Path, requests: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    decisions, failures = [], []
    counts = {"valid": 0, "invalid": 0, "error": 0, "pending": 0}
    for request in requests:
        path = output_dir / "metadata" / f"{request_key(request['request_id'])}.json"
        if not path.is_file():
            counts["pending"] += 1
            continue
        metadata = json.loads(path.read_text(encoding="utf-8"))
        status = metadata.get("status", "pending")
        if status == "valid" and isinstance(metadata.get("decision"), dict):
            decisions.append(metadata["decision"])
            counts["valid"] += 1
        elif status in {"invalid", "error"}:
            failures.append(
                {
                    "request_id": request["request_id"],
                    "task": request["task"],
                    "status": status,
                    "metadata_file": str(path.relative_to(output_dir)),
                    "errors": metadata.get("final_errors", []),
                }
            )
            counts[status] += 1
        else:
            counts["pending"] += 1
    return decisions, failures, counts


def run_judge_bundle(
    bundle_path: str | Path,
    output_dir: str | Path,
    backend: Any,
    *,
    tasks: Iterable[str] | None = None,
    limit: int | None = None,
    resume: bool = True,
    retry_failures: bool = False,
    max_attempts: int = 2,
    progress: bool = False,
    papers: str | Path | None = None,
    case_cache: str | Path | None = None,
) -> dict[str, Any]:
    """Run a filtered bundle and return a resumable, audit-ready summary."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    if limit is not None and limit < 0:
        raise ValueError("limit cannot be negative")
    task_filter = tuple(dict.fromkeys(tasks or SUPPORTED_TASKS))
    unknown = set(task_filter) - set(SUPPORTED_TASKS)
    if unknown:
        raise ValueError(f"Unsupported task filters: {sorted(unknown)}")

    bundle_path = Path(bundle_path)
    output_dir = Path(output_dir)
    all_requests = load_jsonl(bundle_path)
    _validate_requests(all_requests)
    selected = [row for row in all_requests if row["task"] in task_filter]
    if limit not in (None, 0):
        selected = selected[:limit]

    scoped_evidence = [r for r in selected if r["task"] == "task2_evidence_support" and "paper_sha256" in r]
    article_context = {}
    if scoped_evidence:
        from curatebench_evaluation import load_prepared_papers
        from .prompts import sections_to_text
        manifest = bundle_path.with_name("evaluation_manifest.json")
        if papers is None and manifest.is_file():
            papers = json.loads(manifest.read_text())["source"]["ground_truth"]
        if papers is None:
            raise ValueError("Choose the prepared papers for source-grounded evidence review with --papers")
        records = load_prepared_papers(papers)
        for r in scoped_evidence:
            paper = records.get(r["pmid"])
            if paper is None or canonical_sha256(paper) != r["paper_sha256"]:
                raise ValueError(f"Article text or annotations changed: {r['pmid']}")
            article_context[r["pmid"]] = sections_to_text(paper["sections"])

    bundle_hash = sha256_file(bundle_path)
    backend_provenance = _json_safe(backend.provenance())
    identity = {
        "provider": backend_provenance.get("provider"),
        "model": backend_provenance.get("model"),
    }
    protocols = {task: judge_protocol_sha256(task, backend_provenance, "single-case with verified evidence article v1")
                 for task in task_filter}
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists():
        if not resume:
            raise FileExistsError(
                f"Judge output already exists at {output_dir}; use resume or a new directory"
            )
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        if previous.get("bundle", {}).get("sha256") != bundle_hash:
            raise ValueError("Cannot resume: judge bundle content has changed")
        if previous.get("judge_protocols") != protocols:
            raise ValueError("Cannot resume: judge protocol changed")
        if previous.get("judge_system_prompt_sha256") != sha256_text(JUDGE_SYSTEM_PROMPT):
            raise ValueError("Cannot resume: judge instructions changed")
        if previous.get("backend_identity") != identity:
            raise ValueError("Cannot resume: judge backend or model has changed")
        if previous.get("selection", {}).get("tasks") != list(task_filter):
            raise ValueError("Cannot resume: task filter has changed")
        if previous.get("selection", {}).get("limit") != limit:
            raise ValueError("Cannot resume: request limit has changed")
        previous_backend = previous.get("requested_backend", previous.get("backend", {}))
        for field, value in backend_provenance.items():
            if not field.startswith("resolved_") and previous_backend.get(field) != value:
                raise ValueError(f"Cannot resume: judge backend setting changed: {field}")
        started_at = previous.get("started_at", utc_now())
    else:
        if output_dir.exists() and any(output_dir.iterdir()):
            raise ValueError("Judge output directory contains files without a resume manifest")
        output_dir.mkdir(parents=True, exist_ok=True)
        started_at = utc_now()

    bound = any("request_sha256" in r for r in selected)
    cache_path = Path(case_cache or ("outputs/evaluation/shared_judge_cases.sqlite3" if bound
                                     else output_dir / "shared_judge_cases.sqlite3"))
    cache = VerdictCache(cache_path)
    manifest = {
        "case_cache": str(cache_path),
        "judge_protocols": protocols,
        "schema_version": JUDGE_RUN_SCHEMA_VERSION,
        "status": "running",
        "started_at": started_at,
        "updated_at": utc_now(),
        "bundle": {
            "path": str(bundle_path),
            "sha256": bundle_hash,
            "request_count": len(all_requests),
        },
        "backend_identity": identity,
        "requested_backend": backend_provenance,
        "backend": backend_provenance,
        "judge_system_prompt_sha256": sha256_text(JUDGE_SYSTEM_PROMPT),
        "runner_sha256": sha256_file(__file__),
        "selection": {
            "tasks": list(task_filter),
            "limit": limit,
            "selected_count": len(selected),
            "request_ids": [row["request_id"] for row in selected],
        },
        "configuration": {
            "max_attempts_per_invocation": max_attempts,
            "resume": resume,
            "retry_failures": retry_failures,
        },
        "runtime": {
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
    }
    atomic_json(manifest_path, manifest)

    skipped = 0
    interrupted = False
    try:
        for index, request in enumerate(selected, 1):
            key = request_key(request["request_id"])
            metadata_path = output_dir / "metadata" / f"{key}.json"
            effective_prompt = request["prompt"]
            if request["task"] == "task2_evidence_support" and request.get("pmid") in article_context:
                effective_prompt = ("Source article:\n" + article_context[request["pmid"]] + "\n\n" + effective_prompt)
            case_id = canonical_sha256([protocols[request["task"]], request.get("pmid"), effective_prompt])
            cached = cache.verdict(case_id, request["task"])
            previous_metadata = None
            if metadata_path.is_file():
                previous_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if (previous_metadata.get("request_id") != request["request_id"]
                        or previous_metadata.get("prompt_sha256") != sha256_text(effective_prompt)
                        or previous_metadata.get("case_sha256") != case_id):
                    raise ValueError("Cannot resume: per-request provenance differs")
                previous_status = previous_metadata.get("status")
                if previous_status == "valid":
                    expected = previous_metadata["decision"]
                    payload = {k: v for k, v in expected.items() if k not in ("request_id", "request_sha256", "judge_protocol_sha256")}
                    from curatebench_evaluation import judge_request_sha256
                    if (expected.get("request_id") != request["request_id"] or
                            expected.get("request_sha256") != judge_request_sha256(request)
                            or expected.get("judge_protocol_sha256") != protocols[request["task"]] or cached != payload):
                        raise ValueError(f"Cannot resume: stored decision or binding differs for {key}")
                    for attempt in previous_metadata["attempts"]:
                        if attempt.get("raw_file") and sha256_file(output_dir / attempt["raw_file"]) != attempt["raw_sha256"]:
                            raise ValueError(f"Cannot resume: stored judge response changed for {key}")
                if previous_status == "valid" or (
                    previous_status in {"invalid", "error"} and not retry_failures
                ):
                    skipped += 1
                    if progress:
                        print(f"[{index}/{len(selected)}] {request['request_id']} resume-skip")
                    continue

            attempts = list((previous_metadata or {}).get("attempts", []))
            metadata = {
                "schema_version": JUDGE_RUN_SCHEMA_VERSION,
                "request_id": request["request_id"],
                "request_key": key,
                "task": request["task"],
                "status": "running",
                "started_at": (previous_metadata or {}).get("started_at", utc_now()),
                "updated_at": utc_now(),
                "prompt_sha256": sha256_text(effective_prompt),
                "case_sha256": case_id,
                "reused_case": cached is not None,
                "backend": _json_safe(backend.provenance()),
                "attempts": attempts,
            }
            atomic_json(metadata_path, metadata)
            attempt_prompt = effective_prompt
            decision = None
            final_errors = []
            for _ in range(max_attempts if cached is None else 0):
                attempt_number = len(attempts) + 1
                attempt_started = utc_now()
                try:
                    raw_text, generation = backend.generate(
                        attempt_prompt, request["task"]
                    )
                    raw_text = str(raw_text)
                    raw_relative = Path("raw") / key / f"attempt-{attempt_number:02d}.txt"
                    atomic_text(output_dir / raw_relative, raw_text)
                    decision, validation = parse_and_validate_decision(request, raw_text)
                    final_errors = validation["errors"]
                    attempt = {
                        "attempt": attempt_number,
                        "started_at": attempt_started,
                        "completed_at": utc_now(),
                        "raw_file": raw_relative.as_posix(),
                        "raw_sha256": sha256_text(raw_text),
                        "generation": _json_safe(generation),
                        "validation": validation,
                    }
                except KeyboardInterrupt:
                    raise
                except Exception as exc:  # Provider failures are research metadata.
                    decision = None
                    final_errors = [f"backend_error: {type(exc).__name__}: {str(exc)[:500]}"]
                    attempt = {
                        "attempt": attempt_number,
                        "started_at": attempt_started,
                        "completed_at": utc_now(),
                        "raw_file": None,
                        "generation": {},
                        "validation": {
                            "valid": False,
                            "parse_method": "not_run",
                            "errors": final_errors,
                        },
                    }
                attempts.append(attempt)
                metadata["attempts"] = attempts
                metadata["updated_at"] = utc_now()
                atomic_json(metadata_path, metadata)
                if decision is not None:
                    break
                attempt_prompt = _retry_prompt(effective_prompt, final_errors)

            if cached is not None or decision is not None:
                from curatebench_evaluation import judge_request_sha256
                if cached is None:
                    payload = {k: v for k, v in decision.items() if k not in ("request_id", "request_sha256", "judge_protocol_sha256")}
                    cached = cache.verdict(case_id, request["task"], payload, origin={
                        "raw_file": str(output_dir / attempts[-1]["raw_file"]),
                        "raw_sha256": attempts[-1]["raw_sha256"],
                    })
                metadata["case_origin"] = cache.origin(case_id)
                decision = {"request_id": request["request_id"], "request_sha256": judge_request_sha256(request),
                            "judge_protocol_sha256": protocols[request["task"]], **cached}
            metadata["status"] = (
                "valid"
                if decision is not None
                else "error"
                if final_errors and final_errors[0].startswith("backend_error:")
                else "invalid"
            )
            metadata["decision"] = decision
            metadata["final_errors"] = final_errors
            metadata["completed_at"] = utc_now()
            metadata["updated_at"] = metadata["completed_at"]
            metadata["backend"] = _json_safe(backend.provenance())
            atomic_json(metadata_path, metadata)
            if progress:
                print(
                    f"[{index}/{len(selected)}] {request['request_id']} "
                    f"{metadata['status']} attempts={len(attempts)}"
                )
    except KeyboardInterrupt:
        interrupted = True
    decisions, failures, counts = _terminal_metadata(output_dir, selected)
    write_jsonl(output_dir / "decisions.jsonl", decisions)
    write_jsonl(output_dir / "failures.jsonl", failures)
    manifest.update(
        {
            "status": "interrupted" if interrupted else "completed",
            "updated_at": utc_now(),
            "completed_at": None if interrupted else utc_now(),
            "backend": _json_safe(backend.provenance()),
            "counts": counts,
            "skipped_this_invocation": skipped,
            "outputs": {
                "decisions": "decisions.jsonl",
                "failures": "failures.jsonl",
                "raw_directory": "raw",
                "metadata_directory": "metadata",
            },
        }
    )
    atomic_json(manifest_path, manifest)
    if interrupted:
        raise KeyboardInterrupt
    return {
        "output_dir": str(output_dir),
        "manifest": manifest,
        "decisions": decisions,
        "failures": failures,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Execute CurateBench judge prompts")
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--backend", required=True, choices=("openai", "hf", "chat"))
    parser.add_argument("--model", required=True)
    parser.add_argument("--task", action="append", choices=SUPPORTED_TASKS)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--retry-failures", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--max-output-tokens", type=int, default=256)
    parser.add_argument(
        "--temperature",
        type=float,
        help=(
            "Sampling temperature. Omitted by default for API-model compatibility; "
            "the local backend defaults to deterministic decoding."
        ),
    )

    parser.add_argument("--papers", help="Prepared paper records for bound evidence requests")
    parser.add_argument("--case-cache", help="Shared SQLite file for equivalent judge cases")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--base-url")
    parser.add_argument("--no-structured-output", action="store_true")

    parser.add_argument("--model-kind", choices=("auto", "causal", "multimodal"), default="auto")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--dtype", default="auto")
    parser.add_argument("--revision")
    parser.add_argument("--max-input-tokens", type=int, default=4096)
    parser.add_argument("--top-p", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=42)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.backend == "chat":
        backend = ChatJudgeBackend(args.model)
    elif args.backend == "openai":
        backend = OpenAIResponsesBackend(
            args.model,
            api_key_env=args.api_key_env,
            base_url=args.base_url,
            max_output_tokens=args.max_output_tokens,
            temperature=args.temperature,
            structured_output=not args.no_structured_output,
        )
    else:
        backend = HuggingFaceJudgeBackend(
            args.model,
            model_kind=args.model_kind,
            device=args.device,
            dtype=args.dtype,
            revision=args.revision,
            max_input_tokens=args.max_input_tokens,
            max_output_tokens=args.max_output_tokens,
            temperature=0.0 if args.temperature is None else args.temperature,
            top_p=args.top_p,
            seed=args.seed,
        )
    result = run_judge_bundle(
        args.bundle,
        args.output_dir,
        backend,
        tasks=args.task,
        limit=args.limit,
        resume=not args.no_resume,
        retry_failures=args.retry_failures,
        max_attempts=args.max_attempts,
        progress=True, papers=args.papers, case_cache=args.case_cache,
    )
    print(json.dumps(result["manifest"]["counts"], indent=2))
    return 0 if not result["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
