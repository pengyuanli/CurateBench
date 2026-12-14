"""Run shared, model-blind semantic review on saved extraction outputs."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from itertools import islice
from pathlib import Path
from random import Random

from curatebench_evaluation import apply_judge_decisions, build_judge_prompt, judge_request_sha256, load_prepared_papers

from .codex_pilot import BASELINE, DATASET, EFFORT, TRACKS, _codex_extract
from .experiment import atomic_json, atomic_text, sha256_file, sha256_text, utc_now
from .hf_inference import parse_json_response
from .judge_runner import JUDGE_SYSTEM_PROMPT, SUPPORTED_TASKS, validate_judge_payload
from .prompts import sections_to_text
from .review_provenance import VerdictCache, canonical_sha256, evaluation_sha256, judge_protocol_sha256


def _review_prompt(task: str, prompts: list[str], article: str) -> str:
    policy = JUDGE_SYSTEM_PROMPT.removesuffix(
        "Return exactly one JSON object matching the requested schema, with no Markdown or commentary."
    )
    batch = (
        f"{policy}\nReview the {len(prompts)} cases below independently. "
        "For each case apply its supplied criteria and JSON schema. Return one JSON array, "
        "with one object per case containing its requested fields plus the integer case_id. "
        "Include every case exactly once. Keep each reason brief.\n"
    )
    if task == "task2_evidence_support":
        batch += f"\nSource article for checking the claimed evidence:\n{article}\n"
    cases = "\n\n".join(f"Case {index}\n{prompt}" for index, prompt in enumerate(prompts, 1))
    return f"{batch}\n{cases}\n\nReturn only the JSON array with case_id for every case."


def _decisions(raw: str, task: str, size: int) -> dict[int, dict]:
    parsed = parse_json_response(raw)
    if not isinstance(parsed, list):
        return {}
    found, seen, duplicate = {}, set(), set()
    for row in parsed:
        if not isinstance(row, dict) or type(row.get("case_id")) is not int:
            continue
        index = row["case_id"]
        if not 1 <= index <= size:
            continue
        payload = {key: value for key, value in row.items() if key != "case_id"}
        if index in seen:
            duplicate.add(index)
        seen.add(index)
        if not validate_judge_payload(task, payload):
            found[index] = payload
    return {key: value for key, value in found.items() if key not in duplicate}


def run_review(label: str, model: str, workers: int, tracks: tuple[str, ...]) -> None:
    root = Path("outputs/evaluation") / f"{label}_review"
    base = BASELINE.parent / "evaluation"
    source_states = {
        (cohort, track): path
        for track in tracks
        for cohort, path in (
            ("qwen", base / track / "evaluation_state.json"),
            ("codex", Path("outputs/evaluation") / f"{label}_{track.lower()}" / "evaluation_state.json"),
        )
    }
    review_states(source_states, DATASET, root, model, workers)


def review_states(source_states, dataset, root, model, workers, *, tasks=SUPPORTED_TASKS, case_cache=None,
                  endpoint=None, require_complete=False):
    """Review matching paper sets from any number of extractors under one rubric.

    Set require_complete for unattended runs. Incomplete batches then stop
    the run after one retry. Reuse the same arguments to resume from cache.
    """
    if not source_states or not tasks or set(tasks) - set(SUPPORTED_TASKS):
        raise ValueError("Choose saved evaluations and supported review tasks")
    states = {key: json.loads(path.read_text(encoding="utf-8")) for key, path in source_states.items()}
    root = Path(root)
    state_hashes = {f"{label}_{track}": evaluation_sha256(state)
                    for (label, track), state in states.items()}
    case_cache = Path(case_cache or "outputs/evaluation/shared_judge_cases.sqlite3")
    if not isinstance(workers, int) or workers < 1:
        raise ValueError("Review workers must be positive")
    settings = {"provider": "codex_cli", "model": model, "reasoning_effort": EFFORT}
    generate = _codex_extract
    if endpoint is not None:
        if not model or model != endpoint.judge_model:
            raise ValueError("Choose the judge model configured in .env.")
        settings = endpoint.judge_settings()
        generate = endpoint.judge
    protocols = {task: judge_protocol_sha256(task, settings, _review_prompt(task, ["<case>"], "<article>"))
                 for task in tasks}
    records = load_prepared_papers(dataset)
    receipt = {
        "states_sha256": state_hashes, "judge_model": model, "judge_settings": settings,
        "judge_protocols": protocols, "tasks": list(tasks),
        "case_cache": str(case_cache), "dataset_sha256": sha256_file(dataset),
    }
    manifest_path = root / "manifest.json"
    if manifest_path.is_file():
        previous = json.loads(manifest_path.read_text())
        if any(previous.get(field) != value for field, value in receipt.items()):
            raise ValueError(f"Review source, model, or settings differ from saved manifest. Choose a fresh directory: {root}")
    for track in {key[1] for key in states}:
        attempted = {
            frozenset(row["pmid"] for row in state["run_rows"])
            for (_, state_track), state in states.items() if state_track == track
        }
        if len(attempted) != 1:
            raise ValueError(f"Attempted paper sets differ for {track}")

    groups = defaultdict(dict)
    requests_by_state = {}
    for key, state in states.items():
        pending = [request for request in state["judge_requests"] if request["task"] in tasks]
        requests_by_state[key] = pending
        for request in pending:
            group = groups[request["pmid"], request["task"]]
            group.setdefault(build_judge_prompt(request), []).append((key, request))
    paper_hashes = {}
    for requests in requests_by_state.values():
        for request in requests:
            pmid = request["pmid"]
            if "request_sha256" in request and request["request_sha256"] != judge_request_sha256(request):
                raise ValueError(f"Stale judge request binding: {request['request_id']}")
            if "rubric_sha256" in request:
                from curatebench_evaluation import judge_rubric_sha256
                if request["rubric_sha256"] != judge_rubric_sha256(request):
                    raise ValueError("Judge rubric changed since evaluation")
            if pmid not in records:
                raise ValueError(f"Missing review paper {pmid} in {dataset}")
            if pmid not in paper_hashes:
                paper_hashes[pmid] = canonical_sha256(records[pmid])
            if "paper_sha256" in request and request["paper_sha256"] != paper_hashes[pmid]:
                raise ValueError(f"Review paper differs from evaluated annotations or text: {pmid}")

    atomic_json(manifest_path, {**receipt, "status": "running", "judged": {}})
    cache = VerdictCache(case_cache)
    rng = Random(42)
    keys = {}
    case_decisions = {}
    batches = []
    for (pmid, task), group in sorted(groups.items()):
        cases = sorted(group)
        rng.shuffle(cases)
        article = sections_to_text(records[pmid]["sections"]) if task == "task2_evidence_support" else ""
        missing_cases = []
        for case in cases:
            case_id = canonical_sha256([protocols[task], pmid, _review_prompt(task, [case], article)])
            keys[pmid, task, case] = case_id
            cached = cache.verdict(case_id, task)
            if cached is None:
                missing_cases.append(case)
            else:
                case_decisions[case_id] = cached
        cases = missing_cases
        for start in range(0, len(cases), 24):
            prompts = cases[start:start + 24]
            batches.append((pmid, task, article, prompts, group))

    def review(batch):
        pmid, task, article, prompts, group = batch
        prompt = _review_prompt(task, prompts, article)
        batch_key = canonical_sha256([protocols[task], prompt])
        folder = root / "batches" / f"{pmid}_{batch_key[:16]}"
        saved = folder / "decision_batch.json"
        if saved.is_file():
            artifact = json.loads(saved.read_text(encoding="utf-8"))
            if (artifact.get("judge_protocol_sha256") != protocols[task] or artifact["judge_model"] != model
                    or artifact["prompt_sha256"] != sha256_text(prompt)
                    or (folder / "prompt.txt").read_text() != prompt):
                raise ValueError(f"Judge model changed for {folder}")
            decisions = _decisions((folder / "raw.txt").read_text(), task, len(prompts))
            if decisions != {int(key): value for key, value in artifact["decisions"].items()}:
                raise ValueError(f"Saved review output differs from the raw response: {folder}")
        else:
            atomic_text(folder / "prompt.txt", prompt)
            raw, generation = generate(prompt, model)
            atomic_text(folder / "raw.txt", raw)
            decisions = _decisions(raw, task, len(prompts))
            atomic_json(saved, {
                "judge_model": model, "judge_protocol_sha256": protocols[task], "pmid": pmid, "task": task,
                "prompt_sha256": sha256_text(prompt), "generation": generation,
                "case_count": len(prompts), "decisions": decisions,
            })
        sources = {index: ("raw.txt", index) for index in decisions}
        # Replay earlier retries, then make at most one new retry per invocation.
        attempt = 1
        while len(decisions) < len(prompts):
            missing = [index for index in range(1, len(prompts) + 1) if index not in decisions]
            retry_prompt = _review_prompt(task, [prompts[index - 1] for index in missing], article)
            prefix = "retry" if attempt == 1 else f"retry_{attempt}"
            retry = folder / f"{prefix}.json"
            raw_name = f"{prefix}_raw.txt"
            is_new = not retry.is_file()
            if is_new:
                atomic_text(folder / f"{prefix}_prompt.txt", retry_prompt)
                raw, generation = generate(retry_prompt, model)
                atomic_text(folder / raw_name, raw)
                recovered = _decisions(raw, task, len(missing))
                atomic_json(retry, {"generation": generation, "decisions": recovered})
            else:
                stored = json.loads(retry.read_text())
                recovered = _decisions((folder / raw_name).read_text(), task, len(missing))
                if (retry_prompt != (folder / f"{prefix}_prompt.txt").read_text()
                        or recovered != {int(k): v for k, v in stored["decisions"].items()}):
                    raise ValueError(f"Saved retry differs from its prompt or raw response: {retry}")
            for index, decision in recovered.items():
                decisions[missing[index - 1]] = decision
                sources[missing[index - 1]] = (raw_name, index)
            if is_new:
                break
            attempt += 1
        print(f"{pmid} {task}: {len(decisions)}/{len(prompts)} unique cases", flush=True)
        result = {}
        for index, decision in decisions.items():
            if not 1 <= index <= len(prompts):
                raise ValueError(f"Invalid saved case index in {folder}")
            case_id = keys[pmid, task, prompts[index - 1]]
            raw_name, raw_index = sources[index]
            raw_path = folder / raw_name
            result[case_id] = cache.verdict(case_id, task, decision, origin={
                "raw_file": str(raw_path), "raw_sha256": sha256_file(raw_path), "case_id": raw_index,
            })
        if require_complete and len(decisions) != len(prompts):
            raise RuntimeError(
                f"Incomplete judge batch for PMID {pmid} after retry. "
                f"Inspect {folder} before resuming with the same settings."
            )
        return result

    # Bound submitted work so a failing provider or bad batch cannot leave a
    # queue of paid requests behind. Already running workers finish and cache.
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            remaining = iter(batches)
            active = {pool.submit(review, batch) for batch in islice(remaining, workers)}
            while active:
                done, active = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    case_decisions.update(future.result())
                active.update(pool.submit(review, batch) for batch in islice(remaining, len(done)))
    except (Exception, KeyboardInterrupt):
        atomic_json(manifest_path, {**receipt, "status": "interrupted", "judged": {}})
        raise

    all_decisions = defaultdict(list)
    case_sources = []
    for (pmid, task), group in sorted(groups.items()):
        for case, sources in group.items():
            case_id = keys[pmid, task, case]
            if case_id in case_decisions:
                for key, request in sources:
                    case_sources.append({"request_sha256": judge_request_sha256(request),
                                         "case_sha256": case_id, "origin": cache.origin(case_id)})
                    all_decisions[key].append({
                        "request_id": request["request_id"],
                        "request_sha256": judge_request_sha256(request), "judge_protocol_sha256": protocols[task],
                        **case_decisions[case_id],
                    })
    summary = {}
    for (cohort, track), state in states.items():
        decisions = all_decisions[cohort, track]
        out = root / cohort / track
        reviewed = apply_judge_decisions(
            state, decisions, requests=requests_by_state[cohort, track], output_dir=out, review_tasks=tasks, judge_protocols=protocols,
        )
        summary[f"{cohort}_{track}"] = reviewed["judge_summary"]
    atomic_text(root / "case_sources.jsonl", "".join(json.dumps(row) + "\n" for row in case_sources))
    atomic_json(manifest_path, {
        **receipt, "case_sources_sha256": sha256_file(root / "case_sources.jsonl"), "status": "completed", "unique_cases": len(keys), "completed_at": utc_now(), "unique_batches": len(batches), "tasks": list(tasks),
        "policy": "Model-blind mixed batches of existing judge prompts with frozen article context for evidence.",
        "states": {f"{cohort}_{track}": str(path) for (cohort, track), path in source_states.items()},
        "judged": summary,
    })
    print(f"Review artifacts: {root}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="20261117_codex_gold8_v12")
    parser.add_argument("--model", default="gpt-6.2-astra")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--tracks", choices=TRACKS, nargs="+", default=TRACKS)
    args = parser.parse_args()
    if Path(args.label).name != args.label or args.label in {"", ".", ".."}:
        parser.error("--label must be a single filename component")
    run_review(args.label, args.model, args.workers, tuple(args.tracks))


if __name__ == "__main__":
    main()
