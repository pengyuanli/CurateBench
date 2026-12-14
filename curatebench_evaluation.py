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
import tempfile
import unicodedata
from collections import defaultdict, deque
from contextlib import contextmanager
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
TRACKED_EVALUATION_SCHEMA_VERSION = "1.2"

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


def exact_term_key(text):
    """Compare ontology labels conservatively, retaining internal symbols and qualifiers."""
    label = normalize_space(unicodedata.normalize("NFC", str(text or ""))).lower()
    label = label.removesuffix(".").strip().removeprefix("the ")
    # Models sometimes retain the prompt's [term] placeholder brackets around plain words.
    bracketed = re.fullmatch(r"\[([a-z]+(?: [a-z]+)*)\]", label)
    return bracketed.group(1) if bracketed else label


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
                if not isinstance(evidence, list):
                    evidence = []
                evidence = [normalize_space(item) for item in evidence if isinstance(item, str) and normalize_space(item)]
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
        if not isinstance(evidence, list):
            evidence = []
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
                "evidence_sentences": [normalize_space(value) for value in evidence
                                       if isinstance(value, str) and normalize_space(value)],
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
    if paper_record.get("annotation_status") == "pending":
        return []
    facts = paper_record.get("facts")
    if not isinstance(facts, list):
        # Retain compatibility with the legacy selected-GT JSON format.
        return flatten_ground_truth(paper_record, pmid)

    rows = []
    for item in facts:
        if not isinstance(item, dict) or not item.get("category"):
            raise ValueError(f"Malformed reference fact for PMID {pmid}")
        category = str(item.get("category", ""))
        if category not in SCORED_TASK1_CATEGORIES:
            continue
        annotation = normalize_space(item.get("statement", ""))
        term = normalize_space(
            item.get("ontology_label")
            or _term_from_annotation(annotation, category)
        )
        if not normalize_name(item.get("gene_name")) or not normalize_term(term):
            raise ValueError(f"Reference fact missing gene or term for PMID {pmid}")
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


def reference_status(record, ground_truth):
    """Legacy records with usable reference facts are scored; an empty reference needs confirmation."""
    if record is None:
        return "missing_ground_truth"
    status = record.get("annotation_status")
    if status == "pending":
        return "pending_annotation"
    if status not in (None, "complete"):
        raise ValueError(f"Unknown annotation_status: {status!r}")
    if "facts" in record and not isinstance(record["facts"], list):
        raise ValueError("Prepared facts must be a list")
    if ground_truth:
        return "evaluated"
    if status == "complete":
        if "facts" not in record and not any(
            isinstance(record.get(key), list) for aliases in GT_CATEGORY_KEYS.values() for key in aliases
        ):
            raise ValueError("A completed annotation requires a reference list; use facts=[] for confirmed empty")
        return "evaluated"
    return "pending_annotation"


def bind_judge_requests(requests, run_id, track, paper_record):
    if requests:
        from curatebench.review_provenance import canonical_sha256

        paper_hash = canonical_sha256(paper_record)
        for request in requests:
            request.update(run_id=run_id, experiment_track=track, paper_sha256=paper_hash)
            request["rubric_sha256"] = judge_rubric_sha256(request)
            request["request_sha256"] = judge_request_sha256(request)


def judge_rubric_sha256(request):
    from curatebench.judge_runner import JUDGE_SYSTEM_PROMPT, TASK_JSON_SCHEMAS
    from curatebench.review_provenance import canonical_sha256

    return canonical_sha256([
        JUDGE_SYSTEM_PROMPT, TASK_JSON_SCHEMAS[request["task"]], build_judge_prompt(request),
    ])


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
    candidate_policy="top_one_v1",
):
    """Match exact facts and export the semantic candidates for the chosen protocol."""
    if candidate_policy not in {"top_one_v1", "exact_first_all_pairs_v2"}:
        raise ValueError(f"Unknown fact candidate policy: {candidate_policy}")
    all_pairs = candidate_policy == "exact_first_all_pairs_v2"
    gt_by_key = defaultdict(list)
    for gt in ground_truth:
        gt_by_key[(gt["gene"], gt["category"])].append(gt)

    used_gt = set()
    exact_by_prediction = {}
    conflicting_subject = set()
    if all_pairs:
        exact_refs = defaultdict(deque)
        for gt in ground_truth:
            key = exact_term_key(gt["term"])
            if gt["gene"] and key:
                exact_refs[gt["gene"], gt["category"], key].append(gt)
        for prediction in predictions:
            pred_id = prediction["prediction_id"]
            statement = normalize_space(prediction["statement"])
            if (statement and statement_term(statement, prediction["category"]) != statement
                    and normalize_name(statement.split()[0]) != prediction["gene"]):
                conflicting_subject.add(pred_id)
                continue
            refs = exact_refs.get((prediction["gene"], prediction["category"], exact_term_key(prediction["term"])))
            if refs:
                ref = refs.popleft()
                exact_by_prediction[pred_id] = ref
                used_gt.add(ref["ground_truth_id"])

    fact_rows, judge_requests = [], []
    for prediction in predictions:
        candidates = [
            item for item in gt_by_key[(prediction["gene"], prediction["category"])]
            if item["ground_truth_id"] not in used_gt
        ]
        if all_pairs:
            matched = exact_by_prediction.get(prediction["prediction_id"])
            score = 1.0 if matched else 0.0
            status, method = ("TP", "exact_term") if matched else ("FP", "unmatched")
            if prediction["prediction_id"] in conflicting_subject:
                method = "conflicting_statement_subject"
            review_candidates = candidates if method == "unmatched" else []
        else:
            ranked = sorted(
                ((term_similarity(prediction["term_norm"], item["term_norm"]), item) for item in candidates),
                key=lambda pair: pair[0], reverse=True,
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
            review_candidates = [matched] if matched and status == "FP" and score > 0 else []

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

        for candidate in review_candidates:
            request_id = f"judge:{prediction['prediction_id']}"
            if all_pairs:
                request_id += f":{candidate['ground_truth_id']}"
            judge_requests.append(
                {
                    "request_id": request_id,
                    "task": "task1_fact_equivalence",
                    "pmid": prediction["pmid"],
                    "model": prediction["model"],
                    "prediction_id": prediction["prediction_id"],
                    "predicted_statement": prediction["statement"],
                    "predicted_term": prediction["term"],
                    "ground_truth_id": candidate["ground_truth_id"],
                    "ground_truth_statement": candidate["annotation"],
                    "ground_truth_term": candidate["term"],
                    "ontology_id": candidate["ontology_id"],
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


@contextmanager
def _atomic_writer(path, *, newline=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", newline=newline, delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            yield handle
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_csv(path, rows):
    rows = list(rows)
    fieldnames = list(dict.fromkeys(key for row in rows for key in row))
    with _atomic_writer(path, newline="") as handle:
        if not rows:
            return
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value) if isinstance(value, (list, dict)) else value for key, value in row.items()})


def _write_jsonl(path, rows):
    with _atomic_writer(path) as handle:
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


def judge_request_sha256(request):
    """Fingerprint the scoped candidate, independently of the bundle's rendered prompt."""
    from curatebench.review_provenance import canonical_sha256

    fields = {key: value for key, value in request.items() if key not in {"prompt", "request_sha256"}}
    return canonical_sha256(fields)


def write_judge_prompt_bundle(requests, path):
    """Write prompts ready for any API, local model, or manual annotation tool."""
    bundle = [{**request, "prompt": build_judge_prompt(request)} for request in requests]
    _write_jsonl(path, bundle)
    return bundle


def load_jsonl(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _index_review_records(records, kind):
    indexed = {}
    for row in records:
        key = row.get("request_id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"Missing request_id in judge {kind}")
        if key in indexed:
            raise ValueError(f"Duplicate request_id in judge {kind}: {key}")
        indexed[key] = row
    return indexed


def _validated_review(evaluation, requests, decisions, review_tasks, allow_legacy_unbound, judge_protocols):
    from curatebench.judge_runner import SUPPORTED_TASKS, validate_judge_payload

    if not isinstance(evaluation.get("judge_requests"), list):
        raise ValueError("Evaluation is missing its canonical judge_requests list")
    canonical = _index_review_records(evaluation["judge_requests"], "evaluation requests")
    tasks = set(SUPPORTED_TASKS if review_tasks is None else review_tasks)
    if not tasks or tasks.difference(SUPPORTED_TASKS):
        raise ValueError("Unsupported or empty judge task scope")
    if any(r.get("task") not in SUPPORTED_TASKS for r in canonical.values()):
        raise ValueError("Unsupported task in evaluation requests")
    declared = {} if judge_protocols is None else judge_protocols
    if (not isinstance(declared, dict) or not set(declared) <= tasks or
            any(not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                for digest in declared.values())):
        raise ValueError("Invalid judge protocol fingerprint or task")
    observed = {}
    expected = {k: r for k, r in canonical.items() if r["task"] in tasks}
    if requests is not None:
        supplied = _index_review_records(requests, "selected requests")
        if supplied.keys() != expected.keys() or any(
            judge_request_sha256(r) != judge_request_sha256(expected[k]) for k, r in supplied.items()
        ):
            raise ValueError("Selected judge requests do not match the evaluation's declared task scope")
    recognized = _index_review_records(decisions, "decisions")
    for key, request in expected.items():
        if "request_sha256" in request and request["request_sha256"] != judge_request_sha256(request):
            raise ValueError(f"Stale judge request binding: {key}")
    for key, decision in recognized.items():
        if key not in expected:
            raise ValueError(f"Unknown or out-of-scope judge request_id: {key}")
        request = expected[key]
        if "request_sha256" in decision:
            if decision["request_sha256"] != judge_request_sha256(request):
                raise ValueError(f"Decision refers to a different judge candidate: {key}")
        elif "request_sha256" in request or not allow_legacy_unbound:
            raise ValueError(f"Missing request_sha256 on judge decision: {key}")
        task = request["task"]
        protocol = decision.get("judge_protocol_sha256")
        if ("judge_protocol_sha256" in decision and
                (not isinstance(protocol, str) or not re.fullmatch(r"[0-9a-f]{64}", protocol))):
            raise ValueError(f"Invalid judge protocol fingerprint on decision: {key}")
        if declared.get(task, protocol) != protocol or observed.get(task, protocol) != protocol:
            raise ValueError(f"Inconsistent judge protocol for task {task}")
        observed[task] = protocol
        payload = {k: v for k, v in decision.items()
                   if k not in {"request_id", "request_sha256", "judge_protocol_sha256"}}
        errors = validate_judge_payload(request["task"], payload)
        if errors:
            raise ValueError(f"Invalid judge decision {key}: {', '.join(errors)}")
    protocols = {task: declared.get(task, observed.get(task)) for task in sorted(tasks)}
    return expected, list(recognized.values()), sorted(tasks), protocols


def _assign_equivalent_pairs(choices):
    """Maximum-cardinality matching. Prefer confidence-ordered edges and short reassignment paths."""
    edges = defaultdict(list)
    for confidence, request_id, pred, gt in sorted(choices, key=lambda c: (-c[0], c[1])):
        edges[pred].append((gt, request_id))
    assigned_to_ref = {}
    selected = {}
    for start in edges:
        queue = deque([start])
        seen = {start}
        parent = {}
        while queue:
            pred = queue.popleft()
            for gt, request_id in edges[pred]:
                owner = assigned_to_ref.get(gt)
                if owner is None:
                    # Flip the alternating path back to this unmatched prediction.
                    while True:
                        assigned_to_ref[gt] = pred
                        selected[pred] = request_id
                        if pred == start:
                            break
                        pred, gt, request_id = parent[pred]
                    break
                if owner not in seen:
                    seen.add(owner)
                    parent[owner] = (pred, gt, request_id)
                    queue.append(owner)
            else:
                continue
            break
    return set(selected.values())


def apply_judge_decisions(
    evaluation,
    decisions,
    *,
    requests=None,
    review_tasks=None,
    allow_legacy_unbound=False,
    judge_protocols=None,
    output_dir="outputs/evaluation/judged",
):
    """Apply judge JSON records and recompute final metrics.

    Each decision must contain request_id plus the fields requested in
    judge_requests.jsonl. A fact judged equivalent converts its FP to TP and
    resolves the paired FN. Evidence decisions add the PDF's faithfulness fields.
    """
    decisions = load_jsonl(decisions) if isinstance(decisions, (str, Path)) else list(decisions)
    request_by_id, recognized_decisions, tasks, protocols = _validated_review(
        evaluation, requests, decisions, review_tasks, allow_legacy_unbound, judge_protocols
    )
    from curatebench.review_provenance import evaluation_sha256

    output_dir = Path(output_dir)
    source_hash = evaluation_sha256(evaluation)
    receipt_path = output_dir / "judge_summary.json"
    if receipt_path.is_file():
        prior = json.loads(receipt_path.read_text(encoding="utf-8"))
        if prior.get("evaluation_sha256") != source_hash or prior.get("tasks") != tasks:
            raise ValueError(f"Existing review belongs to another evaluation or scope: {output_dir}")
        if any(value is not None and protocols.get(task) != value
               for task, value in prior.get("judge_protocols", {}).items()):
            raise ValueError(f"Existing review uses a different judge protocol: {output_dir}")
        decisions_path = output_dir / "decisions.jsonl"
        if _sha256_file(decisions_path) != prior["table_sha256"]["decisions.jsonl"]:
            raise ValueError(f"Previously applied judge decisions changed: {decisions_path}")
        incoming = {r["request_id"]: r for r in recognized_decisions}
        for saved in load_jsonl(decisions_path):
            if incoming.get(saved["request_id"]) != saved:
                raise ValueError("To remove or revise a saved verdict, use a new review directory")
    facts = [dict(row) for row in evaluation["fact_rows"]]
    evidence = [dict(row) for row in evaluation["evidence_rows"]]

    by_prediction = {row["prediction_id"]: row for row in facts if row.get("prediction_id")}
    if len(by_prediction) != sum(bool(row.get("prediction_id")) for row in facts):
        raise ValueError("Duplicate prediction_id in evaluated facts")
    references = {
        (row["model"], row["test"], row["pmid"], row["ground_truth_id"]): row
        for row in facts if row["status"] in {"TP", "FN"} and row.get("ground_truth_id")
    }
    decisions_by_id = {decision["request_id"]: decision for decision in recognized_decisions}
    candidates_by_pred = defaultdict(list)
    choices = []
    for key, request in request_by_id.items():
        if request["task"] != "task1_fact_equivalence":
            continue
        pred = request["prediction_id"]
        row = by_prediction.get(pred)
        if row is None or row["pmid"] != request["pmid"] or row["model"] != request["model"]:
            raise ValueError(f"Judge candidate has no corresponding prediction: {key}")
        gt_key = (row["model"], row["test"], row["pmid"], request["ground_truth_id"])
        if gt_key not in references:
            raise ValueError(f"Judge candidate has no corresponding reference: {key}")
        candidates_by_pred[pred].append((key, gt_key))
        decision = decisions_by_id.get(key)
        if (decision and decision["equivalent"] and row["status"] == "FP"
                and references[gt_key]["status"] == "FN"):
            choices.append((decision["confidence"], key, pred, gt_key))

    selected = _assign_equivalent_pairs(choices)
    candidate_audit = []
    for pred, candidates in candidates_by_pred.items():
        row = by_prediction[pred]
        accepted = any(key in selected for key, _ in candidates)
        for key, gt_key in candidates:
            request = request_by_id[key]
            ref = references[gt_key]
            decision = decisions_by_id.get(key)
            if decision is None:
                assignment = "unreviewed"
            elif not decision["equivalent"]:
                assignment = "not_equivalent"
            elif key in selected:
                assignment = "accepted_one_to_one"
            elif accepted or row["status"] == "TP":
                assignment = "prediction_already_matched"
            else:
                assignment = "ground_truth_already_matched"
            audit = {**request, "judge_assignment": assignment, "decision": decision}
            candidate_audit.append(audit)
            if decision is not None and (len(candidates) == 1 or key in selected):
                for field in ("equivalent", "relation", "confidence", "reason"):
                    row[f"judge_{field}"] = decision[field]
                row["judge_assignment"] = assignment
            if key in selected:
                row.update(status="TP", match_method="llm_judge", ground_truth_id=gt_key[-1])
                for field in ("ground_truth_annotation", "ground_truth_term", "ontology_id"):
                    if field in ref:
                        row[field] = ref[field]
                if "ground_truth_term" in ref:
                    row["match_score"] = round(term_similarity(row["term"], ref["ground_truth_term"]), 4)
                ref.update(status="RESOLVED_BY_JUDGE", match_method="llm_judge")

    evidence_by_id = {}
    legacy_evidence = defaultdict(list)
    for row in evidence:
        key = row.get("judge_request_id")
        if key:
            if key in evidence_by_id:
                raise ValueError(f"Duplicate evidence judge_request_id: {key}")
            evidence_by_id[key] = row
        else:
            legacy_evidence[row["prediction_id"], row["evidence_sentence"]].append(row)
    for decision in recognized_decisions:
        key = decision["request_id"]
        request = request_by_id[key]
        if request["task"] != "task2_evidence_support":
            continue
        matched_row = evidence_by_id.get(key)
        if matched_row is None:
            # Older evidence rows identify a citation by its text and prediction.
            matches = legacy_evidence[request["prediction_id"], request["evidence_sentence"]]
            if len(matches) != 1:
                raise ValueError(f"Evidence decision has no unique evaluated citation: {key}")
            matched_row = matches[0]
        for field in ("supports_fact", "evidence_class", "experimental_support", "experiment_type",
                      "faithfulness_score", "hallucination", "reason"):
            matched_row[f"judge_{field}"] = decision[field]

    summaries = aggregate_model_metrics(facts, evidence)
    paper_statuses = defaultdict(list)
    for run in evaluation.get("run_rows", []):
        paper_statuses[run["model"], run["test"]].append(run.get("evaluation_status"))
    no_reference = {
        key for key, statuses in paper_statuses.items()
        if all(status in {"pending_annotation", "missing_ground_truth"} for status in statuses)
    }
    existing_groups = {(s["model"], s["test"]) for s in summaries}
    for model, test in sorted(set(paper_statuses) - existing_groups):
        summaries.append({"model": model, "test": test, "TP": 0, "FP": 0, "FN": 0,
                          "precision": 0.0, "recall": 0.0, "f1": 0.0})
    coverage_stage = (
        "judge_adjusted_complete"
        if len(recognized_decisions) == len(request_by_id)
        else "judge_adjusted_partial"
    )
    requested_counts, applied_counts = defaultdict(int), defaultdict(int)
    for key, request in request_by_id.items():
        if request["task"] == "task1_fact_equivalence":
            subject = by_prediction[request["prediction_id"]]
        else:
            subject = evidence_by_id.get(key)
            if subject is None:
                matches = legacy_evidence[request["prediction_id"], request["evidence_sentence"]]
                if len(matches) != 1:
                    raise ValueError(f"Evidence candidate has no unique evaluated citation: {key}")
                subject = matches[0]
        group = (subject["model"], subject["test"], request["task"])
        requested_counts[group] += 1
        applied_counts[group] += key in decisions_by_id

    def task_stage(model, test, task):
        if task not in tasks:
            return "deterministic_pre_judge"
        group = (model, test, task)
        if not requested_counts[group]:
            return "no_candidates_for_review"
        return ("judge_adjusted_complete" if applied_counts[group] == requested_counts[group]
                else "judge_adjusted_partial")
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
        summary["fact_score_stage"] = task_stage(summary["model"], summary["test"], "task1_fact_equivalence")
        summary["evidence_score_stage"] = task_stage(summary["model"], summary["test"], "task2_evidence_support")
        if (summary["model"], summary["test"]) in no_reference:
            summary["fact_score_stage"] = "not_evaluated"
            for field in ("TP", "FP", "FN", "precision", "recall", "f1"):
                summary[field] = None
        summary["score_stage"] = summary["fact_score_stage"]

    _write_csv(output_dir / "fact_level_judged.csv", facts)
    _write_csv(output_dir / "evidence_level_judged.csv", evidence)
    _write_csv(output_dir / "model_summary_judged.csv", summaries)
    _write_jsonl(output_dir / "candidate_decisions.jsonl", candidate_audit)
    _write_jsonl(output_dir / "decisions.jsonl", recognized_decisions)
    decision_counts = defaultdict(int)
    for decision in recognized_decisions:
        decision_counts[request_by_id[decision["request_id"]]["task"]] += 1
    judge_summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "evaluation_sha256": source_hash,
        "tasks": tasks,
        "judge_protocols": protocols,
        "allow_legacy_unbound": bool(allow_legacy_unbound),
        "score_stage": "not_evaluated" if paper_statuses and len(no_reference) == len(paper_statuses) else coverage_stage,
        "table_sha256": {name: _sha256_file(output_dir / name) for name in (
            "fact_level_judged.csv", "evidence_level_judged.csv", "model_summary_judged.csv",
            "candidate_decisions.jsonl", "decisions.jsonl",
        )},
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
    all_gt = load_prepared_papers(gt_file)
    output_dir = Path(output_dir)
    fact_rows, evidence_rows, judge_requests, run_manifest = [], [], [], []

    seen = set()
    for run in load_runs(run_specs):
        identity = (run["pmid"], run["model"], run["test"])
        if identity in seen:
            raise ValueError(f"Overlapping legacy runs for {identity}; evaluate each run separately")
        seen.add(identity)
        paper_record = all_gt.get(run["pmid"])
        ground_truth = flatten_prepared_ground_truth(paper_record, run["pmid"]) if paper_record is not None else []
        status = reference_status(paper_record, ground_truth)
        if status != "evaluated":
            run_manifest.append({**run, "response": "", "status": status})
            continue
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
                [p for p in predictions if p["category"] in SCORED_TASK1_CATEGORIES],
                ground_truth,
                fuzzy_threshold=fuzzy_threshold,
                fallback_model=run["model"],
                fallback_test=run["test"],
                accept_high_similarity=False,
                candidate_policy="exact_first_all_pairs_v2",
            )
            matched.extend(_unscored_fact_row(p) for p in predictions if p["category"] in UNSCORED_TASK1_CATEGORIES)
        evidence, evidence_judges = evaluate_evidence(predictions, paper_record)
        bind_judge_requests(fact_judges + evidence_judges, run["run_label"], run["test"], paper_record)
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
    with _atomic_writer(path) as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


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
                if not isinstance(record, dict):
                    raise ValueError(f"Invalid paper record in {path}:{line_number}")
                pmid = str(record.get("pmid") or "").strip()
                if not pmid:
                    raise ValueError(f"Missing PMID in {path}:{line_number}")
                if pmid in records:
                    raise ValueError(f"Duplicate PMID {pmid} in {path}:{line_number}")
                records[pmid] = record
        return records

    def unique_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError(f"Duplicate JSON key in {path}")
        return result

    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle, object_pairs_hook=unique_keys)
    if not isinstance(payload, dict):
        raise ValueError(f"Ground truth must be a JSON object or JSONL records: {path}")
    records = {}
    for key, value in payload.items():
        pmid = key.removesuffix(".json")
        if pmid in records:
            raise ValueError(f"Duplicate PMID {pmid} in {path}")
        if not isinstance(value, dict):
            raise ValueError(f"Invalid paper record for PMID {pmid} in {path}")
        records[pmid] = value
    return records


def _tracked_response(run_dir, metadata):
    """Load one normalized response without recovering facts from invalid raw text."""
    relative = metadata.get("parsed_file") or f"parsed/{metadata['pmid']}.json"
    path = run_dir / relative
    if metadata.get("status") == "failed":
        return None, path, "failed_attempt"
    if not path.is_file():
        return None, path, "missing_parsed_file"
    if metadata.get("parsed_sha256") and metadata["parsed_sha256"] != _sha256_file(path):
        raise ValueError(f"Parsed artifact changed after extraction: {path}")
    if metadata.get("raw_sha256"):
        raw_path = run_dir / metadata["raw_file"]
        if not raw_path.is_file() or metadata["raw_sha256"] != _sha256_file(raw_path):
            raise ValueError(f"Raw artifact changed after extraction: {raw_path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, path, "unreadable_parsed_file"

    response = payload
    if isinstance(payload, dict):
        for key in (metadata.get("model_key"), metadata.get("model")):
            if key and key in payload:
                response = payload[key]
                break
        else:
            if not any(field in payload for field in ("genes", "gene_name", "_parse_error")):
                raise ValueError(f"Parsed artifact has no output for the recorded model: {path}")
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
        scored_runs = [row for row in relevant_runs if row["evaluation_status"] == "evaluated"]
        evaluable_pmids = {
            row["pmid"] for row in scored_runs if row["content_evaluable"]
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
                "scored_papers": len(scored_runs),
                "pending_annotation_papers": sum(row["evaluation_status"] == "pending_annotation" for row in relevant_runs),
                "missing_ground_truth_papers": sum(row["evaluation_status"] == "missing_ground_truth" for row in relevant_runs),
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
                    row["status"].startswith("UNSCORED_")
                    for row in relevant_facts
                ),
                "ground_truth_fact_count": sum(
                    int(row["ground_truth_fact_count"]) for row in scored_runs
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
        elif not scored_runs or any(row["target_scope_status"] != "scored" for row in scored_runs):
            summary.update(_unavailable_target_scope("incomplete_target_scope"))
        else:
            counts = {
                key: sum(int(row[f"target_scoped_{key}"]) for row in scored_runs)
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
                    for row in scored_runs
                ),
                "target_scoped_out_of_target_prediction_count": sum(
                    int(row["target_scoped_out_of_target_prediction_count"])
                    for row in scored_runs
                ),
                "target_scoped_out_of_target_native_tp_count": sum(
                    int(row["target_scoped_out_of_target_native_tp_count"])
                    for row in scored_runs
                ),
            })
        if not scored_runs:
            for key in ("TP", "FP", "FN", "precision", "recall", "f1", "ground_truth_fact_count",
                        "content_evaluable_TP", "content_evaluable_FP", "content_evaluable_FN",
                        "content_evaluable_precision", "content_evaluable_recall", "content_evaluable_f1"):
                summary[key] = None
    return summaries


def _run_quality_summary(run_manifest, run_rows, selection=None):
    selected = len(selection if selection is not None else run_manifest.get("data", {}).get("selected_pmids", []))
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
    candidate_policy="exact_first_all_pairs_v2",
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
    track = run_manifest.get("experiment_track") or ("B" if run_manifest.get("test") == "B" else "A1")
    if candidate_policy not in {"top_one_v1", "exact_first_all_pairs_v2"}:
        raise ValueError(f"Unknown candidate policy: {candidate_policy}")
    default_output = output_dir is None
    output_dir = Path(output_dir or Path("outputs/evaluation") / run_id)
    previous_manifest = output_dir / "evaluation_manifest.json"
    if default_output and previous_manifest.is_file():
        previous_version = json.loads(previous_manifest.read_text(encoding="utf-8")).get("schema_version")
        if previous_version != TRACKED_EVALUATION_SCHEMA_VERSION:
            output_dir = output_dir.with_name(f"{run_id}_{candidate_policy}")
    gt_file = Path(gt_file)
    papers = load_prepared_papers(gt_file)
    selected = None if paper_ids is None else {str(pmid) for pmid in paper_ids}
    if selected is not None and selected - papers.keys():
        raise ValueError("The ground truth is missing selected PMIDs")
    gt_hash = _sha256_file(gt_file)
    previous_manifest = output_dir / "evaluation_manifest.json"
    if previous_manifest.is_file():
        previous = json.loads(previous_manifest.read_text(encoding="utf-8"))
        source = previous["source"]
        if (previous.get("schema_version") != TRACKED_EVALUATION_SCHEMA_VERSION
                or previous.get("candidate_policy") != candidate_policy
                or source["run_id"] != run_id or Path(source["run_dir"]).resolve() != run_dir.resolve()
                or source["ground_truth_sha256"] != gt_hash
                or source.get("selected_pmids") != (sorted(selected, key=int) if selected is not None else None)):
            raise ValueError(f"Evaluation source or policy changed; choose a new output directory: {output_dir}")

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
    seen_pmids = set()

    for metadata_path in metadata_paths:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        pmid = str(metadata.get("pmid") or metadata_path.stem)
        if selected is not None and pmid not in selected:
            continue
        if pmid in seen_pmids or metadata_path.stem != pmid:
            raise ValueError(f"Duplicate or mislabelled PMID in {metadata_path}")
        seen_pmids.add(pmid)
        if metadata.get("run_id", run_id) != run_id:
            raise ValueError(f"Metadata belongs to another run: {metadata_path}")
        model = str(
            metadata.get("model")
            or run_manifest.get("model", {}).get("id", "unknown-model")
        )
        test = str(metadata.get("test") or run_manifest.get("test", "A")).upper()
        if run_manifest.get("model", {}).get("id", model) != model or test != ("B" if track == "B" else "A"):
            raise ValueError(f"Metadata model or test differs from run manifest: {metadata_path}")
        validation = metadata.get("validation", {})
        checks = validation.get("checks", {}) if isinstance(validation, dict) else {}
        paper_record = papers.get(pmid)
        prompt_digest = metadata.get("prompt_sha256")
        if prompt_digest and metadata.get("prompt_file"):
            prompt_path = run_dir / metadata["prompt_file"]
            if not prompt_path.is_file() or _sha256_file(prompt_path) != prompt_digest:
                raise ValueError(f"Extraction prompt differs from its recorded hash: {prompt_path}")
        response, parsed_path, parse_state = _tracked_response(run_dir, metadata)
        if parse_state in {"missing_parsed_file", "unreadable_parsed_file"}:
            raise ValueError(f"Cannot score damaged run artifact: {parsed_path} ({parse_state})")
        predictions = (
            flatten_predictions(response, pmid, model, test)
            if response is not None else []
        )
        content_evaluable = response is not None

        ground_truth = (
            flatten_prepared_ground_truth(paper_record, pmid)
            if paper_record is not None else []
        )
        status = reference_status(paper_record, ground_truth)
        scored_predictions = [
            row for row in predictions if row["category"] in SCORED_TASK1_CATEGORIES
        ]
        unscored_predictions = [
            row for row in predictions if row["category"] in UNSCORED_TASK1_CATEGORIES
        ]

        if status == "evaluated":
            matched, fact_judges = match_facts(
                scored_predictions,
                ground_truth,
                fuzzy_threshold=fuzzy_threshold,
                fallback_model=model,
                fallback_test=test,
                accept_high_similarity=False,
                candidate_policy=candidate_policy,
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
            bind_judge_requests(fact_judges + evidence_judges, run_id, track, paper_record)
            judge_requests.extend(fact_judges)
            judge_requests.extend(evidence_judges)
        else:
            matched = []
            unscored = [dict(_unscored_fact_row(p), status="UNSCORED_" + status.upper(),
                             match_method=status, scoring_note="Awaiting a scored reference annotation.")
                        for p in predictions]
            fact_rows.extend(unscored)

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
        elif status != "evaluated":
            target_scope = _unavailable_target_scope(status)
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
                "evaluation_status": status,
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
                "scored_prediction_count": len(scored_predictions) if status == "evaluated" else 0,
                "unscored_prediction_count": len(unscored),
                "ground_truth_fact_count": len(ground_truth) if status == "evaluated" else None,
                "target_gene_source": target_gene_source,
                "target_gene_count": (
                    len({normalized for gene in target_genes
                         if (normalized := normalize_name(gene))})
                    if isinstance(target_genes, list) else None
                ),
                **target_scope,
                **{key: sum(row.get("status") == key for row in paper_fact_rows) if status == "evaluated" else None
                   for key in ("TP", "FP", "FN")},
                "metadata_file": str(metadata_path),
                "parsed_file": str(parsed_path),
                "input_prompt_sha256": prompt_digest,
            }
        )

    model_summary = _tracked_model_summary(
        fact_rows, evidence_rows, run_rows, run_id
    )
    quality_summary = _run_quality_summary(run_manifest, run_rows, selected)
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
            "matching": candidate_policy,
            "pending_annotation_policy": "Retain predictions and exclude the paper from fact scoring until annotated.",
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
        "candidate_policy": candidate_policy,
        "generated_at": summary["generated_at"],
        "evaluator": "curatebench_evaluation.evaluate_tracked_run",
        "source": {
            "run_dir": str(run_dir),
            "run_id": run_id,
            "run_manifest": str(manifest_path),
            "run_manifest_sha256": _sha256_file(manifest_path),
            "ground_truth": str(gt_file),
            "ground_truth_sha256": gt_hash,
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
    evaluation_manifest["evaluation_state_sha256"] = _sha256_file(output_dir / output_files["evaluation_state"])
    _write_json(output_dir / output_files["evaluation_manifest"], evaluation_manifest)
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
    tracked.add_argument("--candidate-policy", choices=("exact_first_all_pairs_v2", "top_one_v1"),
                         default="exact_first_all_pairs_v2")
    apply_parser = subparsers.add_parser(
        "apply-judge",
        help="apply validated judge decisions to a saved tracked evaluation",
    )
    apply_parser.add_argument("--evaluation-dir", required=True)
    apply_parser.add_argument("--decisions", required=True)
    apply_parser.add_argument("--output-dir")
    apply_parser.add_argument("--review-task", action="append",
                              choices=("task1_fact_equivalence", "task2_evidence_support"))
    apply_parser.add_argument("--allow-legacy-unbound", action="store_true",
                              help="Replay a verified historical decision file against its archived unbound state")
    return parser


def main(argv=None):
    args = _build_cli_parser().parse_args(argv)
    if args.command == "tracked":
        result = evaluate_tracked_run(
            args.run_dir,
            gt_file=args.ground_truth,
            output_dir=args.output_dir,
            fuzzy_threshold=args.fuzzy_threshold,
            candidate_policy=args.candidate_policy,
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
            review_tasks=args.review_task,
            allow_legacy_unbound=args.allow_legacy_unbound,
            output_dir=output_dir,
        )
        print(f"judge_output={output_dir}")
        print(json.dumps(result["judge_summary"], indent=2, ensure_ascii=False))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
