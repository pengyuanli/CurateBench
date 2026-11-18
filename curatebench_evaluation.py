"""Evaluation pipeline for CurateBench Tasks 1 and 2.

The module is intentionally provider-neutral. It evaluates deterministic facts
and evidence first, exports ambiguous pairs as LLM-as-a-judge requests, and can
later apply judge decisions without rerunning model inference.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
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

# Alliance ground truth currently covers these five Task 1 categories.  The
# The extraction contract also asks for interactions, pathways, and
# modifiers, but treating those predictions as false positives would be
# incorrect because the supplied benchmark has no annotations for them.
SCORED_TASK1_CATEGORIES = tuple(GT_CATEGORY_KEYS)
UNSCORED_TASK1_CATEGORIES = tuple(
    category for category in PREDICTED_CATEGORIES
    if category not in SCORED_TASK1_CATEGORIES
)
TRACKED_EVALUATION_SCHEMA_VERSION = "1.1"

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
    # The extraction prompt combines tissue expression and cellular location.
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


def flatten_prepared_ground_truth(paper_record, pmid):
    """Flatten normalized ``prepared_data/papers.jsonl`` Alliance facts.

    The preparation pipeline has already deduplicated raw Alliance records that
    refer to the same gene/category/ontology term. Evaluation uses those facts
    directly and never consults model output to construct the reference set.
    """
    facts = paper_record.get("facts")
    if not isinstance(facts, list):
        # Retain compatibility with the legacy selected-GT JSON format.
        return flatten_ground_truth(paper_record, pmid)

    rows = []
    for item in facts:
        if not isinstance(item, dict):
            continue
        category = str(item.get("category", ""))
        if category not in SCORED_TASK1_CATEGORIES:
            continue
        annotation = normalize_space(item.get("statement", ""))
        term = normalize_space(
            item.get("ontology_label")
            or _term_from_annotation(annotation, category)
        )
        rows.append(
            {
                "ground_truth_id": f"{pmid}:gt:{len(rows)}",
                "pmid": str(pmid),
                "gene": normalize_name(item.get("gene_name", "")),
                "category": category,
                "annotation": annotation,
                "term": term,
                "term_norm": normalize_term(term),
                "ontology_id": normalize_space(item.get("ontology_id", "")),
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
    accept_high_similarity=True,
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
        elif matched and accept_high_similarity and score >= fuzzy_threshold:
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
    sections = paper_record.get("sections", paper_record.get("paper_text", []))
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
            request_id = f"judge:evidence:{prediction['prediction_id']}:{evidence_index}"
            row = {
                "judge_request_id": request_id,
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
                        "supports_fact": "Yes|Partial/Weak|No",
                        "evidence_class": (
                            "direct_experimental|background_only|"
                            "interpretive_or_speculative|other"
                        ),
                        "experimental_support": "boolean",
                        "experiment_type": "short label or null",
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
        by_prediction = defaultdict(list)
        for row in evidence:
            by_prediction[row["prediction_id"]].append(row)
        prediction_evidence = list(by_prediction.values())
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
                "evidence_fact_count": len(prediction_evidence),
                "fact_with_any_supplied_evidence_rate": round(
                    _safe_div(
                        sum(
                            any(not bool(row["missing_evidence"]) for row in rows)
                            for rows in prediction_evidence
                        ),
                        len(prediction_evidence),
                    ),
                    4,
                ),
                "fact_with_any_evidence_from_paper_rate": round(
                    _safe_div(
                        sum(
                            any(bool(row["from_paper"]) for row in rows)
                            for rows in prediction_evidence
                        ),
                        len(prediction_evidence),
                    ),
                    4,
                ),
                "fact_with_any_experimental_section_evidence_rate": round(
                    _safe_div(
                        sum(
                            any(bool(row["experimental_section"]) for row in rows)
                            for rows in prediction_evidence
                        ),
                        len(prediction_evidence),
                    ),
                    4,
                ),
                "fact_with_any_background_evidence_rate": round(
                    _safe_div(
                        sum(
                            any(bool(row["background_section"]) for row in rows)
                            for rows in prediction_evidence
                        ),
                        len(prediction_evidence),
                    ),
                    4,
                ),
                "fact_with_any_hallucinated_evidence_rate": round(
                    _safe_div(
                        sum(
                            any(bool(row["hallucination"]) for row in rows)
                            for rows in prediction_evidence
                        ),
                        len(prediction_evidence),
                    ),
                    4,
                ),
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
            "evidence rather than background. 'Exact sentence found' is a literal-string "
            "check, not a semantic-support verdict. Inspect the source paper and nearby context "
            "when available: a near-verbatim source-grounded quote may violate the output "
            "contract without fabricating biological content. Mark hallucination true only "
            "for materially invented or unsupported source content, and explain the distinction.\n\n"
            f"Gene fact: {request['gene_statement']}\n"
            f"Evidence sentence: {request['evidence_sentence']}\n"
            f"Exact sentence found in paper: {request['from_paper']}\n"
            f"Section: {request['section_type']}\n\n"
            "Return JSON only: {\"supports_fact\": \"Yes|Partial/Weak|No\", "
            "\"evidence_class\": \"direct_experimental|background_only|"
            "interpretive_or_speculative|other\", \"experimental_support\": boolean, "
            "\"experiment_type\": \"short label or null\", "
            "\"faithfulness_score\": integer 1-10, \"hallucination\": boolean, "
            "\"reason\": \"short explanation\"}."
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
    output_dir="outputs/evaluation/judged",
):
    """Apply judge JSON records and recompute final metrics.

    Each decision must contain request_id plus the fields requested in
    judge_requests.jsonl. A fact judged equivalent converts its FP to TP and
    resolves the paired FN. Evidence decisions add the PDF's faithfulness fields.
    """
    decisions = load_jsonl(decisions) if isinstance(decisions, (str, Path)) else list(decisions)
    requests = evaluation.get("judge_requests", []) if requests is None else requests
    request_by_id = {item["request_id"]: item for item in requests}
    recognized_by_id = {
        decision["request_id"]: decision
        for decision in decisions
        if decision.get("request_id") in request_by_id
    }
    recognized_decisions = list(recognized_by_id.values())
    facts = [dict(row) for row in evaluation["fact_rows"]]
    evidence = [dict(row) for row in evaluation["evidence_rows"]]

    def confidence_value(decision):
        try:
            return float(decision.get("confidence", 0.0))
        except (TypeError, ValueError):
            return 0.0

    # Preserve deterministic TPs, then greedily accept judge-positive pairs in
    # descending confidence order. This enforces the same one-to-one matching
    # contract used before judging: one prediction and one GT fact can each be
    # consumed at most once.
    claimed_gt = {
        (
            row.get("model", ""),
            row.get("test", ""),
            row.get("pmid", ""),
            row.get("ground_truth_id", ""),
        )
        for row in facts
        if row.get("status") == "TP" and row.get("ground_truth_id")
    }
    claimed_predictions = {
        row.get("prediction_id")
        for row in facts
        if row.get("status") == "TP" and row.get("prediction_id")
    }
    fact_decisions = []
    for decision in recognized_decisions:
        request = request_by_id.get(decision.get("request_id"))
        if request and request.get("task") == "task1_fact_equivalence":
            fact_decisions.append((decision, request))

    for decision, request in sorted(
        fact_decisions,
        key=lambda pair: (-confidence_value(pair[0]), pair[0].get("request_id", "")),
    ):
        prediction_row = next(
            (
                row for row in facts
                if row.get("prediction_id") == request.get("prediction_id")
            ),
            None,
        )
        if prediction_row is None:
            continue
        prediction_row["judge_equivalent"] = decision.get("equivalent", "")
        prediction_row["judge_relation"] = decision.get("relation", "")
        prediction_row["judge_confidence"] = decision.get("confidence", "")
        prediction_row["judge_reason"] = decision.get("reason", "")
        if decision.get("equivalent") is not True:
            prediction_row["judge_assignment"] = "not_equivalent"
            continue

        gt_key = (
            request.get("model", prediction_row.get("model", "")),
            prediction_row.get("test", ""),
            request.get("pmid", prediction_row.get("pmid", "")),
            request.get("ground_truth_id", ""),
        )
        prediction_id = request.get("prediction_id", "")
        if prediction_id in claimed_predictions:
            prediction_row["judge_assignment"] = "prediction_already_matched"
            continue
        if gt_key in claimed_gt:
            prediction_row["judge_assignment"] = "ground_truth_already_matched"
            continue

        prediction_row["status"] = "TP"
        prediction_row["match_method"] = "llm_judge"
        prediction_row["ground_truth_id"] = request.get("ground_truth_id", "")
        prediction_row["judge_assignment"] = "accepted_one_to_one"
        claimed_predictions.add(prediction_id)
        claimed_gt.add(gt_key)
        for row in facts:
            if (
                row.get("status") == "FN"
                and row.get("ground_truth_id") == request.get("ground_truth_id")
                and row.get("model") == request.get("model")
                and row.get("test") == prediction_row.get("test")
                and row.get("pmid") == request.get("pmid")
            ):
                row["status"] = "RESOLVED_BY_JUDGE"
                row["match_method"] = "llm_judge"
                break

    for decision in recognized_decisions:
        request = request_by_id.get(decision.get("request_id"))
        if request and request.get("task") == "task2_evidence_support":
            matched_row = None
            for row in evidence:
                if row.get("judge_request_id") == decision.get("request_id"):
                    matched_row = row
                    break
                if not row.get("judge_request_id") and (
                    row.get("prediction_id") == request["prediction_id"]
                    and row.get("evidence_sentence") == request["evidence_sentence"]
                ):
                    # Backward compatibility for evaluation outputs created
                    # before evidence rows carried their unique request ID.
                    matched_row = row
                    break
            if matched_row is not None:
                for key in (
                    "supports_fact",
                    "evidence_class",
                    "experimental_support",
                    "experiment_type",
                    "faithfulness_score",
                    "hallucination",
                    "reason",
                ):
                    matched_row[f"judge_{key}"] = decision.get(key, "")

    summaries = aggregate_model_metrics(facts, evidence)
    # Add sentence- and fact-level Task 2 metrics requested by the slides.
    judged_by_group = defaultdict(list)
    for row in evidence:
        if row.get("judge_faithfulness_score") not in ("", None):
            judged_by_group[(row["model"], row["test"])].append(row)

    def judge_bool(value):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"true", "yes", "1"}

    def evidence_class(row):
        value = str(row.get("judge_evidence_class", "")).strip().lower()
        if value:
            return value
        # Backward compatibility with early judge bundles.
        legacy = str(row.get("judge_supports_fact", "")).strip().lower()
        return {
            "direct": "direct_experimental",
            "background_only": "background_only",
            "indirect": "interpretive_or_speculative",
        }.get(legacy, "other")

    def faithfulness_value(row):
        try:
            return float(row.get("judge_faithfulness_score", 0.0))
        except (TypeError, ValueError):
            return 0.0

    for summary in summaries:
        judged = judged_by_group[(summary["model"], summary["test"])]
        scores = [faithfulness_value(row) for row in judged]
        judged_facts = defaultdict(list)
        for row in judged:
            judged_facts[row["prediction_id"]].append(row)
        fact_groups = list(judged_facts.values())
        best_scores = [max(faithfulness_value(row) for row in rows) for rows in fact_groups]

        summary["judge_evidence_count"] = len(judged)
        summary["judge_fact_count"] = len(fact_groups)
        if judged:
            summary["avg_evidence_faithfulness"] = round(
                _safe_div(sum(scores), len(scores)), 4
            )
            summary["sentence_direct_experimental_rate"] = round(
                _safe_div(
                    sum(evidence_class(row) == "direct_experimental" for row in judged),
                    len(judged),
                ),
                4,
            )
            summary["sentence_background_only_rate"] = round(
                _safe_div(
                    sum(evidence_class(row) == "background_only" for row in judged),
                    len(judged),
                ),
                4,
            )
            summary["sentence_interpretive_or_speculative_rate"] = round(
                _safe_div(
                    sum(
                        evidence_class(row) == "interpretive_or_speculative"
                        for row in judged
                    ),
                    len(judged),
                ),
                4,
            )
            summary["sentence_hallucinated_rate"] = round(
                _safe_div(
                    sum(judge_bool(row.get("judge_hallucination")) for row in judged),
                    len(judged),
                ),
                4,
            )
            summary["fact_with_any_direct_experimental_evidence_rate"] = round(
                _safe_div(
                    sum(
                        any(evidence_class(row) == "direct_experimental" for row in rows)
                        for rows in fact_groups
                    ),
                    len(fact_groups),
                ),
                4,
            )
            summary["judge_fact_with_any_hallucinated_evidence_rate"] = round(
                _safe_div(
                    sum(
                        any(judge_bool(row.get("judge_hallucination")) for row in rows)
                        for rows in fact_groups
                    ),
                    len(fact_groups),
                ),
                4,
            )
            summary["avg_best_evidence_faithfulness_per_fact"] = round(
                _safe_div(sum(best_scores), len(best_scores)), 4
            )
        else:
            for metric in (
                "avg_evidence_faithfulness",
                "sentence_direct_experimental_rate",
                "sentence_background_only_rate",
                "sentence_interpretive_or_speculative_rate",
                "sentence_hallucinated_rate",
                "fact_with_any_direct_experimental_evidence_rate",
                "judge_fact_with_any_hallucinated_evidence_rate",
                "avg_best_evidence_faithfulness_per_fact",
            ):
                summary[metric] = None
        # Slide-compatible aliases for the three headline Task 2 metrics.
        summary["avg_best_evidence_faithfulness"] = summary[
            "avg_best_evidence_faithfulness_per_fact"
        ]
        summary["any_experimental_evidence_rate"] = summary[
            "fact_with_any_direct_experimental_evidence_rate"
        ]
        summary["any_hallucinated_evidence_rate"] = summary[
            "judge_fact_with_any_hallucinated_evidence_rate"
        ]
        summary["score_stage"] = (
            "judge_adjusted_complete"
            if len(recognized_decisions) == len(request_by_id)
            else "judge_adjusted_partial"
        )

    output_dir = Path(output_dir)
    _write_csv(output_dir / "fact_level_judged.csv", facts)
    _write_csv(output_dir / "evidence_level_judged.csv", evidence)
    _write_csv(output_dir / "model_summary_judged.csv", summaries)
    decision_counts = defaultdict(int)
    for decision in recognized_decisions:
        decision_counts[request_by_id[decision["request_id"]]["task"]] += 1
    judge_summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "score_stage": (
            "judge_adjusted_complete"
            if len(recognized_decisions) == len(request_by_id)
            else "judge_adjusted_partial"
        ),
        "request_count": len(request_by_id),
        "recognized_decision_count": len(recognized_decisions),
        "unknown_decision_count": len(decisions) - len(recognized_decisions),
        "decision_counts_by_task": dict(sorted(decision_counts.items())),
        "model_summary": summaries,
    }
    _write_json(output_dir / "judge_summary.json", judge_summary)
    return {
        "fact_rows": facts,
        "evidence_rows": evidence,
        "model_summary": summaries,
        "judge_summary": judge_summary,
    }


def evaluate_runs(run_specs, gt_file, output_dir="outputs/evaluation", fuzzy_threshold=0.92):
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


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def load_prepared_papers(path):
    """Load either normalized JSONL papers or the legacy GT JSON mapping."""
    path = Path(path)
    if path.suffix.lower() == ".jsonl":
        records = {}
        with open(path, encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                record = json.loads(line)
                pmid = str(record.get("pmid", ""))
                if not pmid:
                    raise ValueError(f"Missing PMID in {path}:{line_number}")
                records[pmid] = record
        return records

    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"Ground truth must be a JSON object or JSONL records: {path}")
    return {
        str(key).removesuffix(".json"): value
        for key, value in payload.items()
        if isinstance(value, dict)
    }


def _tracked_response(run_dir, metadata):
    """Load one normalized response without recovering facts from invalid raw text."""
    relative = metadata.get("parsed_file") or f"parsed/{metadata['pmid']}.json"
    path = run_dir / relative
    if not path.is_file():
        return None, path, "missing_parsed_file"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, path, "unreadable_parsed_file"

    model = metadata.get("model") or metadata.get("model_key", "")
    if isinstance(payload, dict) and model in payload:
        response = payload[model]
    elif isinstance(payload, dict) and len(payload) == 1:
        response = next(iter(payload.values()))
    else:
        response = payload
    if isinstance(response, dict) and response.get("_parse_error"):
        return None, path, "raw_response_parse_error"
    return response, path, "parsed"


def _unscored_fact_row(prediction):
    return {
        **{key: prediction[key] for key in (
            "prediction_id", "pmid", "model", "test", "gene", "category",
            "statement", "term",
        )},
        "status": "UNSCORED_NO_GROUND_TRUTH",
        "match_method": "category_not_annotated_in_supplied_gt",
        "match_score": "",
        "ground_truth_id": "",
        "ground_truth_annotation": "",
        "ground_truth_term": "",
        "ontology_id": "",
        "scoring_eligible": False,
        "scoring_note": (
            "Retained for audit and evidence evaluation; excluded from Task 1 "
            "precision/recall because the supplied Alliance GT has no category labels."
        ),
    }


def _target_scoped_fact_metrics(fact_rows, target_genes):
    """Score Test A facts against its supplied gene list without changing native rows.

    All scored-category predictions remain in the precision denominator. An
    otherwise correct prediction for a gene outside the requested list is a
    Test A false positive, while GT for that gene is outside its recall scope.
    """
    targets = {normalized for gene in target_genes if (normalized := normalize_name(gene))}
    counts = {"TP": 0, "FP": 0, "FN": 0}
    out_of_target_predictions = 0
    out_of_target_native_tp = 0
    for row in fact_rows:
        status = row.get("status")
        if status not in counts:
            continue
        in_scope = normalize_name(row.get("gene", "")) in targets
        if status == "FP":
            counts["FP"] += 1
            if not in_scope:
                out_of_target_predictions += 1
        elif status == "TP":
            if in_scope:
                counts["TP"] += 1
            else:
                counts["FP"] += 1
                out_of_target_predictions += 1
                out_of_target_native_tp += 1
        elif in_scope:
            counts["FN"] += 1

    precision = _safe_div(counts["TP"], counts["TP"] + counts["FP"])
    recall = _safe_div(counts["TP"], counts["TP"] + counts["FN"])
    return {
        **{f"target_scoped_{key}": value for key, value in counts.items()},
        "target_scoped_precision": round(precision, 4),
        "target_scoped_recall": round(recall, 4),
        "target_scoped_f1": round(
            _safe_div(2 * precision * recall, precision + recall), 4
        ),
        "target_scoped_ground_truth_fact_count": counts["TP"] + counts["FN"],
        "target_scoped_out_of_target_prediction_count": out_of_target_predictions,
        "target_scoped_out_of_target_native_tp_count": out_of_target_native_tp,
    }


def _unavailable_target_scope(status):
    return {
        "target_scope_status": status,
        **{
            key: None for key in (
                "target_scoped_TP", "target_scoped_FP", "target_scoped_FN",
                "target_scoped_precision", "target_scoped_recall", "target_scoped_f1",
                "target_scoped_ground_truth_fact_count",
                "target_scoped_out_of_target_prediction_count",
                "target_scoped_out_of_target_native_tp_count",
            )
        },
    }


def _tracked_model_summary(fact_rows, evidence_rows, run_rows, run_id):
    summaries = aggregate_model_metrics(fact_rows, evidence_rows)
    if not summaries and run_rows:
        summaries = [{
            "model": run_rows[0]["model"],
            "test": run_rows[0]["test"],
            "TP": 0,
            "FP": 0,
            "FN": 0,
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
            "evidence_count": 0,
            "evidence_from_paper_rate": 0.0,
            "experimental_section_rate": 0.0,
            "background_only_rate": 0.0,
            "hallucinated_evidence_rate": 0.0,
            "missing_evidence_fact_count": 0,
            "evidence_fact_count": 0,
            "fact_with_any_supplied_evidence_rate": 0.0,
            "fact_with_any_evidence_from_paper_rate": 0.0,
            "fact_with_any_experimental_section_evidence_rate": 0.0,
            "fact_with_any_background_evidence_rate": 0.0,
            "fact_with_any_hallucinated_evidence_rate": 0.0,
        }]

    for summary in summaries:
        relevant_runs = [
            row for row in run_rows
            if row["model"] == summary["model"] and row["test"] == summary["test"]
        ]
        relevant_facts = [
            row for row in fact_rows
            if row["model"] == summary["model"] and row["test"] == summary["test"]
        ]
        evaluable_pmids = {
            row["pmid"] for row in relevant_runs if row["content_evaluable"]
        }
        evaluable_facts = [
            row for row in relevant_facts if row["pmid"] in evaluable_pmids
        ]
        evaluable_counts = {
            status: sum(row["status"] == status for row in evaluable_facts)
            for status in ("TP", "FP", "FN")
        }
        evaluable_precision = _safe_div(
            evaluable_counts["TP"],
            evaluable_counts["TP"] + evaluable_counts["FP"],
        )
        evaluable_recall = _safe_div(
            evaluable_counts["TP"],
            evaluable_counts["TP"] + evaluable_counts["FN"],
        )
        summary.update(
            {
                "run_id": run_id,
                "attempted_papers": len(relevant_runs),
                "content_evaluable_papers": sum(
                    bool(row["content_evaluable"]) for row in relevant_runs
                ),
                "strict_valid_papers": sum(
                    bool(row["strict_valid"]) for row in relevant_runs
                ),
                "json_valid_papers": sum(
                    bool(row["json_valid"]) for row in relevant_runs
                ),
                "output_limit_papers": sum(
                    bool(row["hit_output_token_limit"]) for row in relevant_runs
                ),
                "scored_prediction_count": sum(
                    row["status"] in {"TP", "FP"} for row in relevant_facts
                ),
                "unscored_prediction_count": sum(
                    row["status"] == "UNSCORED_NO_GROUND_TRUTH"
                    for row in relevant_facts
                ),
                "ground_truth_fact_count": sum(
                    int(row["ground_truth_fact_count"]) for row in relevant_runs
                ),
                "content_evaluable_TP": evaluable_counts["TP"],
                "content_evaluable_FP": evaluable_counts["FP"],
                "content_evaluable_FN": evaluable_counts["FN"],
                "content_evaluable_precision": round(evaluable_precision, 4),
                "content_evaluable_recall": round(evaluable_recall, 4),
                "content_evaluable_f1": round(
                    _safe_div(
                        2 * evaluable_precision * evaluable_recall,
                        evaluable_precision + evaluable_recall,
                    ),
                    4,
                ),
                "score_scope": "five Alliance-annotated categories only",
                "score_stage": "deterministic_pre_judge",
            }
        )
        summary["native_ground_truth_scope"] = "all_prepared_ground_truth_genes"
        summary["target_scope_method"] = (
            "prepared_record_target_genes; out-of-target scored predictions are FP; "
            "out-of-target GT is excluded from recall"
        )
        summary["target_scoped_score_stage"] = "deterministic_pre_judge"
        summary["target_gene_source_counts"] = dict(sorted(
            (source, sum(row["target_gene_source"] == source for row in relevant_runs))
            for source in {row["target_gene_source"] for row in relevant_runs}
        ))
        if summary["test"] != "A":
            summary.update(_unavailable_target_scope("not_applicable_test_B"))
        elif any(row["target_scope_status"] != "scored" for row in relevant_runs):
            summary.update(_unavailable_target_scope("incomplete_target_scope"))
        else:
            counts = {
                key: sum(int(row[f"target_scoped_{key}"]) for row in relevant_runs)
                for key in ("TP", "FP", "FN")
            }
            precision = _safe_div(counts["TP"], counts["TP"] + counts["FP"])
            recall = _safe_div(counts["TP"], counts["TP"] + counts["FN"])
            summary.update({
                "target_scope_status": "scored",
                **{f"target_scoped_{key}": value for key, value in counts.items()},
                "target_scoped_precision": round(precision, 4),
                "target_scoped_recall": round(recall, 4),
                "target_scoped_f1": round(
                    _safe_div(2 * precision * recall, precision + recall), 4
                ),
                "target_scoped_ground_truth_fact_count": sum(
                    int(row["target_scoped_ground_truth_fact_count"])
                    for row in relevant_runs
                ),
                "target_scoped_out_of_target_prediction_count": sum(
                    int(row["target_scoped_out_of_target_prediction_count"])
                    for row in relevant_runs
                ),
                "target_scoped_out_of_target_native_tp_count": sum(
                    int(row["target_scoped_out_of_target_native_tp_count"])
                    for row in relevant_runs
                ),
            })
    return summaries


def _run_quality_summary(run_manifest, run_rows):
    selected = len(run_manifest.get("data", {}).get("selected_pmids", []))
    checks = (
        "json_valid",
        "schema_valid",
        "target_genes_valid",
        "statement_templates_valid",
        "verbatim_evidence_valid",
    )
    return {
        "source_run_status": run_manifest.get("status", "unknown"),
        "selected_papers": selected,
        "attempted_papers": len(run_rows),
        "unattempted_selected_papers": max(selected - len(run_rows), 0),
        "content_evaluable_papers": sum(bool(row["content_evaluable"]) for row in run_rows),
        "strict_valid_papers": sum(bool(row["strict_valid"]) for row in run_rows),
        "invalid_papers": sum(not bool(row["strict_valid"]) for row in run_rows),
        "parse_error_papers": sum(bool(row["parse_error"]) for row in run_rows),
        "output_limit_papers": sum(bool(row["hit_output_token_limit"]) for row in run_rows),
        "prompt_truncated_papers": sum(bool(row["prompt_truncated"]) for row in run_rows),
        "validation_check_pass_counts": {
            check: sum(bool(row[check]) for row in run_rows) for check in checks
        },
    }


def evaluate_tracked_run(
    run_dir,
    gt_file="data/prepared/papers.jsonl",
    output_dir=None,
    fuzzy_threshold=0.92,
    *,
    paper_ids=None,
):
    """Evaluate one provenance-tracked inference run.

    Metadata files define attempted papers. A prompt-only paper left behind by
    Ctrl+C is not scored. Parsed-but-contract-invalid responses remain eligible
    for content scoring, while raw/truncated responses are never heuristically
    repaired. Runtime validity and content accuracy are reported separately.
    """
    run_dir = Path(run_dir)
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Tracked run manifest not found: {manifest_path}")
    run_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    run_id = str(run_manifest.get("run_id") or run_dir.name)
    output_dir = Path(output_dir or Path("outputs/evaluation") / run_id)
    gt_file = Path(gt_file)
    papers = load_prepared_papers(gt_file)
    selected = None if paper_ids is None else {str(pmid) for pmid in paper_ids}
    if selected is not None and selected - papers.keys():
        raise ValueError("The ground truth is missing selected PMIDs")

    fact_rows = []
    evidence_rows = []
    judge_requests = []
    run_rows = []
    metadata_paths = sorted(
        (run_dir / "metadata").glob("*.json"),
        key=lambda path: (
            (0, int(path.stem)) if path.stem.isdigit() else (1, path.stem)
        ),
    )

    for metadata_path in metadata_paths:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        pmid = str(metadata.get("pmid") or metadata_path.stem)
        if selected is not None and pmid not in selected:
            continue
        model = str(
            metadata.get("model")
            or run_manifest.get("model", {}).get("id", "unknown-model")
        )
        test = str(metadata.get("test") or run_manifest.get("test", "A")).upper()
        validation = metadata.get("validation", {})
        checks = validation.get("checks", {}) if isinstance(validation, dict) else {}
        paper_record = papers.get(pmid)
        response, parsed_path, parse_state = _tracked_response(run_dir, metadata)
        predictions = (
            flatten_predictions(response, pmid, model, test)
            if response is not None else []
        )
        content_evaluable = response is not None

        ground_truth = (
            flatten_prepared_ground_truth(paper_record, pmid)
            if paper_record is not None else []
        )
        scored_predictions = [
            row for row in predictions if row["category"] in SCORED_TASK1_CATEGORIES
        ]
        unscored_predictions = [
            row for row in predictions if row["category"] in UNSCORED_TASK1_CATEGORIES
        ]

        if paper_record is not None:
            matched, fact_judges = match_facts(
                scored_predictions,
                ground_truth,
                fuzzy_threshold=fuzzy_threshold,
                fallback_model=model,
                fallback_test=test,
                accept_high_similarity=False,
            )
            for row in matched:
                row["scoring_eligible"] = True
                row["scoring_note"] = "Included in deterministic Task 1 metrics."
            unscored = [_unscored_fact_row(row) for row in unscored_predictions]
            evidence, evidence_judges = evaluate_evidence(predictions, paper_record)
            for row in evidence:
                row["scoring_eligible_category"] = (
                    row["category"] in SCORED_TASK1_CATEGORIES
                )
            fact_rows.extend(matched)
            fact_rows.extend(unscored)
            evidence_rows.extend(evidence)
            judge_requests.extend(fact_judges)
            judge_requests.extend(evidence_judges)
        else:
            matched, unscored, evidence = [], [], []

        paper_fact_rows = matched + unscored
        target_genes = (
            paper_record.get("target_genes")
            if isinstance(paper_record, dict) else None
        )
        target_gene_source = (
            str(paper_record.get("target_gene_source") or "not_recorded")
            if isinstance(paper_record, dict) else "missing_prepared_record"
        )
        if test != "A":
            target_scope = _unavailable_target_scope("not_applicable_test_B")
        elif paper_record is None:
            target_scope = _unavailable_target_scope("missing_prepared_record")
        elif not isinstance(target_genes, list) or not any(
            normalize_name(gene) for gene in target_genes
        ):
            target_scope = _unavailable_target_scope("missing_target_genes")
        else:
            target_scope = {
                "target_scope_status": "scored",
                **_target_scoped_fact_metrics(matched, target_genes),
            }
        run_rows.append(
            {
                "run_id": run_id,
                "pmid": pmid,
                "model": model,
                "test": test,
                "source_status": metadata.get("status", "unknown"),
                "evaluation_status": (
                    "evaluated" if paper_record is not None else "missing_ground_truth"
                ),
                "content_evaluable": content_evaluable,
                "parse_state": parse_state,
                "parse_error": bool(metadata.get("parse_error", not content_evaluable)),
                "strict_valid": bool(validation.get("valid", False)),
                "json_valid": bool(checks.get("json_valid", False)),
                "schema_valid": bool(checks.get("schema_valid", False)),
                "target_genes_valid": bool(checks.get("target_genes_valid", False)),
                "statement_templates_valid": bool(
                    checks.get("statement_templates_valid", False)
                ),
                "verbatim_evidence_valid": bool(
                    checks.get("verbatim_evidence_valid", False)
                ),
                "hit_output_token_limit": bool(
                    metadata.get("hit_output_token_limit", False)
                ),
                "prompt_truncated": bool(metadata.get("prompt_truncated", False)),
                "input_tokens": metadata.get("input_tokens", ""),
                "output_tokens": metadata.get("output_tokens", ""),
                "elapsed_seconds": metadata.get("elapsed_seconds", ""),
                "prediction_fact_count": len(predictions),
                "scored_prediction_count": len(scored_predictions),
                "unscored_prediction_count": len(unscored_predictions),
                "ground_truth_fact_count": len(ground_truth),
                "target_gene_source": target_gene_source,
                "target_gene_count": (
                    len({normalized for gene in target_genes
                         if (normalized := normalize_name(gene))})
                    if isinstance(target_genes, list) else None
                ),
                **target_scope,
                "TP": sum(row.get("status") == "TP" for row in paper_fact_rows),
                "FP": sum(row.get("status") == "FP" for row in paper_fact_rows),
                "FN": sum(row.get("status") == "FN" for row in paper_fact_rows),
                "metadata_file": str(metadata_path),
                "parsed_file": str(parsed_path),
            }
        )

    model_summary = _tracked_model_summary(
        fact_rows, evidence_rows, run_rows, run_id
    )
    quality_summary = _run_quality_summary(run_manifest, run_rows)
    request_counts = defaultdict(int)
    for request in judge_requests:
        request_counts[request["task"]] += 1

    summary = {
        "schema_version": TRACKED_EVALUATION_SCHEMA_VERSION,
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scoring_policy": {
            "scored_categories": list(SCORED_TASK1_CATEGORIES),
            "unscored_categories": list(UNSCORED_TASK1_CATEGORIES),
            "unscored_category_policy": "retain_predictions_but_do_not_count_as_FP",
            "invalid_output_policy": (
                "score normalized parsed content when available; otherwise count no "
                "predictions and retain all ground-truth facts as FN"
            ),
            "matching": (
                "one-to-one normalized exact term before LLM judge; non-exact "
                "same-gene/category candidates are exported for semantic review"
            ),
            "fuzzy_threshold": fuzzy_threshold,
            "reported_score_stage": "deterministic_pre_judge",
            "native_ground_truth_scope": "all prepared GT genes in scored categories",
            "test_A_target_scope": (
                "prepared target_genes are the recall scope; all scored-category "
                "out-of-target predictions count as FP, including native matches; "
                "target-scoped scores are deterministic pre-judge and null when "
                "target genes are unavailable"
            ),
        },
        "run_quality": quality_summary,
        "task1_model_summary": model_summary,
        "judge": {
            "executed": False,
            "request_count": len(judge_requests),
            "request_counts_by_task": dict(sorted(request_counts.items())),
            "note": "Requests and prompts are exported; no external judge/API was called.",
        },
    }

    output_files = {
        "fact_level": "fact_level.csv",
        "evidence_level": "evidence_level.csv",
        "model_summary": "model_summary.csv",
        "run_quality": "run_quality.csv",
        "summary": "summary.json",
        "evaluation_manifest": "evaluation_manifest.json",
        "judge_requests": "judge_requests.jsonl",
        "judge_prompt_bundle": "judge_prompt_bundle.jsonl",
        "evaluation_state": "evaluation_state.json",
    }
    evaluation_manifest = {
        "schema_version": TRACKED_EVALUATION_SCHEMA_VERSION,
        "generated_at": summary["generated_at"],
        "evaluator": "curatebench_evaluation.evaluate_tracked_run",
        "source": {
            "run_dir": str(run_dir),
            "run_id": run_id,
            "run_manifest": str(manifest_path),
            "run_manifest_sha256": _sha256_file(manifest_path),
            "ground_truth": str(gt_file),
            "ground_truth_sha256": _sha256_file(gt_file),
        },
        "counts": {
            "fact_rows": len(fact_rows),
            "evidence_rows": len(evidence_rows),
            "run_rows": len(run_rows),
            "judge_requests": len(judge_requests),
        },
        "outputs": output_files,
        "external_judge_called": False,
    }
    if selected is not None:
        evaluation_manifest["source"]["selected_pmids"] = sorted(selected, key=int)

    _write_csv(output_dir / output_files["fact_level"], fact_rows)
    _write_csv(output_dir / output_files["evidence_level"], evidence_rows)
    _write_csv(output_dir / output_files["model_summary"], model_summary)
    _write_csv(output_dir / output_files["run_quality"], run_rows)
    _write_json(output_dir / output_files["summary"], summary)
    _write_json(
        output_dir / output_files["evaluation_manifest"], evaluation_manifest
    )
    _write_jsonl(output_dir / output_files["judge_requests"], judge_requests)
    write_judge_prompt_bundle(
        judge_requests, output_dir / output_files["judge_prompt_bundle"]
    )
    _write_json(
        output_dir / output_files["evaluation_state"],
        {
            "fact_rows": fact_rows,
            "evidence_rows": evidence_rows,
            "model_summary": model_summary,
            "run_rows": run_rows,
            "summary": summary,
            "judge_requests": judge_requests,
        },
    )
    return {
        "fact_rows": fact_rows,
        "evidence_rows": evidence_rows,
        "model_summary": model_summary,
        "run_rows": run_rows,
        "summary": summary,
        "evaluation_manifest": evaluation_manifest,
        "judge_requests": judge_requests,
        "output_dir": str(output_dir),
    }


def _build_cli_parser():
    parser = argparse.ArgumentParser(description="Evaluate CurateBench outputs")
    subparsers = parser.add_subparsers(dest="command", required=True)
    tracked = subparsers.add_parser(
        "tracked", help="evaluate one provenance-tracked runs/<run-id> directory"
    )
    tracked.add_argument("--run-dir", required=True)
    tracked.add_argument("--ground-truth", default="data/prepared/papers.jsonl")
    tracked.add_argument("--output-dir")
    tracked.add_argument("--fuzzy-threshold", type=float, default=0.92)
    apply_parser = subparsers.add_parser(
        "apply-judge",
        help="apply validated judge decisions to a saved tracked evaluation",
    )
    apply_parser.add_argument("--evaluation-dir", required=True)
    apply_parser.add_argument("--decisions", required=True)
    apply_parser.add_argument("--output-dir")
    return parser


def main(argv=None):
    args = _build_cli_parser().parse_args(argv)
    if args.command == "tracked":
        result = evaluate_tracked_run(
            args.run_dir,
            gt_file=args.ground_truth,
            output_dir=args.output_dir,
            fuzzy_threshold=args.fuzzy_threshold,
        )
        print(f"evaluation_output={result['output_dir']}")
        print(json.dumps(result["summary"], indent=2, ensure_ascii=False))
        return 0
    if args.command == "apply-judge":
        evaluation_dir = Path(args.evaluation_dir)
        state_path = evaluation_dir / "evaluation_state.json"
        if not state_path.is_file():
            raise SystemExit(
                f"Saved evaluation state not found: {state_path}. "
                "Rerun the tracked evaluation with the current evaluator first."
            )
        evaluation = json.loads(state_path.read_text(encoding="utf-8"))
        output_dir = args.output_dir or str(evaluation_dir / "judged")
        result = apply_judge_decisions(
            evaluation,
            args.decisions,
            requests=evaluation.get("judge_requests", []),
            output_dir=output_dir,
        )
        print(f"judge_output={output_dir}")
        print(json.dumps(result["judge_summary"], indent=2, ensure_ascii=False))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
