"""Run frozen CurateBench Task 1 prompts through the Sail Research API."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from curatebench_evaluation import load_prepared_papers

from .codex_pilot import DATASET, TRACKS, VERSION, ReplayBackend, run_track
from .experiment import atomic_json, sha256_text, utc_now
from .export_subset import _selection_pmids
from .hf_inference import model_slug, prompt_transcript, validate_target_scope
from .prompts import build_task1_prompt, build_task1_single_gene_prompt


BASE_URL = "https://api.sailresearch.com/v1"
DEFAULT_MODEL = "zai-org/GLM-5.3-Flash"
MAX_COMPLETION_TOKENS = 2048
TEMPERATURE = 0.2
TOP_P = 0.8
KIMI_MODEL = "moonshotai/Kimi-K3.1-Pro"
KIMI_MODELS = {KIMI_MODEL, "moonshotai/Kimi-K3"}


def _decoding_settings(model: str) -> dict:
    if model in KIMI_MODELS:
        # Both endpoints omit the sampling parameters for these models.
        return {"temperature": None, "top_p": None}
    return {"temperature": TEMPERATURE, "top_p": TOP_P}


def _sail_api_key(root: Path | None = None) -> str:
    key_name = "SAIL_API_KEY"
    value = os.environ.get(key_name, "").strip()
    if value:
        return value
    env_path = (root or Path(__file__).resolve().parents[1]) / ".env"
    if not env_path.is_file():
        return ""
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.strip().removeprefix("export ").partition("=")
        if separator and name.strip() == key_name:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                return value[1:-1].strip()
            return value
    return ""


def _request(
    path: str, api_key: str, payload: dict | None = None, *, idempotency_key: str | None = None,
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(f"{BASE_URL}/{path}", data=data, headers={"Content-Type": "application/json"})
    request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    if idempotency_key:
        request.add_header("Idempotency-Key", idempotency_key)
    try:
        with urlopen(request, timeout=180) as reply:
            result = json.load(reply)
    except HTTPError as error:
        detail = ""
        if error.code == 400:
            try:
                body = json.loads(error.read(8192))
            except (ValueError, OSError):
                body = {}
            failure = body.get("error") if isinstance(body, dict) else None
            message = failure.get("message") if isinstance(failure, dict) else None
            if isinstance(message, str):
                detail = " " + " ".join(message.replace(api_key, "[redacted]").split())[:300]
        raise RuntimeError(
            f"Sail {path} returned HTTP {error.code}.{detail or ' Check your model, tier, settings, and account.'}"
        ) from None
    except (URLError, TimeoutError):
        raise RuntimeError(f"Sail {path} could not complete the connection.") from None
    if not isinstance(result, dict):
        raise RuntimeError(f"Unexpected Sail response at {path}.")
    return result


def _prompt_messages(prompt: str) -> list[dict]:
    system, delimiter, user = prompt.removeprefix("[SYSTEM]\n").partition("\n\n[USER]\n")
    if not prompt.startswith("[SYSTEM]\n") or not delimiter:
        raise ValueError("Expected the archived Task 1 system/user transcript")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _extract(
    prompt: str, model: str, *, api_key: str, tier: str, reasoning_effort: str,
    max_completion_tokens: int = MAX_COMPLETION_TOKENS, request=None,
) -> tuple[str, dict]:
    payload = {
        "model": model,
        "messages": _prompt_messages(prompt),
        "max_completion_tokens": max_completion_tokens,
        "service_tier": tier,
    }
    if model not in KIMI_MODELS:
        payload.update(_decoding_settings(model))
    if reasoning_effort != "default":
        payload["reasoning_effort"] = reasoning_effort
    started_at = utc_now()
    start = time.monotonic()
    response = (request or _request)("chat/completions", api_key, payload)
    choices = response.get("choices") or []
    if len(choices) != 1 or not isinstance(choices[0].get("message"), dict):
        raise RuntimeError("Sail did not return one assistant message")
    message = choices[0]["message"]
    finish = choices[0].get("finish_reason")
    usage = response.get("usage") or {}
    text = message.get("content")
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise RuntimeError("Sail returned content in an unexpected format")
    return text, {
        "sail_response_id": response.get("id"),
        "resolved_model": response.get("model"),
        "finish_reason": finish,
        "hit_output_token_limit": finish == "length",
        "prompt_truncated": None,
        "input_tokens": usage.get("prompt_tokens"),
        "output_tokens": usage.get("completion_tokens"),
        "reasoning_output_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "cached_input_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
        "started_at": started_at,
        "completed_at": utc_now(),
        "elapsed_seconds": round(time.monotonic() - start, 3),
    }


def _flex_results(track, model, label, pmids, papers, api_key, reasoning_effort, *,
                  max_completion_tokens=MAX_COMPLETION_TOKENS, request=None):
    send = request or _request
    requests = {}
    for pmid in pmids:
        record = papers[pmid]
        if track == "A2":
            prompts = [
                build_task1_single_gene_prompt(record, gene, prompt_version=VERSION)
                for gene in record["target_genes"]
            ]
        else:
            prompts = [build_task1_prompt(record, test="B" if track == "B" else "A",
                                          prompt_version=VERSION)]
        for prompt in prompts:
            transcript = prompt_transcript(prompt)
            params = {"model": model, "input": _prompt_messages(transcript),
                      "max_output_tokens": max_completion_tokens}
            if model not in KIMI_MODELS:
                params.update(_decoding_settings(model))
            if reasoning_effort != "default":
                params["reasoning"] = {"effort": reasoning_effort}
            requests[sha256_text(transcript)] = params

    folder = Path("outputs/inference/Sail/runs") / f"{label}_{track.lower()}" / "sail_batch"
    ledger_path = folder / "submission.json"
    final_path = folder / "results.json"
    payload = {"endpoint": "/v1/responses", "label": f"{label}_{track.lower()}",
               "requests": [{"custom_id": key, "params": params} for key, params in requests.items()]}
    payload_hash = sha256_text(json.dumps(payload, sort_keys=True, ensure_ascii=False))
    ledger = (json.loads(ledger_path.read_text()) if ledger_path.is_file()
              else {"payload_sha256": payload_hash, "idempotency_key": str(uuid4()), "started_at": utc_now()})
    if ledger["payload_sha256"] != payload_hash:
        raise ValueError("Cannot resume a Sail batch with changed prompts or settings")
    if "batch_id" not in ledger:
        atomic_json(ledger_path, ledger)
        response = send("batches", api_key, payload, idempotency_key=ledger["idempotency_key"])
        ledger["batch_id"] = response["id"]
        atomic_json(ledger_path, ledger)

    if final_path.is_file():
        response = json.loads(final_path.read_text())
    else:
        deadline = time.monotonic() + 3_720
        while time.monotonic() < deadline:
            response = send(f"batches/{ledger['batch_id']}", api_key)
            status = response["status"]
            atomic_json(folder / "progress.json", {
                "status": status, "request_counts": response.get("request_counts"), "checked_at": utc_now(),
            })
            if status == "completed":
                atomic_json(final_path, response)
                break
            if status not in {"in_progress", "queued", "validating", "pending"}:
                raise RuntimeError(f"Sail batch stopped with status {status}")
            time.sleep(15)
        else:
            raise RuntimeError("Sail batch is still active. Resume with the same label to retrieve it.")

    results = {}
    for item in response.get("results") or []:
        if item.get("error") or not item.get("response"):
            continue
        body = item["response"]["body"]
        if body.get("status") not in {"completed", "incomplete"}:
            continue
        content = "".join(
            part["text"] for message in body.get("output", []) for part in message.get("content", [])
            if part.get("type") == "output_text"
        )
        usage = body.get("usage") or {}
        reason = (body.get("incomplete_details") or {}).get("reason")
        results[item["custom_id"]] = content, {
            "sail_response_id": body.get("id"), "sail_batch_id": ledger["batch_id"],
            "resolved_model": body.get("model"), "finish_reason": reason or body.get("status"),
            "hit_output_token_limit": reason == "max_output_tokens", "prompt_truncated": None,
            "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
            "reasoning_output_tokens": (usage.get("output_tokens_details") or {}).get("reasoning_tokens"),
            "cached_input_tokens": (usage.get("input_tokens_details") or {}).get("cached_tokens"),
        }
    if results.keys() != requests.keys():
        raise RuntimeError(f"Sail batch has {len(results)}/{len(requests)} outputs. Full provider results were saved.")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--label", help="Local run ID prefix")
    parser.add_argument("--tracks", nargs="+", choices=TRACKS, default=("A1", "B", "A2"))
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--paper-id", action="append", default=[])
    parser.add_argument("--tier", choices=("asap", "balanced", "flex"), default="asap")
    parser.add_argument("--max-completion-tokens", type=int, default=MAX_COMPLETION_TOKENS,
                        help="Completion budget per call, including reasoning (default: %(default)s)")
    parser.add_argument("--reasoning-effort", choices=("none", "minimal", "low", "default"), default="minimal")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="Send live extraction requests to Sail")
    mode.add_argument("--list-models", action="store_true", help="List the models available to your Sail API key")
    args = parser.parse_args()
    if args.max_completion_tokens < 1:
        parser.error("--max-completion-tokens must be a positive integer")

    if args.list_models or args.execute:
        api_key = _sail_api_key()
        if not api_key:
            parser.error("Fill in SAIL_API_KEY in the repository's .env file first.")
    try:
        if args.list_models:
            response = _request("models", api_key)
            for model in sorted(item["id"] for item in response.get("data", [])):
                print(model)
            return

        if args.dataset != DATASET and args.selection is None:
            parser.error("A custom prepared dataset requires a frozen --selection file.")
        papers = load_prepared_papers(args.dataset)
        selected = _selection_pmids(args.selection) if args.selection else list(papers)
        missing = (set(selected) - papers.keys()) | (set(args.paper_id) - set(selected))
        if missing:
            parser.error(f"PMIDs outside the frozen sample: {sorted(missing)}")
        pmids = tuple(dict.fromkeys(args.paper_id or selected))
        tracks = tuple(dict.fromkeys(args.tracks))
        if any(track != "B" for track in tracks):
            for pmid in pmids:
                validate_target_scope(papers[pmid])
        scope = args.selection.stem if args.selection else "gold8"
        label = args.label or f"sail_{model_slug(args.model)}_{scope if not args.paper_id else '_'.join(pmids)}"
        if not args.label and args.max_completion_tokens != MAX_COMPLETION_TOKENS:
            label += f"_cap{args.max_completion_tokens}"
        if Path(label).name != label or label in {"", ".", ".."}:
            parser.error("--label must be a single filename component")
        calls = sum(
            len(papers[pmid]["target_genes"]) if track == "A2" else 1
            for track in tracks for pmid in pmids
        )
        print(f"{args.model}: {len(pmids)} papers, {calls} calls, tier={args.tier}, "
              f"cap={args.max_completion_tokens}, label={label}", flush=True)
        if not args.execute:
            print("Dry run. Add --execute to call Sail.")
            return

        for track in tracks:
            if args.tier == "flex":
                results = None
                batch_lock = Lock()
                endpoint, transport = "batches", "Frozen Task 1 roles submitted to the Sail Responses batch API."

                def generate(prompt, model):
                    nonlocal results
                    with batch_lock:
                        if results is None:
                            results = _flex_results(
                                track, model, label, pmids, papers, api_key, args.reasoning_effort,
                                max_completion_tokens=args.max_completion_tokens,
                            )
                    return results[sha256_text(prompt)]
            else:
                endpoint = "chat/completions"
                transport = "Frozen Task 1 system and user text sent as separate Chat Completions roles."

                def generate(prompt, model):
                    return _extract(prompt, model, api_key=api_key, tier=args.tier,
                                    reasoning_effort=args.reasoning_effort,
                                    max_completion_tokens=args.max_completion_tokens)

            backend = ReplayBackend(
                name="Sail Research", output_slug="Sail", extract=generate,
                generation={
                    "max_new_tokens": args.max_completion_tokens, **_decoding_settings(args.model),
                    "top_k": None, "seed": None,
                    "reasoning_effort": args.reasoning_effort, "service_tier": args.tier,
                },
                transport=transport, provenance={"api_endpoint": f"{BASE_URL}/{endpoint}"},
            )
            run_track(track, args.model, label, args.workers, backend=backend, paper_ids=tuple(args.paper_id),
                      dataset=args.dataset, selection=args.selection)
    except (ValueError, RuntimeError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
