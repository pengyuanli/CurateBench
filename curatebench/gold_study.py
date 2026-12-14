"""Reproducible Task 1 study. Preview by default. All paid traffic uses one budget ledger."""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from threading import Lock

from curatebench_evaluation import evaluate_tracked_run, load_prepared_papers
from . import sail_inference as sail
from .codex_pilot import TRACKS, ReplayBackend, run_track
from .codex_pilot_review import review_states
from .compare_models import compare_models
from .experiment import atomic_json, atomic_text, sha256_file, sha256_text, utc_now
from .export_subset import _selection_pmids, export_subset
from .hf_inference import validate_target_scope
from .sail_budget import Budget, MAX_USD, Pause
from .sail_judge import SailJudgeEndpoint
from .workbench_data import WorkbenchData

ROOT = Path("outputs/studies/gold_20261214")
INPUT = Path("outputs/benchmark_inputs/gold_20261214")
EVAL = Path("outputs/evaluation")
GOLD = Path("data/prepared/gold.json")
PREPARED = Path("data/prepared/papers.jsonl")
DATA = INPUT / "gold.jsonl"
PRIOR = EVAL / "task1_gold24_exact_v2_20261213/run_plan.json"
CAP = 4096
JUDGE = "deepseek-ai/DeepSeek-V4-Flash-0731"
MODELS = {
    "glmflash": "zai-org/GLM-5.3-Flash",
    "deepseek": "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    "glm": "zai-org/GLM-5.3",
    "gemma": "google/gemma-4-31B-it",
    "kimi": "moonshotai/Kimi-K3.1-Pro",
    "inkling": "thinkingmachines/Inkling-2-Mini",
    "qwen36": "Qwen/Qwen3.6-35B-A3B",
    "gemma4bit": "nvidia/Gemma-4-31B-IT-NVFP4",
    "kimik3": "moonshotai/Kimi-K3",
}
PILOT = ("glmflash", "deepseek")
FACT = "task1_fact_equivalence"


def read(path):
    return Path(path).read_text(encoding="utf-8")


def load(path):
    return json.loads(read(path))


def freeze(path, obj):
    if path.exists():
        if load(path) != obj:
            raise Pause(f"Study input changed: {path}")
    else:
        atomic_json(path, obj)


def prepare():
    ids = _selection_pmids(GOLD)
    export_subset(dataset=PREPARED, selection=GOLD, output=DATA)
    papers = load_prepared_papers(DATA)
    if len(ids) != 468 or set(ids) != papers.keys():
        raise Pause("Expected all 468 frozen Gold papers")
    for rec in papers.values():
        validate_target_scope(rec)
        if not rec["facts"] or rec["target_gene_source"] not in ("title_abstract", "ground_truth_fallback"):
            raise Pause("Unexpected missing reference or target source")
    previous = load_prepared_papers(load(PRIOR)["dataset"])
    if len(previous) != 24 or any(papers.get(k) != v for k,v in previous.items()):
        raise Pause("Gold24 differs from the current snapshot")
    ids.sort(key=lambda i: sha256_text("curatebench-gold-20261214:" + i))
    main = [i for i in ids if papers[i]["target_gene_source"] == "title_abstract"]
    sensitivity = [i for i in ids if i not in main]
    pilot = next(i for i in main if len(papers[i]["target_genes"]) == 2 and i not in previous)
    freeze(INPUT / "pilot.json", [pilot])
    freeze(INPUT / "main.json", main)
    freeze(INPUT / "sensitivity.json", sensitivity)
    freeze(INPUT / "anchor.json", [i for i in main if i in previous])
    freeze(INPUT / "snapshot.json", {
        "dataset_sha256": sha256_file(DATA), "gold_sha256": sha256_file(GOLD),
        "prompt_version": sail.VERSION, "completion_cap": CAP, "models": MODELS, "judge": JUDGE,
        "primary": len(main), "answer_derived_hints": len(sensitivity), "pilot": pilot,
        "extraction_calls_per_model": sum(2 + len(r["target_genes"]) for r in papers.values()),
    })
    return papers


def label(cohort, alias):
    return f"gold26_{cohort}_{alias}_c{CAP}"


def backend(budget, alias, cohort, track, papers, ids):
    model = MODELS[alias]
    flex = alias == "qwen36"
    tier = "flex" if flex else "asap"
    lock = Lock()
    results = None

    def generate(prompt, requested):
        nonlocal results
        if requested != model:
            raise Pause("Unexpected model")
        if not flex:
            return sail._extract(prompt, model, api_key="", tier=tier, reasoning_effort="minimal",
                                 max_completion_tokens=CAP, request=budget.request)
        with lock:
            if results is None:
                results = sail._flex_results(track, model, label(cohort, alias), ids, papers, "", "minimal",
                                             max_completion_tokens=CAP, request=budget.request)
            return results[sha256_text(prompt)]

    settings = {"max_new_tokens": CAP, **sail._decoding_settings(model), "top_k": None, "seed": None,
                "reasoning_effort": "minimal", "service_tier": tier}
    endpoint = "batches" if flex else "chat/completions"
    return ReplayBackend("Sail Research", "Sail", generate, settings,
                         "Task 1 frozen system and user messages via " + endpoint,
                         {"api_endpoint": sail.BASE_URL + "/" + endpoint})


def extract(budget, alias, cohort, track, papers, workers):
    selection = INPUT / (cohort + ".json")
    ids = _selection_pmids(selection)
    name = label(cohort, alias)
    run_id = name + "_" + track.lower()
    directory = EVAL / run_id
    run = Path("outputs/inference/Sail/runs") / run_id
    if budget.stopped.is_set():
        raise Pause("Another worker stopped")
    try:
        run_track(track, MODELS[alias], name, workers, backend=backend(budget, alias, cohort, track, papers, ids),
                  dataset=DATA, selection=selection)
        if not (directory / "evaluation_state.json").is_file():
            evaluate_tracked_run(run, DATA, directory)
        state = load(directory / "evaluation_state.json")
        rows = state["run_rows"]
        if sorted(r["pmid"] for r in rows) != sorted(ids):
            raise Pause("Missing extraction attempts")
        return str(directory)
    except BaseException:
        budget.stopped.set()
        raise


def config(cohort, aliases, folder):
    return {"selection": str(INPUT / (cohort + ".json")),
            "review_directory": str(folder / "reviews" / cohort),
            "evaluations": {t: {a: str(EVAL / (label(cohort,a) + "_" + t.lower())) for a in aliases}
                            for t in TRACKS}}


def plan_for(aliases, cohorts):
    return {"dataset": str(DATA), "models": {a: {"id": MODELS[a], "label": MODELS[a].split("/")[-1],
            "completion_cap": CAP} for a in aliases}, "cohorts": cohorts, "pooled_tracks": list(TRACKS),
            "score_gene_discovery": True}


def judge(budget, cfg, dataset, workers):
    states = {(a,t): Path(p) / "evaluation_state.json"
              for t,models in cfg["evaluations"].items() for a,p in models.items()}
    root = Path(cfg["review_directory"])
    receipt = root / "manifest.json"
    if not receipt.exists() or load(receipt).get("status") != "completed":
        review_states(states, dataset, root, JUDGE, workers, tasks=(FACT,),
                      case_cache=ROOT / "judge.sqlite3", endpoint=SailJudgeEndpoint(JUDGE, budget.judge),
                      require_complete=True)
    review = load(receipt)
    if (review.get("judge_model") != JUDGE or review.get("status") != "completed"
            or set(review["judged"]) != {a+"_"+t for a,t in states}
            or any(s["score_stage"] != "judge_adjusted_complete" or s["unknown_decision_count"]
                   for s in review["judged"].values())):
        raise Pause("Incomplete review")


def verify_ui(folder, plan, sample_only=False):
    catalog = WorkbenchData(Path.cwd())
    if catalog.warnings:
        raise Pause(str(catalog.warnings))
    with (folder / "per_paper.csv").open() as f:
        rows = [r for r in csv.DictReader(f) if r["stage"] == "fact_reviewed"]
    expected = sum(len(_selection_pmids(Path(c["selection"]))) * sum(len(m) for m in c["evaluations"].values())
                   for c in plan["cohorts"].values())
    if not rows or len(rows) != expected:
        raise Pause(f"Expected {expected} reviewed results, received {len(rows)}")
    checked = set()
    for row in rows:
        pmid = row["pmid"]
        runs = [r for r in catalog.runs(pmid) if r["run_id"] == row["run_id"]
                and r["policy"] == "exact_first_all_pairs_v2" and r["has_review"]]
        if len(runs) != 1:
            raise Pause(f"Expected one reviewed result in the workbench for {row['run_id']} and {pmid}")
        if sample_only and row["run_id"] in checked:
            continue
        detail = catalog.detail(pmid, runs[0]["id"])
        if (detail["fact_review"]["remaining"] or detail["track"] != row["track"]
                or any(detail["metrics"][k] != int(row[k]) for k in ("TP","FP","FN"))):
            raise Pause("Workbench and comparison table disagree")
        checked.add(row["run_id"])
    status = {"paper_count": len(catalog.papers()), "reviewed_rows": len(rows),
              "detail_runs": len(checked), "checked_at": utc_now()}
    atomic_json(folder / "ui_check.json", status)
    print("Workbench check", status, flush=True)


def publish(folder, plan, *, sample_only=False):
    pending = folder / "pending_plan.json"
    atomic_json(pending, plan)
    receipt = compare_models(pending, folder)
    if any(c["missing_models"] or len(c.get("common_pmids", [])) != c["selected_papers"]
           for c in receipt["coverage"].values()):
        raise Pause("Incomplete comparison")
    destination = folder / "run_plan.json"
    receipt["plan"] = str(destination)
    atomic_json(folder / "comparison_manifest.json", receipt)
    pending.replace(destination)
    verify_ui(folder,plan,sample_only)


def pilot(budget, papers):
    folder = EVAL / "task1_gold26_pilot"
    cfg = config("pilot", PILOT, folder)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(extract,budget,a,"pilot",t,papers,1) for t in TRACKS for a in PILOT]
        for job in jobs:
            job.result()
    plan = plan_for(PILOT, {"pilot": cfg})
    compare_models_without_review(folder, plan)
    judge(budget,cfg,DATA,2)
    publish(folder,plan)
    if not all(any(r["content_evaluable"] for r in load(Path(p) / "evaluation_state.json")["run_rows"])
               for models in cfg["evaluations"].values() for p in models.values()):
        raise Pause("Inspect pilot format failures before expanding the study")
    atomic_json(ROOT/"pilot_ok.json", {"at":utc_now(),"receipt":sha256_file(folder/"comparison_manifest.json")})


def compare_models_without_review(folder, plan):
    staging = folder / "exact"
    plan = {**plan, "cohorts": {key: {**cfg,"review_directory": str(staging/"unreviewed")}
                                 for key,cfg in plan["cohorts"].items()}}
    atomic_json(staging / "inputs.json",plan)
    compare_models(staging/"inputs.json",staging)


# Stages are disjoint in PMID within each panel. First finish the established
# foreground models. Slow Flex and additional models cannot block their reports.
PANELS = {
    "core": (*PILOT, "glm", "gemma", "kimi"),
    "extension": ("inkling", "gemma4bit"),
    "flex": ("qwen36",),
    "kimi3": ("kimik3",),
}
LEGACY = EVAL / "task1_gold24_reviewed_v2_20261214"
PILOT_DIR = EVAL / "task1_gold26_pilot"


def blocks():
    main = load(INPUT/"main.json")
    pilot_ids = load(INPUT/"pilot.json")
    anchors = load(INPUT/"anchor.json")
    rest = [i for i in main if i not in pilot_ids + anchors]
    # Keep the completed pilot and screen intact. The order of all PMIDs is
    # unchanged, including the 24 historical papers immediately after them.
    primary = {"pilot": pilot_ids, "screen": rest[:3]}
    for prefix, items in (("anchor", anchors), ("part", rest[3:])):
        for start in range(0, len(items), 4):
            primary[f"{prefix}{start // 4 + 1:02}"] = items[start:start + 4]
    extra = load(INPUT/"sensitivity.json")
    groups = {"primary": primary, "sensitivity": {"answer01":extra[:14], "answer02":extra[14:]}}
    all_ids = [i for group in groups.values() for items in group.values() for i in items]
    if sorted(all_ids) != sorted(_selection_pmids(GOLD)) or set(main).intersection(extra):
        raise Pause("Study split does not cover the frozen selection")
    for group in groups.values():
        for cohort, items in group.items():
            freeze(INPUT/(cohort + ".json"), items)
    return groups


def progress(status, **fields):
    data = dict(timestamp=utc_now(), pid=os.getpid(), status=status, **fields)
    atomic_json(ROOT/"status.json", data)
    print(data, flush=True)


def quality_gate(cfg, preceding=()):
    for track, models in cfg["evaluations"].items():
        for alias, path in models.items():
            rows = load(Path(path)/"evaluation_state.json")["run_rows"]
            # Apply the same systemic failure check across short blocks.
            for previous in reversed(preceding):
                if len(rows) >= 12:
                    break
                earlier = previous["evaluations"][track][alias]
                rows = load(Path(earlier)/"evaluation_state.json")["run_rows"] + rows
            usable = sum(r["content_evaluable"] for r in rows)
            if len(rows) >= 10 and usable * 10 < len(rows):
                raise Pause(f"Inspect {alias} {track}: only {usable}/{len(rows)} usable outputs")


def ready(folder):
    marker = folder/"verified.json"
    if not marker.is_file():
        return False
    for name, digest in load(marker).items():
        if sha256_file(folder/name) != digest:
            raise Pause(f"Completed comparison changed: {folder/name}")
    return True


def seal(folder, title):
    from .study_summary import write_summary
    write_summary(folder, folder/"README.md", title=title)
    tables = load(folder/"comparison_manifest.json")["published_tables"]
    freeze(folder/"verified.json", {**tables, **{k:sha256_file(folder/k) for k in
           ("comparison_manifest.json", "run_plan.json", "README.md", "ui_check.json")}})
    update_index()


def update_index():
    """Provide a single stable entry point for finished work without publishing live data."""
    from os.path import relpath
    rows = []
    for marker in EVAL.glob("task1_gold*/verified.json"):
        folder = marker.parent
        summary = folder/"README.md"
        if not summary.is_file() or sha256_file(summary) != load(marker).get("README.md"):
            continue
        heading, counts = read(summary).splitlines()[::2][:2]
        extra = folder/"completion_limits.md"
        links = f"[{heading.removeprefix('# ')}]({relpath(summary, ROOT)})"
        if extra.exists():
            links += f" · [Token limits]({relpath(extra, ROOT)})"
        rows.append((marker.stat().st_mtime_ns, links + "  \n" + counts))
    atomic_text(ROOT/"README.md", "\n\n".join([
        "# Task 1 · Gold study",
        "Verified comparisons appear here, newest first. Each report includes the exact and reviewed scores. "
        "The same paper can appear in both a block and a cumulative report. Use one report at a time.",
        "The primary set uses title and abstract hints. The sensitivity set uses hints from reference annotations. "
        "The judge evaluates fact equivalence only. DeepSeek V4 Flash and the V4.1 extractor belong to the same family.",
        *[line for _, line in sorted(rows, reverse=True)]]) + "\n")


def legacy(budget):
    if ready(LEGACY):
        return
    plan = load(PRIOR)
    # Keep all historical exact and v1 files immutable.
    for cohort, cfg in plan["cohorts"].items():
        cfg.pop("review_locations", None)
        cfg["review_directory"] = str(LEGACY/"reviews"/cohort)
    progress("checking", study="gold24", papers=24)
    compare_models_without_review(LEGACY, plan)
    for name in ("scores.csv", "per_paper.csv"):
        from collections import Counter
        def rows(path):
            with path.open() as f:
                return Counter(tuple(sorted(r.items())) for r in csv.DictReader(f) if r["stage"] == "exact")
        if rows(PRIOR.parent/name) != rows(LEGACY/"exact"/name):
            raise Pause("Historical exact scores changed")
    for cohort, cfg in plan["cohorts"].items():
        progress("judging", study="gold24", cohort=cohort)
        judge(budget,cfg,plan["dataset"],6)
    publish(LEGACY,plan)
    seal(LEGACY, "Task 1 · Gold24 · Eight extractors under the current matching policy")
    progress("verified", study="gold24", report=str(LEGACY/"README.md"))


def run_group(budget, papers, panel, cohort, aliases, cfg, folder):
    if ready(folder):
        return
    n = len(load(Path(cfg["selection"])))
    progress("extracting", panel=panel, cohort=cohort, papers=n, models=list(aliases))
    # The two original pilot runs are replayed by run_track with no new API calls.
    # A separate model and track each have unique immutable output directories.
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [(a, t) for t in ("A2", "B", "A1") for a in aliases]
        # Give the slowest model a head start without raising concurrency.
        jobs.sort(key=lambda pair: pair[0] != "glmflash")
        futures = [pool.submit(extract,budget,a,cohort,t,papers,1 if n == 1 or a == "qwen36" else 2)
                   for a, t in jobs]
        try:
            for request in as_completed(futures):
                request.result()
        except BaseException:
            budget.stopped.set()
            for request in futures:
                request.cancel()
            raise
    plan = plan_for(aliases, {cohort:cfg})
    compare_models_without_review(folder, plan)
    progress("judging", panel=panel, cohort=cohort, papers=n)
    judge(budget,cfg,DATA,6)
    publish(folder,plan,sample_only=n>4)
    seal(folder, f"Task 1 · {panel} · {cohort}")
    progress("verified", panel=panel, cohort=cohort, report=str(folder/"README.md"))


def checkpoint(name, aliases, groups):
    folder = EVAL / ("task1_gold26_" + name)
    if not ready(folder):
        progress("reporting", study=name)
        publish(folder,plan_for(aliases,groups),sample_only=True)
        seal(folder, "Task 1 · " + name.replace("_", " "))
    progress("verified", study=name, report=str(folder/"README.md"))
    return folder


CORE_CHECKPOINTS = range(4, 441, 4)
BLOCK_BUFFER = 60 * 60
SEND_BUFFER = 20 * 60


def full(budget, papers, groups, *, through_core=None, finish_by=None):
    if through_core is not None and through_core not in CORE_CHECKPOINTS:
        raise ValueError("Choose a primary core checkpoint")
    if finish_by is not None and through_core is None:
        raise ValueError("A timed session requires a primary paper limit")
    if not (ROOT/"pilot_ok.json").is_file():
        raise Pause("Confirm the pilot before starting the study")
    if load(ROOT/"pilot_ok.json")["receipt"] != sha256_file(PILOT_DIR/"comparison_manifest.json"):
        raise Pause("Pilot comparison changed")
    if not ready(PILOT_DIR):
        verify_ui(PILOT_DIR, load(PILOT_DIR/"run_plan.json"))
        seal(PILOT_DIR,"Task 1 · One-paper workflow check")
    # Test the other core models on the same pilot while judging saved
    # predictions. Both parts share one ledger and a cumulative $5 ceiling.
    # A later run resumes prior progress without lowering an already-used cap.
    first_gate = ROOT/"anchor_review_ok.json"
    if not first_gate.exists():
        if finish_by is not None and time.time() >= finish_by - BLOCK_BUFFER:
            raise Pause("Insufficient time for the initial checks")
        original_limit = budget.limit
        budget.limit = min(5, budget.limit)
        with ThreadPoolExecutor(max_workers=4) as pool:
            additional = [a for a in PANELS["core"] if a not in PILOT]
            probes = [pool.submit(extract, budget, a, "pilot", t, papers, 1)
                      for t in TRACKS for a in additional]
            try:
                legacy(budget)
                for job in as_completed(probes):
                    job.result()
            except BaseException:
                budget.stopped.set()
                for job in probes:
                    job.cancel()
                raise
        for a in additional:
            if not any(load(EVAL/(label("pilot",a)+"_"+t.lower())/"evaluation_state.json")
                       ["run_rows"][0]["content_evaluable"] for t in TRACKS):
                raise Pause(f"Check the pilot outputs for {a} before expansion")
        freeze(first_gate, {"legacy_sha256": sha256_file(LEGACY/"verified.json")})
        budget.limit = original_limit
        budget.refresh()
    if not ready(LEGACY) or load(first_gate)["legacy_sha256"] != sha256_file(LEGACY/"verified.json"):
        raise Pause("Gold24 v2 report changed")
    for panel, aliases in PANELS.items():
        for source, group in groups.items():
            current = {}
            count = 0
            latest = None
            group_size = sum(map(len, group.values()))
            for cohort, ids in group.items():
                folder = EVAL/f"task1_gold26_{panel}_{cohort}"
                if finish_by is not None and time.time() >= finish_by - BLOCK_BUFFER and not ready(folder):
                    if not current or count not in CORE_CHECKPOINTS:
                        raise Pause("Not enough time to start another block")
                    return latest or checkpoint(f"{panel}_{source}_{count}", aliases, current)
                cfg = config(cohort,aliases,folder)
                run_group(budget,papers,panel,cohort,aliases,cfg,folder)
                quality_gate(cfg, list(current.values()))
                current[cohort] = cfg
                count += len(ids)
                latest = None
                if count == 4:
                    for a in aliases:
                        rows = [r for c in current.values() for t in TRACKS for r in
                                load(Path(c["evaluations"][t][a])/"evaluation_state.json")["run_rows"]]
                        if not any(r["content_evaluable"] for r in rows):
                            raise Pause(f"No usable response for {a} in the first four papers")
                if count == group_size or (
                        count in CORE_CHECKPOINTS and (count <= 40 or count % 20 == 0 or count == through_core)):
                    latest = checkpoint(f"{panel}_{source}_{count}",aliases,current)
                    if count == 28 and source == "primary" and panel == "core":
                        from .study_summary import write_cap_comparison
                        write_cap_comparison(LEGACY, latest, latest/"completion_limits.md")
                        update_index()
                    if panel == "core" and source == "primary" and count == through_core:
                        return latest
        # Each comparison below has all matched models on exactly the same inputs.
        if panel != "core":
            for source, group in groups.items():
                joined = {}
                selected = []
                for name, members in PANELS.items():
                    selected.extend(members)
                    for cohort in group:
                        cfg = config(cohort,members,EVAL/f"task1_gold26_{name}_{cohort}")
                        combined = joined.setdefault(cohort, dict(selection=cfg["selection"], review_directory="",
                                                                  evaluations={}, review_locations={}))
                        for t, runs in cfg["evaluations"].items():
                            combined["evaluations"].setdefault(t,{}).update(runs)
                            combined["review_locations"].setdefault(t,{}).update(
                                {a:cfg["review_directory"] for a in runs})
                    if name == panel:
                        break
                checkpoint(f"matched_{len(selected)}_{source}",selected,joined)


def finish_timestamp(value):
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise argparse.ArgumentTypeError("Include a UTC offset such as -05:00")
    return moment.timestamp()


def session_progress():
    """Read local receipts only. One A2 paper can contribute several calls."""
    markers = EVAL.glob("task1_gold26_core_primary_*/verified.json")
    finished = max((int(path.parent.name.split("_")[-1]) for path in markers
                    if path.parent.name.split("_")[-1].isdigit()), default=0)
    info = {"verified_core_papers": finished}
    if finished:
        info["latest_report"] = str(EVAL/f"task1_gold26_core_primary_{finished}"/"README.md")
    if not (ROOT/"status.json").exists():
        return info
    state = load(ROOT/"status.json")
    if state.get("status") == "paused":
        state = state.get("previous", {})
    cohort = state.get("cohort", "")
    if state.get("panel") != "core" or not cohort.isalnum() or not DATA.is_file():
        return info
    ids = _selection_pmids(INPUT/f"{cohort}.json")
    papers = load_prepared_papers(DATA)
    saved = 0
    for alias in PANELS["core"]:
        for track in TRACKS:
            run = Path("outputs/inference/Sail/runs")/(label(cohort, alias)+"_"+track.lower())
            if track == "A2":
                saved += sum(1 for path in run.glob("calls/*/*/metadata.json")
                             if path.parent.parent.name in ids)
            else:
                saved += sum((run/"metadata"/f"{i}.json").is_file() for i in ids)
    expected = len(PANELS["core"]) * sum(2 + len(papers[i]["target_genes"]) for i in ids)
    info.update(block=cohort, block_pmids=ids, saved_extractions=saved, expected_extractions=expected)
    return info


def main():
    import fcntl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage",choices=("pilot","legacy","full"),default="pilot")
    parser.add_argument("--through-core", type=int,
                        help="Stop at a cumulative primary paper count (4–440, multiples of 4)")
    parser.add_argument("--finish-by", type=finish_timestamp, metavar="ISO_TIMESTAMP",
                        help="Local finish target with UTC offset. Reserve one hour before starting a new block.")
    parser.add_argument("--spend-limit", type=float, default=MAX_USD,
                        help="Cumulative study guard in USD, including earlier sessions")
    parser.add_argument("--execute",action="store_true")
    parser.add_argument("--status", action="store_true", help="Show local progress without network access")
    args = parser.parse_args()
    if args.through_core is not None and args.stage != "full":
        parser.error("--through-core applies only to --stage full")
    if args.through_core is not None and args.through_core not in CORE_CHECKPOINTS:
        parser.error("--through-core must be a multiple of four between 4 and 440")
    if args.finish_by is not None and (not args.through_core or args.finish_by <= time.time() + SEND_BUFFER):
        parser.error("--finish-by requires --through-core and more than 20 minutes remaining")
    if not 0 < args.spend_limit <= MAX_USD:
        parser.error(f"--spend-limit must be positive and at most {MAX_USD}")
    if args.status:
        print(json.dumps(session_progress(), indent=2))
        for name in ("session.json", "status.json", "usage.json"):
            if (ROOT/name).exists():
                print(read(ROOT/name))
        print("Stop requested:", (ROOT/"STOP").exists())
        print("Reports:", ROOT/"README.md")
        return
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT/"lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        papers = prepare()
        groups = blocks()
        session = {"started_at": utc_now(), "stage": args.stage, "through_core": args.through_core,
                   "spend_limit_usd": min(args.spend_limit, {"pilot":1, "legacy":5, "full":MAX_USD}[args.stage])}
        if args.finish_by is not None:
            for key, offset in (("last_block_start", BLOCK_BUFFER), ("last_submission", SEND_BUFFER),
                                ("finish_target", 0)):
                session[key] = datetime.fromtimestamp(args.finish_by - offset).astimezone().isoformat()
        print(session, flush=True)
        if not args.execute:
            return
        if (ROOT/"STOP").exists():
            raise Pause("Study is paused")
        atomic_json(ROOT/"session.json", session)
        progress("starting", stage=args.stage)
        budget = None
        try:
            budget = Budget(ROOT, sail._sail_api_key(), session["spend_limit_usd"],
                            retry_chat=args.finish_by is not None,
                            send_until=args.finish_by - SEND_BUFFER if args.finish_by is not None else None)
            destination = None
            if args.stage == "pilot":
                pilot(budget,papers)
            elif args.stage == "legacy":
                legacy(budget)
            else:
                destination = full(budget,papers,groups,through_core=args.through_core,finish_by=args.finish_by)
            budget.refresh()
            if destination is not None:
                finished = int(destination.name.rsplit("_", 1)[-1])
                progress("checkpoint_complete", stage=args.stage, through_core=finished,
                         stop_reason="paper limit" if finished == args.through_core else "time buffer",
                         report=str(destination/"README.md"))
            else:
                progress("completed", stage=args.stage)
        except BaseException as error:
            last = load(ROOT/"status.json")
            reason = str(error)[:240] if isinstance(error, Pause) else "Check the local run log."
            if budget and budget.first_pause and reason in ("Stop requested", "Another worker stopped"):
                reason = budget.first_pause
            progress("paused", stage=args.stage, previous=last, error=type(error).__name__,
                     reason=reason)
            raise
        finally:
            if budget:
                budget.report()
                budget.db.close()


if __name__ == "__main__":
    main()
