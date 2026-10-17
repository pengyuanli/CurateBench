"""Publish a small, auditable inference/evaluation bundle for a paper pilot.

Only explicitly named runs are read. The exporter copies the files needed to
inspect each selected PMID and the small evaluation/judge artifacts, never a
model cache or the full prepared-paper dataset. Source files are not changed.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .experiment import sha256_file


SCHEMA_VERSION = "1.0"
MAX_PAPERS = 20
MAX_FILE_BYTES = 2_000_000
MAX_BUNDLE_BYTES = 25_000_000
RUN_FILES = ("manifest.json", "summary.json")
PAPER_FILES = (
    ("prompts", ".txt"),
    ("raw", ".txt"),
    ("parsed", ".json"),
    ("metadata", ".json"),
)
CALL_FILES = ("prompt.txt", "raw.txt", "parsed.json", "metadata.json")
EVALUATION_FILES = (
    "evaluation_manifest.json",
    "evaluation_state.json",
    "summary.json",
    "fact_level.csv",
    "evidence_level.csv",
    "model_summary.csv",
    "run_quality.csv",
    "judge_requests.jsonl",
    "judge_prompt_bundle.jsonl",
)
JUDGED_FILES = (
    "judge_summary.json",
    "fact_level_judged.csv",
    "evidence_level_judged.csv",
    "model_summary_judged.csv",
)
COMPARISON_FILES = (
    "comparison.json",
    "category_scores.csv",
    "track_summary.csv",
    "per_paper.csv",
    "summary.csv",
    "report.md",
)


def _named_paths(values: list[str], option: str) -> dict[str, Path]:
    result = {}
    for value in values:
        label, separator, directory = value.partition("=")
        if not separator or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", label) or not directory:
            raise ValueError(f"{option} needs LABEL=PATH, with a simple label: {value!r}")
        if label in result:
            raise ValueError(f"Duplicate {option} label: {label}")
        result[label] = Path(directory)
    return result


def _source_hint(path: Path, repo_root: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return str(resolved)


def _json_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def publish_experiment(
    *,
    output: str | Path,
    runs: dict[str, str | Path],
    evaluations: dict[str, str | Path],
    judged: dict[str, str | Path] | None = None,
    decisions: dict[str, str | Path] | None = None,
    comparison: str | Path | None = None,
    comparison_exact: str | Path | None = None,
    pmids: list[str] | None = None,
    repo_root: str | Path = ".",
) -> dict:
    """Copy a fixed, bounded experiment subset without replacing existing data.

    The returned manifest is also written to ``output/bundle_manifest.json``.
    Existing output directories are rejected, including identical prior exports.
    """
    output = Path(output)
    repo_root = Path(repo_root)
    judged = judged or {}
    decisions = decisions or {}
    if not runs or set(runs) != set(evaluations):
        raise ValueError("Provide matching, nonempty --run and --evaluation labels")
    if not set(judged) <= set(runs) or not set(decisions) <= set(runs):
        raise ValueError("Judged/decision labels must be present in --run")
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing bundle: {output}")

    resolved_runs = {label: Path(path).resolve(strict=True) for label, path in runs.items()}
    resolved_evaluations = {
        label: Path(path).resolve(strict=True) for label, path in evaluations.items()
    }
    resolved_judged = {label: Path(path).resolve(strict=True) for label, path in judged.items()}
    resolved_decisions = {label: Path(path).resolve(strict=True) for label, path in decisions.items()}
    resolved_comparison = Path(comparison).resolve(strict=True) if comparison else None
    resolved_comparison_exact = Path(comparison_exact).resolve(strict=True) if comparison_exact else None
    source_roots = [*resolved_runs.values(), *resolved_evaluations.values(), *resolved_judged.values()]
    if resolved_comparison:
        source_roots.append(resolved_comparison)
    if resolved_comparison_exact:
        source_roots.append(resolved_comparison_exact)
    if any(output.resolve().is_relative_to(source) for source in source_roots):
        raise ValueError("Bundle output must not be inside any source directory")

    plan: list[tuple[Path, Path]] = []
    metadata: dict[str, dict] = {}
    all_pmids: list[str] | None = None

    def add(source: Path, destination: Path, *, required: bool = True) -> None:
        if not source.is_file():
            if required:
                raise FileNotFoundError(f"Missing required source file: {source}")
            return
        if source.is_symlink():
            raise ValueError(f"Refusing symlink source file: {source}")
        if source.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(f"Source exceeds {MAX_FILE_BYTES} bytes: {source}")
        plan.append((source, destination))

    for label in sorted(resolved_runs):
        run_dir = resolved_runs[label]
        eval_dir = resolved_evaluations[label]
        run_manifest_path = run_dir / "manifest.json"
        eval_manifest_path = eval_dir / "evaluation_manifest.json"
        run_manifest = _json_object(run_manifest_path)
        eval_manifest = _json_object(eval_manifest_path)
        selected = [str(item) for item in run_manifest.get("data", {}).get("selected_pmids", [])]
        if not selected or len(selected) != len(set(selected)):
            raise ValueError(f"Missing or duplicate selected PMIDs in {run_manifest_path}")
        if any(not re.fullmatch(r"\d+", pmid) for pmid in selected):
            raise ValueError(f"Non-numeric selected PMID in {run_manifest_path}")
        chosen = [str(pmid) for pmid in pmids] if pmids else selected
        if not chosen or len(chosen) != len(set(chosen)) or not set(chosen) <= set(selected):
            raise ValueError(f"Requested PMIDs are not a unique subset of run {label}")
        if len(chosen) > MAX_PAPERS:
            raise ValueError(f"Bundle exceeds {MAX_PAPERS} papers; specify a smaller --paper-id subset")
        if all_pmids is None:
            all_pmids = chosen
        elif set(all_pmids) != set(chosen):
            raise ValueError("Every run must cover the same exported PMIDs")

        eval_source = eval_manifest.get("source", {})
        if eval_source.get("run_id") != run_manifest.get("run_id"):
            raise ValueError(f"Evaluation {label} references a different run ID")
        if eval_source.get("run_manifest_sha256") != sha256_file(run_manifest_path):
            raise ValueError(f"Evaluation {label} references a different run manifest hash")

        for name in RUN_FILES:
            add(run_dir / name, Path("inference") / label / name)
        for pmid in chosen:
            for folder, extension in PAPER_FILES:
                name = pmid + extension
                add(run_dir / folder / name, Path("inference") / label / folder / name)
            call_root = run_dir / "calls" / pmid
            if run_manifest.get("experiment_track") == "A2" and not call_root.is_dir():
                raise FileNotFoundError(f"A2 call records are missing for PMID {pmid}: {call_root}")
            if call_root.exists():
                if not call_root.is_dir() or call_root.is_symlink():
                    raise ValueError(f"Invalid call directory: {call_root}")
                for call_dir in sorted(call_root.iterdir()):
                    if not call_dir.is_dir() or call_dir.is_symlink() or not re.fullmatch(
                        r"[A-Za-z0-9_.-]+", call_dir.name
                    ):
                        raise ValueError(f"Invalid call directory: {call_dir}")
                    for name in CALL_FILES:
                        add(
                            call_dir / name,
                            Path("inference") / label / "calls" / pmid / call_dir.name / name,
                        )

        for name in EVALUATION_FILES:
            add(eval_dir / name, Path("evaluation") / label / name)
        judged_dir = resolved_judged.get(label)
        if judged_dir:
            for name in JUDGED_FILES:
                add(judged_dir / name, Path("judged") / label / name)
        decision_file = resolved_decisions.get(label)
        if decision_file:
            add(decision_file, Path("judged") / label / "decisions.jsonl")
        metadata[label] = {
            "run_id": run_manifest.get("run_id"),
            "run_source": _source_hint(run_dir, repo_root),
            "evaluation_source": _source_hint(eval_dir, repo_root),
            "judged_source": _source_hint(judged_dir, repo_root) if judged_dir else None,
            "decisions_source": _source_hint(decision_file, repo_root) if decision_file else None,
            "exported_pmids": chosen,
            "run_selected_pmids": selected,
        }

    for source_dir, destination_dir in (
        (resolved_comparison, Path("comparison")),
        (resolved_comparison_exact, Path("comparison") / "exact"),
    ):
        if source_dir:
            for name in COMPARISON_FILES:
                add(
                    source_dir / name,
                    destination_dir / name,
                    required=name == "comparison.json",
                )
    destinations = [destination.as_posix() for _, destination in plan]
    if len(destinations) != len(set(destinations)):
        raise ValueError("Multiple sources map to the same bundle destination")
    total_bytes = sum(source.stat().st_size for source, _ in plan)
    if total_bytes > MAX_BUNDLE_BYTES:
        raise ValueError(f"Bundle would exceed {MAX_BUNDLE_BYTES} bytes")

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "description": "Compact source-preserving experiment export; unlisted files were not copied.",
        "tracks": metadata,
        "comparison_source": _source_hint(resolved_comparison, repo_root) if resolved_comparison else None,
        "comparison_exact_source": (
            _source_hint(resolved_comparison_exact, repo_root) if resolved_comparison_exact else None
        ),
        "files": [
            {
                "path": destination.as_posix(),
                "source": _source_hint(source, repo_root),
                "bytes": source.stat().st_size,
                "sha256": sha256_file(source),
            }
            for source, destination in plan
        ],
        "copied_bytes": total_bytes,
    }
    output.mkdir(parents=True, exist_ok=False)
    for source, destination in plan:
        target = output / destination
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if sha256_file(target) != sha256_file(source):
            raise IOError(f"Copy integrity check failed: {target}")
    (output / "bundle_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="New bundle directory (must not already exist)")
    parser.add_argument("--run", action="append", required=True, metavar="LABEL=DIR")
    parser.add_argument("--evaluation", action="append", required=True, metavar="LABEL=DIR")
    parser.add_argument("--judged", action="append", default=[], metavar="LABEL=DIR")
    parser.add_argument("--decisions", action="append", default=[], metavar="LABEL=FILE")
    parser.add_argument(
        "--comparison",
        help="Optional default/judge-adjusted comparison; copied to comparison/",
    )
    parser.add_argument(
        "--comparison-exact",
        help="Optional deterministic pre-judge comparison; copied to comparison/exact/",
    )
    parser.add_argument("--paper-id", action="append", dest="pmids", help="Export only this PMID")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    manifest = publish_experiment(
        output=args.output,
        runs=_named_paths(args.run, "--run"),
        evaluations=_named_paths(args.evaluation, "--evaluation"),
        judged=_named_paths(args.judged, "--judged"),
        decisions=_named_paths(args.decisions, "--decisions"),
        comparison=args.comparison,
        comparison_exact=args.comparison_exact,
        pmids=args.pmids,
    )
    print(json.dumps({"output": args.output, "tracks": list(manifest["tracks"]), "copied_bytes": manifest["copied_bytes"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
