"""Local, one-paper Workbench jobs using the benchmark's ordinary pipeline artifacts."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from uuid import uuid4

from curatebench_evaluation import evaluate_tracked_run, load_prepared_papers

from .chat_endpoint import load_endpoint
from .codex_pilot import TRACKS, run_track
from .codex_pilot_review import review_states
from .experiment import atomic_json, atomic_text, sha256_file, utc_now
from .hf_inference import validate_target_scope
from .review_provenance import canonical_sha256
from .sail_inference import DEFAULT_MODEL, MAX_COMPLETION_TOKENS, _sail_api_key

MODELS = {
    "sail": (
        DEFAULT_MODEL, "deepseek-ai/DeepSeek-V4.1-Flash-1017", "zai-org/GLM-5.3",
        "moonshotai/Kimi-K3.1-Pro", "google/gemma-4-31B-it", "Qwen/Qwen3.6-35B-A3B",
    ),
    "codex": ("gpt-6.2-sol",),
}
JUDGE_MODEL = "gpt-6.2-astra"
OUTPUT_LIMITS = (1536, 2048, 4096)
_ACTIVE = {"queued", "running"}


class JobError(ValueError):
    """A message suitable for displaying to the reviewer."""


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _connections(root):
    """Resolve model IDs server-side. An explicit connection owns both roles."""
    endpoint = load_endpoint(root)
    if endpoint is not None:
        return dict.fromkeys(endpoint.models, "chat"), endpoint.judge_model, endpoint.identity
    routes = {}
    if _sail_api_key(root):
        routes.update(dict.fromkeys(MODELS["sail"], "sail"))
    if shutil.which("codex"):
        routes.update(dict.fromkeys(MODELS["codex"], "codex"))
    return routes, JUDGE_MODEL if "codex" in routes.values() else None, None


def _options(routes, judge, identity):
    return {
        "models": [{"id": name, "limit": route != "codex"} for name, route in routes.items()],
        "output_limits": list(OUTPUT_LIMITS),
        "judge": judge,
        "revision": canonical_sha256([routes, judge, identity]),
    }


def model_options(root):
    try:
        return _options(*_connections(root))
    except (ValueError, OSError):
        # Reading papers and offline rescoring must still work with an incomplete .env.
        return {"models": [], "judge": None, "error": "Check the model settings in .env and reload."}


def _path_ref(path, root):
    path = Path(path).resolve()
    return str(path.relative_to(root)) if path.is_relative_to(root) else str(path)


def _status(folder, row, **changes):
    row.update(**changes, updated_at=utc_now())
    atomic_json(folder / "status.json", row)


def _process_exists(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


class WorkbenchJobs:
    """One active job per local server; read-only access never starts a worker."""

    def __init__(self, root, jobs_dir=None):
        self.root = Path(root).resolve()
        self.jobs_dir = (self.root / (jobs_dir or "outputs/workbench/jobs")).resolve()
        self._lock = threading.Lock()

    def get(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise ValueError("Invalid job ID")
        folder = self.jobs_dir / job_id
        if not (folder / "status.json").is_file():
            raise KeyError(job_id)
        row = _json(folder / "status.json")
        if (not isinstance(row, dict) or row.get("id") != job_id
                or not isinstance(row.get("created_at"), str)
                or row.get("status") not in {"queued", "running", "completed", "failed"}):
            raise JobError("This job record is incomplete. Refresh after the job finishes.")
        if row["status"] in _ACTIVE and (type(row.get("pid")) is not int or not 0 < row["pid"] < 2**31):
            raise JobError("This job has no valid worker process ID.")
        if row["status"] in _ACTIVE and not _process_exists(row["pid"]):
            _status(folder, row, status="failed", error="The job process stopped before completion.")
        return row

    def list(self):
        rows = []
        for path in self.jobs_dir.glob("*/status.json"):
            try:
                rows.append(self.get(path.parent.name))
            except (KeyError, TypeError, ValueError, OSError):
                # The catalog reports damaged receipts. Keep other jobs accessible.
                continue
        return sorted(rows, key=lambda row: row["created_at"], reverse=True)

    def start(self, record, *, action="extract", track=None, backend=None, model=None, connection_revision=None,
              semantic=False, confirm_live=False, run_dir=None, annotation_revision=None,
              annotation_base_sha256=None, max_completion_tokens=None):
        if action not in ("extract", "evaluate") or type(semantic) is not bool or type(confirm_live) is not bool:
            raise JobError("Choose an extraction or evaluation job and boolean review options.")
        if (action == "extract" or semantic) and not confirm_live:
            raise JobError("Confirm the live model call before starting this job.")
        identity = judge = None
        if action == "extract" or semantic:
            routes, judge, identity = _connections(self.root)
            if connection_revision is not None and connection_revision != _options(routes, judge, identity)["revision"]:
                raise JobError("The model settings changed. Reload before submitting.")
            if semantic and not judge:
                raise JobError("Configure a judge model in .env before requesting semantic review.")
            if action == "extract":
                if model is None and backend in ("sail", "codex"):
                    model = MODELS[backend][0]
                if not isinstance(model, str) or model not in routes or backend not in (None, routes[model]):
                    raise JobError("Choose one of the configured extraction models.")
                backend = routes[model]
        if action == "extract" and backend in ("sail", "chat"):
            if max_completion_tokens is None:
                max_completion_tokens = MAX_COMPLETION_TOKENS
            if type(max_completion_tokens) is not int or max_completion_tokens not in OUTPUT_LIMITS:
                raise JobError("Choose a supported output limit per call.")
        elif max_completion_tokens is not None:
            raise JobError("This operation does not accept a completion budget.")
        if annotation_revision is not None and (type(annotation_revision) is not int or annotation_revision < 0):
            raise JobError("Invalid annotation revision.")
        if annotation_base_sha256 is not None and (
            not isinstance(annotation_base_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", annotation_base_sha256)
        ):
            raise JobError("Invalid annotation base fingerprint.")
        pmid = str(record.get("pmid", "")) if isinstance(record, dict) else ""
        if not re.fullmatch(r"[0-9]+", pmid):
            raise JobError("A prepared article with a numeric PMID is required.")
        sections = record.get("sections")
        if not isinstance(sections, list) or not sections or any(
            not isinstance(s, dict) or not isinstance(s.get("text"), str) for s in sections
        ) or not any(s["text"].strip() for s in sections):
            raise JobError("The prepared article must include paper text.")
        if action == "extract":
            track = "B" if track is None else track
            if track not in TRACKS or run_dir is not None:
                raise JobError("Choose a supported extraction track.")
            if track != "B":
                validate_target_scope(record)
        else:
            if not run_dir:
                raise JobError("Select a saved extraction to evaluate.")
            path = (self.root / run_dir).resolve()
            if not (path.is_relative_to(self.root / "outputs/inference") or
                    path.is_relative_to(self.root / "results/experiments")):
                raise JobError("Select a saved run from the Workbench catalog.")
            if not (path / "manifest.json").is_file() or not (path / "metadata" / f"{pmid}.json").is_file():
                raise JobError("The selected extraction has no recorded attempt on this paper.")
            manifest = _json(path / "manifest.json")
            native_track = manifest.get("experiment_track") or ("B" if manifest.get("test") == "B" else "A1")
            if native_track not in TRACKS or (track is not None and track != native_track):
                raise JobError("The track differs from the saved run.")
            track = native_track
            model = manifest.get("model", {}).get("id")
            backend = manifest.get("model", {}).get("backend") or "saved"
            run_dir = _path_ref(path, self.root)

        with self._lock:
            if any(job["status"] in _ACTIVE for job in self.list()):
                raise JobError("A job is already running. Wait for it to finish before starting another.")
            job_id = uuid4().hex
            folder = self.jobs_dir / job_id
            folder.mkdir(parents=True)
            paper = folder / "paper.jsonl"
            atomic_text(paper, json.dumps({**record, "pmid": pmid}, ensure_ascii=False) + "\n")
            atomic_json(folder / "selection.json", [pmid])
            row = {
                "id": job_id, "pmid": pmid, "action": action, "track": track,
                "model": model, "backend": backend, "semantic": semantic,
                "max_completion_tokens": max_completion_tokens,
                "judge_model": judge if semantic else None, "created_at": utc_now(),
                "endpoint_sha256": identity,
                "dataset": _path_ref(paper, self.root), "dataset_sha256": sha256_file(paper),
                "annotation_revision": annotation_revision, "annotation_base_sha256": annotation_base_sha256,
                "run_dir": run_dir, "evaluation_dir": None, "judged_dir": None,
                "expected_extraction_calls": (len(record["target_genes"]) if track == "A2" else 1)
                if action == "extract" else 0,
            }
            _status(folder, row, status="queued", phase="queued", pid=os.getpid(), error=None)
            try:
                proc = subprocess.Popen(
                    [sys.executable, "-m", "curatebench.workbench_jobs", "--worker", str(folder)],
                    cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True,
                )
            except OSError as error:
                _status(folder, row, status="failed", error="The local worker could not start.")
                raise JobError(row["error"]) from error
            threading.Thread(target=self._reap, args=(proc, folder), daemon=True).start()
            return row

    @staticmethod
    def _reap(process, folder):
        if process.wait():
            try:
                row = _json(folder / "status.json")
            except FileNotFoundError:
                return
            if row["status"] in _ACTIVE:
                _status(folder, row, status="failed", error="The local worker exited before completion.")


def _extraction(row, dataset, folder):
    backend = row["backend"]
    if backend == "sail" and not _sail_api_key():
        raise JobError("Check the model settings in .env and start a new job.")
    if backend == "codex" and not shutil.which("codex"):
        raise JobError("The selected model is unavailable. Check your local sign-in.")
    label = f"wb_{row['id']}"
    name = f"{label}_{row['track'].lower()}"
    slug = {"chat": "Chat", "sail": "Sail", "codex": "CodexCLI"}[backend]
    run_dir = Path("outputs/inference") / slug / "runs" / name
    _status(folder, row, phase="extracting", run_dir=str(run_dir))
    if backend == "chat":
        endpoint = _job_endpoint(row)
        run_track(row["track"], row["model"], label, 1, dataset=dataset,
                  selection=Path(_path_ref(folder / "selection.json", Path.cwd())),
                  backend=endpoint.backend(row["max_completion_tokens"]))
        return Path("outputs/evaluation") / name
    module = "curatebench.sail_inference" if backend == "sail" else "curatebench.codex_pilot"
    command = [sys.executable, "-m", module, "--model", row["model"], "--label", label,
               "--dataset", str(dataset), "--selection", _path_ref(folder / "selection.json", Path.cwd()),
               "--tracks", row["track"], "--workers", "1"]
    if backend == "sail":
        cap = row.get("max_completion_tokens", MAX_COMPLETION_TOKENS)
        command.extend(["--max-completion-tokens", str(cap), "--execute"])
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True, errors="replace")
    if result.returncode:
        http_status = re.search(r"returned HTTP ([45][0-9]{2})\b", result.stderr)
        detail = f" (HTTP {http_status[1]})" if http_status else ""
        raise JobError(f"Extraction failed{detail}. Check model access and the run artifacts.")
    return Path("outputs/evaluation") / name


def _check_article(run, dataset, row, jobs_dir):
    manifest = _json(run / "manifest.json")
    source = manifest.get("data", {}).get("dataset")
    if not source:
        raise JobError("The run has no original dataset pointer to verify its article.")
    source = Path(source).resolve()
    allowed = (Path.cwd() / "data", Path.cwd() / "outputs", Path.cwd() / "results", jobs_dir)
    if not any(source.is_relative_to(p) for p in allowed) or not source.is_file():
        raise JobError("Restore the original prepared dataset to verify the article before rescoring.")
    fingerprint = manifest["data"].get("dataset_sha256")
    if fingerprint and sha256_file(source) != fingerprint:
        raise JobError("The extraction's source dataset changed. Restore its recorded version before rescoring.")
    pmid = row["pmid"]
    if source.suffix == ".jsonl":
        with source.open(encoding="utf-8") as stream:
            records = (json.loads(line) for line in stream if line.strip())
            original = next((r for r in records if str(r.get("pmid")) == pmid), None)
    else:
        original = load_prepared_papers(source).get(pmid)
    revised = load_prepared_papers(dataset)[pmid]
    if not original or original.get("sections") != revised.get("sections"):
        raise JobError("The article text differs from the saved run. Start a new extraction for this version.")
    if row["track"] != "B" and original.get("target_genes") != revised.get("target_genes"):
        raise JobError("The target genes changed. Start a new targeted extraction for this version.")


def _job_endpoint(row):
    endpoint = load_endpoint(Path.cwd())
    if not endpoint or endpoint.identity != row.get("endpoint_sha256"):
        raise JobError("The model connection changed. Reload and start a new job.")
    return endpoint


def _work(folder):
    folder = folder.resolve()
    root = Path.cwd()
    row = _json(folder / "status.json")
    if row["status"] != "queued":
        return
    _status(folder, row, status="running", pid=os.getpid(), phase="preparing")
    try:
        dataset = Path(row["dataset"])
        if sha256_file(dataset) != row["dataset_sha256"]:
            raise JobError("The job's saved input changed. Start a fresh job.")
        if row["action"] == "extract":
            evaluation = _extraction(row, dataset, folder)
        else:
            _status(folder, row, phase="evaluating")
            run = Path(row["run_dir"])
            _check_article(run, dataset, row, folder.parent)
            evaluation = Path(_path_ref(folder / "evaluation", root))
            evaluate_tracked_run(run, dataset, evaluation, paper_ids=[row["pmid"]])
        state = evaluation / "evaluation_state.json"
        evaluated = _json(state)
        if [str(p["pmid"]) for p in evaluated["run_rows"]] != [row["pmid"]]:
            raise JobError("The evaluation did not produce a record for the selected paper.")
        _status(folder, row, evaluation_dir=str(evaluation))
        if row["semantic"]:
            _status(folder, row, phase="judging")
            endpoint = _job_endpoint(row) if row.get("endpoint_sha256") else None
            if evaluated["judge_requests"] and not endpoint and not shutil.which("codex"):
                raise JobError("Exact scores were saved. Check your local judge connection.")
            review = Path(_path_ref(folder / "review", root))
            # Isolated Workbench state (e.g. a demo) also gets an isolated verdict cache.
            cache = None if folder.parent == root / "outputs/workbench/jobs" else folder.parent / "judge_cases.sqlite3"
            review_states({("run", row["track"]): state}, dataset, review, row["judge_model"], 1,
                          case_cache=cache, endpoint=endpoint)
            _status(folder, row, judged_dir=str(review / "run" / row["track"]))
        _status(folder, row, status="completed", phase="completed")
    except Exception as error:
        # Provider responses, article text and credentials must not enter HTTP job receipts.
        message = str(error) if isinstance(error, JobError) else (
            f"The {row['phase']} step failed ({type(error).__name__}). Check the saved inputs and artifacts."
        )
        _status(folder, row, status="failed", error=message)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path, required=True)
    _work(parser.parse_args().worker)
