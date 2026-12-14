"""Compare label-informed all-gene (A1) and per-gene (A2) evaluations.

The comparison is deliberately performed from saved ``evaluation_state.json``
files.  It therefore never reparses or repairs model output, and both tracks
retain the exact deterministic scoring policy used by the evaluator.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path


SCHEMA_VERSION = "1.0"
SCORED_STATUSES = ("TP", "FP", "FN")
QUALITY_FIELDS = (
    "content_evaluable",
    "strict_valid",
    "json_valid",
    "schema_valid",
    "target_genes_valid",
    "statement_templates_valid",
    "verbatim_evidence_valid",
    "parse_error",
    "hit_output_token_limit",
    "prompt_truncated",
)
NUMERIC_FIELDS = ("input_tokens", "output_tokens", "elapsed_seconds")


def _safe_div(numerator: float, denominator: float):
    return numerator / denominator if denominator else 0.0


def _round(value):
    return round(value, 4)


def _normalize_gene(value):
    value = re.sub(r"\s+", " ", str(value or "")).strip().lower().replace("_", " ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9-]+", " ", value)).strip()


def _load_state(directory):
    directory = Path(directory)
    path = directory / "evaluation_state.json"
    if not path.is_file():
        raise FileNotFoundError(f"Evaluation state not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload.get("fact_rows"), list) or not isinstance(
        payload.get("run_rows"), list
    ):
        raise ValueError(f"Invalid evaluation state (missing fact_rows/run_rows): {path}")
    return payload, path


def _load_targets(path):
    targets = {}
    with Path(path).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            pmid = str(record.get("pmid", ""))
            if not pmid:
                raise ValueError(f"Missing PMID in {path}:{line_number}")
            targets[pmid] = {
                _normalize_gene(gene) for gene in record.get("target_genes", []) if gene
            }
    return targets


def _rows_by_pmid(rows):
    result = {}
    for row in rows:
        pmid = str(row.get("pmid", ""))
        if not pmid:
            continue
        if pmid in result:
            raise ValueError(f"Evaluation state contains duplicate run row for PMID {pmid}")
        result[pmid] = row
    return result


def _metric(rows):
    counts = {status: sum(row.get("status") == status for row in rows) for status in SCORED_STATUSES}
    precision = _safe_div(counts["TP"], counts["TP"] + counts["FP"])
    recall = _safe_div(counts["TP"], counts["TP"] + counts["FN"])
    f1 = _safe_div(2 * precision * recall, precision + recall)
    return {
        **counts,
        "precision": _round(precision),
        "recall": _round(recall),
        "f1": _round(f1),
    }


def _primary_scored_rows(rows, targets_by_pmid):
    """Scope GT to targets and penalize every out-of-target prediction.

    A native TP outside the requested targets is an accurate *paper* fact but
    still violates Test A's extraction scope.  Score it as a primary FP using
    a temporary row; never alter the saved native evaluation state.
    """
    scored = []
    for row in rows:
        status = row.get("status")
        in_scope = _normalize_gene(row.get("gene")) in targets_by_pmid[
            str(row.get("pmid"))
        ]
        if status == "FP" or (in_scope and status in {"TP", "FN"}):
            scored.append(row)
        elif status == "TP":
            scored.append({**row, "status": "FP"})
    return scored


def _numeric(value):
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _quality(run_rows):
    paper_count = len(run_rows)
    result = {"paper_count": paper_count}
    for field in QUALITY_FIELDS:
        count = sum(bool(row.get(field)) for row in run_rows)
        result[f"{field}_paper_count"] = count
        result[f"{field}_paper_rate"] = _round(_safe_div(count, paper_count))
    for field in NUMERIC_FIELDS:
        values = [_numeric(row.get(field)) for row in run_rows]
        values = [value for value in values if value is not None]
        result[f"{field}_available_papers"] = len(values)
        result[f"total_{field}"] = _round(sum(values)) if values else None
        result[f"mean_{field}_per_paper"] = (
            _round(_safe_div(sum(values), len(values))) if values else None
        )
    return result


def _track_summary(state, pmids, target_genes):
    pmid_set = set(pmids)
    fact_rows = [row for row in state["fact_rows"] if str(row.get("pmid")) in pmid_set]
    eligible_rows = [row for row in fact_rows if row.get("status") in SCORED_STATUSES]
    primary_rows = _primary_scored_rows(eligible_rows, target_genes)
    native_prediction_rows = [
        row for row in eligible_rows if row.get("status") in {"TP", "FP"}
    ]
    out_of_scope_predictions = [
        row
        for row in native_prediction_rows
        if _normalize_gene(row.get("gene")) not in target_genes[str(row.get("pmid"))]
    ]
    by_pmid = _rows_by_pmid(state["run_rows"])
    run_rows = [by_pmid[pmid] for pmid in pmids]
    models = sorted({str(row.get("model", "")) for row in run_rows if row.get("model")})
    tests = sorted({str(row.get("test", "")) for row in run_rows if row.get("test")})
    run_ids = sorted({str(row.get("run_id", "")) for row in run_rows if row.get("run_id")})
    return {
        "run_ids": run_ids,
        "models": models,
        "tests": tests,
        "overlap_paper_count": len(pmids),
        "target_gene_count": sum(len(target_genes[pmid]) for pmid in pmids),
        "primary_target_gene_scope": _metric(primary_rows),
        "secondary_native_all_ground_truth_scope": _metric(eligible_rows),
        "out_of_target_scored_prediction_count": len(out_of_scope_predictions),
        "run_quality": _quality(run_rows),
    }


def _delta(a1, a2):
    result = {}
    for scope in (
        "primary_target_gene_scope",
        "secondary_native_all_ground_truth_scope",
    ):
        result[scope] = {
            key: _round(a2[scope][key] - a1[scope][key])
            for key in ("TP", "FP", "FN", "precision", "recall", "f1")
        }
    result["run_quality"] = {}
    for field in NUMERIC_FIELDS:
        key = f"total_{field}"
        left, right = a1["run_quality"].get(key), a2["run_quality"].get(key)
        result["run_quality"][f"delta_{key}"] = (
            _round(right - left) if left is not None and right is not None else None
        )
        result["run_quality"][f"a2_over_a1_{key}_ratio"] = (
            _round(right / left)
            if left not in (None, 0) and right is not None
            else None
        )
    return result


def _per_paper_rows(states, pmids, targets):
    output = []
    for pmid in pmids:
        row = {"pmid": pmid, "target_gene_count": len(targets[pmid])}
        for label, state in states.items():
            paper_facts = [
                fact
                for fact in state["fact_rows"]
                if str(fact.get("pmid")) == pmid and fact.get("status") in SCORED_STATUSES
            ]
            primary = _primary_scored_rows(paper_facts, targets)
            run = _rows_by_pmid(state["run_rows"])[pmid]
            for key, value in _metric(primary).items():
                row[f"{label}_primary_{key}"] = value
            for key, value in _metric(paper_facts).items():
                row[f"{label}_native_{key}"] = value
            for key in QUALITY_FIELDS + NUMERIC_FIELDS:
                row[f"{label}_{key}"] = run.get(key, "")
        row["delta_primary_f1"] = _round(row["a2_primary_f1"] - row["a1_primary_f1"])
        output.append(row)
    return output


def _flatten_track(label, track):
    row = {"track": label}
    for key in ("run_ids", "models", "tests"):
        row[key] = ";".join(track[key])
    for key in ("overlap_paper_count", "target_gene_count", "out_of_target_scored_prediction_count"):
        row[key] = track[key]
    for scope_name, prefix in (
        ("primary_target_gene_scope", "primary"),
        ("secondary_native_all_ground_truth_scope", "native"),
    ):
        for key, value in track[scope_name].items():
            row[f"{prefix}_{key}"] = value
    row.update(track["run_quality"])
    return row


def _write_csv(path, rows):
    rows = list(rows)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def compare_tracks(a1_evaluation, a2_evaluation, papers, output_dir):
    """Compare two saved tracked evaluations on their PMID intersection."""
    a1, a1_path = _load_state(a1_evaluation)
    a2, a2_path = _load_state(a2_evaluation)
    targets = _load_targets(papers)
    from curatebench_evaluation import load_prepared_papers
    from .review_provenance import matching_policy, verify_comparison_inputs
    paper_records = load_prepared_papers(papers)
    source_cache = {}
    for state, path, track in ((a1, a1_path, "A1"), (a2, a2_path, "A2")):
        verify_comparison_inputs(state, path, track, paper_records, source_cache)
    if matching_policy(a1) != matching_policy(a2):
        raise ValueError("Cannot compare different fact matching policies")
    a1_runs = _rows_by_pmid(a1["run_rows"])
    a2_runs = _rows_by_pmid(a2["run_rows"])
    attempted = set(a1_runs) & set(a2_runs)
    scorable = {p for p in attempted if all(r[p].get("evaluation_status","evaluated") == "evaluated"
                                           for r in (a1_runs, a2_runs))}
    overlap = sorted(scorable, key=lambda value: (not value.isdigit(), int(value) if value.isdigit() else value))
    if not overlap:
        raise ValueError("A1 and A2 evaluations have no overlapping PMIDs eligible for scoring")
    missing_papers = [pmid for pmid in overlap if pmid not in targets]
    if missing_papers:
        raise ValueError(
            "Prepared papers are missing overlapping PMIDs: " + ", ".join(missing_papers)
        )

    track_summaries = {
        "a1": _track_summary(a1, overlap, targets),
        "a2": _track_summary(a2, overlap, targets),
    }
    warnings = []
    if attempted - scorable:
        warnings.append(f"Excluded {len(attempted - scorable)} common paper(s) without completed annotation.")
    if track_summaries["a1"]["models"] != track_summaries["a2"]["models"]:
        warnings.append("A1 and A2 model identifiers differ; performance is not a controlled track comparison.")
    if track_summaries["a1"]["tests"] != track_summaries["a2"]["tests"]:
        warnings.append("A1 and A2 test labels differ; performance is not a controlled track comparison.")

    result = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "comparison": "A1 targeted all genes per call vs A2 targeted one gene per call",
        "policy": {
            "paper_scope": "intersection of attempted/evaluated PMID rows in both evaluation states",
            "primary_score": (
                "TP/FN restricted to prepared target genes; all scored FP retained; "
                "out-of-target native TP scored as primary FP"
            ),
            "secondary_score": "native scored rows for all ground-truth genes; no output repair",
            "score_stage": "deterministic pre-judge",
        },
        "inputs": {
            "a1_evaluation_state": str(a1_path),
            "a2_evaluation_state": str(a2_path),
            "prepared_papers": str(Path(papers)),
        },
        "overlap_pmids": overlap,
        "excluded_unannotated_pmids": sorted(attempted - scorable),
        "tracks": track_summaries,
        "a2_minus_a1": _delta(track_summaries["a1"], track_summaries["a2"]),
        "warnings": warnings,
    }
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "comparison.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    _write_csv(
        output_dir / "track_summary.csv",
        [_flatten_track("A1", track_summaries["a1"]), _flatten_track("A2", track_summaries["a2"])],
    )
    _write_csv(output_dir / "per_paper.csv", _per_paper_rows({"a1": a1, "a2": a2}, overlap, targets))
    result["output_dir"] = str(output_dir)
    return result


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--a1-evaluation", required=True, help="A1 evaluation output directory")
    parser.add_argument("--a2-evaluation", required=True, help="A2 evaluation output directory")
    parser.add_argument("--papers", default="data/prepared/papers.jsonl")
    parser.add_argument("--output-dir", required=True)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    result = compare_tracks(
        args.a1_evaluation, args.a2_evaluation, args.papers, args.output_dir
    )
    primary = result["tracks"]
    print(f"overlap_papers={len(result['overlap_pmids'])}")
    print(
        "primary_target_gene_f1: "
        f"A1={primary['a1']['primary_target_gene_scope']['f1']:.4f} "
        f"A2={primary['a2']['primary_target_gene_scope']['f1']:.4f}"
    )
    print(f"outputs={result['output_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
