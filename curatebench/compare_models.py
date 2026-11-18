"""Compare named extractors on matched prepared papers and tracks."""

from __future__ import annotations

import argparse
import csv
import io
import json
from math import fsum
from pathlib import Path

from curatebench_evaluation import SCORED_TASK1_CATEGORIES

from .compare_experiments import _curated_gene_sets, _gene_discovery
from .compare_tracks import _load_targets, _metric, _primary_scored_rows
from .experiment import atomic_json, atomic_text, sha256_file
from .export_subset import _selection_pmids


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _csv(path: Path, rows: list[dict]) -> None:
    if rows:
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        atomic_text(path, stream.getvalue())


def compare_models(plan_file: str | Path, output: str | Path) -> dict:
    """Write exact and, when complete, reviewed scores on common PMIDs."""
    plan_file, output = Path(plan_file), Path(output)
    plan = _read(plan_file)
    targets = _load_targets(plan["dataset"])
    model_names = plan["models"]
    coverage = {}
    sources = {}
    groups = {}

    for cohort, config in plan["cohorts"].items():
        selected = _selection_pmids(Path(config["selection"]))
        for track, evaluations in config["evaluations"].items():
            reports = {}
            review_locations = config.get("review_locations", {}).get(track, {})
            available = {
                model: (Path(directory) / "evaluation_state.json")
                for model, directory in evaluations.items()
            }
            present = {model: path for model, path in available.items() if path.is_file()}
            key = f"{cohort}:{track}"
            coverage[key] = {
                "selected_papers": len(selected),
                "missing_models": sorted(set(available) - set(present)),
            }
            expected_sources = set()
            for model, path in present.items():
                state = _read(path)
                evaluation_source = _read(path.with_name("evaluation_manifest.json"))["source"]
                expected_sources.add(evaluation_source["ground_truth_sha256"])
                by_pmid = {str(row["pmid"]): row for row in state["run_rows"]}
                if len(by_pmid) != len(state["run_rows"]) or set(by_pmid) - set(selected):
                    raise ValueError(f"Unexpected attempted papers in {path}")
                if any(row["model"] != model_names[model]["id"] for row in by_pmid.values()):
                    raise ValueError(f"Model ID mismatch in {path}")
                reports[model] = {"runs": by_pmid, "exact": state["fact_rows"]}
                info = {
                    "evaluation_state": str(path), "sha256": sha256_file(path),
                    "ground_truth_sha256": evaluation_source["ground_truth_sha256"],
                    "run_manifest_sha256": evaluation_source["run_manifest_sha256"],
                    "attempted": len(by_pmid),
                    "fact_review_requests": sum(r["task"] == "task1_fact_equivalence" for r in state["judge_requests"]),
                    "evidence_review_requests": sum(r["task"] == "task2_evidence_support" for r in state["judge_requests"]),
                }
                review_root = Path(review_locations.get(model, config["review_directory"]))
                review_path = review_root / "manifest.json"
                review = _read(review_path) if review_path.exists() else None
                judged = review_root / model / track
                review_id = f"{model}_{track}"
                if review and "task1_fact_equivalence" in review.get("tasks", []) and review_id in review["judged"]:
                    reviewed_state = Path(review["states"][review_id])
                    if reviewed_state.resolve() != path.resolve():
                        raise ValueError(f"Judge decisions refer to a different evaluation: {reviewed_state}")
                    summary = review["judged"][review_id]
                    info["judge_coverage"] = {
                        field: summary[field] for field in ("score_stage", "request_count", "recognized_decision_count")
                    }
                    if summary["score_stage"] == "judge_adjusted_complete" and not summary["unknown_decision_count"]:
                        with (judged / "fact_level_judged.csv").open(newline="", encoding="utf-8") as handle:
                            reports[model]["fact_reviewed"] = list(csv.DictReader(handle))
                        info["decisions_sha256"] = sha256_file(judged / "decisions.jsonl")
                sources[f"{cohort}:{track}:{model}"] = info
            if len(expected_sources) > 1:
                raise ValueError(f"Ground-truth dataset hashes differ for {key}")
            coverage[key]["attempted_by_model"] = {model: len(report["runs"]) for model, report in reports.items()}
            if len(reports) == len(available):
                common = set.intersection(*(set(report["runs"]) for report in reports.values()))
                coverage[key]["common_pmids"] = [pmid for pmid in selected if pmid in common]
                if common:
                    groups[cohort, track] = common, reports

    for track in plan.get("pooled_tracks", []):
        components = [groups.get((cohort, track)) for cohort in plan["cohorts"]]
        if any(component is None for component in components):
            continue
        common = set().union(*(component[0] for component in components))
        if sum(len(component[0]) for component in components) != len(common):
            raise ValueError("Pooling would count some papers more than once")
        models = set.intersection(*(set(component[1]) for component in components))
        if any(set(component[1]) != models for component in components):
            raise ValueError("Pooled components must have the same models")
        merged = {}
        for model in model_names:
            if model not in models:
                continue
            extracts = [component[1][model] for component in components]
            merged[model] = {
                "runs": {pmid: run for extract in extracts for pmid, run in extract["runs"].items()},
                "exact": [row for extract in extracts for row in extract["exact"]],
            }
            if all("fact_reviewed" in extract for extract in extracts):
                merged[model]["fact_reviewed"] = [row for extract in extracts for row in extract["fact_reviewed"]]
        groups["pooled", track] = common, merged

    scores, papers, categories, gene_scores = [], [], [], []
    for (cohort, track), (common, reports) in groups.items():
        if track == "B" and plan.get("score_gene_discovery"):
            reference_genes = _curated_gene_sets(plan["dataset"], common)
            states = {model: {"run_rows": list(report["runs"].values())} for model, report in reports.items()}
            discovery, _ = _gene_discovery(states, common, reference_genes)
            for model, row in discovery.items():
                gene_scores.append({"cohort": cohort, "model": model_names[model]["label"], **row})
        stages = ["exact"]
        if all("fact_reviewed" in report for report in reports.values()):
            stages.append("fact_reviewed")
        for pmid in common:
            counts = {report["runs"][pmid]["ground_truth_fact_count"] for report in reports.values()}
            if len(counts) != 1:
                raise ValueError(f"Mismatched ground-truth denominators: {cohort} {track} {pmid}")
        for stage in stages:
            for model, report in reports.items():
                context = {"cohort": cohort, "track": track, "stage": stage, "model": model_names[model]["label"]}
                runs = [report["runs"][pmid] for pmid in common]
                cap = model_names[model].get("completion_cap")
                fact_rows = [row for row in report[stage] if str(row["pmid"]) in common]
                metrics = {"all": _metric(fact_rows)}
                if track != "B":
                    metrics["target"] = _metric(_primary_scored_rows(fact_rows, targets))
                for category in SCORED_TASK1_CATEGORIES:
                    category_rows = [row for row in fact_rows if row["category"] == category]
                    categories.append({**context, "category": category, "papers": len(common),
                                       **_metric(category_rows)})
                for scope, metric in metrics.items():
                    scores.append({
                        **context, "scope": scope, "papers": len(common), **metric,
                        "strict_valid": sum(bool(run["strict_valid"]) for run in runs),
                        "content_evaluable": sum(bool(run["content_evaluable"]) for run in runs),
                        "parse_errors": sum(bool(run["parse_error"]) for run in runs),
                        "completion_cap": cap,
                        "output_cap_papers": sum(bool(run["hit_output_token_limit"]) for run in runs) if cap else "",
                        "input_tokens": sum(int(run["input_tokens"] or 0) for run in runs),
                        "output_tokens": sum(int(run["output_tokens"] or 0) for run in runs),
                        "generation_seconds": round(fsum(float(run["elapsed_seconds"] or 0) for run in runs), 2) or "",
                    })
                if cohort != "pooled":
                    for pmid in sorted(common, key=int):
                        run = report["runs"][pmid]
                        exact_scope = _metric([row for row in fact_rows if str(row["pmid"]) == pmid])
                        papers.append({**context, "pmid": pmid, **exact_scope,
                                       "strict_valid": run["strict_valid"], "parse_error": run["parse_error"],
                                       "output_cap": run["hit_output_token_limit"] if cap else "", "run_id": run["run_id"]})

    if not scores:
        raise ValueError("No common scored papers are available for the models in this plan")
    _csv(output / "scores.csv", scores)
    _csv(output / "per_paper.csv", papers)
    _csv(output / "category_scores.csv", categories)
    tables = ["scores.csv", "per_paper.csv", "category_scores.csv"]
    if gene_scores:
        _csv(output / "gene_discovery.csv", gene_scores)
        tables.append("gene_discovery.csv")
    manifest = {"plan": str(plan_file), "coverage": coverage, "sources": sources,
                "published_tables": {name: sha256_file(output / name) for name in tables
                                     if (output / name).exists()}}
    atomic_json(output / "comparison_manifest.json", manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    compare_models(args.plan, args.output_dir)
    print(f"Matched score tables: {args.output_dir}")


if __name__ == "__main__":
    main()
