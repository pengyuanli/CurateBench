"""Evaluation pipeline for CurateBench Tasks 1 and 2.

The module is intentionally provider-neutral. It evaluates deterministic facts
and evidence first, exports ambiguous pairs as LLM-as-a-judge requests, and can
later apply judge decisions without rerunning model inference.
"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path


PREDICTED_CATEGORIES = [
    "biological_processes",
    "molecular_functions",
    "gene_expression",
    "relevance_to_disease",
    "interactions",
    "pathways",
    "modifiers",
]

GT_CATEGORY_KEYS = {
    "biological_processes": ("bp", "biological_processes"),
    "molecular_functions": ("mf", "molecular_functions"),
    "cellular_component": ("cc", "cellular_component"),
    "gene_expression": ("expression", "gene_expression"),
    "relevance_to_disease": ("disease", "relevance_to_disease"),
}

SECTION_EXPERIMENTAL = {"RESULT", "RESULTS", "FIG", "FIGURE", "FIG_CAPTION"}
SECTION_BACKGROUND = {"INTRO", "INTRODUCTION", "BACKGROUND"}


@dataclass(frozen=True)
class RunSpec:
    """A folder containing one prediction JSON per PMID."""

    folder: str
    test: str = "A"
    label: str | None = None
    task: str = "task1"


def normalize_space(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def normalize_name(text):
    text = normalize_space(text).lower().replace("_", " ")
    text = re.sub(r"[^a-z0-9-]+", " ", text)
    return normalize_space(text)


def normalize_term(text):
    text = normalize_name(text)
    # Articles and punctuation differences should not change ontology matching.
    return normalize_space(re.sub(r"\b(a|an|the)\b", " ", text))


def statement_term(statement, category):
    """Extract the ontology/fact object from one model-generated statement."""
    statement = normalize_space(statement)
    patterns = {
        "biological_processes": [
            r"^\S+\s+is involved in\s+(.+)$",
            r"^\S+\s+acts upstream of or within\s+(.+)$",
            r"^\S+\s+is predicted to be involved in\s+(.+)$",
        ],
        "molecular_functions": [
            r"^\S+\s+enables(?: the)?\s+(.+)$",
            r"^\S+\s+contributes to\s+(.+)$",
            r"^\S+\s+is predicted to (?:enable|contribute to)\s+(.+)$",
        ],
        "cellular_component": [
            r"^\S+\s+is located in\s+(.+)$",
            r"^\S+\s+(?:is )?predicted to be located in\s+(.+)$",
        ],
        "gene_expression": [
            r"^\S+\s+is expressed in\s+(.+)$",
            r"^\S+\s+is predicted to be expressed in\s+(.+)$",
        ],
        "relevance_to_disease": [
            r"^\S+\s+is used to study\s+(.+)$",
            r"^\S+\s+is (?:implicated in|annotated to)\s+(.+)$",
        ],
        "interactions": [r"^\S+\s+(?:is predicted to )?interact(?:s)? with\s+(.+)$"],
        "pathways": [r"^\S+\s+(?:is |is predicted to be )?part of\s+(.+)$"],
        "modifiers": [r"^\S+\s+(?:ameliorates|exacerbates)\s+(.+)$"],
    }
    for pattern in patterns.get(category, []):
        match = re.match(pattern, statement, flags=re.IGNORECASE)
        if match:
            return match.group(1).rstrip(" .")
    return statement


def predicted_category(source_category, statement):
    # The professor's prompt combines tissue expression and cellular location.
    if source_category == "gene_expression" and re.search(
        r"\b(?:located in|predicted to be located in)\b", statement, re.I
    ):
        return "cellular_component"
    return source_category


def flatten_predictions(model_response, pmid, model, test):
    """Convert a model response into one row per predicted fact."""
    if isinstance(model_response, dict) and isinstance(model_response.get("genes"), list):
        model_response = model_response["genes"]
    items = model_response if isinstance(model_response, list) else [model_response]
    rows = []
    for gene_object in items:
        if not isinstance(gene_object, dict) or gene_object.get("_parse_error"):
            continue
        gene = normalize_name(gene_object.get("gene_name", ""))
        properties = gene_object.get("properties", {})
        if not isinstance(properties, dict):
            continue
        for source_category in PREDICTED_CATEGORIES:
            facts = properties.get(source_category, [])
            if not isinstance(facts, list):
                continue
            for index, fact in enumerate(facts):
                fact = fact if isinstance(fact, dict) else {"statement": str(fact)}
                statement = normalize_space(fact.get("statement", ""))
                if not statement:
                    continue
                category = predicted_category(source_category, statement)
                evidence = fact.get("evidence_sentences", [])
                if isinstance(evidence, str):
                    evidence = [evidence]
                evidence = [normalize_space(item) for item in evidence if normalize_space(item)]
                rows.append(
                    {
                        "prediction_id": f"{pmid}:{model}:{test}:{len(rows)}",
                        "pmid": str(pmid),
                        "model": model,
                        "test": test,
                        "gene": gene,
                        "category": category,
                        "statement": statement,
                        "term": statement_term(statement, category),
                        "term_norm": normalize_term(statement_term(statement, category)),
                        "evidence_sentences": evidence,
                    }
                )
    return rows


def flatten_task2_predictions(model_response, pmid, model, test, ground_truth):
    """Normalize the PDF's standalone Task 2 gene_statement/evidence format."""
    if isinstance(model_response, dict):
        for key in ("results", "annotations", "data", "evidence"):
            if isinstance(model_response.get(key), list):
                model_response = model_response[key]
                break
    items = model_response if isinstance(model_response, list) else [model_response]
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        statement = normalize_space(
            item.get("gene_statement") or item.get("statement") or item.get("annotation")
        )
        if not statement:
            continue
        evidence = item.get("evidence_sentences", item.get("Evidence_sentences", []))
        if isinstance(evidence, str):
            evidence = [evidence]
        gene = normalize_name(statement.split()[0]) if statement.split() else ""
        candidates = [gt for gt in ground_truth if gt["gene"] == gene]
        ranked = sorted(
            ((term_similarity(statement, gt["annotation"]), gt) for gt in candidates),
            key=lambda pair: pair[0],
            reverse=True,
        )
        matched = ranked[0][1] if ranked else None
        rows.append(
            {
                "prediction_id": f"{pmid}:{model}:{test}:task2:{len(rows)}",
                "pmid": str(pmid),
                "model": model,
                "test": test,
                "gene": gene,
                "category": matched["category"] if matched else "task2_fact",
                "statement": statement,
                "term": matched["term"] if matched else statement,
                "term_norm": matched["term_norm"] if matched else normalize_term(statement),
                "evidence_sentences": [normalize_space(value) for value in evidence if normalize_space(value)],
                "curated_ground_truth_id": matched["ground_truth_id"] if matched else "",
            }
        )
    return rows


def _first_mapping_value(mapping, names):
    for name in names:
        value = mapping.get(name)
        if value is not None:
            return value
    return None


def _ontology_meta(item):
    value = item.get("ontology_meta")
    if isinstance(value, dict):
        return value
    for key in ("bp_meta", "cc_meta", "mf_meta", "expression_meta", "disease_meta"):
        nested = item.get(key)
        if isinstance(nested, dict) and isinstance(nested.get("ontology_meta"), dict):
            return nested["ontology_meta"]
    return {}


def _ontology_label(item):
    meta = _ontology_meta(item)
    for key in ("label", "name", "lbl"):
        if meta.get(key):
            return normalize_space(meta[key])
    return ""


def _ontology_id(item):
    meta = _ontology_meta(item)
    value = meta.get("id", "")
    if value:
        return str(value).replace("http://purl.obolibrary.org/obo/", "").replace("_", ":")
    # Disease data often keeps the DOID outside ontology_meta.
    disease = item.get("disease_meta", {})
    return str(disease.get("DOid", "")) if isinstance(disease, dict) else ""


def _ground_truth_gene(item):
    for key in ("bp_meta", "cc_meta", "mf_meta", "expression_meta"):
        nested = item.get(key)
        if isinstance(nested, dict):
            subject = nested.get("subject", {})
            if isinstance(subject, dict) and subject.get("label"):
                return normalize_name(subject["label"])
    disease = item.get("disease_meta", {})
    if isinstance(disease, dict) and disease.get("objectName"):
        return normalize_name(disease["objectName"])
    words = normalize_space(item.get("annotation", "")).split()
    return normalize_name(words[0]) if words else ""


def _term_from_annotation(annotation, category):
    annotation = normalize_space(annotation)
    patterns = {
        "biological_processes": r"^\S+ is annotated to (?:the )?biological process (.+)$",
        "molecular_functions": r"^\S+ is annotated to (?:the )?molecular function (.+)$",
        "cellular_component": r"^\S+ is annotated to (?:the )?cellular component (.+)$",
        "gene_expression": r"^\S+ is expressed in (.+)$",
        "relevance_to_disease": r"^\S+ is annotated to (.+)$",
    }
    match = re.match(patterns.get(category, r"$^"), annotation, flags=re.I)
    return match.group(1).rstrip(" .") if match else annotation


def flatten_ground_truth(paper_record, pmid):
    rows = []
    for category, keys in GT_CATEGORY_KEYS.items():
        items = _first_mapping_value(paper_record, keys) or []
        if not isinstance(items, list):
            continue
        for item in items:
            annotation = normalize_space(item.get("annotation", ""))
            term = _ontology_label(item) or _term_from_annotation(annotation, category)
            rows.append(
                {
                    "ground_truth_id": f"{pmid}:gt:{len(rows)}",
                    "pmid": str(pmid),
                    "gene": _ground_truth_gene(item),
                    "category": category,
                    "annotation": annotation,
                    "term": term,
                    "term_norm": normalize_term(term),
                    "ontology_id": _ontology_id(item),
                }
            )
    return rows


def term_similarity(left, right):
    left, right = normalize_term(left), normalize_term(right)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    left_tokens, right_tokens = set(left.split()), set(right.split())
    token_score = len(left_tokens & right_tokens) / max(len(left_tokens | right_tokens), 1)
    sequence_score = SequenceMatcher(None, left, right).ratio()
    return max(token_score, sequence_score)


def match_facts(
    predictions,
    ground_truth,
    fuzzy_threshold=0.92,
    *,
    fallback_model="",
    fallback_test="",
):
    """One-to-one deterministic matching; ambiguous pairs are sent to a judge."""
    gt_by_key = defaultdict(list)
    for gt in ground_truth:
        gt_by_key[(gt["gene"], gt["category"])].append(gt)

    used_gt = set()
    fact_rows, judge_requests = [], []
    for prediction in predictions:
        candidates = [
            item for item in gt_by_key[(prediction["gene"], prediction["category"])]
            if item["ground_truth_id"] not in used_gt
        ]
        ranked = sorted(
            ((term_similarity(prediction["term_norm"], item["term_norm"]), item) for item in candidates),
            key=lambda pair: pair[0],
            reverse=True,
        )
        score, matched = ranked[0] if ranked else (0.0, None)
        if matched and score == 1.0:
            status, method = "TP", "exact_term"
            used_gt.add(matched["ground_truth_id"])
        elif matched and score >= fuzzy_threshold:
            status, method = "TP", "high_similarity"
            used_gt.add(matched["ground_truth_id"])
        else:
            status, method = "FP", "unmatched"

        row = {
            **{key: prediction[key] for key in (
                "prediction_id", "pmid", "model", "test", "gene", "category", "statement", "term"
            )},
            "status": status,
            "match_method": method,
            "match_score": round(score, 4),
            "ground_truth_id": matched["ground_truth_id"] if matched else "",
            "ground_truth_annotation": matched["annotation"] if matched else "",
            "ground_truth_term": matched["term"] if matched else "",
            "ontology_id": matched["ontology_id"] if matched else "",
        }
        fact_rows.append(row)

        # Same-gene/category near misses are the useful LLM-judge workload.
        if matched and status == "FP" and score > 0:
            request_id = f"judge:{prediction['prediction_id']}"
            judge_requests.append(
                {
                    "request_id": request_id,
                    "task": "task1_fact_equivalence",
                    "pmid": prediction["pmid"],
                    "model": prediction["model"],
                    "prediction_id": prediction["prediction_id"],
                    "predicted_statement": prediction["statement"],
                    "predicted_term": prediction["term"],
                    "ground_truth_id": matched["ground_truth_id"],
                    "ground_truth_statement": matched["annotation"],
                    "ground_truth_term": matched["term"],
                    "ontology_id": matched["ontology_id"],
                    "required_output": {
                        "equivalent": "boolean",
                        "relation": "exact|broader|narrower|related|unrelated",
                        "confidence": "0-1",
                        "reason": "short explanation",
                    },
                }
            )

    for gt in ground_truth:
        if gt["ground_truth_id"] not in used_gt:
            fact_rows.append(
                {
                    "prediction_id": "",
                    "pmid": gt["pmid"],
                    "model": predictions[0]["model"] if predictions else fallback_model,
                    "test": predictions[0]["test"] if predictions else fallback_test,
                    "gene": gt["gene"],
                    "category": gt["category"],
                    "statement": "",
                    "term": "",
                    "status": "FN",
                    "match_method": "not_retrieved",
                    "match_score": 0.0,
                    "ground_truth_id": gt["ground_truth_id"],
                    "ground_truth_annotation": gt["annotation"],
                    "ground_truth_term": gt["term"],
                    "ontology_id": gt["ontology_id"],
                }
            )
    return fact_rows, judge_requests


def locate_evidence(sentence, sections):
    target = normalize_space(sentence)
    target_lower = target.lower()
    for index, section in enumerate(sections):
        section_text = normalize_space(section.get("text", ""))
        if target_lower and target_lower in section_text.lower():
            return True, str(section.get("section_type", "UNKNOWN")).upper(), index
    return False, "", -1


def evaluate_evidence(predictions, paper_record):
    rows, judge_requests = [], []
    sections = paper_record.get("paper_text", [])
    for prediction in predictions:
        evidence = prediction.get("evidence_sentences", [])
        if not evidence:
            rows.append(
                {
                    "prediction_id": prediction["prediction_id"],
                    "pmid": prediction["pmid"],
                    "model": prediction["model"],
                    "test": prediction["test"],
                    "gene": prediction["gene"],
                    "category": prediction["category"],
                    "statement": prediction["statement"],
                    "evidence_sentence": "",
                    "from_paper": False,
                    "section_type": "",
                    "experimental_section": False,
                    "background_section": False,
                    "hallucination": False,
                    "missing_evidence": True,
                }
            )
            continue
        for evidence_index, sentence in enumerate(evidence):
            found, section_type, section_index = locate_evidence(sentence, sections)
            section_root = section_type.split("_")[0]
            row = {
                "prediction_id": prediction["prediction_id"],
                "pmid": prediction["pmid"],
                "model": prediction["model"],
                "test": prediction["test"],
                "gene": prediction["gene"],
                "category": prediction["category"],
                "statement": prediction["statement"],
                "evidence_sentence": sentence,
                "from_paper": found,
                "section_type": section_type,
                "section_index": section_index,
                "experimental_section": section_type in SECTION_EXPERIMENTAL or section_root in SECTION_EXPERIMENTAL,
                "background_section": section_type in SECTION_BACKGROUND or section_root in SECTION_BACKGROUND,
                "hallucination": not found,
                "missing_evidence": False,
            }
            rows.append(row)
            request_id = f"judge:evidence:{prediction['prediction_id']}:{evidence_index}"
            judge_requests.append(
                {
                    "request_id": request_id,
                    "task": "task2_evidence_support",
                    "pmid": prediction["pmid"],
                    "model": prediction["model"],
                    "prediction_id": prediction["prediction_id"],
                    "gene_statement": prediction["statement"],
                    "evidence_sentence": sentence,
                    "from_paper": found,
                    "section_type": section_type,
                    "required_output": {
                        "supports_fact": "direct|indirect|background_only|contradicts|irrelevant",
                        "experimental_support": "boolean",
                        "faithfulness_score": "integer 1-10",
                        "hallucination": "boolean",
                        "reason": "short explanation",
                    },
                }
            )
    return rows, judge_requests


def load_runs(run_specs):
    """Yield one normalized model response from every PMID JSON in all runs."""
    for spec in run_specs:
        spec = spec if isinstance(spec, RunSpec) else RunSpec(**spec)
        folder = Path(spec.folder)
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.json")):
            with open(path) as handle:
                payload = json.load(handle)
            if not isinstance(payload, dict):
                continue
            for model, response in payload.items():
                yield {
                    "pmid": path.stem,
                    "model": model,
                    "test": spec.test.upper(),
                    "run_label": spec.label or folder.parent.name,
                    "task": spec.task.lower(),
                    "response": response,
                    "source_file": str(path),
                }


def _safe_div(numerator, denominator):
    return numerator / denominator if denominator else 0.0


def aggregate_model_metrics(fact_rows, evidence_rows):
    groups = defaultdict(lambda: {"TP": 0, "FP": 0, "FN": 0})
    for row in fact_rows:
        key = (row["model"], row["test"])
        if row["status"] in groups[key]:
            groups[key][row["status"]] += 1

    evidence_groups = defaultdict(list)
    for row in evidence_rows:
        evidence_groups[(row["model"], row["test"])].append(row)

    summaries = []
    for key in sorted(set(groups) | set(evidence_groups)):
        model, test = key
        counts = groups[key]
        precision = _safe_div(counts["TP"], counts["TP"] + counts["FP"])
        recall = _safe_div(counts["TP"], counts["TP"] + counts["FN"])
        f1 = _safe_div(2 * precision * recall, precision + recall)
        evidence = evidence_groups[key]
        cited = [row for row in evidence if not row["missing_evidence"]]
        summaries.append(
            {
                "model": model,
                "test": test,
                **counts,
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
                "evidence_count": len(cited),
                "evidence_from_paper_rate": round(
                    _safe_div(sum(bool(row["from_paper"]) for row in cited), len(cited)), 4
                ),
                "experimental_section_rate": round(
                    _safe_div(sum(bool(row["experimental_section"]) for row in cited), len(cited)), 4
                ),
                "background_only_rate": round(
                    _safe_div(sum(bool(row["background_section"]) for row in cited), len(cited)), 4
                ),
                "hallucinated_evidence_rate": round(
                    _safe_div(sum(bool(row["hallucination"]) for row in cited), len(cited)), 4
                ),
                "missing_evidence_fact_count": sum(bool(row["missing_evidence"]) for row in evidence),
            }
        )
    return summaries


def _write_csv(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value) if isinstance(value, (list, dict)) else value for key, value in row.items()})


def _write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def build_judge_prompt(request):
    """Render one provider-neutral, JSON-only LLM-as-a-judge prompt."""
    if request["task"] == "task1_fact_equivalence":
        return (
            "You are evaluating ontology-aligned biocuration facts. Decide whether the "
            "predicted fact and curated ground-truth fact express the same gene–ontology "
            "annotation. Do not treat merely related biological concepts as equivalent.\n\n"
            f"Predicted statement: {request['predicted_statement']}\n"
            f"Predicted term: {request['predicted_term']}\n"
            f"Ground truth: {request['ground_truth_statement']}\n"
            f"Ground-truth term: {request['ground_truth_term']}\n"
            f"Ontology ID: {request.get('ontology_id', '')}\n\n"
            "Return JSON only: {\"equivalent\": boolean, \"relation\": "
            "\"exact|broader|narrower|related|unrelated\", \"confidence\": 0.0, "
            "\"reason\": \"short explanation\"}."
        )
    if request["task"] == "task2_evidence_support":
        return (
            "You are evaluating evidence used for a biocuration claim. Judge whether the "
            "evidence directly supports the gene fact and whether it represents experimental "
            "evidence rather than background. A sentence absent from the supplied paper metadata "
            "must be marked as hallucinated.\n\n"
            f"Gene fact: {request['gene_statement']}\n"
            f"Evidence sentence: {request['evidence_sentence']}\n"
            f"Sentence found in paper: {request['from_paper']}\n"
            f"Section: {request['section_type']}\n\n"
            "Return JSON only: {\"supports_fact\": "
            "\"direct|indirect|background_only|contradicts|irrelevant\", "
            "\"experimental_support\": boolean, \"faithfulness_score\": integer 1-10, "
            "\"hallucination\": boolean, \"reason\": \"short explanation\"}."
        )
    raise ValueError(f"Unknown judge task: {request.get('task')}")


def write_judge_prompt_bundle(requests, path):
    """Write prompts ready for any API, local model, or manual annotation tool."""
    bundle = [{**request, "prompt": build_judge_prompt(request)} for request in requests]
    _write_jsonl(path, bundle)
    return bundle


def load_jsonl(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def apply_judge_decisions(
    evaluation,
    decisions,
    *,
    requests=None,
    output_dir="evaluation_outputs/judged",
):
    """Apply judge JSON records and recompute final metrics.

    Each decision must contain request_id plus the fields requested in
    judge_requests.jsonl. A fact judged equivalent converts its FP to TP and
    resolves the paired FN. Evidence decisions add the PDF's faithfulness fields.
    """
    decisions = load_jsonl(decisions) if isinstance(decisions, (str, Path)) else list(decisions)
    requests = evaluation.get("judge_requests", []) if requests is None else requests
    request_by_id = {item["request_id"]: item for item in requests}
    facts = [dict(row) for row in evaluation["fact_rows"]]
    evidence = [dict(row) for row in evaluation["evidence_rows"]]

    for decision in decisions:
        request = request_by_id.get(decision.get("request_id"))
        if not request:
            continue
        if request["task"] == "task1_fact_equivalence" and decision.get("equivalent") is True:
            for row in facts:
                if row.get("prediction_id") == request["prediction_id"]:
                    row["status"] = "TP"
                    row["match_method"] = "llm_judge"
                    row["judge_relation"] = decision.get("relation", "")
                    row["judge_confidence"] = decision.get("confidence", "")
                    row["judge_reason"] = decision.get("reason", "")
                elif (
                    row.get("status") == "FN"
                    and row.get("ground_truth_id") == request["ground_truth_id"]
                    and row.get("model") == request["model"]
                    and row.get("pmid") == request["pmid"]
                ):
                    row["status"] = "RESOLVED_BY_JUDGE"
                    row["match_method"] = "llm_judge"
        elif request["task"] == "task2_evidence_support":
            for row in evidence:
                if (
                    row.get("prediction_id") == request["prediction_id"]
                    and row.get("evidence_sentence") == request["evidence_sentence"]
                ):
                    for key in (
                        "supports_fact",
                        "experimental_support",
                        "faithfulness_score",
                        "hallucination",
                        "reason",
                    ):
                        row[f"judge_{key}"] = decision.get(key, "")

    summaries = aggregate_model_metrics(facts, evidence)
    # Add judge-only Task 2 metrics requested by the professor's slides.
    judged_by_group = defaultdict(list)
    for row in evidence:
        if row.get("judge_faithfulness_score") != "":
            judged_by_group[(row["model"], row["test"])].append(row)
    for summary in summaries:
        judged = judged_by_group[(summary["model"], summary["test"])]
        scores = [float(row["judge_faithfulness_score"]) for row in judged]
        summary["judge_evidence_count"] = len(judged)
        summary["avg_evidence_faithfulness"] = round(_safe_div(sum(scores), len(scores)), 4)
        summary["direct_experimental_support_rate"] = round(
            _safe_div(
                sum(row.get("judge_supports_fact") == "direct" and row.get("judge_experimental_support") is True for row in judged),
                len(judged),
            ),
            4,
        )

    output_dir = Path(output_dir)
    _write_csv(output_dir / "fact_level_judged.csv", facts)
    _write_csv(output_dir / "evidence_level_judged.csv", evidence)
    _write_csv(output_dir / "model_summary_judged.csv", summaries)
    return {"fact_rows": facts, "evidence_rows": evidence, "model_summary": summaries}


def evaluate_runs(run_specs, gt_file, output_dir="evaluation_outputs", fuzzy_threshold=0.92):
    """Evaluate all available prediction folders and write audit-friendly files."""
    with open(gt_file) as handle:
        all_gt = json.load(handle)
    output_dir = Path(output_dir)
    fact_rows, evidence_rows, judge_requests, run_manifest = [], [], [], []

    for run in load_runs(run_specs):
        paper_key = f"{run['pmid']}.json"
        paper_record = all_gt.get(paper_key)
        if paper_record is None:
            run_manifest.append({**run, "response": "", "status": "missing_ground_truth"})
            continue
        ground_truth = flatten_ground_truth(paper_record, run["pmid"])
        if run["task"] == "task2":
            predictions = flatten_task2_predictions(
                run["response"], run["pmid"], run["model"], run["test"], ground_truth
            )
            matched, fact_judges = [], []
        else:
            predictions = flatten_predictions(
                run["response"], run["pmid"], run["model"], run["test"]
            )
            matched, fact_judges = match_facts(
                predictions,
                ground_truth,
                fuzzy_threshold=fuzzy_threshold,
                fallback_model=run["model"],
                fallback_test=run["test"],
            )
        evidence, evidence_judges = evaluate_evidence(predictions, paper_record)
        fact_rows.extend(matched)
        evidence_rows.extend(evidence)
        judge_requests.extend(fact_judges)
        judge_requests.extend(evidence_judges)
        run_manifest.append(
            {
                "pmid": run["pmid"],
                "model": run["model"],
                "test": run["test"],
                "run_label": run["run_label"],
                "task": run["task"],
                "source_file": run["source_file"],
                "prediction_fact_count": len(predictions),
                "ground_truth_fact_count": len(ground_truth),
                "status": "evaluated",
            }
        )

    summaries = aggregate_model_metrics(fact_rows, evidence_rows)
    _write_csv(output_dir / "fact_level.csv", fact_rows)
    _write_csv(output_dir / "evidence_level.csv", evidence_rows)
    _write_csv(output_dir / "model_summary.csv", summaries)
    _write_csv(output_dir / "run_manifest.csv", run_manifest)
    _write_jsonl(output_dir / "judge_requests.jsonl", judge_requests)
    return {
        "fact_rows": fact_rows,
        "evidence_rows": evidence_rows,
        "model_summary": summaries,
        "judge_requests": judge_requests,
        "run_manifest": run_manifest,
        "output_dir": str(output_dir),
    }
