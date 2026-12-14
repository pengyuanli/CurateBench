"""Render the Markdown companion to the matched-model score tables."""

from .experiment import atomic_text


def _cell(value):
    return str(value).replace("|", r"\|").replace("\n", " ")


def write_model_report(output, scores, coverage, policy, gene_scores):
    lines = [
        "# Task 1 extraction comparison", "",
        "B discovers genes from the paper. A1 receives the target list in one call. "
        "A2 receives one target per call and merges the predictions for each paper.", "",
        f"Fact matching policy: `{policy}`. Scores use the annotated papers shared by the compared runs. "
        "An unparseable model answer on a scored paper retains its reference facts in the recall denominator.", "",
        "| Sample | Track | Model | Papers | Scope | Stage | TP | FP | FN | Precision | Recall | F1 |",
        "| --- | --- | --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in sorted(scores, key=lambda row: row["cohort"] != "pooled"):
        cells = [r[k] for k in ("cohort", "track", "model", "papers", "scope", "stage", "TP", "FP", "FN")]
        cells.extend(f"{r[k]:.2%}" for k in ("precision", "recall", "f1"))
        lines.append("| " + " | ".join(map(_cell, cells)) + " |")
    lines += ["", "## Coverage", ""]
    for group, entry in coverage.items():
        common = len(entry.get("common_pmids", []))
        lines.append(f"- {_cell(group)} included {common}/{entry['selected_papers']} selected papers.")
        if entry["missing_models"]:
            lines.append("  Missing evaluations: " + ", ".join(map(_cell, entry["missing_models"])) + ".")
        for model, pmids in entry.get("excluded_unannotated_by_model", {}).items():
            lines.append(f"  {_cell(model)} has {len(pmids)} attempts without a scored reference.")
    lines += ["", "Exact and fact-reviewed rows use micro-averaged counts. Reviewed rows require "
              "completed fact reviews for every model in the group.", "",
              "[Scores](scores.csv) · [Per-paper scores](per_paper.csv) · "
              "[Category scores](category_scores.csv) · [Evaluation sources](comparison_manifest.json)"]
    if gene_scores:
        lines[-1] += " · [Blind gene discovery](gene_discovery.csv)"
    atomic_text(output / "report.md", "\n".join(lines) + "\n")
