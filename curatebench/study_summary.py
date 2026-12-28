"""Write a compact reader's guide to one matched Task 1 comparison."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path
from statistics import mean

from .experiment import atomic_text, sha256_file
from .export_subset import _selection_pmids
from .model_report import _cell
from .review_provenance import canonical_sha256


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _verified_tables(folder, manifest, output):
    tables = manifest["published_tables"]
    if not {"scores.csv", "per_paper.csv", "category_scores.csv"} <= tables.keys():
        raise ValueError("Missing comparison table fingerprints")
    for name, digest in tables.items():
        path = folder / name
        if Path(name).name != name or not path.is_file() or sha256_file(path) != digest:
            raise ValueError(f"Missing or changed comparison table: {name}")
        if path.resolve() == output.resolve():
            raise ValueError("Choose a summary path outside the verified comparison tables")
    with (folder / "scores.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _protocol(plan, manifest, reviewed):
    policies, judges, protocols = set(), set(), set()
    candidates = 0
    for cohort, cfg in plan["cohorts"].items():
        for track, models in cfg["evaluations"].items():
            for alias, directory in models.items():
                source = manifest["sources"].get(f"{cohort}:{track}:{alias}")
                if not source:
                    continue
                path = Path(directory) / "evaluation_manifest.json"
                evaluation = _read(path)
                if evaluation.get("evaluation_state_sha256", source["sha256"]) != source["sha256"]:
                    raise ValueError(f"Evaluation changed since comparison: {path}")
                policies.add(evaluation.get("candidate_policy", "top_one_v1"))
                if track not in reviewed:
                    continue
                review = cfg.get("review_locations", {}).get(track, {}).get(alias, cfg["review_directory"])
                receipt = _read(Path(review) / "manifest.json")
                if (receipt.get("status", "completed") != "completed" or
                        source.get("judge_coverage", {}).get("score_stage") != "judge_adjusted_complete"):
                    raise ValueError(f"Incomplete review for {cohort} / {track} / {alias}")
                judges.add(receipt["judge_model"])
                protocols.add(receipt.get("judge_protocols", {}).get("task1_fact_equivalence"))
                candidates += source["fact_review_requests"]
    if len(policies) != 1 or len(judges) > 1 or len(protocols) > 1:
        raise ValueError("A study summary requires a single matching policy and fact judge")
    lines = [f"Matching policy `{policies.pop()}`. Exact scores use normalized gene, category and term matches."]
    if reviewed:
        judge = judges.pop()
        protocol = protocols.pop()
        identifier = f" Fact-review protocol `{protocol}`." if protocol else ""
        lines.append(f"**Judge** · {_cell(judge)} evaluated semantic equivalence. Reviewed tracks cover "
                     f"{candidates:,} candidate pairs before deduplication.{identifier} "
                     "Each prediction and reference can count toward at most one match. "
                     "A semantic match alone does not verify the supporting passage.")
        if judge in {m["id"] for m in plan["models"].values()}:
            lines.append("The judge also appears as an extractor. Its own scores include self-review.")
    else:
        lines.append("Only exact scores are available for this comparison.")
    return lines


def _percent(row, field="f1"):
    return f"{float(row[field]):.2%}" if row else "—"


def _f1(row):
    # Use the counts, avoiding a second round of rounding on the model mean.
    correct = 2 * int(row["TP"])
    denominator = correct + int(row["FP"]) + int(row["FN"])
    return correct / denominator if denominator else 0.0


def write_summary(folder: Path, output: Path, *, title: str) -> Path:
    """Summarize a completed comparison or a matched subset from the project root."""
    folder, output = Path(folder), Path(output)
    if output.suffix.lower() != ".md":
        raise ValueError("The study summary must be a Markdown file")
    manifest = _read(folder / "comparison_manifest.json")
    plan = _read(folder / "run_plan.json")
    rows = _verified_tables(folder, manifest, output)
    cohort = "pooled" if any(r["cohort"] == "pooled" for r in rows) else None
    if not cohort:
        if len(plan["cohorts"]) != 1:
            raise ValueError("Pool disjoint cohorts before writing a multi-cohort summary")
        cohort = next(iter(plan["cohorts"]))
    selected = [r for r in rows if r["cohort"] == cohort]
    scores = {(r["track"], r["model"], r["scope"], r["stage"]): r for r in selected}
    if len(scores) != len(selected):
        raise ValueError("Ambiguous model labels or duplicated comparison scores")
    tracks = [t for t in ("B", "A1", "A2") if any(r["track"] == t for r in selected)]
    models = list(dict.fromkeys(r["model"] for r in selected))
    reviewed = {r["track"] for r in selected if r["stage"] == "fact_reviewed"}
    if not models or not tracks:
        raise ValueError("No common scored papers")
    exact, judged = {}, {}
    coverage, paper_sets, references = [], [], set()
    for track in tracks:
        parts = [manifest["coverage"][f"{group}:{track}"] for group in plan["cohorts"]]
        pmids = [pmid for part in parts for pmid in part["common_pmids"]]
        if not pmids or len(set(pmids)) != len(pmids):
            raise ValueError("Coverage must contain distinct scored papers")
        paper_sets.append(set(pmids))
        total = sum(part["selected_papers"] for part in parts)
        coverage.append(f"{track} {len(pmids)}/{total}")
        for model in models:
            key = track, model
            exact[key] = scores[track, model, "all", "exact"]
            checked = [exact[key]]
            if track in reviewed:
                judged[key] = scores[track, model, "all", "fact_reviewed"]
                checked.append(judged[key])
            for row in checked:
                if int(row["papers"]) != len(pmids):
                    raise ValueError("Score and coverage disagree")
                references.add(int(row["TP"]) + int(row["FN"]))
    if len(references) != 1 or any(pmids != paper_sets[0] for pmids in paper_sets):
        raise ValueError("Cross-track comparisons require common PMIDs and reference counts")
    count = len(paper_sets[0])
    lines = [
        "# " + _cell(title), "",
        f"**Papers {count:,} · Extractors {len(models)} · Reference facts {references.pop():,}**", "",
        "B finds genes from the article alone. A1 receives all target genes together. "
        "A2 receives one target per call and merges the results by paper.", "",
        "**Scored / selected papers** · " + " · ".join(coverage), "",
    ]
    if set(tracks) & {"A1", "A2"}:
        with Path(plan["dataset"]).open(encoding="utf-8") as handle:
            hints = {str(r["pmid"]): r.get("target_gene_source") for r in
                     (json.loads(s) for s in handle if s.strip()) if str(r["pmid"]) in paper_sets[0]}
        if set(hints) != paper_sets[0]:
            raise ValueError("The prepared data is missing a scored paper")
        fallback = sum(v == "ground_truth_fallback" for v in hints.values())
        if fallback:
            lines += [f"**Target source** · Genes from the reference annotations supplied the hints for "
                      f"{fallback} of {count} papers. Treat these results as an assisted setting.", ""]
        elif all(v == "title_abstract" for v in hints.values()):
            lines += ["All supplied target lists come from gene names in titles or abstracts.", ""]
    lines += ["## Fact scores across all annotated genes", "",
              "Each score pools counts across papers. Unusable answers retain all reference facts as misses. "
              "A dash indicates an unavailable measurement.", "",
              "| Model | Track | Exact F1 | Reviewed precision | Reviewed recall | Reviewed F1 | Usable | Parse errors | At limit |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for model in models:
        for track in tracks:
            row, review = exact[track, model], judged.get((track, model))
            cells = [model, track, _percent(row), _percent(review, "precision"), _percent(review, "recall"),
                     _percent(review), row["content_evaluable"], row["parse_errors"], row["output_cap_papers"] or "—"]
            lines.append("| " + " | ".join(map(_cell, cells)) + " |")
    if len(models) > 1:
        lines += ["", "**Mean F1 with equal weight per model**", ""]
        for label, table in (("Exact", exact), ("Reviewed", judged)):
            means = [f"{t} {mean(_f1(table[t, m]) for m in models):.2%}" for t in tracks
                     if all((t, m) in table for m in models)]
            if means:
                lines.append(f"- {label} · " + " · ".join(means))
    if {"A1", "A2"} <= set(tracks):
        lines += ["", "## Supplied genes only", "",
                  "A1 and A2 use the same target genes. Predictions outside the list count as false positives.",
                  "", "| Model | Exact A1 F1 | Exact A2 F1 | Reviewed A1 F1 | Reviewed A2 F1 |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for model in models:
            values = [_percent(scores.get((t, model, "target", stage)))
                      for stage in ("exact", "fact_reviewed") for t in ("A1", "A2")]
            lines.append("| " + " | ".join([_cell(model), *values]) + " |")
    caps = sorted({int(r["completion_cap"]) for r in exact.values() if r["completion_cap"]})
    limits = ", ".join(f"{x:,}" for x in caps) if caps else "unreported"
    missing_limits = sorted({r["model"] for r in exact.values() if not r["completion_cap"]})
    if caps and missing_limits:
        limits += ". No limit recorded for " + ", ".join(_cell(name) for name in missing_limits) + "."
    lines += ["", "## Reading these results", "",
              f"**Output limit per call (tokens)** · {limits}", "",
              "Usable counts papers with content the evaluator could score. Parse errors and limit hits also "
              "count papers. These columns can overlap when A2 recovers facts from some calls and others fail. "
              "Reaching a limit can cut off a response before it finishes.", ""]
    lines += [paragraph + "\n" for paragraph in _protocol(plan, manifest, reviewed)]
    tables = {"scores.csv": "Scores", "per_paper.csv": "Per-paper counts",
              "category_scores.csv": "Categories", "gene_discovery.csv": "Blind gene discovery"}
    links = []
    for name, label in tables.items():
        path = output.parent / name
        if path.is_file() and name in manifest["published_tables"] and sha256_file(path) == manifest["published_tables"][name]:
            links.append(f"[{label}]({name})")
    if links:
        lines.append(" · ".join(links))
    atomic_text(output, "\n".join(lines).rstrip() + "\n")
    return output


def _prompt_digest(row, source):
    digest = row.get("input_prompt_sha256")
    if not digest:
        run = Path(source["run_dir"])
        meta = _read(run / "metadata" / f"{row['pmid']}.json")
        digest = meta["prompt_sha256"]
        prompt = run / meta["prompt_file"]
        if (meta["pmid"] != row["pmid"] or meta["run_id"] != row["run_id"]
                or not prompt.resolve().is_relative_to(run.resolve()) or sha256_file(prompt) != digest):
            raise ValueError("Cannot verify the archived extraction prompt")
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid extraction prompt digest")
    return digest


def _anchor_data(folder, plan, aliases, cap, output):
    """Verify only the common papers. The enclosing dataset and cohort partitions may differ."""
    manifest = _read(folder / "comparison_manifest.json")
    rows = _verified_tables(folder, manifest, output)
    scores = {(r["cohort"], r["model"], r["stage"]): r for r in rows
              if r["track"] == "B" and r["scope"] == "all"}
    totals = {m: {"exact": Counter(), "fact_reviewed": Counter()} for m in aliases}
    pmids, prompts, protocols = set(), {}, set()
    cohorts = plan["cohorts"]
    # The 2,048-token reference uses anchor8 *and* extension16. Only the
    # follow-up uses numbered anchor blocks alongside unrelated new papers.
    blocks = {k: cfg for k, cfg in cohorts.items() if re.fullmatch(r"anchor[0-9]+", k)}
    if cap == 4096 and blocks:
        if "anchor" in cohorts:
            raise ValueError("Ambiguous anchor selection with both intact and split cohorts")
        cohorts = blocks
    elif "anchor" in cohorts:
        cohorts = {"anchor": cohorts["anchor"]}
    for group, cfg in cohorts.items():
        selected = set(_selection_pmids(Path(cfg["selection"])))
        if selected & pmids:
            raise ValueError("Overlapping anchor cohorts")
        pmids.update(selected)
        for track, paths in cfg["evaluations"].items():
            covered = manifest["coverage"][f"{group}:{track}"]["common_pmids"]
            if set(covered) != selected or len(covered) != len(selected):
                raise ValueError("Missing or duplicate scored anchor papers")
            for model, alias in aliases.items():
                state = Path(paths[alias]) / "evaluation_state.json"
                pin = manifest["sources"][f"{group}:{track}:{alias}"]
                evaluation = _read(state.with_name("evaluation_manifest.json"))
                source = evaluation["source"]
                if sha256_file(state) != pin["sha256"] or sha256_file(source["run_manifest"]) != pin["run_manifest_sha256"]:
                    raise ValueError("Source changed since the anchor comparison")
                run = _read(source["run_manifest"])
                if (run["generation"]["max_new_tokens"] != cap or run["model"]["id"] != model
                        or run["experiment_track"] != track):
                    raise ValueError("Unexpected model, track or completion limit")
                attempts = _read(state)["run_rows"]
                if {r["pmid"] for r in attempts} != selected or len(attempts) != len(selected):
                    raise ValueError("Missing or duplicate anchor attempts")
                for row in attempts:
                    key = track, row["pmid"]
                    digest = _prompt_digest(row, source)
                    if row["model"] != model or prompts.setdefault(key, digest) != digest:
                        raise ValueError(f"Model or prompt mismatch for {key}")
                if track != "B":
                    continue
                label = plan["models"][alias]["label"]
                for stage, counts in totals[model].items():
                    score = scores.get((group, label, stage))
                    if stage == "fact_reviewed":
                        if not score or evaluation.get("candidate_policy") != "exact_first_all_pairs_v2":
                            protocols.add(None)
                            continue
                        location = cfg.get("review_locations", {}).get(track, {}).get(alias, cfg["review_directory"])
                        receipt = _read(Path(location) / "manifest.json")
                        protocol = receipt.get("judge_protocols", {}).get("task1_fact_equivalence")
                        if (not protocol or receipt.get("status") != "completed" or
                                pin.get("judge_coverage", {}).get("score_stage") != "judge_adjusted_complete"):
                            protocols.add(None)
                            continue
                        protocols.add((receipt["judge_model"], protocol))
                    if not score or int(score["papers"]) != len(selected) or int(score["completion_cap"]) != cap:
                        raise ValueError("Missing or inconsistent blind score")
                    counts.update({k: int(score[k]) for k in ("TP", "FP", "FN", "parse_errors", "output_cap_papers")})
    records = {}
    with Path(plan["dataset"]).open(encoding="utf-8") as handle:
        for record in (json.loads(line) for line in handle if line.strip()):
            pmid = str(record["pmid"])
            if pmid in pmids:
                if pmid in records:
                    raise ValueError("Duplicate anchor record")
                records[pmid] = canonical_sha256(record)
    if records.keys() != pmids or {p for t, p in prompts if t == "B"} != pmids:
        raise ValueError("Missing anchor paper or blind prompt")
    return records, prompts, totals, protocols


def write_cap_comparison(previous: Path, current: Path, output: Path) -> Path:
    """Compare two completion limits for blind extraction on the same anchor sample."""
    previous, current, output = Path(previous), Path(current), Path(output)
    if output.suffix.lower() != ".md":
        raise ValueError("The cap comparison must be a Markdown file")
    old, new = (_read(root / "run_plan.json") for root in (previous, current))
    prior = {m["id"]: key for key, m in old["models"].items() if m.get("completion_cap") == 2048}
    recent = {m["id"]: key for key, m in new["models"].items()
              if m.get("completion_cap") == 4096 and m["id"] in prior}
    if not recent:
        raise ValueError("No common model IDs with the expected completion limits")
    before = {model: prior[model] for model in recent}
    records, prompts, baseline, protocols = _anchor_data(previous, old, before, 2048, output)
    other, rerun, followup, judges = _anchor_data(current, new, recent, 4096, output)
    if records != other or prompts != rerun:
        raise ValueError("The anchor PMIDs, prepared records or extraction prompts differ")
    judge = next(iter(judges)) if protocols == judges and len(judges) == 1 else None
    lines = [
        "# Blind extraction at two completion limits", "",
        f"**{len(records)} shared papers · {len(recent)} matched model IDs**", "",
        "Each pair reads from 2,048 to 4,096 completion tokens per call. The comparison uses the same "
        "paper text and references. The archived prompt hashes agree for each paper and track. "
        "B receives the article without a gene list.", "",
        "| Model ID | Exact F1 | Change (pp) | Parse errors | At limit | Reviewed F1 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for model in recent:
        old_row, new_row = baseline[model]["exact"], followup[model]["exact"]
        left, right = _f1(old_row), _f1(new_row)
        reviewed = "—"
        if judge:
            reviewed = f"{_f1(baseline[model]['fact_reviewed']):.2%} → {_f1(followup[model]['fact_reviewed']):.2%}"
        lines.append(f"| {_cell(model)} | {left:.2%} → {right:.2%} | {100*(right-left):+.2f} "
                     f"| {old_row['parse_errors']} → {new_row['parse_errors']} "
                     f"| {old_row['output_cap_papers']} → {new_row['output_cap_papers']} | {reviewed} |")
    lines += ["", "F1 pools counts across all reference genes, including missed facts on unusable answers. "
              "Changes are percentage points. Error and limit columns count papers and can overlap.", ""]
    if judge:
        lines.append(f"Both reviews used {_cell(judge[0])} with `exact_first_all_pairs_v2` and fact protocol `{judge[1]}`.")
    else:
        lines.append("Reviewed F1 requires complete reviews under the same v2 judge and protocol in both studies.")
    lines += ["", "The runs took place at different times. Sampling variation and changes in model serving "
              "can also affect the observed differences. A larger token budget does not guarantee a valid response."]
    atomic_text(output, "\n".join(lines) + "\n")
    return output
