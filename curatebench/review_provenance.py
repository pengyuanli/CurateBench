"""Verify the inputs and outputs of semantic reviews before reporting scores."""

import csv
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .experiment import sha256_file


def canonical_sha256(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def judge_protocol_sha256(task, backend, transport):
    """Identify the judge settings and rubric independently of the biological case."""
    from .judge_runner import JUDGE_SYSTEM_PROMPT, TASK_JSON_SCHEMAS
    from curatebench_evaluation import build_judge_prompt

    template = dict.fromkeys(("predicted_statement", "predicted_term", "ground_truth_statement",
                              "ground_truth_term", "ontology_id", "gene_statement", "evidence_sentence",
                              "from_paper", "section_type"), "<field>")
    return canonical_sha256([task, backend, transport, JUDGE_SYSTEM_PROMPT,
                             TASK_JSON_SCHEMAS[task], build_judge_prompt({**template, "task": task})])


def evaluation_sha256(state):
    """Bind the scored inputs and review requests, independent of archive location."""
    inputs = {name: state.get(name, []) for name in ("fact_rows", "evidence_rows", "judge_requests")}
    inputs["run_rows"] = [{k: v for k, v in row.items() if k not in ("metadata_file", "parsed_file")}
                          for row in state.get("run_rows", [])]
    inputs["matching"] = matching_policy(state)
    return canonical_sha256(inputs)


def _verify_compact_bundle(directory, state_path, names):
    bundle = directory.parent.parent
    manifest = bundle / "bundle_manifest.json"
    if directory.parent.name != "judged" or not manifest.is_file():
        return False
    label = directory.name
    if state_path.resolve() != (bundle / "evaluation" / label / "evaluation_state.json").resolve():
        return False
    files = {item["path"]: item["sha256"] for item in json.loads(manifest.read_text())["files"]}
    for path in [state_path, *(directory / name for name in names), directory / "judge_summary.json"]:
        rel = path.resolve().relative_to(bundle.resolve()).as_posix()
        if sha256_file(path) != files.get(rel):
            raise ValueError(f"Published review artifact disagrees with the bundle manifest: {path}")
    return True


def verify_review(directory, state, state_path, summary, *, pin=None, tasks=None):
    """Check current receipts or reconstruct a pinned historical review from its decisions."""
    directory, state_path = Path(directory), Path(state_path)
    names = ("fact_level_judged.csv", "evidence_level_judged.csv", "model_summary_judged.csv")
    if "evaluation_sha256" in summary:
        if evaluation_sha256(state) != summary["evaluation_sha256"]:
            raise ValueError(f"Judge decisions belong to a different evaluation: {directory}")
        digests = summary.get("table_sha256", {})
        if not set((*names, "candidate_decisions.jsonl", "decisions.jsonl")) <= set(digests):
            raise ValueError(f"Incomplete judged table hashes: {directory}")
        for name, digest in digests.items():
            if Path(name).name != name or sha256_file(directory / name) != digest:
                raise ValueError(f"Judged table changed: {name}")
        from curatebench_evaluation import _validated_review, load_jsonl

        declared = {k: v for k, v in summary["judge_protocols"].items() if v is not None}
        expected, decisions, _, protocols = _validated_review(
            state, None, load_jsonl(directory / "decisions.jsonl"), summary["tasks"],
            summary.get("allow_legacy_unbound") is True, declared,
        )
        full = len(decisions) == len(expected)
        statuses = [row.get("evaluation_status", "evaluated") for row in state.get("run_rows", [])]
        stage = "judge_adjusted_complete" if full else "judge_adjusted_partial"
        if statuses and all(s in {"pending_annotation", "missing_ground_truth"} for s in statuses):
            stage = "not_evaluated"
        if (summary.get("score_stage") != stage or summary.get("judge_protocols") != protocols
                or summary.get("request_count") != len(expected) or summary.get("unknown_decision_count") != 0
                or summary.get("recognized_decision_count") != len(decisions)):
            raise ValueError(f"Judge summary disagrees with decision coverage: {directory}")
        return
    if _verify_compact_bundle(directory, state_path, names):
        return
    decisions_path = directory / "decisions.jsonl"
    if (not pin or pin.get("sha256") != sha256_file(state_path) or not decisions_path.is_file()
            or pin.get("decisions_sha256") != sha256_file(decisions_path)):
        raise ValueError(f"Unbound historical judge output: {directory}. Reapply verified decisions to this evaluation.")
    from curatebench_evaluation import apply_judge_decisions

    selected = [r for r in state["judge_requests"] if r["task"] in tasks]
    with TemporaryDirectory(prefix="curatebench-verify-review-") as tmp:
        replay = apply_judge_decisions(state, decisions_path, requests=selected, output_dir=tmp,
                                       allow_legacy_unbound=True, review_tasks=tasks)
        for field in ("score_stage", "request_count", "recognized_decision_count", "unknown_decision_count"):
            if replay["judge_summary"][field] != summary.get(field):
                raise ValueError(f"Historical judge coverage changed: {directory}")
        for name in names:
            with (directory / name).open(newline="", encoding="utf-8") as old, (Path(tmp)/name).open(newline="", encoding="utf-8") as new:
                archived = csv.DictReader(old)
                expected = list(archived)
                fields = archived.fieldnames or []
                reproduced = [{k: row.get(k, "") for k in fields} for row in csv.DictReader(new)]
                if expected != reproduced:
                    raise ValueError(f"Historical review replay differs: {directory/name}")


class VerdictCache:
    """Persist the first verified verdict per judge configuration and semantic case."""

    def __init__(self, path):

        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS verdicts (case_key TEXT PRIMARY KEY, verdict TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS origins (case_key TEXT PRIMARY KEY, source TEXT NOT NULL)")

    def origin(self, key):
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            row = db.execute("SELECT source FROM origins WHERE case_key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def verdict(self, key, task, proposed=None, *, origin=None):
        from .judge_runner import validate_judge_payload

        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            if proposed is not None:
                if validate_judge_payload(task, proposed):
                    raise ValueError(f"Invalid proposed verdict for {key}")
                saved = db.execute("INSERT OR IGNORE INTO verdicts VALUES (?, ?)", (key, json.dumps(proposed)))
                if saved.rowcount and origin is not None:
                    db.execute("INSERT INTO origins VALUES (?, ?)", (key, json.dumps(origin)))
            row = db.execute("SELECT verdict FROM verdicts WHERE case_key = ?", (key,)).fetchone()
        if row is None:
            return None
        payload = json.loads(row[0])
        if validate_judge_payload(task, payload):
            raise ValueError(f"Invalid saved verdict for {key}")
        return payload


def matching_policy(state):
    policy = (state.get("summary") or {}).get("scoring_policy", {}).get("matching", "top_one_v1")
    if policy.startswith("one-to-one normalized exact term before LLM judge;"):
        return "top_one_v1"
    return policy


def _portable_state(state, state_path, track):
    """Resolve archived artifacts in memory, leaving the original evaluation intact."""
    bundle = state_path.parent.parent.parent
    index = bundle / "bundle_manifest.json"
    if state_path.parent.parent.name != "evaluation" or not index.is_file():
        return state, None
    if state_path.parent.name != track:
        raise ValueError(f"Bundle evaluation does not match track {track}")
    pins = {item["path"]: item["sha256"] for item in json.loads(index.read_text())["files"]}

    def checked(path):
        name = path.relative_to(bundle).as_posix()
        if (not path.is_file() or not path.resolve().is_relative_to(bundle.resolve())
                or pins.get(name) != sha256_file(path)):
            raise ValueError(f"Missing or changed bundle file: {name}")
        return path

    checked(state_path)
    run = bundle / "inference" / track
    rows = []
    for row in state["run_rows"]:
        pmid = str(row["pmid"])
        if not pmid.isascii() or not pmid.isdigit():
            raise ValueError("Invalid PMID in archived evaluation")
        rows.append({**row, "metadata_file": str(checked(run / "metadata" / f"{pmid}.json")),
                     "parsed_file": str(checked(run / "parsed" / f"{pmid}.json"))})
    return {**state, "run_rows": rows}, checked(run / "manifest.json")


def verify_comparison_inputs(state, state_path, track, papers, source_cache):
    """Return a checked comparison state with paths resolved for portable bundles."""
    from curatebench_evaluation import load_prepared_papers

    manifest_path = Path(state_path).with_name("evaluation_manifest.json")
    expected_test = "B" if track == "B" else "A"
    if any(row.get("test") != expected_test for row in state["run_rows"]):
        raise ValueError(f"{track} evaluation must have test={expected_test}: {state_path}")
    if not manifest_path.is_file():
        if matching_policy(state) == "exact_first_all_pairs_v2":
            raise ValueError(f"Missing evaluation manifest: {manifest_path}")
        return state
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("evaluation_state_sha256") and manifest["evaluation_state_sha256"] != sha256_file(state_path):
        raise ValueError(f"Saved evaluation state differs from its manifest: {state_path}")
    source = manifest["source"]
    if any(row["run_id"] != source["run_id"] for row in state["run_rows"]):
        raise ValueError(f"Evaluation state and run manifest disagree: {state_path}")
    state, bundled_manifest = _portable_state(state, Path(state_path), track)
    run_path = bundled_manifest or Path(source["run_manifest"])
    if not run_path.is_file() and state_path.parent.parent.name == "evaluation":
        bundled = state_path.parent.parent.parent / "inference" / state_path.parent.name / "manifest.json"
        if bundled.is_file():
            run_path = bundled
    if run_path.is_file():
        if sha256_file(run_path) != source["run_manifest_sha256"]:
            raise ValueError(f"Run manifest changed: {run_path}")
        run = json.loads(run_path.read_text())
        actual = run.get("experiment_track") or ("B" if run.get("test") == "B" else "A1")
        if actual != track:
            raise ValueError(f"Expected track {track}, found {actual}: {run_path}")
    elif not state.get("judge_requests") or any(r.get("experiment_track") != track for r in state["judge_requests"]):
        raise ValueError(f"Cannot verify extraction track: {state_path}")
    gt = Path(source["ground_truth"])
    if not gt.is_file():
        raise ValueError(f"Evaluation reference dataset is unavailable: {gt}")
    if gt not in source_cache:
        source_cache[gt] = sha256_file(gt), load_prepared_papers(gt)
    digest, source_papers = source_cache[gt]
    if digest != source["ground_truth_sha256"]:
        raise ValueError(f"Evaluation reference dataset changed: {gt}")
    for row in state["run_rows"]:
        pmid = str(row["pmid"])
        if row.get("evaluation_status", "evaluated") == "evaluated" and (
                pmid not in source_papers or source_papers[pmid] != papers.get(pmid)):
            raise ValueError(f"Prepared paper or annotations differ for PMID {pmid}")
    return state
