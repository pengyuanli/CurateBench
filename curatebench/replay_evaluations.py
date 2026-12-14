"""Re-score the saved extractions in a comparison plan, entirely offline."""

import argparse
import json
from collections import Counter
from pathlib import Path

from curatebench_evaluation import evaluate_tracked_run, load_prepared_papers

from .compare_models import compare_models
from .experiment import atomic_json, sha256_file
from .export_subset import _selection_pmids
from .review_provenance import verify_comparison_inputs


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _predictions(state):
    """Older extractors did not hash every parsed response. Check the archived statements too."""
    return Counter(
        (row["pmid"], row["prediction_id"], row["gene"], row["category"], row["statement"])
        for row in state["fact_rows"] if row.get("prediction_id")
    )


def _sources(plan, pins):
    papers = load_prepared_papers(plan["dataset"])
    cache = {}
    for cohort, group in plan["cohorts"].items():
        selected = _selection_pmids(Path(group["selection"]))
        for track, models in group["evaluations"].items():
            for alias, directory in models.items():
                if any(not name or name in {".", ".."} or Path(name).name != name for name in (cohort, track, alias)):
                    raise ValueError("Cohort, track and model identifiers must be single path components")
                path = Path(directory) / "evaluation_state.json"
                state = _read_json(path)
                manifest = _read_json(path.with_name("evaluation_manifest.json"))
                source = manifest["source"]
                key = f"{cohort}:{track}:{alias}"
                if pins is not None:
                    pin = pins.get(key, {})
                    if pin.get("sha256") != sha256_file(path) or any(
                        source[name] != pin.get(name) for name in ("ground_truth_sha256", "run_manifest_sha256")
                    ):
                        raise ValueError(f"Source disagrees with the archived comparison: {key}")
                verify_comparison_inputs(state, path, track, papers, cache)
                if Counter(row["pmid"] for row in state["run_rows"]) != Counter(selected):
                    raise ValueError(f"Saved attempts differ from the frozen selection: {key}")
                run = Path(source["run_dir"])
                if not (run / "manifest.json").is_file() and path.parent.parent.name == "evaluation":
                    run = path.parent.parent.parent / "inference" / track
                if sha256_file(run / "manifest.json") != source["run_manifest_sha256"]:
                    raise ValueError(f"Extraction manifest differs from the saved evaluation: {key}")
                yield cohort, track, alias, run, selected, _predictions(state)


def replay_evaluations(plan_file, output):
    """Create a fresh comparison from the same articles and predictions under the current policy."""
    plan_file, output = Path(plan_file), Path(output)
    if output.exists():
        raise FileExistsError(f"Choose a new replay output directory: {output}")
    plan = _read_json(plan_file)
    archive = plan_file.with_name("comparison_manifest.json")
    pins = _read_json(archive)["sources"] if archive.is_file() else None
    # Verify all source archives before writing any replay results.
    sources = list(_sources(plan, pins))
    if not sources:
        raise ValueError("The comparison plan has no saved evaluations")
    output.mkdir(parents=True)
    for cohort, group in plan["cohorts"].items():
        group.pop("review_locations", None)
        group["review_directory"] = str(output / "reviews" / cohort)
    for cohort, track, alias, run, selected, predictions in sources:
        directory = output / "evaluations" / cohort / track / alias
        result = evaluate_tracked_run(run, plan["dataset"], directory, paper_ids=selected)
        if Counter(row["pmid"] for row in result["run_rows"]) != Counter(selected):
            raise ValueError(f"Missing or duplicate extraction attempts in {run}")
        if _predictions(result) != predictions:
            raise ValueError(f"Saved prediction statements changed since the original evaluation: {run}")
        plan["cohorts"][cohort]["evaluations"][track][alias] = str(directory)
    plan["replayed_from"] = {"path": str(plan_file), "sha256": sha256_file(plan_file)}
    if archive.is_file():
        plan["replayed_from"]["comparison_manifest_sha256"] = sha256_file(archive)
    # Publish the discoverable plan only after every comparison check has passed.
    pending = output / "pending_plan.json"
    atomic_json(pending, plan)
    receipt = compare_models(pending, output)
    destination = output / "run_plan.json"
    receipt["plan"] = str(destination)
    atomic_json(output / "comparison_manifest.json", receipt)
    pending.replace(destination)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    receipt = replay_evaluations(args.plan, args.output_dir)
    sources = list(receipt["sources"].values())
    print(f"Replayed {len(sources)} evaluations and {sum(s['attempted'] for s in sources)} paper attempts.")
    print(f"Fact pairs awaiting review: {sum(s['fact_review_requests'] for s in sources)}")
    print(f"Exact report: {args.output_dir / 'report.md'}")


if __name__ == "__main__":
    main()
