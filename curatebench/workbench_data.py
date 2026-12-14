"""Read paper snapshots, extraction runs and verified reviews for the local workbench."""

import csv
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from curatebench_evaluation import (
    _tracked_response, flatten_predictions, flatten_prepared_ground_truth, load_prepared_papers,
    reference_status,
)
from .codex_pilot import recorded_generation
from .experiment import sha256_file
from .review_provenance import canonical_sha256, judge_protocol_sha256, matching_policy, verify_review


# A partially copied external result must not block access to other studies.
_INPUT_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, csv.Error)


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _lines(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def _count(value, minimum=0):
    return type(value) is int and minimum <= value < 2**53


def run_settings(values):
    """Only these manifest fields may travel with the paper. A missing cap stays unknown."""
    if not isinstance(values, dict):
        raise ValueError("Expected a run settings object")
    out = {"max_new_tokens": None}
    for key, value in values.items():
        if value is None:
            continue
        if key in ("max_new_tokens", "max_input_tokens"):
            valid = _count(value, 1)
        elif key in ("top_k", "no_repeat_ngram_size", "seed"):
            valid = _count(value, -(2**53) + 1 if key == "seed" else 0)
        elif key in ("temperature", "top_p", "repetition_penalty"):
            valid = (type(value) in (int, float) and 0 <= value < 2**53 and math.isfinite(value)
                     and (key != "top_p" or value <= 1))
        elif key == "qwen_enable_thinking":
            valid = type(value) is bool
        elif key in ("prompt_version", "section_mode", "service_tier", "reasoning_effort",
                     "actual_device", "actual_dtype"):
            valid = isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}", value)
        else:
            continue
        if not valid:
            raise ValueError(f"Invalid saved run setting: {key}")
        out[key] = value
    return out


def _manifest_settings(manifest):
    values = recorded_generation(manifest)
    values["prompt_version"] = (manifest.get("prompt") or {}).get("version") or manifest.get("prompt_version")
    values["section_mode"] = (manifest.get("data") or {}).get("section_mode")
    return run_settings(values)


def _judge_model(review, summary, receipt):
    """Identify the judge only when the receipt reproduces the stored fact protocol."""
    task = "task1_fact_equivalence"
    protocol = summary.get("judge_protocols", {}).get(task)
    settings = receipt.get("judge_settings")
    name = receipt.get("judge_model")
    key = review.parent.name + "_" + review.name
    if (not protocol or not isinstance(name, str) or not name or not isinstance(settings, dict)
            or name != settings.get("model")
            or receipt.get("status") != "completed" or receipt.get("judged", {}).get(key) != summary
            or receipt.get("states_sha256", {}).get(key) != summary.get("evaluation_sha256")
            or receipt.get("judge_protocols", {}).get(task) != protocol):
        return None
    from .codex_pilot_review import _review_prompt
    expected = judge_protocol_sha256(task, settings, _review_prompt(task, ["<case>"], "<article>"))
    return name if expected == protocol else None


def call_details(rows, quality):
    """Return only display fields, never per-call paths, URLs or provider receipts."""
    if not isinstance(rows, list):
        raise ValueError("Expected a list of per-gene calls")
    result = []
    for i, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or not _count(row.get("call_index"), 1) or row["call_index"] != i
                or not isinstance(row.get("target_gene"), str) or not row["target_gene"].strip()
                or row.get("status") not in ("valid", "invalid", "missing", "failed", "unknown")
                or any(row.get(k) is not None and not _count(row[k]) for k in ("input_tokens", "output_tokens"))
                or type(row.get("hit_output_token_limit")) not in (bool, type(None))):
            raise ValueError("Invalid per-gene call record")
        result.append({k: row.get(k) for k in ("call_index", "target_gene", "status", "input_tokens",
                                               "output_tokens", "hit_output_token_limit")})
    if result:
        for k in ("input_tokens", "output_tokens"):
            if (_count(quality.get(k)) and all(r[k] is not None for r in result)
                    and sum(r[k] for r in result) != quality[k]):
                raise ValueError("Per-gene token counts disagree with the extraction")
        hits = [r["hit_output_token_limit"] for r in result]
        if type(quality.get("hit_output_token_limit")) is bool and None not in hits and (
                any(hits) != quality["hit_output_token_limit"]):
            raise ValueError("Per-gene output limit flags disagree with the extraction")
    return result


def fact_scores(tp, fp, fn):
    def ratio(numerator, denominator):
        return round(numerator / denominator, 4) if denominator else 0.0

    return {"TP": tp, "FP": fp, "FN": fn,
            "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
            "f1": ratio(2 * tp, 2 * tp + fp + fn)}


def _fact_scores(rows):
    return fact_scores(*(sum(row["status"] == s for row in rows) for s in ("TP", "FP", "FN")))


def _typed(row):
    """Restore booleans and numeric fields from published CSVs; keep identifiers as text."""
    out = dict(row)
    for key, value in row.items():
        boolean = key in {
            "scoring_eligible", "judge_equivalent", "from_paper", "experimental_section",
            "background_section", "hallucination", "missing_evidence", "scoring_eligible_category",
            "judge_experimental_support", "judge_hallucination",
        }
        if boolean and value == "True":
            out[key] = True
        elif boolean and value == "False":
            out[key] = False
        elif isinstance(value, str) and value and key in ("section_index", "judge_faithfulness_score"):
            out[key] = int(value)
        elif isinstance(value, str) and value and key in ("match_score", "judge_confidence"):
            out[key] = float(value)
    return out


@dataclass
class _Run:
    directory: Path
    review: Path | None
    dataset: Path
    inference: Path | None
    manifest: dict
    pmids: tuple
    descriptor: dict
    priority: int
    pin: dict | None


def comparison_row(detail):
    """Summarize one saved paper without sending article text or predictions."""
    # Reference IDs depend on input order. Retain duplicate facts and wording,
    # but ignore their position, model assignments and review annotations.
    fields = ("gene", "category", "term", "ontology_id", "annotation")
    references = [tuple(ref.get(k) for k in fields) for ref in detail["references"]]
    quality = detail["quality"]
    diagnostics = {key: quality[key] for key in ("hit_output_token_limit", "parse_error", "strict_valid")
                   if type(quality.get(key)) is bool}
    if _count(quality.get("output_tokens")):
        diagnostics["output_tokens"] = quality["output_tokens"]
    prompt = quality.get("input_prompt_sha256")
    if isinstance(prompt, str) and re.fullmatch(r"[0-9a-f]{64}", prompt):
        diagnostics["input_prompt_sha256"] = prompt
    scope = {
        "pmid": detail["pmid"],
        "sections": detail["paper"]["sections"],
        "references": sorted(references, key=canonical_sha256),
        "evaluation_status": quality.get("evaluation_status", "evaluated"),
    }
    return {
        **diagnostics,
        "run": detail["run"], "track": detail["track"], "metrics": detail["metrics"],
        "exact_metrics": detail.get("exact_metrics"),
        "score_stage": detail["score_stage"], "policy": detail["policy"],
        "fact_judge_protocol": detail.get("fact_judge_protocol"),
        "fact_review": detail["fact_review"],
        "unusable": quality.get("content_evaluable") is False,
        "scope_sha256": canonical_sha256(scope),
    }


class WorkbenchData:
    """Discover compact bundles, run plans and completed workbench jobs without requiring a model."""

    def __init__(self, root, jobs_dir=None):
        self.root = Path(root).resolve()
        self.jobs_dir = (self.root / (jobs_dir or "outputs/workbench/jobs")).resolve()
        self._runs = {}
        self._by_paper = defaultdict(list)
        self._records = {}
        self._digest_cache = {}
        self._validated_states = {}
        self.refresh()

    def _path(self, value):
        if not value:
            return None
        candidate = (self.root / value).resolve()
        if not candidate.is_relative_to(self.root) and not candidate.is_relative_to(self.jobs_dir):
            raise ValueError("Artifact path is outside the workspace")
        return candidate

    def _relative(self, path):
        if not path:
            return None
        if path.is_relative_to(self.root):
            return path.relative_to(self.root).as_posix()
        return "workbench-jobs/" + path.relative_to(self.jobs_dir).as_posix()

    def _visible(self):
        return {key: self._runs[key].descriptor for keys in self._by_paper.values() for key in keys}

    def refresh(self):
        """Rescan completed evaluations and return new or updated result IDs, newest first."""
        previous = self._visible()
        runs = {}
        warnings = []
        registered = set()

        def register(directory, review=None, *, optional=False, **kwargs):
            try:
                directory = self._path(directory)
                if directory in registered or (optional and not directory.is_dir()):
                    return
                run = self._read_header(directory, review, warnings=warnings, **kwargs)
            except _INPUT_ERRORS:
                warnings.append("A saved evaluation is incomplete or inconsistent. Check its files and refresh.")
                return
            if run:
                registered.add(directory)
                runs[run.descriptor["id"]] = run

        for status_path in sorted(self.jobs_dir.glob("*/status.json"), reverse=True):
            try:
                job = _json(self._path(status_path))
                if job.get("status") in {"completed", "failed"} and job.get("evaluation_dir"):
                    review = self._path(job.get("judged_dir")) if job["status"] == "completed" else None
                    register(job["evaluation_dir"], review, priority=0,
                             job_id=job.get("id") or status_path.parent.name)
            except _INPUT_ERRORS:
                warnings.append("A local job receipt could not be read. Refresh after the job finishes.")

        archive = self.root / "results/experiments"
        local = self.root / "outputs/evaluation"
        # A pilot and a cumulative study can share an extraction. Prefer the
        # review cited by the widest verified plan, regardless of folder name.
        def plan_order(path):
            try:
                marker = self._path(path.with_name("verified.json"))
                if marker.is_file() and _json(marker).get("run_plan.json") == self._digest(self._path(path)):
                    return len(_json(self._path(path))["cohorts"]), path
            except _INPUT_ERRORS:
                pass
            return 0, path

        plans = [*sorted(local.glob("*/run_plan.json"), key=plan_order, reverse=True),
                 *sorted(archive.glob("*/three-track/run_plan.json"), reverse=True)]
        for path in plans:
            try:
                self._register_plan(path, register, local=path.is_relative_to(local))
            except _INPUT_ERRORS:
                warnings.append("A comparison plan is incomplete or invalid. Check the plan and refresh.")
        for directory in sorted(archive.glob("*/bundle/evaluation/*")):
            register(directory, directory.parent.parent / "judged" / directory.name,
                     track=directory.name, priority=3)
        for state in sorted(local.glob("*/evaluation_state.json"), reverse=True):
            # A running workbench job publishes through its receipt only.
            if state.parent.name.startswith("wb_"):
                continue
            register(state.parent, state.parent / "judged", priority=5)

        selected = defaultdict(set)
        for run in runs.values():
            selected[run.dataset].update(run.pmids)
        datasets = {}
        for path, pmids in selected.items():
            try:
                datasets[path] = self._dataset(path, pmids)
            except _INPUT_ERRORS:
                warnings.append("A prepared paper dataset could not be read. Restore the saved input and refresh.")

        seen = set()
        by_paper = defaultdict(list)
        for run in sorted(runs.values(), key=lambda r: (
                r.priority, r.descriptor["policy"] != "exact_first_all_pairs_v2",
                {"B": 0, "A1": 1, "A2": 2}.get(r.descriptor["track"], 3), -len(r.pmids), r.descriptor["id"])):
            if run.dataset not in datasets:
                continue
            for pmid in run.pmids:
                if pmid not in datasets[run.dataset]:
                    warnings.append("An evaluated paper is missing from its saved input dataset.")
                    continue
                signature = (pmid, run.descriptor["run_id"], run.descriptor["policy"],
                             run.manifest["source"].get("ground_truth_sha256"))
                # Preserve explicit re-evaluations. Historical direct copies are also
                # published as reviewed bundles and should appear only once.
                if run.priority != 0 and not (run.priority == 5 and run.manifest.get("evaluation_state_sha256")):
                    if signature in seen:
                        continue
                    seen.add(signature)
                by_paper[pmid].append(run.descriptor["id"])
        self._runs = runs
        self._by_paper = by_paper
        self._titles = {}
        self.warnings = list(dict.fromkeys(warnings))
        current = self._visible()
        changed = (key for key, descriptor in current.items() if previous.get(key) != descriptor)
        return sorted(changed, key=lambda key: current[key]["modified_ms"], reverse=True)

    def _register_plan(self, path, register, *, local):
        plan = _json(self._path(path))
        pins_path = path.with_name("comparison_manifest.json")
        pins = _json(self._path(pins_path)).get("sources", {}) if pins_path.is_file() else {}
        for cohort, cfg in plan["cohorts"].items():
            for track, models in cfg.get("evaluations", {}).items():
                for alias, name in models.items():
                    location = cfg.get("review_locations", {}).get(track, {}).get(alias) or cfg.get("review_directory")
                    review = self._path(self._path(location) / alias / track) if location else None
                    directory = self._path(name)
                    if review and (review / "judge_summary.json").is_file():
                        register(directory, review, track=track, label=plan["models"][alias]["label"],
                                 priority=1 if local else 2, pin=pins.get(f"{cohort}:{track}:{alias}"),
                                 optional=not local)
                    elif not (directory.parent.parent / "bundle_manifest.json").is_file():
                        # The published Gold24 plan deliberately omits large local artifacts.
                        register(directory, track=track, label=plan["models"][alias]["label"],
                                 priority=4, optional=not local)

    def _validate_state(self, directory, manifest, pin, qrows, policy):
        path = self._path(directory / "evaluation_state.json")
        digest = self._digest(path)
        if ((manifest.get("evaluation_state_sha256") or digest) != digest
                or (pin and pin.get("sha256") != digest)):
            raise ValueError("Evaluation fingerprint mismatch")
        keys = ("run_rows", "fact_rows", "evidence_rows", "judge_requests")
        if digest not in self._validated_states:
            state = _json(path)
            if any(not isinstance(state[name], list) for name in keys):
                raise ValueError("Invalid evaluation tables")
            if any(not isinstance(item, dict) for name in keys for item in state[name]):
                raise ValueError("Invalid evaluation row")
            self._validated_states[digest] = (
                matching_policy(state), {name: len(state[name]) for name in keys},
                {(str(r["pmid"]), r["run_id"], r["model"], r["test"]) for r in state["run_rows"]},
            )
        saved_policy, counts, index = self._validated_states[digest]
        quality = {(r["pmid"], r["run_id"], r["model"], r["test"]) for r in qrows}
        if (saved_policy != policy or counts != manifest["counts"] or len(index) != len(qrows)
                or index != quality or len({r["pmid"] for r in qrows}) != len(qrows)):
            raise ValueError("Evaluation state and quality index disagree")

    def _read_header(self, directory, review=None, *, track=None, label=None, priority, warnings, pin=None, job_id=None):
        directory = self._path(directory)
        manifest = _json(directory / "evaluation_manifest.json")
        source = manifest["source"]
        # With an exported bundle, prefer its self-contained immutable artifacts.
        bundled = directory.parent.parent / "inference" / directory.name
        exported = (directory.parent.parent / "bundle_manifest.json").is_file()
        run_dir = bundled if exported else self._path(source["run_dir"])
        run_manifest = _json(run_dir / "manifest.json") if (run_dir / "manifest.json").is_file() else {}
        if not run_manifest or self._digest(run_dir / "manifest.json") != source["run_manifest_sha256"]:
            raise ValueError("The original extraction manifest is missing or changed")
        if run_manifest.get("task", "task1") != "task1":
            return None
        dataset = self._path(source["ground_truth"])
        if self._digest(dataset) != source["ground_truth_sha256"]:
            raise ValueError("The prepared input dataset changed")
        qrows = _rows(directory / "run_quality.csv")
        if not qrows:
            return None
        inferred_track = run_manifest.get("experiment_track") or ("B" if qrows[0]["test"] == "B" else "A1")
        if track and (run_manifest and inferred_track != track or
                      qrows[0]["test"] != ("B" if track == "B" else "A")):
            raise ValueError("Track disagrees with the saved extraction")
        track = track or inferred_track
        run_id = source["run_id"]
        policy = matching_policy({"summary": _json(directory / "summary.json")})
        if track not in ("B", "A1", "A2") or any(
                not r["pmid"].isascii() or not r["pmid"].isdigit() or r["run_id"] != run_id
                or r["model"] != qrows[0]["model"] or r["test"] != ("B" if track == "B" else "A")
                for r in qrows):
            raise ValueError("Unexpected evaluation identity")
        self._validate_state(directory, manifest, pin, qrows, policy)
        review = self._path(review) if review and (review / "judge_summary.json").is_file() else None
        modified = (directory / "evaluation_manifest.json").stat().st_mtime_ns
        judge_model = None
        if review:
            try:
                summary_file = self._path(review / "judge_summary.json")
                summary = _json(summary_file)
                if not isinstance(summary, dict) or not summary.get("score_stage"):
                    raise ValueError("Invalid review summary")
                if priority == 5 and manifest.get("evaluation_state_sha256"):
                    state_path = directory / "evaluation_state.json"
                    verify_review(review, _json(state_path), state_path, summary)
                receipt = self._path(review.parent.parent / "manifest.json")
                if summary.get("judge_protocols") and receipt.is_file():
                    judge_model = _judge_model(review, summary, _json(receipt))
                modified = max(modified, summary_file.stat().st_mtime_ns)
            except _INPUT_ERRORS:
                # A notebook can add a semantic review while the exact result is open.
                if priority != 5:
                    raise
                review = None
                warnings.append("A judge result is incomplete or inconsistent. Only exact scores are available.")
        key = sha256(self._relative(directory).encode()).hexdigest()[:20]
        desc = dict(id=key, run_id=run_id, model=qrows[0]["model"], track=track,
                    label=label or qrows[0]["model"], policy=policy,
                    settings=_manifest_settings(run_manifest), judge_model=judge_model,
                    run_dir=self._relative(run_dir), evaluation_dir=self._relative(directory),
                    job_id=job_id, has_review=bool(review), modified_ms=modified // 1_000_000)
        # Start with a paper that has parsed predictions when a fresh clone only has compact bundles.
        qrows.sort(key=lambda r: (r.get("content_evaluable") == "False", -int(r.get("TP") or 0),
                                  -int(r.get("scored_prediction_count") or 0)))
        return _Run(directory, review, dataset, run_dir, manifest, tuple(r["pmid"] for r in qrows),
                    desc, priority, pin)

    def runs(self, pmid):
        return [dict(self._runs[key].descriptor) for key in self._by_paper.get(str(pmid), ())]

    def _digest(self, path):
        stamp = (path.stat().st_mtime_ns, path.stat().st_size)
        if path not in self._digest_cache or self._digest_cache[path][0] != stamp:
            self._digest_cache[path] = (stamp, sha256_file(path))
        return self._digest_cache[path][1]

    def _dataset(self, path, selected=None):
        stamp = (path.stat().st_mtime_ns, path.stat().st_size)
        cached = self._records.get(path)
        if cached and cached[0] == stamp and (selected is None or selected == cached[2]):
            return cached[1]
        if selected is None:
            selected = {p for r in self._runs.values() if r.dataset == path for p in r.pmids}
        if path.suffix == ".jsonl":
            # The full prepared dataset can be large. Retain only attempted papers.
            records = {}
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    pmid = str(record["pmid"])
                    if pmid in selected:
                        if pmid in records:
                            raise ValueError(f"Duplicate PMID {pmid} in {path.name}")
                        records[pmid] = record
        else:
            records = load_prepared_papers(path)
        self._records[path] = stamp, records, selected
        return self._records[path][1]

    def _snapshot(self, run, pmid):
        if not run.dataset.is_file():
            return None
        expected = run.manifest["source"].get("ground_truth_sha256")
        if not expected or self._digest(run.dataset) != expected:
            raise ValueError("The saved evaluation and paper dataset have different fingerprints")
        return self._dataset(run.dataset).get(pmid)

    def _selected(self, pmid, run_id):
        if run_id not in self._by_paper.get(str(pmid), ()):
            raise KeyError("Evaluation not found for this paper")
        return self._runs[run_id]

    def record(self, pmid, run_id=None):
        pmid = str(pmid)
        keys = self._by_paper.get(pmid, ())
        # A completed re-evaluation can point at revised annotations for the same PMID.
        # An annotation's original base must survive adding or refreshing those runs.
        if not run_id:
            keys = sorted(keys, key=lambda key: self._runs[key].priority == 0)
        for key in ([run_id] if run_id else keys):
            snapshot = self._snapshot(self._selected(pmid, key), pmid)
            if snapshot is not None:
                return snapshot
        raise KeyError(f"No prepared paper snapshot for PMID {pmid}")

    paper_record = record
    base_record = record

    def papers(self):
        papers = []
        for pmid, keys in self._by_paper.items():
            if pmid not in self._titles:
                try:
                    self._titles[pmid] = self.record(pmid).get("title") or f"PMID {pmid}"
                except (ValueError, KeyError):
                    self._titles[pmid] = f"PMID {pmid}"
            papers.append({"pmid": pmid, "title": self._titles[pmid], "run_count": len(keys)})
        return papers

    def catalog(self):
        papers = [{**p, "runs": self.runs(p["pmid"])} for p in self.papers()]
        default = {"pmid": papers[0]["pmid"], "run_id": papers[0]["runs"][0]["id"]} if papers else None
        return {"papers": papers, "default": default, "warnings": self.warnings}

    def _artifacts(self, run, pmid):
        if not run.inference:
            return {}, None, None, None
        meta_path = self._path(run.inference / "metadata" / (pmid + ".json"))
        if not meta_path.is_file():
            return {}, None, None, None
        metadata = _json(meta_path)
        if str(metadata.get("pmid")) != pmid:
            raise ValueError("Extraction metadata belongs to a different paper")
        paths = []
        for name, suffix in (("raw", ".txt"), ("parsed", ".json")):
            path = self._path(run.inference / (metadata.get(f"{name}_file") or f"{name}/{pmid}{suffix}"))
            if not path.is_relative_to(run.inference):
                raise ValueError("Invalid inference artifact path")
            digest = metadata.get(f"{name}_sha256")
            if digest and (not path.is_file() or self._digest(path) != digest):
                raise ValueError(f"Saved {name} output changed")
            paths.append(path if path.is_file() else None)
        return metadata, meta_path, *paths

    def detail(self, pmid, run_id):
        pmid = str(pmid)
        run = self._selected(pmid, run_id)
        state_path = run.directory / "evaluation_state.json"
        state = _json(state_path)
        digest = self._digest(state_path)
        if ((run.manifest.get("evaluation_state_sha256") or digest) != digest
                or (run.pin and run.pin.get("sha256") != digest)):
            raise ValueError("Evaluation state disagrees with its saved fingerprint")
        if run.inference and self._digest(run.inference / "manifest.json") != run.manifest["source"]["run_manifest_sha256"]:
            raise ValueError("Extraction manifest changed")
        quality = next((r for r in state["run_rows"] if str(r["pmid"]) == pmid), None)
        expected_test = "B" if run.descriptor["track"] == "B" else "A"
        if (not quality or quality["run_id"] != run.descriptor["run_id"]
                or quality["model"] != run.descriptor["model"] or quality["test"] != expected_test
                or matching_policy(state) != run.descriptor["policy"]):
            raise ValueError("Evaluation index and saved paper row disagree")
        metadata, meta_path, raw_path, parsed_path = self._artifacts(run, pmid)
        bundle = run.directory.parent.parent
        if (bundle / "bundle_manifest.json").is_file():
            pins = {f["path"]: f["sha256"] for f in _json(bundle / "bundle_manifest.json")["files"]}
            files = [state_path, meta_path, raw_path, parsed_path]
            for folder, suffix in (("metadata", ".json"), ("raw", ".txt"), ("parsed", ".json")):
                expected = run.inference / folder / (pmid + suffix)
                if expected.relative_to(bundle).as_posix() in pins and not expected.is_file():
                    raise ValueError(f"Published extraction artifact is missing: {expected.name}")
            if run.review:
                files.append(run.review / "decisions.jsonl")
            for path in files:
                if path and path.is_relative_to(bundle):
                    if pins.get(path.relative_to(bundle).as_posix()) != self._digest(path):
                        raise ValueError(f"Bundle fingerprint changed for {path.name}")
        record = self._snapshot(run, pmid)
        references = flatten_prepared_ground_truth(record, pmid) if record is not None else []
        warnings = []
        if record is None:
            warnings.append("The original paper snapshot is unavailable.")
        state_facts = state["fact_rows"]
        scored = quality.get("evaluation_status", "evaluated") == "evaluated"
        exact = _fact_scores([r for r in state_facts if str(r["pmid"]) == pmid]) if scored else None
        if exact and any(quality.get(k) is not None and quality[k] != exact[k] for k in ("TP", "FP", "FN")):
            raise ValueError("Exact fact counts disagree with the saved paper row")
        evidence_rows = state["evidence_rows"]
        decisions, assignments, summary = {}, {}, {}
        fact_judge_protocol = None
        if run.review:
            review = run.review
            summary = _json(review / "judge_summary.json")
            review_manifest = review.parent.parent / "manifest.json"
            receipt = _json(review_manifest) if review_manifest.is_file() else {}
            receipt_id = review.parent.name + "_" + review.name
            if receipt.get("judged") and (
                    receipt.get("status", "completed") != "completed"
                    or receipt.get("judged", {}).get(receipt_id) != summary):
                raise ValueError("Study review and paper-level receipt disagree")
            if run.descriptor.get("judge_model") != _judge_model(review, summary, receipt):
                raise ValueError("Judge settings changed. Refresh the library.")
            verify_review(review, state, state_path, summary, pin=run.pin,
                          tasks=receipt.get("tasks", ["task1_fact_equivalence"]))
            if "evaluation_sha256" in summary:
                fact_judge_protocol = summary["judge_protocols"].get("task1_fact_equivalence")
            decision_path = review / "decisions.jsonl"
            if run.pin and run.pin.get("decisions_sha256") and self._digest(decision_path) != run.pin["decisions_sha256"]:
                raise ValueError("Judge decisions differ from the saved comparison")
            decisions = {r["request_id"]: r for r in _lines(decision_path)}
            audit = review / "candidate_decisions.jsonl"
            if audit.is_file() and "evaluation_sha256" in summary:
                assignments = {r["request_id"]: r["judge_assignment"] for r in _lines(audit)}
            state_facts = _rows(review / "fact_level_judged.csv")
            evidence_rows = _rows(review / "evidence_level_judged.csv")
        facts = [_typed(r) for r in state_facts if str(r["pmid"]) == pmid]
        known = {r["prediction_id"] for r in facts if r.get("prediction_id")}
        if parsed_path and (not scored or (quality.get("prediction_fact_count") or 0) > len(known)):
            parsed, _, _ = _tracked_response(run.inference, metadata)
            for prediction in flatten_predictions(parsed, pmid, quality["model"], quality["test"]):
                if prediction["prediction_id"] not in known:
                    facts.append({**prediction, "status": "UNSCORED_NO_EVALUATION_ROW",
                                  "scoring_eligible": False, "match_method": "not_evaluated",
                                  "ground_truth_id": None})
        evidence = defaultdict(list)
        for row in evidence_rows:
            if str(row["pmid"]) == pmid:
                evidence[row["prediction_id"]].append(_typed(row))
        pairs = defaultdict(list)
        for req in state["judge_requests"]:
            if req["task"] == "task1_fact_equivalence" and str(req["pmid"]) == pmid:
                req_id = req["request_id"]
                decision = decisions.get(req_id, {})
                pairs[req["prediction_id"]].append({
                    "ground_truth_id": req["ground_truth_id"], "request_id": req_id,
                    "ground_truth_term": req.get("ground_truth_term"), "judge_assignment": assignments.get(req_id),
                    **{k: decision.get(k) for k in ("equivalent", "relation", "confidence", "reason")},
                })
        predictions = []
        matched = {}
        for row in facts:
            pid = row["prediction_id"]
            if not pid:
                continue
            gid = row.get("ground_truth_id") if row["status"] == "TP" else None
            if gid:
                matched[gid] = pid
            for pair in pairs[pid]:
                if not pair["judge_assignment"]:
                    if pair["equivalent"] is None:
                        pair["judge_assignment"] = "unreviewed"
                    elif not pair["equivalent"]:
                        pair["judge_assignment"] = "not_equivalent"
                    elif pair["ground_truth_id"] == gid:
                        pair["judge_assignment"] = "accepted_one_to_one"
                    else:
                        pair["judge_assignment"] = row.get("judge_assignment") or "equivalent_unassigned"
            if row["status"] not in ("TP", "FP"):
                review_status = "unscored"
            elif gid:
                review_status = "semantic_match" if row["match_method"] == "llm_judge" else "exact_match"
            elif any(p["equivalent"] is None for p in pairs[pid]):
                review_status = "unreviewed"
            else:
                review_status = "reviewed_no_match" if pairs[pid] else "no_candidate"
            citations = evidence[pid] or [{"evidence_sentence": s} for s in row.get("evidence_sentences", [])]
            predictions.append({**row, "ground_truth_id": gid, "review_status": review_status,
                                "evidence": citations, "candidates": pairs[pid]})
        for ref in references:
            ref["prediction_id"] = matched.get(ref["ground_truth_id"])
            ref["status"] = ("TP" if ref["prediction_id"] else "FN") if scored else "UNSCORED"
        metrics = _fact_scores(facts) if scored else dict.fromkeys(fact_scores(0, 0, 0))
        calls = call_details(metadata.get("calls", []), quality) if run.descriptor["track"] == "A2" else []
        sources = {k: self._relative(v) for k,v in dict(
            run_dir=run.inference, evaluation_dir=run.directory, judged_dir=run.review,
            dataset=run.dataset if run.dataset.is_file() else None, metadata=meta_path,
            raw=raw_path, parsed=parsed_path).items()}
        # Exports resolve archived source references through the portable bundle.
        quality = {**quality, "metadata_file": sources["metadata"], "parsed_file": sources["parsed"]}
        # The hosted transport does not report prompt truncation. Earlier
        # evaluation rows collapsed that missing value to False, including A2.
        if not quality.get("prompt_truncated") and (
                metadata.get("prompt_truncated") is None or
                (calls and run.descriptor["settings"].get("service_tier"))):
            quality["prompt_truncated"] = None
        # Older runners cast an unavailable finish flag to False while merging
        # A2 calls. Do not present that administrative default as a measured "No".
        if run.descriptor["settings"]["max_new_tokens"] is None:
            if not quality.get("hit_output_token_limit") and (calls or metadata.get("hit_output_token_limit") is None):
                quality["hit_output_token_limit"] = None
            for call in calls:
                if not call["hit_output_token_limit"]:
                    call["hit_output_token_limit"] = None
        paper = {k: (record or {}).get(k) for k in ("title", "sections", "target_genes", "target_gene_source")}
        paper.update(pmid=pmid, annotation_status=reference_status(record, references))
        requested = sum(len(items) for items in pairs.values())
        reviewed = sum(pair["equivalent"] is not None for items in pairs.values() for pair in items)
        stage = "deterministic_pre_judge"
        if not scored:
            stage = "not_evaluated"
        elif run.review and "task1_fact_equivalence" in summary.get("tasks", ["task1_fact_equivalence"]):
            if not requested:
                stage = "no_candidates_for_review"
            else:
                stage = "judge_adjusted_complete" if requested == reviewed else "judge_adjusted_partial"
        if quality.get("content_evaluable") is False:
            warnings.append("No usable extraction was saved. The evaluation counts each annotated fact as missed."
                            if scored else "No usable extraction was saved for this paper.")
        fingerprint = canonical_sha256([digest, summary.get("table_sha256"), list(decisions.values()), pmid])
        return dict(pmid=pmid, run_id=run_id, model=run.descriptor["model"], track=run.descriptor["track"],
                    policy=matching_policy(state), title=paper["title"], run=dict(run.descriptor), paper=paper,
                    paper_available=record is not None, quality=quality, sources=sources, warnings=warnings,
                    references=references, predictions=predictions, metrics=metrics, score_stage=stage,
                    exact_metrics=exact, calls=calls,
                    fact_judge_protocol=fact_judge_protocol,
                    run_score_stage=summary.get("score_stage", "deterministic_pre_judge"),
                    fact_review={"requested": requested, "reviewed": reviewed, "remaining": requested - reviewed},
                    raw=raw_path.read_text(encoding="utf-8") if raw_path else None, fingerprint=fingerprint)
