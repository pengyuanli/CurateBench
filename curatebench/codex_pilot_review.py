"""Run shared, model-blind semantic review on saved extraction outputs."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random

from curatebench_evaluation import apply_judge_decisions, build_judge_prompt, load_prepared_papers

from .codex_pilot import BASELINE, DATASET, TRACKS, _codex_extract
from .experiment import atomic_json, atomic_text, sha256_text, utc_now
from .hf_inference import parse_json_response
from .judge_runner import JUDGE_SYSTEM_PROMPT, SUPPORTED_TASKS, validate_judge_payload
from .prompts import sections_to_text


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
    found, duplicate = {}, set()
    for row in parsed:
        if not isinstance(row, dict) or type(row.get("case_id")) is not int:
            continue
        index = row["case_id"]
        if not 1 <= index <= size:
            continue
        payload = {key: value for key, value in row.items() if key != "case_id"}
        if index in found:
            duplicate.add(index)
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


def review_states(source_states, dataset, root, model, workers, *, tasks=SUPPORTED_TASKS):
    """Review matching paper sets from any number of extractors under one rubric."""
    if not source_states or not tasks or set(tasks) - set(SUPPORTED_TASKS):
        raise ValueError("Choose saved evaluations and supported review tasks")
    states = {key: json.loads(path.read_text(encoding="utf-8")) for key, path in source_states.items()}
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
            group.setdefault(build_judge_prompt(request), []).append((key, request["request_id"]))
    records = load_prepared_papers(dataset)
    rng = Random(42)
    batches = []
    for (pmid, task), group in sorted(groups.items()):
        cases = sorted(group)
        rng.shuffle(cases)
        article = sections_to_text(records[pmid]["sections"]) if task == "task2_evidence_support" else ""
        for start in range(0, len(cases), 24):
            prompts = cases[start:start + 24]
            batches.append((pmid, task, article, prompts, group))

    def review(batch):
        pmid, task, article, prompts, group = batch
        prompt = _review_prompt(task, prompts, article)
        folder = root / "batches" / f"{pmid}_{sha256_text(prompt)[:16]}"
        saved = folder / "decision_batch.json"
        if saved.is_file():
            artifact = json.loads(saved.read_text(encoding="utf-8"))
            if artifact["judge_model"] != model:
                raise ValueError(f"Judge model changed for {folder}")
            decisions = {int(key): value for key, value in artifact["decisions"].items()}
        else:
            atomic_text(folder / "prompt.txt", prompt)
            raw, generation = _codex_extract(prompt, model)
            atomic_text(folder / "raw.txt", raw)
            decisions = _decisions(raw, task, len(prompts))
            atomic_json(saved, {
                "judge_model": model, "pmid": pmid, "task": task,
                "prompt_sha256": sha256_text(prompt), "generation": generation,
                "case_count": len(prompts), "decisions": decisions,
            })
        # Retry only cases with no valid response and preserve the original batch.
        missing = [index for index in range(1, len(prompts) + 1) if index not in decisions]
        if missing:
            retry_prompt = _review_prompt(task, [prompts[index - 1] for index in missing], article)
            retry = folder / "retry.json"
            if retry.is_file():
                recovered = json.loads(retry.read_text(encoding="utf-8"))["decisions"]
            else:
                atomic_text(folder / "retry_prompt.txt", retry_prompt)
                raw, generation = _codex_extract(retry_prompt, model)
                atomic_text(folder / "retry_raw.txt", raw)
                recovered = _decisions(raw, task, len(missing))
                atomic_json(retry, {"generation": generation, "decisions": recovered})
            decisions.update({missing[int(index) - 1]: decision for index, decision in recovered.items()})
        print(f"{pmid} {task}: {len(decisions)}/{len(prompts)} unique cases", flush=True)
        return [
            (key, {"request_id": request_id, **decision})
            for index, decision in decisions.items()
            for key, request_id in group[prompts[index - 1]]
        ]

    all_decisions = defaultdict(list)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for decisions in pool.map(review, batches):
            for key, decision in decisions:
                all_decisions[key].append(decision)
    summary = {}
    for (cohort, track), state in states.items():
        decisions = all_decisions[cohort, track]
        out = root / cohort / track
        atomic_text(out / "decisions.jsonl", "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in decisions))
        reviewed = apply_judge_decisions(
            state, decisions, requests=requests_by_state[cohort, track], output_dir=out,
        )
        summary[f"{cohort}_{track}"] = reviewed["judge_summary"]
    atomic_json(root / "manifest.json", {
        "judge_model": model, "completed_at": utc_now(), "unique_batches": len(batches), "tasks": list(tasks),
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
