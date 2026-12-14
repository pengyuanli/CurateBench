"""Run Task 1 on prepared papers or replay the archived eight-paper sample."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from curatebench_evaluation import evaluate_tracked_run, load_prepared_papers

from .experiment import (
    atomic_json,
    atomic_text,
    git_snapshot,
    sha256_file,
    sha256_text,
    utc_now,
    validate_task1_response,
)
from .export_subset import _selection_pmids
from .hf_inference import (
    bind_prompt_set, model_slug, normalize_response, parse_json_response, prompt_transcript,
    reusable_call, validate_target_scope,
)
from .per_gene_inference import MERGE_POLICY, _call_dir, merge_paper_calls, restore_merged_view
from .prompts import (
    PROMPT_VERSION_V12,
    SYSTEM_PROMPT,
    build_task1_prompt,
    build_task1_single_gene_prompt,
    prompt_contract_sha256,
)


BASELINE = Path("results/experiments/task1_gold8_budgeted_20261016/bundle/inference")
DATASET = Path("data/samples/task1_gold8_budgeted_20261016.jsonl")
TRACKS = ("B", "A1", "A2")
VERSION = PROMPT_VERSION_V12
EFFORT = "low"


@dataclass(frozen=True)
class ReplayBackend:
    name: str
    output_slug: str
    extract: Callable[[str, str], tuple[str, dict]]
    generation: dict
    transport: str
    provenance: dict


def recorded_generation(manifest: dict) -> dict:
    """Read legacy settings without changing immutable run files."""
    values = dict(manifest.get("generation") or {})
    model = manifest.get("model") or {}
    # The original Sail Kimi adapter recorded an assumed default even though
    # both chat and batch requests omitted top_p. Preserve explicit settings.
    if (model.get("backend") == "Sail Research"
            and model.get("id") in {"moonshotai/Kimi-K3.1-Pro", "moonshotai/Kimi-K3"}
            and values.get("temperature") is None and values.get("top_p") == 0.95):
        values["top_p"] = None
    return values


def _codex_extract(prompt: str, model: str) -> tuple[str, dict]:
    started_at = utc_now()
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="curatebench-extractor-") as directory:
        command = [
            "codex", "-a", "never", "exec", "--ephemeral", "--skip-git-repo-check",
            "--ignore-user-config", "--ignore-rules", "--sandbox", "read-only",
            "--model", model, "-c", f'model_reasoning_effort="{EFFORT}"',
            "-c", 'web_search="disabled"', "--json", "-",
        ]
        for feature in ("shell_tool", "unified_exec", "apps", "plugins", "memories", "multi_agent"):
            command.extend(["--disable", feature])
        result = subprocess.run(
            command, cwd=directory, input=prompt, capture_output=True,
            text=True, encoding="utf-8", timeout=360,
        )
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    if result.returncode:
        errors = [
            event.get("message") or event.get("error") for event in events
            if event["type"] in {"error", "turn.failed"}
        ]
        raise RuntimeError(f"Codex CLI exit {result.returncode}: {errors or result.stderr[-700:]}")
    items = [event["item"] for event in events if event["type"] == "item.completed"]
    item_types = [item["type"] for item in items]
    unexpected = set(item_types) - {"reasoning", "agent_message"}
    if unexpected:
        raise RuntimeError(f"Extractor attempted to use tools: {sorted(unexpected)}")
    responses = [item["text"] for item in items if item["type"] == "agent_message"]
    if len(responses) != 1:
        raise RuntimeError(f"Expected one final model response, got {len(responses)}")
    usage = next(event["usage"] for event in events if event["type"] == "turn.completed")
    thread = next(event["thread_id"] for event in events if event["type"] == "thread.started")
    return responses[0], {
        "codex_thread_id": thread, "completed_item_types": item_types,
        "started_at": started_at, "completed_at": utc_now(),
        "elapsed_seconds": round(time.monotonic() - start, 3),
        "hit_output_token_limit": None, "prompt_truncated": None,
        **usage,
    }


def _run_call(
    extract, run_dir, run_id, model, test, record, prompt, source,
    prompt_path, raw_path, parsed_path, metadata_path,
):
    prompt_hash = sha256_text(prompt)
    if metadata_path.is_file():
        expected = {"run_id": run_id, "pmid": str(record["pmid"]), "model": model, "test": test,
                    "prompt_version": VERSION, "prompt_contract_sha256": prompt_contract_sha256(VERSION)}
        saved = reusable_call(metadata_path, prompt_path, raw_path, parsed_path, prompt, model, expected)
        if saved is None:
            raise ValueError(f"Existing artifacts do not match the run: {metadata_path}")
        return saved
    atomic_text(prompt_path, prompt)
    raw, generation = extract(prompt, model)
    atomic_text(raw_path, raw)
    payload = parse_json_response(raw)
    normalized = normalize_response(payload)
    validation = validate_task1_response(payload, record, test=test, raw_text=raw)
    metadata = {
        "run_id": run_id, "model": model, "test": test, "pmid": str(record["pmid"]),
        "status": "valid" if validation["valid"] else "invalid", "validation": validation,
        "parse_error": isinstance(payload, dict) and payload.get("_parse_error", False),
        "prompt_version": VERSION, "prompt_contract_sha256": prompt_contract_sha256(VERSION),
        "prompt_sha256": prompt_hash, "baseline_prompt_file": source.as_posix() if source else None,
        "prompt_file": prompt_path.relative_to(run_dir).as_posix(),
        "raw_file": raw_path.relative_to(run_dir).as_posix(),
        "raw_sha256": sha256_text(raw),
        "parsed_file": parsed_path.relative_to(run_dir).as_posix(),
        **generation,
    }
    atomic_json(parsed_path, {model: normalized})
    metadata["parsed_sha256"] = sha256_file(parsed_path)
    atomic_json(metadata_path, metadata)
    return metadata


def _codex_backend() -> ReplayBackend:
    return ReplayBackend(
        name="Codex CLI",
        output_slug="CodexCLI",
        extract=_codex_extract,
        generation={
            "reasoning_effort": EFFORT, "max_new_tokens": None,
            "temperature": None, "top_p": None, "top_k": None, "seed": None,
        },
        transport=(
            "Task 1 system/user transcript passed as one message to a fresh, "
            "ephemeral Codex CLI session in an empty temporary directory."
        ),
        provenance={"codex_cli_version": subprocess.check_output(["codex", "--version"], text=True).strip()},
    )


def run_track(
    track: str, model: str, label: str, workers: int, *,
    backend: ReplayBackend | None = None, paper_ids: tuple[str, ...] = (),
    dataset: Path = DATASET, selection: Path | None = None,
) -> None:
    source = BASELINE / track
    records = load_prepared_papers(dataset)
    # Only the original sample is a replay. New workbench papers and independent
    # datasets must never inherit another experiment's metadata or saved prompts.
    baseline = None
    data = {"section_mode": "full"}
    archived_pmids = set()
    if dataset.resolve() == DATASET.resolve():
        baseline = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
        data = dict(baseline["data"])
        archived_pmids = set(data["selected_pmids"])
    elif selection is None:
        raise ValueError("A custom prepared dataset requires a frozen --selection file")
    pmids = _selection_pmids(selection) if selection else data["selected_pmids"]
    requested = set(paper_ids)
    if requested - set(pmids):
        raise ValueError(f"PMIDs are outside the selected sample: {sorted(requested - set(pmids))}")
    if requested:
        pmids = [pmid for pmid in pmids if pmid in requested]
    if set(pmids) - records.keys():
        raise ValueError("The prepared dataset does not contain every selected paper")
    if track != "B":
        for pmid in pmids:
            validate_target_scope(records[pmid])
    dataset_hash = sha256_file(dataset)
    if selection:
        data.update(dataset=str(dataset), dataset_sha256=dataset_hash,
                    selection=str(selection), selection_sha256=sha256_file(selection))
    if selection or paper_ids:
        data.update(selected_pmids=pmids, record_count=len(pmids))
        if track == "A2":
            data["expected_gene_calls"] = sum(len(records[pmid]["target_genes"]) for pmid in pmids)
    test = "B" if track == "B" else "A"
    run_id = f"{label}_{track.lower()}"
    backend = backend or _codex_backend()
    run_dir = Path("outputs/inference") / backend.output_slug / "runs" / run_id
    manifest_path = run_dir / "manifest.json"
    generation = backend.generation
    contract = prompt_contract_sha256(VERSION)
    prompt_info = {"version": VERSION, "contract_sha256": contract, "system_prompt": SYSTEM_PROMPT}
    if baseline and (
        baseline["prompt"] != prompt_info or baseline["data"]["dataset_sha256"] != dataset_hash
    ):
        raise ValueError("Frozen prompt contract or prepared sample differs from the Qwen baseline")

    def check_source(path: Path, metadata: Path, expected: str) -> None:
        saved_hash = json.loads(metadata.read_text(encoding="utf-8"))["prompt_sha256"]
        if path.read_bytes() != expected.encode("utf-8") or sha256_file(path) != saved_hash:
            raise ValueError(f"Archived transcript mismatch: {path}")

    prompts = {}
    for pmid in pmids:
        record = records[pmid]
        if track == "A2":
            for index, gene in enumerate(record["target_genes"], 1):
                folder = _call_dir(source, pmid, index, gene)
                expected = prompt_transcript(build_task1_single_gene_prompt(record, gene, prompt_version=VERSION))
                origin = folder / "prompt.txt" if pmid in archived_pmids else None
                if origin:
                    check_source(origin, folder / "metadata.json", expected)
                prompts[pmid, index] = expected, origin
        else:
            expected = prompt_transcript(build_task1_prompt(record, test=test, prompt_version=VERSION))
            origin = source / "prompts" / f"{pmid}.txt" if pmid in archived_pmids else None
            if origin:
                check_source(origin, source / "metadata" / f"{pmid}.json", expected)
            prompts[pmid, None] = expected, origin

    manifest = {
        "schema_version": "1.0", "run_id": run_id, "status": "running", "test": test,
        "task": "task1", "experiment_track": track,
        "prompt": prompt_info, "data": data, "generation": generation,
        "model": {"id": model, "model_key": model, "backend": backend.name, "resolved_revision": None},
        "started_at": utc_now(), "git": git_snapshot(),
        "transport": backend.transport,
        **backend.provenance,
    }
    if baseline:
        manifest["baseline_run_id"] = baseline["run_id"]
    if track == "A2":
        manifest["merge_policy"] = MERGE_POLICY
    if manifest_path.is_file():
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        # Older runs described this same transport using the original pilot name.
        if backend.extract is _codex_extract and previous.get("baseline_run_id"):
            old_transport = backend.transport.replace("Task 1", "Frozen Qwen", 1)
            if previous.get("transport") == old_transport:
                manifest["transport"] = old_transport
        old_contract = {k: v for k, v in previous["prompt"].items() if k != "rendered_prompts_sha256"}
        if manifest["prompt"] != old_contract:
            raise ValueError(f"Cannot resume run with changed prompt: {run_id}")
        for key in ("run_id", "model", "data", "transport", *backend.provenance):
            if manifest[key] != previous[key]:
                raise ValueError(f"Cannot resume run with changed {key}: {run_id}")
        if generation != recorded_generation(previous):
            raise ValueError(f"Cannot resume run with changed generation: {run_id}")
        # Keep the original metadata representation for existing A2 merges.
        generation = previous["generation"]
        manifest = previous

    def merge_options(record):
        return dict(run_dir=run_dir, record=record, run_id=run_id, model_id=model, model_key=model,
                    prompt_version=VERSION, requested_revision=None, resolved_revision=None,
                    section_mode="full", generation_config=generation)

    def call_files(pmid, index):
        if index is not None:
            gene = records[pmid]["target_genes"][index - 1]
            folder = _call_dir(run_dir, pmid, index, gene)
            return folder/"prompt.txt", folder/"raw.txt", folder/"parsed.json", folder/"metadata.json"
        return (run_dir/"prompts"/f"{pmid}.txt", run_dir/"raw"/f"{pmid}.txt",
                run_dir/"parsed"/f"{pmid}.json", run_dir/"metadata"/f"{pmid}.json")

    bind_prompt_set(manifest["prompt"], (
        (text, call_files(pmid, index)[3])
        for (pmid, index), (text, _) in prompts.items()
    ), resume=manifest_path.is_file())
    if manifest.get("status") == "completed":
        for (pmid, index), (text, _) in prompts.items():
            prompt_path, raw_path, parsed_path, metadata_path = call_files(pmid, index)
            expected = {"run_id": run_id, "pmid": pmid, "model": model, "test": test,
                        "prompt_version": VERSION, "prompt_contract_sha256": contract}
            if not reusable_call(metadata_path, prompt_path, raw_path, parsed_path, text, model, expected):
                break
        else:
            if track == "A2":
                for pmid in pmids:
                    restore_merged_view(**merge_options(records[pmid]))
            print(f"Verified completed run {run_id}: {len(prompts)} calls. Evaluate it separately for new scores.")
            return
    manifest["status"] = "running"
    atomic_json(manifest_path, manifest)

    def extract_paper(pmid):
        record = records[pmid]
        metadata = run_dir / "metadata" / f"{pmid}.json"
        if track == "A2":
            for index, gene in enumerate(record["target_genes"], 1):
                prompt, origin = prompts[pmid, index]
                result = _run_call(
                    backend.extract, run_dir, run_id, model, test, {**record, "target_genes": [gene]}, prompt, origin,
                    *call_files(pmid, index),
                )
                print(f"{track} {pmid} gene={gene}: {result['status']}", flush=True)
            _, result, _, _ = merge_paper_calls(**merge_options(record))
            atomic_json(metadata, result)
        else:
            prompt, origin = prompts[pmid, None]
            result = _run_call(
                backend.extract, run_dir, run_id, model, test, record, prompt, origin,
                *call_files(pmid, None),
            )
        print(f"{track} {pmid}: {result['status']}", flush=True)
        return result

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for _ in pool.map(extract_paper, pmids):
                pass
    except (Exception, KeyboardInterrupt) as error:
        manifest.update(status="failed", failed_at=utc_now(), error_type=type(error).__name__)
        atomic_json(manifest_path, manifest)
        raise
    manifest.update(status="completed", completed_at=utc_now())
    atomic_json(manifest_path, manifest)
    evaluation = evaluate_tracked_run(run_dir, dataset)
    atomic_json(run_dir / "summary.json", evaluation["summary"]["run_quality"])
    for score in evaluation["model_summary"]:
        if score["f1"] is None:
            print(f"{track} exact: awaiting reference annotations; F1 unavailable", flush=True)
        else:
            print(f"{track} exact: TP={score['TP']} FP={score['FP']} FN={score['FN']} F1={score['f1']:.4f}", flush=True)
    print(f"{track} evaluation: {evaluation['output_dir']}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("codex", "chat"), default="codex")
    parser.add_argument("--max-completion-tokens", type=int)
    parser.add_argument("--model", default="gpt-6.2-sol")
    parser.add_argument("--label")
    parser.add_argument("--tracks", choices=TRACKS, nargs="+", default=TRACKS)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--paper-id", action="append", default=[])
    args = parser.parse_args()
    backend = None
    if args.backend == "chat":
        from .chat_endpoint import load_endpoint
        endpoint = load_endpoint()
        if endpoint is None or args.model not in endpoint.models:
            parser.error("Choose an extraction model configured in .env.")
        cap = args.max_completion_tokens if args.max_completion_tokens is not None else 2048
        backend = endpoint.backend(cap)
        if args.label is None:
            scope = (args.paper_id, str(args.dataset), str(args.selection), args.model, endpoint.identity, cap)
            args.label = f"chat_{model_slug(args.model)[:80]}_{sha256_text(json.dumps(scope))[:12]}"
    elif args.max_completion_tokens is not None:
        parser.error("--max-completion-tokens requires --backend chat")
    if args.label is None:
        if args.model == "gpt-6.2-sol" and args.selection is None and not args.paper_id:
            args.label = "20261117_codex_gold8_v12"
        else:
            scope = "_".join(args.paper_id) if args.paper_id else (args.selection.stem if args.selection else "gold8")
            args.label = f"codex_{model_slug(args.model)}_{scope}"
    if Path(args.label).name != args.label or args.label in {"", ".", ".."}:
        parser.error("--label must be a single filename component")
    for track in args.tracks:
        run_track(track, args.model, args.label, args.workers, backend=backend, dataset=args.dataset,
                  selection=args.selection, paper_ids=tuple(args.paper_id))


if __name__ == "__main__":
    main()
