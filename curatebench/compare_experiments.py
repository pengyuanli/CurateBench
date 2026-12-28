"""Compare the A1, A2, and B Task 1 tracks on the same papers.

The comparison reads saved evaluation states. Optional judged directories replace
only the fact/evidence rows with the decisions applied by ``apply-judge``; this
module never repairs predictions or runs a judge. A1 versus A2 uses the target-
gene scope, while A1 versus blind B uses the *same all-ground-truth scope*.
The latter compares operational policies, not equivalent extraction instructions.
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from curatebench.compare_tracks import (
    QUALITY_FIELDS,
    SCORED_STATUSES,
    _load_state,
    _load_targets,
    _metric,
    _normalize_gene,
    _primary_scored_rows,
    _quality,
    _round,
    _rows_by_pmid,
    _write_csv,
)
from curatebench_evaluation import SCORED_TASK1_CATEGORIES, load_prepared_papers
from .review_provenance import matching_policy, verify_comparison_inputs, verify_review


SCHEMA_VERSION = "1.0"
TRACKS = ("A1", "A2", "B")
GENERATION_FIELDS = (
    "max_input_tokens",
    "max_new_tokens",
    "temperature",
    "top_p",
    "top_k",
    "repetition_penalty",
    "no_repeat_ngram_size",
    "seed",
    "qwen_enable_thinking",
)


def _pmid_sort_key(value):
    return (not value.isdigit(), int(value) if value.isdigit() else value)


def _read_csv(path):
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _load_judged(directory, state, state_path):
    directory = Path(directory)
    summary = json.loads((directory / "judge_summary.json").read_text(encoding="utf-8"))
    if summary.get("score_stage") not in {
        "judge_adjusted_complete",
        "judge_adjusted_partial",
    }:
        raise ValueError(f"Unrecognized judged score stage in {directory}")
    if "tasks" in summary and "task1_fact_equivalence" not in summary["tasks"]:
        raise ValueError(f"Fact comparison requires fact-equivalence review: {directory}")
    verify_review(directory, state, state_path, summary)
    return {
        "fact_rows": _read_csv(directory / "fact_level_judged.csv"),
        "evidence_rows": _read_csv(directory / "evidence_level_judged.csv"),
        "judge_summary": summary,
    }


def _scored_rows(state, pmids):
    pmid_set = set(pmids)
    return [
        row
        for row in state["fact_rows"]
        if str(row.get("pmid")) in pmid_set and row.get("status") in SCORED_STATUSES
    ]


def _curated_gene_sets(papers, pmids):
    """Use all curated facts, not target labels, as the blind-discovery reference."""
    wanted = set(pmids)
    genes = {}
    with Path(papers).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            pmid = str(record.get("pmid", ""))
            if pmid not in wanted:
                continue
            if pmid in genes:
                raise ValueError(f"Duplicate prepared PMID {pmid} at line {line_number}")
            facts = record.get("facts", [])
            if not isinstance(facts, list):
                raise ValueError(f"Prepared facts must be a list for PMID {pmid}")
            genes[pmid] = {
                name
                for fact in facts
                if isinstance(fact, dict)
                if (name := _normalize_gene(fact.get("gene_name")))
            }
    missing = wanted - set(genes)
    if missing:
        raise ValueError("Prepared facts are missing PMIDs: " + ", ".join(sorted(missing)))
    return genes


def _parsed_gene_set(run_row):
    """Read gene names from saved parsed output, including genes without facts."""
    parsed_file = run_row.get("parsed_file")
    if not parsed_file or not Path(parsed_file).is_file():
        return set(), False
    try:
        payload = json.loads(Path(parsed_file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set(), False
    model = str(run_row.get("model", ""))
    if isinstance(payload, dict) and model in payload:
        response = payload[model]
    elif isinstance(payload, dict) and "genes" in payload:
        response = payload["genes"]
    elif isinstance(payload, dict) and "gene_name" in payload:
        response = [payload]
    elif isinstance(payload, dict) and len(payload) == 1:
        response = next(iter(payload.values()))
    else:
        response = payload
    if isinstance(response, dict) and response.get("_parse_error"):
        return set(), False
    if isinstance(response, dict) and isinstance(response.get("genes"), list):
        response = response["genes"]
    if not isinstance(response, list):
        return set(), False
    return {
        name
        for item in response
        if isinstance(item, dict) and not item.get("_parse_error")
        if (name := _normalize_gene(item.get("gene_name")))
    }, True


def _gene_discovery(states, pmids, curated_genes):
    """Return micro counts and per-paper sets on the common attempted papers."""
    per_paper = {pmid: {} for pmid in pmids}
    summaries = {}
    for label, state in states.items():
        runs = _rows_by_pmid(state["run_rows"])
        scored = []
        unavailable = 0
        for pmid in pmids:
            predicted, parsed_available = _parsed_gene_set(runs[pmid])
            truth = curated_genes[pmid]
            tp, fp, fn = predicted & truth, predicted - truth, truth - predicted
            metric = _metric(
                [{"status": "TP"}] * len(tp)
                + [{"status": "FP"}] * len(fp)
                + [{"status": "FN"}] * len(fn)
            )
            per_paper[pmid][label] = {
                **metric,
                "curated_gene_count": len(truth),
                "discovered_gene_count": len(predicted),
                "parsed_gene_list_available": parsed_available,
            }
            scored.extend(
                [{"status": "TP"}] * len(tp)
                + [{"status": "FP"}] * len(fp)
                + [{"status": "FN"}] * len(fn)
            )
            unavailable += not parsed_available
        summaries[label] = {
            **_metric(scored),
            "paper_count": len(pmids),
            "curated_gene_count": sum(len(curated_genes[pmid]) for pmid in pmids),
            "discovered_gene_count": sum(
                per_paper[pmid][label]["discovered_gene_count"] for pmid in pmids
            ),
            "unavailable_parsed_gene_list_paper_count": unavailable,
        }
    return summaries, per_paper


def _evidence_metrics(state, pmids):
    """Summarize reviewed evidence only, never implying unreviewed coverage."""
    pmid_set = set(pmids)
    all_rows = [
        row for row in state.get("evidence_rows", []) if str(row.get("pmid")) in pmid_set
    ]
    judged = [
        row
        for row in all_rows
        if row.get("judge_faithfulness_score") not in (None, "")
    ]
    if not judged:
        return {
            "total_evidence_sentence_count": len(all_rows),
            "reviewed_evidence_sentence_count": 0,
            "reviewed_prediction_fact_count": 0,
            "mean_sentence_faithfulness_1_to_10": None,
            "mean_best_faithfulness_per_reviewed_fact_1_to_10": None,
            "reviewed_fact_any_direct_experimental_rate": None,
            "reviewed_fact_any_hallucinated_evidence_rate": None,
        }

    def _score(row):
        score = float(row["judge_faithfulness_score"])
        if not 1 <= score <= 10:
            raise ValueError("Judged faithfulness must be in the 1–10 range")
        return score

    def _is_true(value):
        return str(value).strip().lower() in {"true", "yes", "1"}

    grouped = {}
    for row in judged:
        grouped.setdefault(row.get("prediction_id", ""), []).append(row)
    fact_groups = list(grouped.values())
    return {
        "total_evidence_sentence_count": len(all_rows),
        "reviewed_evidence_sentence_count": len(judged),
        "reviewed_prediction_fact_count": len(fact_groups),
        "mean_sentence_faithfulness_1_to_10": _round(
            sum(_score(row) for row in judged) / len(judged)
        ),
        "mean_best_faithfulness_per_reviewed_fact_1_to_10": _round(
            sum(max(_score(row) for row in group) for group in fact_groups)
            / len(fact_groups)
        ),
        "reviewed_fact_any_direct_experimental_rate": _round(
            sum(
                any(row.get("judge_evidence_class") == "direct_experimental" for row in group)
                for group in fact_groups
            )
            / len(fact_groups)
        ),
        "reviewed_fact_any_hallucinated_evidence_rate": _round(
            sum(
                any(_is_true(row.get("judge_hallucination")) for row in group)
                for group in fact_groups
            )
            / len(fact_groups)
        ),
    }


def _summarize_track(label, state, pmids, targets):
    by_pmid = _rows_by_pmid(state["run_rows"])
    run_rows = [by_pmid[pmid] for pmid in pmids]
    scored = _scored_rows(state, pmids)
    result = {
        "run_ids": sorted({str(row.get("run_id")) for row in run_rows if row.get("run_id")}),
        "models": sorted({str(row.get("model")) for row in run_rows if row.get("model")}),
        "test_labels": sorted({str(row.get("test")) for row in run_rows if row.get("test")}),
        "source_paper_count": len(by_pmid),
        "common_paper_count": len(pmids),
        "native_all_ground_truth_scope": _metric(scored),
        "run_quality": _quality(run_rows),
    }
    if label != "B":
        result["target_gene_scope"] = _metric(_primary_scored_rows(scored, targets))
        result["target_gene_count"] = sum(len(targets[pmid]) for pmid in pmids)
        result["out_of_target_scored_prediction_count"] = sum(
            row.get("status") in {"TP", "FP"}
            and _normalize_gene(row.get("gene")) not in targets[str(row.get("pmid"))]
            for row in scored
        )
    else:
        result["target_gene_scope"] = None
    if "judge_summary" in state:
        result["judge_score_stage"] = state["judge_summary"]["score_stage"]
        result["reviewed_evidence"] = _evidence_metrics(state, pmids)
    return result


def _run_protocol(state, pmids):
    """Read the immutable inference manifest linked by an evaluated paper."""
    by_pmid = _rows_by_pmid(state["run_rows"])
    metadata_file = by_pmid[pmids[0]].get("metadata_file")
    if not metadata_file:
        return None
    manifest_path = Path(metadata_file).parent.parent / "manifest.json"
    if not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    model = manifest.get("model") or {}
    prompt = manifest.get("prompt") or {}
    generation = manifest.get("generation") or {}
    data = manifest.get("data") or {}
    return {
        "manifest_file": str(manifest_path),
        "model_id": model.get("id"),
        "model_revision": model.get("resolved_revision"),
        "prompt_version": prompt.get("version"),
        "prompt_contract_sha256": prompt.get("contract_sha256"),
        "generation": {field: generation.get(field) for field in GENERATION_FIELDS},
        "dataset_sha256": data.get("dataset_sha256"),
        "selection_file": data.get("selection"),
        "selection_sha256": data.get("selection_sha256"),
        "selected_paper_count": len(data["selected_pmids"])
        if isinstance(data.get("selected_pmids"), list) else None,
        "section_mode": data.get("section_mode"),
    }


def _coverage(states, protocols, row_maps, common):
    """Verify that common-paper scores cover the same frozen selected set."""
    selected_sets = {}
    by_track = {}
    common_set = set(common)
    for label in TRACKS:
        protocol = protocols[label]
        selected = None
        run_ids = {row.get("run_id") for row in states[label]["run_rows"]}
        if protocol is not None and len(run_ids) == 1:
            manifest = json.loads(Path(protocol["manifest_file"]).read_text(encoding="utf-8"))
            pmids = (manifest.get("data") or {}).get("selected_pmids")
            if isinstance(pmids, list):
                selected = {str(pmid) for pmid in pmids}
        selected_sets[label] = selected
        attempted = set(row_maps[label])
        quality = (states[label].get("summary") or {}).get("run_quality") or {}
        summary_count = quality.get("selected_papers")
        by_track[label] = {
            "selected_papers": len(selected) if selected is not None else summary_count,
            "attempted_papers": len(attempted),
            "common_scored_papers": len(common),
            "attempted_outside_common": len(attempted - common_set),
            "selected_not_attempted": len(selected - attempted) if selected is not None else None,
        }

    if any(selected_sets[label] is None for label in TRACKS):
        status = "selection_unverified"
    elif len({frozenset(selected_sets[label]) for label in TRACKS}) != 1:
        status = "selection_mismatch"
    elif all(set(row_maps[label]) == selected_sets[label] == common_set for label in TRACKS):
        status = "complete_selected_set"
    else:
        status = "partial_selected_set"
    return {"status": status, "common_paper_count": len(common), "tracks": by_track}


def _metric_delta(left, right):
    return {
        key: _round(right[key] - left[key])
        for key in ("TP", "FP", "FN", "precision", "recall", "f1")
    }


def _per_paper_rows(states, pmids, targets, gene_per_paper):
    rows = []
    for pmid in pmids:
        row = {"pmid": pmid, "target_gene_count": len(targets[pmid])}
        for label in TRACKS:
            summary = _summarize_track(label, states[label], [pmid], targets)
            key = label.lower()
            for name, value in summary["native_all_ground_truth_scope"].items():
                row[f"{key}_native_{name}"] = value
            if label != "B":
                for name, value in summary["target_gene_scope"].items():
                    row[f"{key}_target_{name}"] = value
            run = _rows_by_pmid(states[label]["run_rows"])[pmid]
            for field in QUALITY_FIELDS + ("elapsed_seconds", "output_tokens"):
                row[f"{key}_{field}"] = run.get(field, "")
            for field, value in gene_per_paper[pmid][label].items():
                row[f"{key}_gene_{field}"] = value
        rows.append(row)
    return rows


def _category_rows(states, pmids, targets, score_stage):
    """Micro-count each scored category on the common papers, by score scope."""
    rows = []
    for label in TRACKS:
        native = _scored_rows(states[label], pmids)
        scopes = [("native_all_ground_truth", native)]
        if label != "B":
            scopes.append(("target_gene", _primary_scored_rows(native, targets)))
        for scope, facts in scopes:
            for category in SCORED_TASK1_CATEGORIES:
                matching = [row for row in facts if row.get("category") == category]
                rows.append(
                    {
                        "score_stage": score_stage,
                        "track": label,
                        "scope": scope,
                        "category": category,
                        "paper_count": len(pmids),
                        **_metric(matching),
                    }
                )
    return rows


def _markdown(result):
    tracks = result["tracks"]
    coverage = result["coverage"]
    lines = [
        "# Task 1 three-track comparison",
        "",
        f"Score stage: `{result['score_stage']}`. "
        f"Common attempted papers scored: {coverage['common_paper_count']}. "
        "See `per_paper.csv` or `comparison.json` for the complete PMID list.",
        "",
        "A1 extracts all supplied target genes in one call; A2 makes one call per supplied "
        "gene; B extracts without a supplied gene list. These are exploratory results "
        "on the common attempted papers.",
        "",
        "## Selection coverage",
        "",
    ]
    coverage_messages = {
        "complete_selected_set": (
            "All papers in the same selected PMID set were attempted by all three "
            "tracks and included in this comparison. This establishes coverage of "
            "that selection, not necessarily of the entire prepared corpus."
        ),
        "partial_selected_set": (
            "The tracks share a selected PMID set, but their attempted sets do not "
            "all match it. This comparison includes only the common attempted subset; "
            "selected papers not attempted in every track are outside the reported "
            "score denominator."
        ),
        "selection_mismatch": (
            "The tracks' frozen selected PMID sets differ. Only their common "
            "attempted PMIDs are compared; this is not a complete selection score."
        ),
        "selection_unverified": (
            "One or more inference manifests lack a selected PMID list. Full "
            "selection coverage cannot be verified from these artifacts."
        ),
    }
    lines.extend([
        coverage_messages[coverage["status"]],
        "",
        "| Track | Selected | Attempted | Common scored | Attempted outside common | Selected not attempted |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for label in TRACKS:
        counts = coverage["tracks"][label]
        lines.append(
            f"| {label} | {('—' if counts['selected_papers'] is None else counts['selected_papers'])} | "
            f"{counts['attempted_papers']} | {counts['common_scored_papers']} | "
            f"{counts['attempted_outside_common']} | "
            f"{('—' if counts['selected_not_attempted'] is None else counts['selected_not_attempted'])} |"
        )
    lines.extend([
        "",
        "Every precision/recall/F1 value below is micro-aggregated over these "
        "common attempted PMIDs. Malformed attempted responses remain in the "
        "denominator; selected-but-unattempted papers do not. Ground-truth fact "
        "denominators are `TP + FN`, and predicted-fact denominators are `TP + FP`.",
        "",
        "## Runs and protocol",
        "",
        "| Track | Evaluated papers | Model revision | Prompt version | "
        "Temperature / top-p | Output cap | Article section mode |",
        "| --- | ---: | --- | --- | ---: | ---: | --- |",
    ])
    for label in TRACKS:
        protocol = result["protocols"][label] or {}
        generation = protocol.get("generation") or {}
        revision = (protocol.get("model_revision") or "unknown")[:12]
        sampling = (
            f"{generation.get('temperature')} / {generation.get('top_p')}"
            if generation else "unknown"
        )
        lines.append(
            f"| {label} | {tracks[label]['source_paper_count']} | {revision} | "
            f"{protocol.get('prompt_version') or 'unknown'} | {sampling} | "
            f"{generation.get('max_new_tokens', 'unknown')} | "
            f"{protocol.get('section_mode') or 'unknown'} |"
        )
    lines.extend([
        "",
        "## Comparable Task 1 scores",
        "",
        "Native scores below use **all annotated genes** in each common paper for every "
        "track. This gives A1 and B the same reference denominator, but A1 was "
        "instructed to extract only selected genes; interpret this as an operational "
        "policy comparison, not equal instructions. Each cell is TP/FP/FN, "
        "precision, recall, F1.",
        "",
        "| Track | TP/FP/FN | Precision | Recall | F1 | Strict-valid papers | Output-cap papers |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for label in TRACKS:
        track = tracks[label]
        native = track["native_all_ground_truth_scope"]
        quality = track["run_quality"]
        lines.append(
            f"| {label} | {native['TP']}/{native['FP']}/{native['FN']} | "
            f"{native['precision']:.3f} | {native['recall']:.3f} | {native['f1']:.3f} | "
            f"{quality['strict_valid_paper_count']}/{quality['paper_count']} | "
            f"{quality['hit_output_token_limit_paper_count']}/{quality['paper_count']} |"
        )
    lines.extend(
        [
            "",
            "For the **A1-versus-A2** question only, the target-gene score restricts "
            "GT recall to supplied genes and counts every out-of-target scored "
            "prediction as FP:",
            "",
            "| Track | TP/FP/FN | Precision | Recall | F1 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for label in ("A1", "A2"):
        metric = tracks[label]["target_gene_scope"]
        lines.append(
            f"| {label} | {metric['TP']}/{metric['FP']}/{metric['FN']} | "
            f"{metric['precision']:.3f} | {metric['recall']:.3f} | {metric['f1']:.3f} |"
        )
    lines.extend(
        [
            "",
            f"A2 minus A1 target F1: {result['a2_minus_a1_target']['f1']:+.3f}. "
            f"B minus A1 native F1: {result['b_minus_a1_native']['f1']:+.3f}.",
            "",
            "## Scores by annotated category",
            "",
            "All three columns below use the native all-GT scope on the common "
            "papers. Each cell is `TP/FP/FN; precision/recall/F1`. "
            "Target-gene-scope category scores for A1/A2 are also in "
            "`category_scores.csv`.",
            "",
            "| Category | A1 | A2 | B |",
            "| --- | --- | --- | --- |",
        ]
    )
    category_rows = {
        (row["category"], row["track"]): row
        for row in result["category_scores"]
        if row["scope"] == "native_all_ground_truth"
    }
    for category in SCORED_TASK1_CATEGORIES:
        cells = []
        for label in TRACKS:
            metric = category_rows[(category, label)]
            cells.append(
                f"{metric['TP']}/{metric['FP']}/{metric['FN']}; "
                f"{metric['precision']:.3f}/{metric['recall']:.3f}/{metric['f1']:.3f}"
            )
        lines.append(f"| {category} | {' | '.join(cells)} |")
    lines.extend(
        [
            "",
            "The evaluator scores five Alliance-annotated categories. Interactions, "
            "pathways, and modifiers are retained but excluded from TP/FP/FN. "
            "Malformed outputs are **not dropped**: parsed content is scored if "
            "available; otherwise all corresponding GT remains FN. Precision is "
            "reported as 0 when no scored prediction exists.",
            "",
            "## Gene discovery (separate from fact correctness)",
            "",
            "The reference set is every distinct `facts[].gene_name` in each prepared "
            "paper. A discovered gene is any distinct `gene_name` in the saved parsed "
            "response, even if it has no extracted facts. Names are normalized and "
            "compared exactly; an unparsable or missing parsed response contributes no "
            "discovered genes and retains every curated gene as FN. B is the blind "
            "gene-discovery result; A1/A2 were given gene labels, so their rows are "
            "diagnostics only. Gene discovery does not indicate gene–term fact correctness.",
            "",
            "| Track | TP/FP/FN | Precision | Recall | F1 | Parsed lists available |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for label in TRACKS:
        discovery = result["gene_discovery"][label]
        lines.append(
            f"| {label}{' (blind)' if label == 'B' else ''} | "
            f"{discovery['TP']}/{discovery['FP']}/{discovery['FN']} | "
            f"{discovery['precision']:.3f} | {discovery['recall']:.3f} | "
            f"{discovery['f1']:.3f} | "
            f"{discovery['paper_count'] - discovery['unavailable_parsed_gene_list_paper_count']}/"
            f"{discovery['paper_count']} |"
        )
    if result["score_stage"].startswith("judge_adjusted"):
        lines.extend(
            [
                "",
                "## Reviewed evidence attached to predictions",
                "",
                "These diagnostics cover reviewed evidence only, not a separate "
                "curated-fact-to-article Task 2 experiment. The comparison script "
                "applies no judgment itself; inspect the saved decisions and "
                "per-track judged outputs for their provenance.",
                "",
                "| Track | Reviewed sentences / supplied | Mean faithfulness (1–10) | "
                "Mean best per reviewed fact (1–10) | Any direct experiment / reviewed fact | "
                "Any hallucinated evidence / reviewed fact |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for label in TRACKS:
            ev = tracks[label]["reviewed_evidence"]

            def _fmt(value):
                return "—" if value is None else f"{value:.3f}"

            lines.append(
                f"| {label} | {ev['reviewed_evidence_sentence_count']}/"
                f"{ev['total_evidence_sentence_count']} | "
                f"{_fmt(ev['mean_sentence_faithfulness_1_to_10'])} | "
                f"{_fmt(ev['mean_best_faithfulness_per_reviewed_fact_1_to_10'])} | "
                f"{_fmt(ev['reviewed_fact_any_direct_experimental_rate'])} | "
                f"{_fmt(ev['reviewed_fact_any_hallucinated_evidence_rate'])} |"
            )
    lines.extend(["", "## Reproduction and caveats", ""])
    for label in TRACKS:
        track = tracks[label]
        paths = result["inputs"]
        lines.append(
            f"- {label}: run `{', '.join(track['run_ids'])}`; "
            f"evaluation `{paths[label]['evaluation_state']}`"
            + (
                f"; judged output `{paths[label]['judged_directory']}`"
                if paths[label].get("judged_directory")
                else ""
            )
            + "."
        )
    lines.append(f"- Prepared paper records: `{result['inputs']['prepared_papers']}`.")
    lines.append("- Detailed paper-level metrics are in `per_paper.csv`; machine-readable "
                 "scores, protocol hashes, and warnings are in `comparison.json`.")
    if result["warnings"]:
        lines.extend(["", "Warnings:", ""])
        lines.extend(f"- {warning}" for warning in result["warnings"])
    return "\n".join(lines) + "\n"


def compare_experiments(
    a1_evaluation,
    a2_evaluation,
    b_evaluation,
    papers,
    output_dir,
    *,
    a1_judged=None,
    a2_judged=None,
    b_judged=None,
):
    """Write a fair common-paper A1/A2/B comparison and Markdown report."""
    evaluation_dirs = dict(zip(TRACKS, (a1_evaluation, a2_evaluation, b_evaluation)))
    judged_dirs = dict(zip(TRACKS, (a1_judged, a2_judged, b_judged)))
    if any(judged_dirs.values()) and not all(judged_dirs.values()):
        raise ValueError("Provide judged outputs for all three tracks or none")
    states, state_paths = {}, {}
    paper_records = load_prepared_papers(papers)
    source_cache = {}
    for label in TRACKS:
        states[label], state_paths[label] = _load_state(evaluation_dirs[label])
        states[label] = verify_comparison_inputs(
            states[label], state_paths[label], label, paper_records, source_cache
        )
    if len({matching_policy(state) for state in states.values()}) > 1:
        raise ValueError("Cannot compare different fact matching policies")
    row_maps = {label: _rows_by_pmid(states[label]["run_rows"]) for label in TRACKS}
    attempted = set.intersection(*(set(rows) for rows in row_maps.values()))
    common = sorted((p for p in attempted if all(rows[p].get("evaluation_status", "evaluated") == "evaluated"
                                                 for rows in row_maps.values())), key=_pmid_sort_key)
    if not common:
        raise ValueError("A1, A2, and B have no common evaluated PMIDs")
    targets = _load_targets(papers)
    missing = [pmid for pmid in common if pmid not in targets or not targets[pmid]]
    if missing:
        raise ValueError("Prepared target genes are missing for PMIDs: " + ", ".join(missing))
    curated_genes = _curated_gene_sets(papers, common)
    for label, expected_test in (("A1", "A"), ("A2", "A"), ("B", "B")):
        actual_tests = {str(row_maps[label][pmid].get("test")) for pmid in common}
        if actual_tests != {expected_test}:
            raise ValueError(f"{label} evaluation must have test={expected_test}; got {actual_tests}")

    warnings = []
    protocols = {label: _run_protocol(states[label], common) for label in TRACKS}
    coverage = _coverage(states, protocols, row_maps, common)
    coverage["excluded_unannotated_pmids"] = sorted(attempted - set(common), key=_pmid_sort_key)
    if coverage["excluded_unannotated_pmids"]:
        warnings.append(f"Excluded {len(coverage['excluded_unannotated_pmids'])} common paper(s) without completed annotation.")
    if coverage["status"] != "complete_selected_set":
        warnings.append(
            f"Selection coverage is {coverage['status']}; scores use only "
            f"the {len(common)} common attempted papers."
        )
    if any(protocol is None for protocol in protocols.values()):
        warnings.append("One or more inference manifests could not be read; check run protocol manually.")
    else:
        for field in (
            "model_id",
            "model_revision",
            "prompt_version",
            "prompt_contract_sha256",
            "generation",
            "dataset_sha256",
            "section_mode",
        ):
            if len({json.dumps(protocols[label][field], sort_keys=True) for label in TRACKS}) > 1:
                warnings.append(f"Run protocol differs across tracks: {field}.")
    categories = [
        (states[label].get("summary") or {}).get("scoring_policy", {}).get("scored_categories")
        for label in TRACKS
    ]
    if len({json.dumps(value, sort_keys=True) for value in categories}) > 1:
        warnings.append("Scored category policies differ across evaluations.")

    score_stage = "deterministic_pre_judge"
    if all(judged_dirs.values()):
        for label in TRACKS:
            judged = _load_judged(judged_dirs[label], states[label], state_paths[label])
            states[label] = {**states[label], **judged}
        fact_protocols = {states[label]["judge_summary"].get("judge_protocols", {}).get("task1_fact_equivalence")
                          for label in TRACKS}
        if len(fact_protocols) > 1:
            raise ValueError("Cannot compare scores from different fact-judge protocols")
        if fact_protocols == {None}:
            warnings.append("The saved review receipts do not record a judge model and rubric identity.")
        score_stage = (
            "judge_adjusted_complete"
            if all(
                states[label]["judge_summary"]["score_stage"] == "judge_adjusted_complete"
                for label in TRACKS
            )
            else "judge_adjusted_partial"
        )
        if score_stage == "judge_adjusted_partial":
            warnings.append("At least one track has incomplete judge-request coverage; adjusted scores are provisional.")

    summaries = {
        label: _summarize_track(label, states[label], common, targets) for label in TRACKS
    }
    discovery, gene_per_paper = _gene_discovery(states, common, curated_genes)
    for label in TRACKS:
        if len(summaries[label]["run_ids"]) != 1:
            warnings.append(
                f"{label} contains multiple inference run IDs; the displayed protocol "
                "is only the first common paper's manifest."
            )
    if len({tuple(summaries[label]["models"]) for label in TRACKS}) > 1:
        warnings.append("Model identifiers differ across tracks; this is not a controlled track comparison.")
    for label in TRACKS:
        if summaries[label]["run_quality"]["strict_valid_paper_count"] < len(common):
            warnings.append(f"{label} has strict-invalid output(s); they remain in the score denominator.")
        if discovery[label]["unavailable_parsed_gene_list_paper_count"]:
            warnings.append(
                f"{label} lacks a readable parsed gene list for "
                f"{discovery[label]['unavailable_parsed_gene_list_paper_count']} common paper(s); "
                "those contribute no discovered genes."
            )
    inputs = {
        label: {
            "evaluation_state": str(state_paths[label]),
            "judged_directory": str(judged_dirs[label]) if judged_dirs[label] else None,
        }
        for label in TRACKS
    }
    inputs["prepared_papers"] = str(Path(papers))
    result = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "score_stage": score_stage,
        "common_pmids": common,
        "coverage": coverage,
        "policy": {
            "paper_scope": "PMID intersection across all three evaluation states",
            "a1_a2_comparison": "target-gene GT recall; all scored out-of-target predictions count as FP",
            "a1_b_comparison": (
                "native all-ground-truth gene scope on identical PMIDs; "
                "operational policies have different extraction instructions"
            ),
            "invalid_output": "keep all attempted common papers; evaluate parsed content or retain GT as FN",
            "categories": "five scored categories; interactions/pathways/modifiers excluded",
            "gene_discovery": (
                "distinct normalized prepared facts[].gene_name per PMID versus "
                "distinct parsed response gene_name; unavailable parse is zero predictions"
            ),
        },
        "inputs": inputs,
        "protocols": protocols,
        "tracks": summaries,
        "gene_discovery": discovery,
        "category_scores": _category_rows(states, common, targets, score_stage),
        "a2_minus_a1_target": _metric_delta(
            summaries["A1"]["target_gene_scope"], summaries["A2"]["target_gene_scope"]
        ),
        "b_minus_a1_native": _metric_delta(
            summaries["A1"]["native_all_ground_truth_scope"],
            summaries["B"]["native_all_ground_truth_scope"],
        ),
        "warnings": warnings,
    }
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "comparison.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    _write_csv(
        output_dir / "per_paper.csv",
        _per_paper_rows(states, common, targets, gene_per_paper),
    )
    _write_csv(output_dir / "category_scores.csv", result["category_scores"])
    (output_dir / "report.md").write_text(_markdown(result), encoding="utf-8")
    result["output_dir"] = str(output_dir)
    return result


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    for label in TRACKS:
        key = label.lower()
        parser.add_argument(f"--{key}-evaluation", required=True)
        parser.add_argument(f"--{key}-judged", default=None)
    parser.add_argument("--papers", default="data/prepared/papers.jsonl")
    parser.add_argument("--output-dir", required=True)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    result = compare_experiments(
        args.a1_evaluation,
        args.a2_evaluation,
        args.b_evaluation,
        args.papers,
        args.output_dir,
        a1_judged=args.a1_judged,
        a2_judged=args.a2_judged,
        b_judged=args.b_judged,
    )
    print(f"common_papers={len(result['common_pmids'])}")
    print(f"score_stage={result['score_stage']}")
    print(f"report={Path(result['output_dir']) / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
