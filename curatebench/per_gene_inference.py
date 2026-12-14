"""Run CurateBench Task 1 once per labelled gene, then merge per paper.

This is the A2 research condition.  The existing all-genes Test A runner is
left untouched; this module reuses its model loader, parser, normalization,
and generation settings while preserving every individual gene call.
"""

from __future__ import annotations

import json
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
from .hf_inference import (
    HuggingFaceGenerator,
    archive_legacy_outputs,
    bind_prompt_set,
    build_parser as build_base_parser,
    load_selection,
    model_slug,
    normalize_response,
    parse_json_response,
    prompt_transcript,
    reusable_call,
    select_records,
    validate_target_scope,
)
from .prompts import (
    SYSTEM_PROMPT,
    build_task1_single_gene_prompt,
    prompt_contract_sha256,
    select_sections,
)


EXPERIMENT_TRACK = "A2"
EXTRACTION_UNIT = "single_gene"
MERGE_POLICY = "concatenate_normalized_calls_in_frozen_target_order_v1"
LATEST_TEST_DIR = "test_A_targeted_per_gene"


def build_parser():
    parser = build_base_parser()
    parser.description = __doc__
    parser.set_defaults(test="A")
    return parser


def _call_dir(run_dir: Path, pmid: str, index: int, gene: str) -> Path:
    slug = model_slug(gene) or "gene"
    return run_dir / "calls" / pmid / f"{index:03d}_{slug}"


def _project_record(record: dict, gene: str) -> dict:
    return {**record, "target_genes": [gene]}


def _load_call_response(run_dir: Path, metadata: dict, model_key: str):
    relative = metadata.get("parsed_file")
    if not relative:
        return None
    path = run_dir / relative
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict) and model_key in payload:
        payload = payload[model_key]
    elif isinstance(payload, dict) and len(payload) == 1:
        payload = next(iter(payload.values()))
    return payload


def merge_paper_calls(
    *,
    run_dir: Path,
    record: dict,
    run_id: str,
    model_id: str,
    model_key: str,
    prompt_version: str,
    requested_revision: str | None,
    resolved_revision: str | None,
    section_mode: str,
    generation_config: dict,
    write_files: bool = True,
) -> tuple[object, dict, str, str]:
    """Create the evaluator-compatible paper view without biological repair."""
    validate_target_scope(record)
    pmid = str(record["pmid"])
    targets = list(record.get("target_genes") or [])
    merged = []
    call_rows = []
    prompt_parts = []
    raw_parts = []
    call_validations = []
    has_json_payload = False
    input_tokens = output_tokens = 0
    elapsed_seconds = 0.0
    any_output_limit = any_prompt_truncated = any_parse_error = False
    completed_calls = valid_calls = invalid_calls = failed_calls = 0

    for index, gene in enumerate(targets, 1):
        folder = _call_dir(run_dir, pmid, index, gene)
        metadata_path = folder / "metadata.json"
        relative_folder = folder.relative_to(run_dir)
        if not metadata_path.is_file():
            call_rows.append(
                {
                    "call_index": index,
                    "target_gene": gene,
                    "status": "missing",
                    "call_dir": relative_folder.as_posix(),
                }
            )
            failed_calls += 1
            any_parse_error = True
            continue

        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        status = str(metadata.get("status", "unknown"))
        if status == "failed":
            failed_calls += 1
        else:
            completed_calls += 1
            valid_calls += status == "valid"
            invalid_calls += status != "valid"
        any_output_limit |= bool(metadata.get("hit_output_token_limit", False))
        any_prompt_truncated |= bool(metadata.get("prompt_truncated", False))
        any_parse_error |= bool(metadata.get("parse_error", status == "failed"))
        input_tokens += int(metadata.get("input_tokens") or 0)
        output_tokens += int(metadata.get("output_tokens") or 0)
        elapsed_seconds += float(metadata.get("elapsed_seconds") or 0.0)
        validation = metadata.get("validation")
        if isinstance(validation, dict):
            call_validations.append((gene, validation))

        response = _load_call_response(run_dir, metadata, model_key)
        if isinstance(response, list):
            has_json_payload = True
            merged.extend(response)

        prompt_path = folder / "prompt.txt"
        raw_path = folder / "raw.txt"
        if prompt_path.is_file():
            prompt_parts.append(
                f"===== call {index}/{len(targets)} target_gene={gene} =====\n"
                + prompt_path.read_text(encoding="utf-8").rstrip()
            )
        if raw_path.is_file():
            raw_parts.append(
                f"===== call {index}/{len(targets)} target_gene={gene} =====\n"
                + raw_path.read_text(encoding="utf-8").rstrip()
            )
        call_rows.append(
            {
                "call_index": index,
                "target_gene": gene,
                "status": status,
                "call_dir": relative_folder.as_posix(),
                "prompt_sha256": metadata.get("prompt_sha256"),
                "input_tokens": metadata.get("input_tokens"),
                "output_tokens": metadata.get("output_tokens"),
                "elapsed_seconds": metadata.get("elapsed_seconds"),
                "hit_output_token_limit": bool(
                    metadata.get("hit_output_token_limit", False)
                ),
            }
        )

    visible_record = {
        **record,
        "sections": select_sections(record["sections"], section_mode),
    }
    merged_validation = validate_task1_response(merged, visible_record, test="A")
    complete = completed_calls == len(targets) and failed_calls == 0
    aggregate_errors = list(merged_validation["errors"])
    aggregate_warnings = list(merged_validation["warnings"])
    checks = dict(merged_validation["checks"])
    if not complete or len(call_validations) != len(targets):
        aggregate_errors.append("one_or_more_single_gene_calls_are_missing_or_failed")
        for key in checks:
            checks[key] = False
    for gene, validation in call_validations:
        for check, passed in validation.get("checks", {}).items():
            if passed is not True:
                checks[check] = False
        aggregate_errors.extend(
            f"target_gene={gene}: {message}"
            for message in validation.get("errors", [])
        )
        aggregate_warnings.extend(
            f"target_gene={gene}: {message}"
            for message in validation.get("warnings", [])
        )
    aggregate_errors = list(dict.fromkeys(aggregate_errors))
    aggregate_warnings = list(dict.fromkeys(aggregate_warnings))
    merged_validation.update(
        valid=(
            complete
            and valid_calls == len(targets)
            and merged_validation["valid"]
            and all(checks.values())
        ),
        checks=checks,
        errors=aggregate_errors,
        warnings=aggregate_warnings,
        error_count=len(aggregate_errors),
        warning_count=len(aggregate_warnings),
    )

    response: object = merged if has_json_payload else {
        "_raw": "No single-gene call produced a parseable JSON list.",
        "_parse_error": True,
    }
    prompt_text = "\n\n".join(prompt_parts) + ("\n" if prompt_parts else "")
    raw_text = "\n\n".join(raw_parts) + ("\n" if raw_parts else "")
    paper_prompt_path = run_dir / "prompts" / f"{pmid}.txt"
    paper_raw_path = run_dir / "raw" / f"{pmid}.txt"
    paper_parsed_path = run_dir / "parsed" / f"{pmid}.json"
    if write_files:
        atomic_text(paper_prompt_path, prompt_text)
        atomic_text(paper_raw_path, raw_text)
        atomic_json(paper_parsed_path, {model_key: response})

    metadata = {
        "schema_version": EXPERIMENT_SCHEMA_VERSION,
        "run_id": run_id,
        "status": "valid" if merged_validation["valid"] else "invalid",
        "completed_at": utc_now(),
        "pmid": pmid,
        "model": model_id,
        "model_key": model_key,
        "requested_revision": requested_revision,
        "resolved_revision": resolved_revision,
        "task": "task1",
        "test": "A",
        "experiment_track": EXPERIMENT_TRACK,
        "extraction_unit": EXTRACTION_UNIT,
        "merge_policy": MERGE_POLICY,
        "section_mode": section_mode,
        "prompt_version": prompt_version,
        "prompt_contract_sha256": prompt_contract_sha256(prompt_version),
        "prompt_sha256": sha256_text(prompt_text),
        "prompt_file": str(paper_prompt_path.relative_to(run_dir)),
        "raw_file": str(paper_raw_path.relative_to(run_dir)),
        "parsed_file": str(paper_parsed_path.relative_to(run_dir)),
        "target_genes": targets,
        "target_gene_source": record.get("target_gene_source"),
        "parse_error": any_parse_error or not has_json_payload,
        "validation": merged_validation,
        "call_counts": {
            "expected": len(targets),
            "completed": completed_calls,
            "valid": valid_calls,
            "invalid": invalid_calls,
            "failed_or_missing": failed_calls,
        },
        "calls": call_rows,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "elapsed_seconds": round(elapsed_seconds, 3),
        "hit_output_token_limit": any_output_limit,
        "prompt_truncated": any_prompt_truncated,
        **generation_config,
    }
    if write_files:
        metadata["parsed_sha256"] = sha256_file(paper_parsed_path)
    return response, metadata, prompt_text, raw_text


def restore_merged_view(**kwargs) -> bool:
    """Verify a derived A2 paper against verified calls. Repair only a damaged view."""
    response, expected, prompt, raw = merge_paper_calls(**kwargs, write_files=False)
    run_dir = kwargs["run_dir"]
    meta_path = run_dir / "metadata" / f"{expected['pmid']}.json"
    parsed_path = run_dir / expected["parsed_file"]
    prompt_path = run_dir / expected["prompt_file"]
    raw_path = run_dir / expected["raw_file"]
    payload = {kwargs["model_key"]: response}
    try:
        saved = json.loads(meta_path.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            expected["completed_at"] = saved.get("completed_at") or expected["completed_at"]
            if "parsed_sha256" in saved:
                expected["parsed_sha256"] = sha256_file(parsed_path)
        if (saved == expected and json.loads(parsed_path.read_text(encoding="utf-8")) == payload
                and prompt_path.read_bytes() == prompt.encode("utf-8") and raw_path.read_bytes() == raw.encode("utf-8")):
            return False
    except (OSError, UnicodeError, ValueError):
        pass
    atomic_text(prompt_path, prompt)
    atomic_text(raw_path, raw)
    atomic_json(parsed_path, payload)
    expected["parsed_sha256"] = sha256_file(parsed_path)
    atomic_json(meta_path, expected)
    return True


def _resume_compatible(manifest: dict, args, dataset_hash: str, selection_hash, pmids):
    checks = {
        "model": manifest.get("model", {}).get("id") == args.model,
        "model_key": manifest.get("model", {}).get("model_key") == (args.model_key or args.model),
        "revision": manifest.get("model", {}).get("requested_revision") == args.revision,
        "model_kind": manifest.get("model", {}).get("requested_kind") == args.model_kind,
        "prompt": manifest.get("prompt", {}).get("version") == args.prompt_version,
        "prompt_hash": manifest.get("prompt", {}).get("contract_sha256")
        == prompt_contract_sha256(args.prompt_version),
        "track": manifest.get("experiment_track") == EXPERIMENT_TRACK,
        "dataset": manifest.get("data", {}).get("dataset_sha256") == dataset_hash,
        "selection": manifest.get("data", {}).get("selection_sha256") == selection_hash,
        "pmids": manifest.get("data", {}).get("selected_pmids") == pmids,
        "section_mode": manifest.get("data", {}).get("section_mode") == args.section_mode,
    }
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise SystemExit("Existing A2 run differs for: " + ", ".join(failed))


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.test.upper() != "A":
        raise SystemExit("Per-gene inference is the targeted A2 condition and requires --test A")
    selection = load_selection(args.selection)
    paper_ids = {str(value).removesuffix(".json") for value in args.paper_id}
    records = select_records(
        args.dataset,
        selection,
        paper_ids,
        None if args.limit == 0 else args.limit,
    )
    if not records:
        raise SystemExit("No records matched the requested selection/paper IDs")
    for row in records:
        validate_target_scope(row)

    model_key = args.model_key or args.model
    root = Path(args.output_root) / model_slug(args.model)
    output_dir = root / LATEST_TEST_DIR
    raw_dir = root / "_raw" / LATEST_TEST_DIR
    metadata_dir = root / "_metadata" / LATEST_TEST_DIR
    total_calls = sum(len(row["target_genes"]) for row in records)
    first_gene = records[0]["target_genes"][0]
    first_prompt = build_task1_single_gene_prompt(
        records[0], first_gene, section_mode=args.section_mode,
        prompt_version=args.prompt_version,
    )
    print(f"model={args.model}")
    print(f"records={len(records)} gene_calls={total_calls} track={EXPERIMENT_TRACK}")
    print(
        f"prompt_version={args.prompt_version} "
        f"contract_sha256={prompt_contract_sha256(args.prompt_version)}"
    )
    print(
        f"first_pmid={records[0]['pmid']} first_gene={first_gene} "
        f"prompt_chars={len(first_prompt):,}"
    )
    if args.dry_run:
        print(first_prompt[:4000])
        print("\nDRY RUN: model was not loaded and no outputs were written.")
        return 0

    if args.resume and not args.run_id:
        raise SystemExit("--resume requires an explicit --run-id")
    if args.run_id and (Path(args.run_id).name != args.run_id or args.run_id in {".", ".."}):
        raise SystemExit("--run-id must be a single filename component")
    run_id = args.run_id or make_run_id(args.experiment_name or "task1-a2-per-gene")
    run_dir = root / "runs" / run_id
    manifest_path = run_dir / "manifest.json"
    if run_dir.exists() and not args.resume:
        raise SystemExit(f"Run directory already exists: {run_dir}. Use --resume.")
    if args.resume and not manifest_path.is_file():
        raise SystemExit(f"Cannot resume because manifest is missing: {manifest_path}")

    dataset_path = Path(args.dataset)
    selection_path = Path(args.selection) if args.selection else None
    dataset_hash = sha256_file(dataset_path)
    selection_hash = sha256_file(selection_path) if selection_path else None
    pmids = [str(row["pmid"]) for row in records]
    generation_config = {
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
    if args.resume:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        _resume_compatible(manifest, args, dataset_hash, selection_hash, pmids)
        previous_generation = manifest.get("generation", {})
        mismatched_generation = [
            key for key, value in generation_config.items()
            if previous_generation.get(key) != value
        ]
        if mismatched_generation:
            raise SystemExit(
                "Existing A2 run generation configuration differs for: "
                + ", ".join(mismatched_generation)
            )
    else:
        manifest = {
            "schema_version": EXPERIMENT_SCHEMA_VERSION,
            "run_id": run_id,
            "experiment_name": args.experiment_name or "",
            "notes": args.notes,
            "status": "initializing",
            "started_at": utc_now(),
            "task": "task1",
            "test": "A",
            "experiment_track": EXPERIMENT_TRACK,
            "extraction_unit": EXTRACTION_UNIT,
            "merge_policy": MERGE_POLICY,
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
                "dataset_sha256": dataset_hash,
                "selection": str(selection_path) if selection_path else None,
                "selection_sha256": selection_hash,
                "selected_pmids": pmids,
                "record_count": len(records),
                "expected_gene_calls": total_calls,
                "section_mode": args.section_mode,
            },
            "generation": generation_config,
            "git": git_snapshot(),
            "source": source_snapshot(),
            "software": software_snapshot(),
        }
    def make_prompt(record, gene):
        return build_task1_single_gene_prompt(record, gene, section_mode=args.section_mode,
                                              prompt_version=args.prompt_version)

    def is_reusable(record, index, gene, transcript):
        pmid = str(record["pmid"])
        folder = _call_dir(run_dir, pmid, index, gene)
        expected = {"run_id": run_id, "pmid": pmid, "model": args.model, "model_key": model_key,
                    "test": "A", "section_mode": args.section_mode, "target_gene": gene,
                    "call_index": index, "prompt_version": args.prompt_version,
                    "prompt_contract_sha256": prompt_contract_sha256(args.prompt_version)}
        return reusable_call(folder/"metadata.json", folder/"prompt.txt", folder/"raw.txt",
                             folder/"parsed.json", transcript, model_key, expected)

    def merge_options(record):
        generation = manifest["generation"]
        settings = {key: generation[key] for key in ("max_input_tokens","max_new_tokens","temperature",
                    "top_p","top_k","repetition_penalty","no_repeat_ngram_size","seed")}
        settings.update(device=generation["actual_device"], dtype=generation["actual_dtype"])
        return dict(run_dir=run_dir, record=record, run_id=run_id, model_id=args.model,
                    model_key=model_key, prompt_version=args.prompt_version, requested_revision=args.revision,
                    resolved_revision=manifest["model"]["resolved_revision"], section_mode=args.section_mode,
                    generation_config=settings)

    bind_prompt_set(manifest["prompt"], (
        (prompt_transcript(make_prompt(record, gene)), _call_dir(run_dir, str(record["pmid"]), index, gene) / "metadata.json")
        for record in records for index, gene in enumerate(record["target_genes"], 1)
    ), resume=args.resume)
    if args.resume and not args.overwrite and manifest.get("status") == "completed":
        if all(is_reusable(r, i, g, prompt_transcript(make_prompt(r, g)))
               for r in records for i, g in enumerate(r["target_genes"], 1)):
            repairs = sum(restore_merged_view(**merge_options(r)) for r in records)
            print(f"Verified completed A2 run {run_id}: {total_calls} calls, {repairs} paper views rebuilt")
            return 0
    archive_legacy_outputs(root, LATEST_TEST_DIR)
    if args.resume:
        manifest.setdefault("resume_events", []).append(utc_now())
    manifest["status"] = "loading_model"
    atomic_json(manifest_path, manifest)
    print(f"run_id={run_id}")
    print(f"run_dir={run_dir}")

    generator = HuggingFaceGenerator(
        args.model,
        model_kind=args.model_kind,
        device=args.device,
        dtype=args.dtype,
        revision=(
            (manifest.get("model", {}).get("resolved_revision") or args.revision)
            if args.resume else args.revision
        ),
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
        manifest.update(
            status="failed_model_load",
            completed_at=utc_now(),
            fatal_error={"type": type(exc).__name__, "message": str(exc)},
        )
        atomic_json(manifest_path, manifest)
        return 1

    manifest["status"] = "running"
    manifest["model"].update(
        resolved_kind=generator.model_kind,
        resolved_revision=generator.resolved_revision,
    )
    manifest["generation"].update(
        actual_device=generator.device,
        actual_dtype=str(generator.dtype),
    )
    atomic_json(manifest_path, manifest)

    invocation = Counter()
    overall_index = 0
    for paper_index, record in enumerate(records, 1):
        pmid = str(record["pmid"])
        paper_metadata_path = run_dir / "metadata" / f"{pmid}.json"
        for call_index, gene in enumerate(record["target_genes"], 1):
            overall_index += 1
            folder = _call_dir(run_dir, pmid, call_index, gene)
            call_metadata_path = folder / "metadata.json"
            call_parsed_path = folder / "parsed.json"
            projected = _project_record(record, gene)
            prompt = make_prompt(record, gene)
            transcript = prompt_transcript(prompt)
            prompt_hash = sha256_text(transcript)
            if args.resume and not args.overwrite and is_reusable(record, call_index, gene, transcript):
                invocation["skipped_calls"] += 1
                print(f"[{overall_index}/{total_calls}] {pmid} gene={gene}: skipped completed call")
                continue
            atomic_text(folder / "prompt.txt", transcript)
            started_at = utc_now()
            raw_saved = False
            try:
                raw, generation = generator.generate(prompt)
                atomic_text(folder / "raw.txt", raw)
                raw_saved = True
                parsed_raw = parse_json_response(raw)
                parsed = normalize_response(parsed_raw)
                visible_projected = {
                    **projected,
                    "sections": select_sections(record["sections"], args.section_mode),
                }
                validation = validate_task1_response(
                    parsed_raw, visible_projected, test="A", raw_text=raw
                )
                status = "valid" if validation["valid"] else "invalid"
                atomic_json(call_parsed_path, {model_key: parsed})
                call_metadata = {
                    "schema_version": EXPERIMENT_SCHEMA_VERSION,
                    "run_id": run_id,
                    "status": status,
                    "started_at": started_at,
                    "completed_at": utc_now(),
                    "pmid": pmid,
                    "call_index": call_index,
                    "target_gene": gene,
                    "target_gene_source": record.get("target_gene_source"),
                    "model": args.model,
                    "model_key": model_key,
                    "requested_revision": args.revision,
                    "resolved_revision": generator.resolved_revision,
                    "task": "task1",
                    "test": "A",
                    "experiment_track": EXPERIMENT_TRACK,
                    "extraction_unit": EXTRACTION_UNIT,
                    "section_mode": args.section_mode,
                    "prompt_version": args.prompt_version,
                    "prompt_contract_sha256": prompt_contract_sha256(args.prompt_version),
                    "prompt_sha256": prompt_hash,
                    "prompt_file": str((folder / "prompt.txt").relative_to(run_dir)),
                    "raw_file": str((folder / "raw.txt").relative_to(run_dir)),
                    "raw_sha256": sha256_text(raw),
                    "parsed_file": str(call_parsed_path.relative_to(run_dir)),
                    "parsed_sha256": sha256_file(call_parsed_path),
                    "max_input_tokens": args.max_input_tokens,
                    "max_new_tokens": args.max_new_tokens,
                    "parse_error": isinstance(parsed_raw, dict)
                    and parsed_raw.get("_parse_error") is True,
                    "validation": validation,
                    **generation,
                }
                atomic_json(call_metadata_path, call_metadata)
                invocation["generated_calls"] += 1
                invocation[f"{status}_calls"] += 1
                print(
                    f"[{overall_index}/{total_calls}] {pmid} gene={gene}: {status} "
                    f"({generation['elapsed_seconds']}s, "
                    f"{len(validation['errors'])} validation errors)"
                )
            except Exception as exc:
                invocation["failed_calls"] += 1
                call_parsed_path.unlink(missing_ok=True)
                error = {
                    "timestamp": utc_now(),
                    "run_id": run_id,
                    "pmid": pmid,
                    "call_index": call_index,
                    "target_gene": gene,
                    "model": args.model,
                    "prompt_version": args.prompt_version,
                    "prompt_contract_sha256": prompt_contract_sha256(args.prompt_version),
                    "prompt_sha256": prompt_hash,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
                if raw_saved:
                    error.update(raw_file=str((folder / "raw.txt").relative_to(run_dir)), raw_sha256=sha256_text(raw))
                atomic_json(
                    call_metadata_path,
                    {
                        "schema_version": EXPERIMENT_SCHEMA_VERSION,
                        "status": "failed",
                        "started_at": started_at,
                        "completed_at": utc_now(),
                        **error,
                    },
                )
                append_jsonl(run_dir / "errors.jsonl", error)
                print(
                    f"[{overall_index}/{total_calls}] {pmid} gene={gene}: "
                    f"FAILED: {type(exc).__name__}: {exc}"
                )

        response, paper_metadata, prompt_text, raw_text = merge_paper_calls(**merge_options(record))
        atomic_json(paper_metadata_path, paper_metadata)
        atomic_json(output_dir / f"{pmid}.json", {model_key: response})
        atomic_text(raw_dir / f"{pmid}.txt", raw_text)
        atomic_json(metadata_dir / f"{pmid}.json", paper_metadata)
        invocation["merged_papers"] += 1
        print(
            f"[{paper_index}/{len(records)}] {pmid}: merged "
            f"{paper_metadata['call_counts']['completed']}/"
            f"{paper_metadata['call_counts']['expected']} calls; "
            f"paper_status={paper_metadata['status']}"
        )

    paper_statuses = Counter()
    call_statuses = Counter()
    validation_checks = Counter()
    for record in records:
        path = run_dir / "metadata" / f"{record['pmid']}.json"
        if not path.is_file():
            continue
        metadata = json.loads(path.read_text(encoding="utf-8"))
        paper_statuses[metadata.get("status", "unknown")] += 1
        for status, count in metadata.get("call_counts", {}).items():
            if status in {"valid", "invalid", "failed_or_missing"}:
                call_statuses[status] += int(count)
        for check, passed in metadata.get("validation", {}).get("checks", {}).items():
            if passed is True:
                validation_checks[check] += 1

    summary = {
        "schema_version": EXPERIMENT_SCHEMA_VERSION,
        "run_id": run_id,
        "timestamp": utc_now(),
        "model": args.model,
        "model_key": model_key,
        "experiment_track": EXPERIMENT_TRACK,
        "extraction_unit": EXTRACTION_UNIT,
        "merge_policy": MERGE_POLICY,
        "prompt_version": args.prompt_version,
        "prompt_contract_sha256": prompt_contract_sha256(args.prompt_version),
        "dataset": args.dataset,
        "selection": args.selection,
        "test": "A",
        "section_mode": args.section_mode,
        "requested_papers": len(records),
        "requested_gene_calls": total_calls,
        "merged_papers": sum(paper_statuses.values()),
        "valid_papers": paper_statuses["valid"],
        "invalid_papers": paper_statuses["invalid"],
        "unrecorded_papers": len(records) - sum(paper_statuses.values()),
        "call_status_counts": dict(sorted(call_statuses.items())),
        "validation_check_pass_counts": dict(sorted(validation_checks.items())),
        "this_invocation": dict(sorted(invocation.items())),
        "run_dir": str(run_dir),
    }
    atomic_json(run_dir / "summary.json", summary)
    has_failures = call_statuses["failed_or_missing"] > 0
    manifest.update(
        status="completed_with_failures" if has_failures else "completed",
        completed_at=utc_now(),
        summary=summary,
    )
    atomic_json(manifest_path, manifest)
    append_jsonl(root / "run_history.jsonl", summary)
    print(json.dumps(summary, indent=2))
    return 1 if has_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
