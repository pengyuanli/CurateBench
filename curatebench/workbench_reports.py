"""Read compact scores from completed comparisons, without running the pipeline.

Paths are chosen by the server. Neither requests nor report text name files
to open, and the API returns only validated identifiers and numeric fields.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

from curatebench_evaluation import SCORED_TASK1_CATEGORIES

_EVIDENCE = "task1_multimodel_gold24_20261117"
_V1 = _EVIDENCE + "/three-track"
_V2 = "task1_gold24_reviewed_v2_20261214"
_ANCHOR = "task1_gold26_core_primary_28"
_POLICIES = {"top_one_v1": "v1", "exact_first_all_pairs_v2": "v2"}
_ERRORS = (OSError, RuntimeError, KeyError, TypeError, ValueError, AttributeError, csv.Error, OverflowError)
_COUNTS = ("strict_valid", "content_evaluable", "parse_errors", "output_cap_papers")
_TRACKS = ("B", "A1", "A2")


def _unique_mapping(items):
    """JSON normally drops duplicate cohort keys, making a partial pair look complete."""
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate report key")
    return result


def _file(path, digest=None):
    # A copied study can contain absolute paths, parent traversal or symlinks.
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("Invalid report file")
    data = path.read_bytes()
    if digest is not None and hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Report fingerprint mismatch")
    return data.decode("utf-8-sig")


def _label(value):
    name = re.sub(r" \((Sail|Codex)\)$", "", value, flags=re.I)
    if not re.fullmatch(r"(?:[\w.-]+/)?[\w][\w .()+:-]{0,109}", name):
        raise ValueError("Invalid model name")
    return name.split("/")[-1]


def _number(value, *, maximum=10**10):
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("Invalid count")
    return value


def _rate(value):
    if type(value) not in (int, float, str) or not 0 <= float(value) <= 1:
        raise ValueError("Invalid score")
    return float(value)


def _score(row, genes=False):
    track, stage = ("B", "exact") if genes else (row["track"], row["stage"])
    scope = row.get("scope", "all")
    if (track not in ("A1", "A2", "B") or stage not in ("exact", "fact_reviewed")
            or scope not in ("target", "all") or (track == "B" and scope == "target")):
        raise ValueError("Unknown study dimension")
    papers = _number(row["paper_count" if genes else "papers"])
    if not papers:
        raise ValueError("Empty study")
    result = dict(model=_label(row["model"]), papers=papers, track=track, stage=stage, scope=scope)
    result.update({k: _number(row[k]) for k in ("TP", "FP", "FN")})
    result.update({k: _rate(row[k]) for k in ("precision", "recall", "f1")})
    tp, fp, fn = (result[k] for k in ("TP", "FP", "FN"))
    # The evaluator stores four decimal places.
    for key, top, bottom in (("precision", tp, tp + fp), ("recall", tp, tp + fn),
                             ("f1", 2 * tp, 2 * tp + fp + fn)):
        if abs(result[key] - (top / bottom if bottom else 0.0)) > 0.000051:
            raise ValueError("Inconsistent score")
    return result


def _scores(table, categories, genes):
    cohorts = {r["cohort"] for r in table}
    cohort = "pooled" if "pooled" in cohorts else next(iter(cohorts)) if len(cohorts) == 1 else None
    if not cohort:
        raise ValueError("No pooled scores")
    scores, by_category, discovery = [], [], []
    limits, labels, seen = {}, {}, set()
    for r in table:
        if r["cohort"] != cohort:
            continue
        row = _score(r)
        model = row["model"]
        key = (model, row["track"], row["stage"], row["scope"])
        cap = _number(r["completion_cap"]) if r.get("completion_cap") else None
        if (key in seen or labels.setdefault(model, r["model"]) != r["model"]
                or limits.setdefault(model, cap) != cap or cap == 0):
            raise ValueError("Ambiguous model or result")
        seen.add(key)
        row["completion_cap"] = cap
        row.update({k: _number(r[k], maximum=row["papers"]) if r.get(k) not in (None, "") else None
                    for k in _COUNTS})
        row.update({k: _number(r[k]) if r.get(k) not in (None, "") else None
                    for k in ("input_tokens", "output_tokens")})
        seconds = r.get("generation_seconds")
        if seconds not in (None, "") and not 0 <= float(seconds) <= 10**10:
            raise ValueError("Invalid generation time")
        row["generation_seconds"] = float(seconds) if seconds not in (None, "") else None
        scores.append(row)
    if not scores or len({r["papers"] for r in scores}) != 1:
        raise ValueError("Mismatched coverage")
    if not all((model, track, "exact", "all") in seen for model, track, _, _ in seen):
        raise ValueError("Missing exact scores")
    for data, dest, is_gene in ((categories, by_category, False), (genes, discovery, True)):
        added = set()
        for r in data:
            if r["cohort"] != cohort:
                continue
            row = _score(r, is_gene)
            if ((row["model"], row["track"], row["stage"], "all") not in seen
                    or row["papers"] != scores[0]["papers"]):
                raise ValueError("Unexpected category or gene row")
            row["completion_cap"] = limits[row["model"]]
            if not is_gene:
                row["category"] = r["category"]
                if row["category"] not in SCORED_TASK1_CATEGORIES:
                    raise ValueError("Invalid category")
            key = row["model"], row["track"], row["stage"], row.get("category")
            if key in added:
                raise ValueError("Duplicate detail")
            added.add(key)
            dest.append(row)
    return scores, by_category, discovery


def _title(folder, count, source):
    if folder.name == _V2:
        return "Gold24 · December review (v2)"
    if folder.name == _EVIDENCE and source == "published":
        return "Gold24 · A1 evidence review (v1)"
    if source == "published":
        return "Gold24 · November review (v1)"
    if folder.name == "task1_gold24_exact_v2_20261213":
        return "Gold24 · Exact replay (v2)"
    if folder.name == "20261201_pipeline_v2_smoke":
        return "Single-paper pipeline check (v2)"
    if folder.name == "task1_v2_verified_20261201":
        return "Single-paper verification (v2)"
    found = re.fullmatch(r"task1_gold26_(core|extension|flex|kimi3|matched_\d+)_(primary|sensitivity)(?:_\d+)?",
                         folder.name)
    if found:
        group, scope = found.groups()
        name = group.replace("_", " ").title()
        return f"{name} · {scope} · {count} papers"
    # Never pass user-chosen folder names through to the client.
    return f"Task 1 · {count} paper{'s' if count != 1 else ''}"


def _evidence(rows, scores, judge):
    """This historic check rated A1 citations supplied by each of five extractors."""
    if any(r["track"] != "A1" for r in scores):
        raise ValueError("Citation review covers A1 only")
    expected = {r["model"] for r in scores if r["stage"] == "fact_reviewed"}
    result = []
    for row in rows:
        if row["cohort"] != "pooled":
            continue
        model = _label(row["model"])
        expected.remove(model)
        n = _number(row["reviewed_evidence_sentences"])
        mean = float(row["mean_faithfulness_1_to_10"])
        if not n or not 1 <= mean <= 10:
            raise ValueError("Invalid evidence review")
        result.append(dict(model=model, reviewed_evidence_sentences=n,
                           direct_experimental=_number(row["direct_experimental"], maximum=n),
                           judge_flagged_hallucination=_number(row["judge_flagged_hallucination"], maximum=n),
                           mean_faithfulness_1_to_10=mean))
    total = sum(_number(n) for k, n in judge["decision_counts"].items() if k.endswith(":task2_evidence_support"))
    if expected or not total or sum(row["reviewed_evidence_sentences"] for row in result) != total:
        raise ValueError("Incomplete evidence review")
    return result


def _study(folder, source):
    compact = folder.name == _V2 and source == "published"
    verified = None
    if source == "local" and (folder.name.startswith("task1_gold26_") or folder.name == _V2
                               or (folder / "verified.json").exists()):
        verified = json.loads(_file(folder / "verified.json"), object_pairs_hook=_unique_mapping)
        if not verified or not all(re.fullmatch("[0-9a-f]{64}", verified[k])
                                   for k in ("comparison_manifest.json", "run_plan.json", "README.md")):
            raise ValueError("Invalid verification receipt")
    manifest = json.loads(_file(folder / "comparison_manifest.json",
                                verified["comparison_manifest.json"] if verified is not None else None),
                          object_pairs_hook=_unique_mapping)
    pins = manifest["published_tables"]
    if verified is not None and any(verified[k] != v for k, v in pins.items()):
        raise ValueError("Unfinished checkpoint")
    plan_pin = verified["run_plan.json"] if verified is not None else pins.get("run_plan.json")
    plan = {} if compact else json.loads(_file(folder / "run_plan.json", plan_pin), object_pairs_hook=_unique_mapping)

    def pinned(name):
        if not re.fullmatch("[0-9a-f]{64}", pins[name]):
            raise ValueError("Missing table hash")
        return _file(folder / name, pins[name])

    def csv_rows(name):
        return list(csv.DictReader(io.StringIO(pinned(name))))

    table = csv_rows("scores.csv")
    scores, categories, genes = _scores(table, csv_rows("category_scores.csv"),
                                        csv_rows("gene_discovery.csv") if "gene_discovery.csv" in pins else [])
    count = scores[0]["papers"]
    policy = manifest.get("matching_policy")
    judge = manifest.get("judge_model")
    protocol = manifest.get("judge_protocols", {}).get("task1_fact_equivalence")
    if compact and manifest["papers"] != count:
        raise ValueError("Published study size mismatch")
    if not compact:
        if not plan["models"] or not plan["cohorts"] or not manifest["coverage"]:
            raise ValueError("Empty plan")
        for c in manifest["coverage"].values():
            if c.get("missing_models") or len(c["common_pmids"]) != c["selected_papers"]:
                raise ValueError("Incomplete coverage")
        if source == "published":
            policy, judge = "top_one_v1", "gpt-6.2-astra"
        elif "report.md" in pins:
            match = re.search(r"Fact matching policy: `([^\r\n`]+)`", pinned("report.md"))
            policy = match.group(1) if match else None
        if verified is not None:
            # Only extract the judge and protocol, from the sealed summary.
            summary = _file(folder / "README.md", verified["README.md"])
            match = re.search(r"\*\*Judge\*\* · ([^\s]+) evaluated .+?Fact-review protocol `([a-f0-9]{64})`", summary)
            if match:
                if (judge and match[1] != judge) or (protocol and match[2] != protocol):
                    raise ValueError("Conflicting judge provenance")
                judge, protocol = match.groups()
    policy = policy if policy in _POLICIES else None
    evidence = []
    if folder.name == _EVIDENCE and source == "published":
        evidence = _evidence(csv_rows("evidence_review.csv"), scores, manifest["judge"])
    study = dict(id=hashlib.sha256((source + folder.name).encode()).hexdigest()[:20],
                 title=_title(folder, count, source), papers=count, models=len({r['model'] for r in scores}),
                 policy=_POLICIES.get(policy), matching_policy=policy, judge_model=_label(judge) if judge else None,
                 source=source, scores=scores, categories=categories, genes=genes, evidence=evidence)
    archived = None
    if compact and "completion_limits.json" in pins:
        archived = _published_limits(json.loads(pinned("completion_limits.json"), object_pairs_hook=_unique_mapping))
        if "completion_limits_per_paper.csv" in pins:
            details = pinned("completion_limits_per_paper.csv")
            baseline = csv_rows("per_paper.csv") if "per_paper.csv" in pins else []
            archived["paper_scores"] = _paper_scores(details, archived, baseline)
    method = (judge, protocol) if judge and protocol and study["policy"] == "v2" else None
    return study, (plan, manifest, table, method), archived


def _paired_counts(study, cap, track):
    """Pool the all-gene rows only. Prompt and record equality are checked at publication."""
    plan, manifest, table, protocol = study
    if not protocol:
        raise ValueError("Missing judge protocol")
    groups = set(plan["cohorts"])
    if cap == 4096:
        groups = {g for g in groups if re.fullmatch(r"anchor\d*", g)}
        if "anchor" in groups and len(groups) > 1:
            raise ValueError("Ambiguous anchor cohorts")
    papers = {}
    for group in groups:
        covered = manifest["coverage"][f"{group}:{track}"]["common_pmids"]
        ids = [str(_number(pmid)) for pmid in covered]
        reference = manifest["coverage"][group + ":B"]["common_pmids"]
        if not ids or set(ids) != {str(_number(pmid)) for pmid in reference}:
            raise ValueError("Different papers within cohort")
        papers[group] = ids
    ids = [pmid for group in papers.values() for pmid in group]
    if len(ids) != 24 or len(set(ids)) != 24:
        raise ValueError("Not the matched 24 papers")
    results = {}
    for alias, model in plan["models"].items():
        if model.get("completion_cap") != cap:
            continue
        if model["id"] in results:
            raise ValueError("Duplicate model ID")
        for group in groups:
            source = manifest["sources"][f"{group}:{track}:{alias}"]
            coverage = source["judge_coverage"]
            if (source["attempted"] != len(papers[group])
                    or coverage["score_stage"] != "judge_adjusted_complete"
                    or coverage["request_count"] != coverage["recognized_decision_count"]
                    or coverage["request_count"] != source["fact_review_requests"]):
                raise ValueError("Incomplete review coverage")
        metrics = {}
        for stage, key in (("exact", "exact"), ("fact_reviewed", "reviewed")):
            rows = [r for r in table if r["cohort"] in groups and r["model"] == model["label"]
                    and r["track"] == track and r["scope"] == "all" and r["stage"] == stage]
            if (len(rows) != len(groups) or {r["cohort"] for r in rows} != groups
                    or any(_number(r["completion_cap"]) != cap for r in rows)
                    or any(_score(r)["papers"] != len(papers[r["cohort"]]) for r in rows)):
                raise ValueError("Incomplete paired comparison")
            tp, fp, fn = (sum(_number(r[k]) for r in rows) for k in ("TP", "FP", "FN"))
            metrics[key] = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
            if stage == "exact":
                for field in ("parse_errors", "output_cap_papers"):
                    metrics[field] = sum(_number(r[field], maximum=_number(r["papers"])) for r in rows)
        results[model["id"]] = metrics
    return set(ids), protocol, results


def _compare_limits(before, after):
    by_track = {}
    for track in _TRACKS:
        if track != "B" and not all(any(r["track"] == track for r in data[2]) for data in (before, after)):
            continue
        first, protocol, low = _paired_counts(before, 2048, track)
        second, other, high = _paired_counts(after, 4096, track)
        if first != second or protocol != other:
            raise ValueError("Paper or judge mismatch")
        rows = [dict(model=_label(k), before=low[k], after=high[k]) for k in high if k in low]
        if not rows or len({r["model"] for r in rows}) != len(rows):
            raise ValueError("No unambiguous common model")
        by_track[track] = rows
    limits = dict(source="local", papers=24, track="B", low=2048, high=4096, rows=by_track["B"], by_track=by_track)
    return limits, first


def _published_rows(items, track):
    rows = []
    for raw in items:
        if raw.get("track", track) != track or raw.get("scope", "all") != "all":
            raise ValueError("Mixed track or scope")
        row = {"model": _label(raw["model"])}
        for side in ("before", "after"):
            if (raw[side].get("scope", "all") != "all" or raw[side].get("papers", 24) != 24
                    or raw[side].get("track", track) != track):
                raise ValueError("Mixed comparison scope")
            row[side] = {k: _rate(raw[side][k]) for k in ("exact", "reviewed")}
            row[side].update({k: _number(raw[side][k], maximum=24)
                              for k in ("parse_errors", "output_cap_papers")})
        rows.append(row)
    if not rows or len({r["model"] for r in rows}) != len(rows):
        raise ValueError("Missing or duplicate model")
    return rows


def _published_limits(stored):
    if ((stored["papers"], stored["track"], stored["low"], stored["high"]) != (24, "B", 2048, 4096)
            or stored.get("scope", "all") != "all"):
        raise ValueError("Unknown comparison")
    rows = _published_rows(stored["rows"], "B")
    tracks = stored.get("by_track", {"B": rows})
    if "B" not in tracks or not set(tracks) <= set(_TRACKS):
        raise ValueError("Unexpected paired tracks")
    by_track = {t: _published_rows(items, t) for t, items in tracks.items()}
    models = {r["model"] for r in rows}
    if by_track["B"] != rows or any({r["model"] for r in items} != models for items in by_track.values()):
        raise ValueError("Different paired models")
    return dict(source="published", papers=24, track="B", low=2048, high=4096, rows=rows, by_track=by_track)


def _paper_scores(text, limits, baseline):
    """Verify both scoring stages on the same papers before exposing any paired counts."""
    references, predictions, groups = {}, {}, {}
    stages = {"exact": "exact", "fact_reviewed": "reviewed"}
    expected = {(track, row["model"], stage): row for track, rows in limits["by_track"].items()
                for row in rows for stage in stages}
    original = {(r["run_id"], r["track"], r["stage"], r["pmid"]): r for r in baseline}
    if len(original) != len(baseline):
        raise ValueError("Ambiguous reference scores")
    rows = csv.DictReader(io.StringIO(text), strict=True)
    if not rows.fieldnames or len(rows.fieldnames) != len(set(rows.fieldnames)):
        raise ValueError("Invalid paired score header")
    result = []
    for r in rows:
        key = r["track"], r["model"], r["stage"]
        pmid = r["pmid"]
        group = groups.setdefault(key, {})
        if (key not in expected or None in r or not re.fullmatch("[1-9][0-9]{0,9}", pmid)
                or pmid in group or r.get("scope", "all") != "all"):
            raise ValueError("Unknown or duplicate paired paper score")
        if original:
            old = original[r["run_id_2048"], r["track"], r["stage"], pmid]
            if any(old[k] != r[k + "_2048"] for k in ("TP", "FP", "FN", "parse_error", "output_cap")):
                raise ValueError("Reference paper score mismatch")
        row = dict(track=r["track"], model=r["model"], stage=r["stage"], pmid=pmid)
        for side, cap in (("before", "2048"), ("after", "4096")):
            counts = {k: _number(r[k + "_" + cap]) for k in ("TP", "FP", "FN")}
            for key_out, field in (("parse_error", "parse_error"), ("hit", "output_cap")):
                counts[key_out] = {"True": True, "False": False}[r[field + "_" + cap]]
            gold = counts["TP"] + counts["FN"]
            attempts = counts["TP"] + counts["FP"], counts["parse_error"], counts["hit"]
            case = r["track"], r["model"], pmid, side
            if references.setdefault(pmid, gold) != gold or predictions.setdefault(case, attempts) != attempts:
                raise ValueError("Different paper inputs or predictions between scoring stages")
            row[side] = counts
        group[pmid] = row
        result.append(row)
    if len(references) != limits["papers"] or groups.keys() != expected.keys():
        raise ValueError("Incomplete paired results")
    for key, group in groups.items():
        if group.keys() != references.keys():
            raise ValueError("Different papers across comparisons")
        for side in ("before", "after"):
            summary = expected[key][side]
            tp, fp, fn, errors, hits = (sum(r[side][k] for r in group.values())
                                        for k in ("TP", "FP", "FN", "parse_error", "hit"))
            f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
            if (f1 != summary[stages[key[2]]] or errors != summary["parse_errors"]
                    or hits != summary["output_cap_papers"]):
                raise ValueError("Paired scores disagree with summary")
    return result


def reports(root: Path) -> dict:
    """List complete comparison tables. Refreshing the view discovers new checkpoints."""
    root = Path(root).resolve()
    experiments = root / "results/experiments"
    local = root / "outputs/evaluation"
    candidates = [(experiments / name, "published") for name in (_V2, _V1, _EVIDENCE)]
    if local.is_dir() and not (root / "outputs").is_symlink() and not local.is_symlink():
        for folder in sorted(local.iterdir()):
            if folder.is_symlink() or not (folder / "run_plan.json").is_file():
                continue
            if re.fullmatch(r"task1_gold26_(?:(?:core|extension|flex|kimi3)_)?(?:anchor\d*|part\d+|pilot|screen|answer\d+)", folder.name):
                continue  # Individual blocks overlap the cumulative studies.
            candidates.append((folder, "local"))
    studies, anchors = [], {}
    skipped = 0
    limits = None
    published_method = None
    for folder, source in candidates:
        try:
            if folder.resolve() != folder or not (folder / "comparison_manifest.json").is_file():
                continue
            study, internal, archived = _study(folder, source)
            if archived:
                limits, published_method = archived, internal[3]
            if folder.name in (_V2, _ANCHOR) and source == "local":
                anchors[folder.name] = internal
            if folder.name == _V2 and any(r["title"] == study["title"] for r in studies):
                continue
            studies.append(study)
        except _ERRORS:
            skipped += 1
    if _V2 in anchors and _ANCHOR in anchors:
        try:
            local_limits, ids = _compare_limits(anchors[_V2], anchors[_ANCHOR])
            if limits and "paper_scores" in limits:
                details = limits["paper_scores"]
                if (published_method == anchors[_V2][3] and limits["by_track"] == local_limits["by_track"]
                        and {r["pmid"] for r in details} == ids):
                    local_limits["paper_scores"] = details
                else:
                    skipped += 1
            limits = local_limits
        except _ERRORS:
            skipped += 1
    titles = [s["title"] for s in studies]
    for s in studies:
        if titles.count(s["title"]) > 1:
            s["title"] += " · " + s["id"][:6]
    studies.sort(key=lambda s: (not s["title"].startswith("Core · primary"), -s["papers"],
                                0 if s["policy"] == "v2" and s["judge_model"] else 1,
                                bool(s["evidence"]), s["title"]))
    return dict(studies=studies, limits=limits, skipped=skipped)
