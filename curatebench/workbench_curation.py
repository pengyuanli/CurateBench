"""Local, versioned annotation and paper-level review for the research workbench."""

import html
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from curatebench.data_pipeline import (
    CATEGORY_NAMES, SCHEMA_VERSION, canonical_statement, extract_bioc_document, normalize_pmid,
)
from curatebench.review_provenance import canonical_sha256
from curatebench.workbench_data import call_details, fact_scores, run_settings
from curatebench_evaluation import (
    SCORED_TASK1_CATEGORIES, UNSCORED_TASK1_CATEGORIES, flatten_prepared_ground_truth, normalize_name,
    normalize_space, reference_status,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    pmid TEXT PRIMARY KEY, record TEXT NOT NULL, imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions (
    pmid TEXT NOT NULL, base_hash TEXT NOT NULL, revision INTEGER NOT NULL,
    record TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (pmid, base_hash, revision)
);
CREATE TABLE IF NOT EXISTS verdicts (
    scope TEXT NOT NULL, version INTEGER NOT NULL, prediction_id TEXT NOT NULL,
    ground_truth_id TEXT, verdict TEXT NOT NULL, reason TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (scope, version)
);
CREATE TABLE IF NOT EXISTS received_reviews (
    run_id TEXT PRIMARY KEY, pmid TEXT NOT NULL, descriptor TEXT NOT NULL,
    detail TEXT NOT NULL, imported_at TEXT NOT NULL
);
"""
REVIEW_FORMAT = "curatebench.paper-review.v1"
_SHORT_CATEGORY = {value: key for key, value in CATEGORY_NAMES.items()}


class ConflictError(ValueError):
    """An edit is stale or conflicts with a previously recorded identity."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _string(value, name, *, required=True):
    if value is None:
        value = ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f"{name} must be a nonempty string" if required else f"{name} must be text")
    if re.search(r"[\x00\ud800-\udfff]", value):
        raise ValueError(f"{name} contains an invalid text character")
    return value.strip()


def _paper_id(value):
    pmid = normalize_pmid(value)
    if not re.fullmatch(r"[1-9][0-9]*", pmid):
        raise ValueError("A positive numeric PMID is required. Omit leading zeros.")
    return pmid


def _validate_ontology_id(identifier, category):
    if not identifier:
        return
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]*:[^:\s]+", identifier):
        raise ValueError("Enter an ontology ID such as GO:0015811, or leave it blank.")
    prefix, number = identifier.split(":")
    namespace = prefix.upper()
    if namespace in ("GO", "WBBT") and not re.fullmatch(r"[0-9]{7}", number):
        raise ValueError(f"{prefix} IDs require seven digits after the colon.")
    if namespace == "DOID" and not re.fullmatch(r"[0-9]+", number):
        raise ValueError("DOID requires a numeric identifier after the colon.")
    # Expression annotations can use a GO location as well as a WormBase anatomy term.
    if ((namespace == "WBBT" and category != "gene_expression")
            or (namespace == "DOID" and category != "relevance_to_disease")
            or (namespace == "GO" and category == "relevance_to_disease")):
        raise ValueError(f"{prefix} IDs do not apply to {category.replace('_', ' ')}. Check the category or ID.")


def _facts(rows):
    if not isinstance(rows, list):
        raise ValueError("facts must be a list")
    result = []
    seen = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Each fact must be an object")
        category = _string(row.get("category"), "category")
        if category not in _SHORT_CATEGORY:
            raise ValueError(f"Unknown Task 1 reference category: {category}")
        gene = _string(row.get("gene_name", row.get("gene")), "gene")
        term = _string(row.get("ontology_label", row.get("term")), "term", required=False)
        ontology_id = _string(row.get("ontology_id"), "ontology_id", required=False)
        _validate_ontology_id(ontology_id, category)
        statement = _string(row.get("statement", row.get("annotation")), "statement", required=False)
        if not term:
            if not statement:
                raise ValueError("Reference fact requires a term or a statement")
            # Older prepared rows carry the canonical statement without a separate ontology label.
            term = flatten_prepared_ground_truth(
                {"facts": [{"category": category, "gene_name": gene, "statement": statement}]}, "import"
            )[0]["term"]
        # A manual entry often omits the source IDs. A genuinely distinct source
        # relation, gene or ontology ID must be explicit on both rows.
        key = (normalize_name(gene), category, normalize_space(term).casefold())
        source = (ontology_id.casefold(), _string(row.get("relation"), "relation", required=False).casefold(),
                  _string(row.get("gene_id"), "gene_id", required=False).casefold())
        prior = seen.setdefault(key, [])
        if any(all(not a or not b or a == b for a, b in zip(source, other)) for other in prior):
            raise ValueError(f"Duplicate reference fact: {gene} / {category} / {term}")
        prior.append(source)
        fact = {k: v for k, v in row.items() if k not in {
            "ground_truth_id", "pmid", "gene", "term", "annotation", "term_norm",
        }}
        fact.update(category=category, gene_name=gene, ontology_label=term, ontology_id=ontology_id,
                    statement=statement or canonical_statement(_SHORT_CATEGORY[category], gene, term))
        result.append(fact)
    return result


def _status(value):
    if value not in ("pending", "complete"):
        raise ValueError("annotation_status must be pending or complete")
    return value


def _single_input(payload):
    # Some of the original PMC downloads store a JSON-encoded collection
    # inside a JSON string, wrapped in a one-element list.
    if isinstance(payload, str):
        payload = json.loads(payload)
    if isinstance(payload, list):
        if len(payload) != 1:
            raise ValueError("Import one paper at a time")
        payload = payload[0]
    if not isinstance(payload, dict):
        raise ValueError("Paper input must be a JSON object")
    return payload


def _import_record(payload):
    payload = _single_input(payload)
    if "documents" in payload or "collection" in payload or "bioc" in payload:
        bioc = _single_input(payload.get("bioc", payload))
        collection = bioc.get("collection", bioc)
        documents = collection.get("documents") if isinstance(collection, dict) else None
        if not isinstance(documents, list) or len(documents) != 1:
            raise ValueError("Import a BioC collection containing exactly one document")
        if not isinstance(documents[0], dict) or not isinstance(documents[0].get("passages"), list):
            raise ValueError("BioC document must have a passages list")
        supplied = _paper_id(payload["pmid"]) if "pmid" in payload else ""
        for passage in documents[0]["passages"]:
            if not isinstance(passage, dict) or not isinstance(passage.get("infons", {}), dict):
                raise ValueError("Invalid BioC passage")
            _string(passage.get("text"), "BioC passage text", required=False)
            infons = passage.get("infons", {})
            _string(infons.get("section_type"), "BioC section type", required=False)
            if infons.get("article-id_pmid") not in (None, ""):
                passage_id = _paper_id(infons["article-id_pmid"])
                if supplied and supplied != passage_id:
                    raise ValueError("PMID disagrees with BioC passage metadata")
                supplied = passage_id
        with TemporaryDirectory(prefix="curatebench-bioc-") as temp:
            file = Path(temp) / "paper.json"
            file.write_text(_json(bioc), encoding="utf-8")
            extracted = extract_bioc_document(file)
        payload = {**{k: v for k, v in payload.items() if k not in {"bioc", "collection", "documents"}},
                   **extracted, "pmid": extracted["pmid"] or supplied,
                   "title": extracted["title"] or payload.get("title", "")}
    pmid = _paper_id(payload.get("pmid"))
    source = _string(payload.get("source_file"), "source_file", required=False)
    if normalize_pmid(source) and normalize_pmid(source) != pmid:
        raise ValueError("PMID disagrees with the source filename")
    sections = payload.get("sections")
    if sections is None and "text" in payload:
        sections = [{"section_type": "TEXT", "text": payload["text"]}]
    if not isinstance(sections, list) or not sections:
        raise ValueError("Paper requires sections or nonempty text")
    cleaned = []
    for section in sections:
        if not isinstance(section, dict):
            raise ValueError("Each section must be an object")
        cleaned.append({**section, "section_type": _string(section.get("section_type", "TEXT"), "section"),
                        "text": _string(section.get("text"), "section text")})
    genes = payload.get("target_genes", [])
    if not isinstance(genes, list):
        raise ValueError("target_genes must be a list")
    targets = {}
    for name in genes:
        name = _string(name, "target gene")
        normalized = normalize_name(name)
        if not re.search(r"[a-z0-9]", normalized):
            raise ValueError("Target gene must include a gene name")
        if normalized in targets:
            raise ValueError(f"Duplicate target gene: {name}")
        targets[normalized] = name
    facts = _facts(payload.get("facts", []))
    status = _status(payload.get("annotation_status", "complete" if facts else "pending"))
    if status == "complete" and "facts" not in payload:
        raise ValueError("Supply facts=[] to confirm an empty annotation")
    record = {k: v for k, v in payload.items() if k != "text"}
    record.update(schema_version=payload.get("schema_version", SCHEMA_VERSION), pmid=pmid,
                  title=_string(payload.get("title"), "title", required=False), sections=cleaned,
                  target_genes=list(targets.values()), facts=facts, annotation_status=status)
    record.setdefault("target_gene_source", "manual" if targets else "none")
    flatten_prepared_ground_truth({**record, "annotation_status": "complete"}, pmid)
    return record


def _view(record, base_hash, revision, history):
    pmid = str(record["pmid"])
    references = flatten_prepared_ground_truth({**record, "annotation_status": "complete"}, pmid)
    active = reference_status(record, references) == "evaluated"
    return {"pmid": pmid, "record": record, "base_sha256": base_hash, "paper_sha256": canonical_sha256(record),
            "revision": revision, "history": history, "annotation_status": "complete" if active else "pending",
            "references": references}


def _fact_difference(facts, other):
    """Compare the saved facts independent of their list position or key order."""
    remaining = Counter(canonical_sha256(fact) for fact in other)
    changes = []
    for fact in facts:
        key = canonical_sha256(fact)
        if remaining[key]:
            remaining[key] -= 1
        else:
            changes.append(fact)
    return changes


def _scope(view, detail):
    if not detail or str(detail.get("pmid")) != view["pmid"] or not detail.get("run_id"):
        raise ValueError("Select a run for this paper")
    rows = detail["predictions"]
    identities = [row["prediction_id"] for row in rows]
    if len(identities) != len(set(identities)):
        raise ValueError("Duplicate prediction ID in run")
    # Candidate decisions can be rerun independently of the original extraction.
    extraction = []
    for row in rows:
        facts = {k: row.get(k) for k in ("prediction_id", "gene", "category", "statement", "term")}
        facts["evidence"] = [
            ev.get("evidence_sentence", ev.get("text")) if isinstance(ev, dict) else ev
            for ev in row.get("evidence", [])
        ]
        extraction.append(facts)
    fingerprint = canonical_sha256([detail["run_id"], detail.get("model"), detail.get("track"), extraction])
    return canonical_sha256([view["pmid"], view["base_sha256"], view["revision"], view["paper_sha256"], fingerprint])


def _check_version(expected, current, item):
    if type(expected) is not int or expected != current:
        raise ConflictError(f"{item} changed; reload before saving")


def _read_review(conn, view, detail, scope):
    rows = conn.execute("SELECT version,prediction_id,ground_truth_id,verdict,reason,updated_at "
                        "FROM verdicts WHERE scope=? ORDER BY version", (scope,)).fetchall()
    return _review_summary(view, detail, scope, rows)


def _review_summary(view, detail, scope, rows):
    active = {}
    for row in rows:
        if row["verdict"] == "clear":
            active.pop(row["prediction_id"], None)
        else:
            active[row["prediction_id"]] = dict(row)
    # Compare reference *content* as well as local IDs. IDs are positional and a
    # different term can occupy the same slot after a reference edit.
    def reference_key(ref):
        return tuple(ref.get(k, "") for k in ("ground_truth_id", "gene", "category", "term", "ontology_id", "annotation"))

    live_refs = sorted(reference_key(r) for r in view["references"])
    source_refs = sorted(reference_key(r) for r in detail["references"])
    changed = live_refs != source_refs
    peer = detail.get("received")
    received_changed = bool(peer) and (
        peer["annotation_status"] != view["annotation_status"]
        or sorted(reference_key(r) for r in peer["references"]) != live_refs
    )
    for prediction in detail["predictions"]:
        decision = active.get(prediction["prediction_id"])
        if decision:
            status = prediction.get("status")
            agreement = None
            if not changed and status in ("TP", "FP"):
                agrees_match = (status == "TP" and decision["verdict"] == "match"
                                and decision["ground_truth_id"] == prediction.get("ground_truth_id"))
                agreement = agrees_match or (status == "FP" and decision["verdict"] == "no_match")
            decision["agrees_with_pipeline"] = agreement
    matched = sum(r["verdict"] == "match" for r in active.values())
    no_match = len(active) - matched
    eligible = sum(r["category"] in SCORED_TASK1_CATEGORIES for r in detail["predictions"])
    unreviewed = eligible - len(active)
    complete = (view["annotation_status"] == "complete" and unreviewed == 0
                and detail.get("quality", {}).get("content_evaluable") is not False)
    metrics = fact_scores(matched, no_match, len(view["references"]) - matched) if complete else None
    return {"scope_id": scope, "annotation_revision": view["revision"], "paper_sha256": view["paper_sha256"],
            "references_changed": changed, "received_references_changed": received_changed,
            "version": rows[-1]["version"] if rows else 0,
            "decisions": list(active.values()), "history": [dict(row) for row in rows],
            "counts": {"matched": matched, "no_match": no_match, "unreviewed": unreviewed,
                       "scorable": eligible, "references": len(view["references"])},
            "completed": complete, "metrics": metrics}


def _reviewer(value):
    name = _string(value, "Reviewer", required=False)
    if len(name) > 100 or not all(c.isprintable() for c in name):
        raise ValueError("Use a reviewer name or initials of up to 100 characters")
    return name


def _snapshot_hash(snapshot):
    # A browser round trip serializes 1.0 as 1. Ignore the export clock so the
    # same review can be downloaded twice without adding a duplicate local run.
    def browser_number(text):
        number = float(text)
        return int(number) if number.is_integer() else number

    content = {k: v for k, v in snapshot.items() if k not in {"exported_at", "snapshot_sha256"}}
    return canonical_sha256(json.loads(_json(content), parse_float=browser_number))


def _objects(rows, name):
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"Invalid {name} in the shared review")
    return rows


def _indexed(rows, key):
    items = {}
    for item in _objects(rows, key):
        identity = _string(item.get(key), key)
        if (identity != item[key] or not identity.isprintable()
                or any(c in identity for c in '<>"\\') or ".." in identity.split("/")):
            raise ValueError(f"Invalid {key} in the shared review")
        if identity in items:
            raise ValueError(f"Duplicate {key} in the shared review")
        items[identity] = item
    return items


def _check_assignment(prediction, reference):
    if (not reference or normalize_name(reference["gene"]) != normalize_name(prediction["gene"])
            or reference["category"] != prediction["category"]):
        raise ValueError("Select a reference for the same gene and category")


def _matched_reference(prediction, references, gid):
    if not isinstance(gid, str):
        raise ValueError("Select the reference annotation to match")
    _check_assignment(prediction, references.get(gid))


def _peer_review(view, run, review):
    """Restore the sender's verdicts as a comparison, outside local verdict history."""
    if not isinstance(review, dict) or review.get("paper_sha256") != view["paper_sha256"]:
        raise ValueError("Human review and shared paper fingerprints differ")
    if review.get("annotation_revision") != view["revision"]:
        raise ValueError("Human verdicts refer to another annotation revision")
    predictions = _indexed(run.get("predictions"), "prediction_id")
    references = _indexed(view["references"], "ground_truth_id")
    assigned = set()
    versions = set()
    decisions = _indexed(review.get("decisions"), "prediction_id")
    for pid, row in decisions.items():
        pred = predictions.get(pid)
        if not pred or pred["category"] not in SCORED_TASK1_CATEGORIES or view["annotation_status"] != "complete":
            raise ValueError("Human verdict has no eligible prediction or annotation")
        gid = row.get("ground_truth_id")
        if row.get("verdict") == "match":
            _matched_reference(pred, references, gid)
            if gid in assigned:
                raise ValueError("Received verdicts assign the same reference more than once")
            assigned.add(gid)
        elif row.get("verdict") != "no_match" or gid is not None:
            raise ValueError("Invalid received human verdict")
        version = row.get("version")
        if type(version) is not int or version < 1 or version in versions:
            raise ValueError("Each shared verdict needs a distinct positive version")
        versions.add(version)
        _string(row.get("reason"), "Review reason", required=False)
    # The receiving reviewer compares against the current sender. Earlier forwarded
    # reviews do not contribute to the sender's independent scores.
    summary = _review_summary(view, {**run, "received": None}, review.get("scope_id"), list(decisions.values()))
    return {key: summary[key] for key in ("counts", "metrics", "decisions", "completed")}


def _received_exact(run, metrics, quality, predictions):
    """Recover pre-review counts only when all matches have attributable methods."""
    saved = run.get("exact_metrics")
    if saved is None:
        return None
    if not isinstance(saved, dict) or metrics["TP"] is None:
        raise ValueError("Invalid shared exact metrics")
    added = 0
    for prediction in predictions.values():
        if prediction["status"] != "TP":
            continue
        method = prediction.get("match_method")
        if method == "exact_term":
            continue
        if method != "llm_judge" or not any(
                c.get("ground_truth_id") == prediction["ground_truth_id"] and c.get("equivalent") is True
                and c.get("judge_assignment") == "accepted_one_to_one" for c in prediction.get("candidates", [])):
            raise ValueError("Missing match provenance for shared exact metrics")
        added += 1
    exact = fact_scores(metrics["TP"] - added, metrics["FP"] + added, metrics["FN"] + added)
    if saved != exact or any(type(saved[k]) is not int or quality.get(k, exact[k]) != exact[k]
                             for k in ("TP", "FP", "FN")):
        raise ValueError("Shared exact metrics disagree with saved matches")
    return exact


def _received_run(payload, view, digest):
    """Load data only. A sender's artifact paths are never local job inputs."""
    run = payload["run"]
    pmid = view["pmid"]
    if not isinstance(run, dict) or run.get("pmid") != pmid or run.get("track") not in ("B", "A1", "A2"):
        raise ValueError("The shared run must belong to this paper and a known extraction track")
    model = _string(run.get("model"), "Model")
    source = run.get("run", {})
    if (not isinstance(source, dict) or source.get("track", run["track"]) != run["track"]
            or source.get("model", model) != model):
        raise ValueError("Invalid shared run descriptor")
    source_id = _string(source.get("run_id") or run.get("run_id"), "Source run")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", source_id):
        raise ValueError("Invalid source run identifier")
    # The workbench also uses a short prefix of the fingerprint in download names.
    fingerprint = run.get("fingerprint", digest)
    if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise ValueError("Invalid run fingerprint")
    paper = run.get("paper", {})
    if not isinstance(paper, dict) or paper.get("pmid", pmid) != pmid:
        raise ValueError("The run contains an unrelated paper")
    if paper.get("sections") and paper["sections"] != view["record"]["sections"]:
        raise ValueError("Run and exported paper contain different article text")
    genes = paper.get("target_genes")
    if genes is not None and (not isinstance(genes, list) or any(
            not isinstance(name, str) or not name.strip() for name in genes)):
        raise ValueError("Expected a target gene list")
    _string(run.get("raw"), "Raw model output", required=False)
    if not isinstance(run.get("warnings", []), list):
        raise ValueError("Expected a list of run warnings")
    references = _indexed(run.get("references"), "ground_truth_id")
    predictions = _indexed(run.get("predictions"), "prediction_id")
    matches = {}
    requested = reviewed = 0
    for row in [*references.values(), *predictions.values()]:
        if row.get("pmid", pmid) != pmid:
            raise ValueError("An exported fact belongs to another PMID")
        _string(row.get("gene"), "Gene")
        _string(row.get("category"), "Category")
    for row in references.values():
        if row["category"] not in SCORED_TASK1_CATEGORIES:
            raise ValueError("Unknown shared annotation category")
        _string(row.get("term") or row.get("annotation"), "Reference term")
    quality = run.get("quality", {})
    if not isinstance(quality, dict):
        raise ValueError("Invalid extraction quality record")
    stage = quality.get("evaluation_status", "evaluated")
    if stage not in ("evaluated", "pending_annotation", "missing_ground_truth"):
        raise ValueError("Unknown evaluation status")
    scored = stage == "evaluated"
    for pid, row in predictions.items():
        _string(row.get("statement"), "AI statement")
        if row["category"] not in SCORED_TASK1_CATEGORIES + UNSCORED_TASK1_CATEGORIES:
            raise ValueError("Unknown shared prediction category")
        status = _string(row.get("status"), "Prediction status")
        if status in ("TP", "FP"):
            if not scored or row["category"] not in SCORED_TASK1_CATEGORIES:
                raise ValueError("This prediction is outside the scored categories or evaluation")
        elif status.upper() not in ("UNSCORED", "UNSCORED_NO_GROUND_TRUTH", "UNSCORED_PENDING_ANNOTATION",
                                    "UNSCORED_MISSING_GROUND_TRUTH", "UNSCORED_NO_EVALUATION_ROW"):
            raise ValueError("Unknown prediction status")
        gid = row.get("ground_truth_id")
        if row.get("status") == "TP":
            _matched_reference(row, references, gid)
            if gid in matches:
                raise ValueError("Multiple predictions claim the same saved reference")
            matches[gid] = pid
        elif gid:
            raise ValueError("Only a matched prediction can claim a run reference")
        for evidence in _objects(row.get("evidence", []), "evidence"):
            if evidence.get("pmid", pmid) != pmid or evidence.get("prediction_id", pid) != pid:
                raise ValueError("An evidence sentence belongs to another prediction")
            _string(evidence.get("evidence_sentence"), "Evidence sentence", required=False)
        seen_refs = set()
        for pair in _objects(row.get("candidates", []), "judge candidates"):
            candidate = pair.get("ground_truth_id")
            if not isinstance(candidate, str) or candidate not in references:
                raise ValueError("Unknown judge candidate reference")
            if candidate in seen_refs:
                raise ValueError("Duplicate judge candidate for one prediction")
            seen_refs.add(candidate)
            _check_assignment(row, references[candidate])
            if pair.get("equivalent") is not None and type(pair["equivalent"]) is not bool:
                raise ValueError("Invalid judge decision")
            _string(pair.get("reason"), "Judge reason", required=False)
            requested += 1
            reviewed += pair.get("equivalent") is not None
    refs = [{**ref, "prediction_id": matches.get(gid),
             "status": ("TP" if gid in matches else "FN") if scored else "UNSCORED"}
            for gid, ref in references.items()]
    metrics = fact_scores(len(matches), sum(p.get("status") == "FP" for p in predictions.values()),
                          len(refs) - len(matches))
    if not scored:
        metrics = dict.fromkeys(metrics)
    if not isinstance(run.get("metrics"), dict) or any(
            metrics[key] != run["metrics"].get(key) or (scored and type(run["metrics"].get(key)) is not int)
            for key in ("TP", "FP", "FN")):
        raise ValueError("Shared metrics and fact assignments disagree")
    reviewer = _reviewer(payload.get("reviewer"))
    peer = _peer_review(view, run, payload.get("human_review"))
    peer.update(reviewer=reviewer, exported_at=_string(payload.get("exported_at"), "Export date"),
                revision=view["revision"], annotation_status=view["annotation_status"],
                references=view["references"], facts=_facts(view["record"].get("facts", view["references"])),
                source_run_id=source_id, snapshot_sha256=digest)
    # A reviewed run can contain papers without any ambiguous candidate pairs.
    has_review = source.get("has_review", reviewed > 0 or run.get("score_stage") == "no_candidates_for_review")
    if type(has_review) is not bool:
        raise ValueError("Invalid review-stage flag")
    judge = source.get("judge_model")
    if judge is not None and (not has_review or not isinstance(judge, str) or len(judge) > 256
                              or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*(/[A-Za-z0-9][A-Za-z0-9_.:-]*)*", judge)):
        raise ValueError("Invalid shared judge model")
    calls = call_details(run.get("calls", []), quality)
    if calls and run["track"] != "A2":
        raise ValueError("Per-gene calls require an A2 run")
    exact = _received_exact(run, metrics, quality, predictions)
    descriptor = dict(id="received-" + digest, run_id=source_id, model=model, track=run["track"],
                      label=f"{model} · Shared by {reviewer}" if reviewer else f"{model} · Shared review",
                      policy=run.get("policy"), run_dir=None, evaluation_dir=None, job_id=None,
                      received=True, has_review=has_review, settings=run_settings(source.get("settings", {})),
                      judge_model=judge)
    return dict(pmid=pmid, run_id=descriptor["id"], run=descriptor, track=run["track"], model=model,
                title=view["record"].get("title"), policy=run.get("policy"), paper_available=True,
                paper={**paper, "pmid": pmid, "sections": view["record"]["sections"]},
                quality={k: v for k, v in quality.items() if k not in {"metadata_file", "parsed_file"}},
                sources={"run_dir": None}, predictions=list(predictions.values()), references=refs,
                metrics=metrics, exact_metrics=exact, calls=calls, raw=run.get("raw"), fingerprint=fingerprint,
                warnings=[str(w) for w in run.get("warnings", [])], received=peer,
                score_stage=run.get("score_stage"), run_score_stage=run.get("run_score_stage"),
                fact_review={"requested": requested, "reviewed": reviewed, "remaining": requested - reviewed})


class CurationStore:
    """Archived paper/run artifacts stay in place; mutable work lives in a local SQLite file."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connection(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield conn

    def list_papers(self):
        with self._connection() as conn:
            return [json.loads(row[0]) for row in conn.execute("SELECT record FROM papers ORDER BY pmid")]

    def import_paper(self, payload, *, existing_pmid=False):
        record = _import_record(payload)
        already_exists = existing_pmid(record["pmid"]) if callable(existing_pmid) else existing_pmid
        if already_exists:
            raise ConflictError(f"PMID {record['pmid']} already exists")
        with self._connection(write=True) as conn:
            try:
                conn.execute("INSERT INTO papers VALUES (?,?,?)", (record["pmid"], _json(record), _now()))
            except sqlite3.IntegrityError as exc:
                raise ConflictError(f"PMID {record['pmid']} already exists") from exc
        return self.paper(record["pmid"])

    def import_review(self, payload, *, base=None):
        """Pin a shared review alongside local work. Never write to archived runs."""
        if not isinstance(payload, dict) or payload.get("format") != REVIEW_FORMAT:
            raise ValueError("Select a CurateBench paper review JSON export")
        digest = _snapshot_hash(payload)
        if payload.get("snapshot_sha256", digest) != digest:
            raise ValueError("Shared review checksum differs from the exported snapshot")
        paper = payload.get("paper")
        if not isinstance(paper, dict) or not isinstance(paper.get("record"), dict):
            raise ValueError("Shared review requires a prepared paper record")
        original = paper["record"]
        record = _import_record(original)
        pmid = record["pmid"]
        if (pmid != paper.get("pmid") or pmid != str(original.get("pmid"))
                or canonical_sha256(original) != paper.get("paper_sha256")):
            raise ValueError("Shared paper does not match its PMID or fingerprint")
        revision = paper.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Invalid shared annotation revision")
        view = _view(original, paper.get("base_sha256"), revision, [])
        if view["references"] != paper.get("references") or view["annotation_status"] != paper.get("annotation_status"):
            raise ValueError("Shared annotations disagree with the prepared facts")
        detail = _received_run(payload, view, digest) if payload.get("run") is not None else None
        if not detail and payload.get("human_review") is not None:
            raise ValueError("Human verdicts require a run in the shared file")
        if callable(base):
            try:
                base = base(pmid)
            except KeyError:
                base = None
        with self._connection(write=True) as conn:
            stored = conn.execute("SELECT record FROM papers WHERE pmid=?", (pmid,)).fetchone()
            if stored:
                base = json.loads(stored["record"])
            if base is not None:
                if str(base.get("pmid")) != pmid or base.get("sections") != record["sections"]:
                    raise ConflictError(f"PMID {pmid} already has different article text")
                if not detail:
                    local = self._paper(conn, pmid, base)
                    if local["references"] != view["references"] or local["annotation_status"] != view["annotation_status"]:
                        raise ConflictError("This paper already has different annotations. Import a review with its run.")
            if not stored:
                conn.execute("INSERT INTO papers VALUES (?,?,?)", (pmid, _json(base or record), _now()))
            existing = base is not None
            if detail:
                result = conn.execute("INSERT OR IGNORE INTO received_reviews VALUES (?,?,?,?,?)",
                                      (detail["run_id"], pmid, _json(detail["run"]), _json(detail), _now()))
                existing = result.rowcount == 0
        return {"pmid": pmid, "run_id": detail["run_id"] if detail else None,
                "existing": existing, "received": True}

    def add_received_runs(self, papers):
        by_pmid = {p["pmid"]: p for p in papers}
        with self._connection() as conn:
            for pmid, descriptor in conn.execute(
                    "SELECT pmid, descriptor FROM received_reviews ORDER BY imported_at DESC"):
                if pmid in by_pmid:
                    paper = by_pmid[pmid]
                    paper["runs"].append(json.loads(descriptor))
                    paper["run_count"] = len(paper["runs"])

    def received_detail(self, pmid, run_id):
        with self._connection() as conn:
            row = conn.execute("SELECT detail FROM received_reviews WHERE pmid=? AND run_id=?",
                               (str(pmid), run_id)).fetchone()
        if not row:
            raise KeyError("Shared review is unavailable for this paper")
        return json.loads(row["detail"])

    @staticmethod
    def _base_record(conn, pmid, base):
        if base is None:
            row = conn.execute("SELECT record FROM papers WHERE pmid=?", (pmid,)).fetchone()
            if not row:
                raise KeyError(f"Unknown PMID {pmid}")
            base = json.loads(row[0])
        if str(base.get("pmid")) != str(pmid):
            raise ValueError("Paper PMID disagrees with its source record")
        return base

    def _paper(self, conn, pmid, base):
        base = self._base_record(conn, pmid, base)
        base_hash = canonical_sha256(base)
        versions = conn.execute("SELECT revision,created_at,json_extract(record,'$.annotation_status') annotation_status, "
                                "json_array_length(record,'$.facts') fact_count FROM revisions WHERE pmid=? AND base_hash=? "
                                "ORDER BY revision", (pmid, base_hash)).fetchall()
        base_refs = flatten_prepared_ground_truth(base, pmid)
        base_status = "complete" if reference_status(base, base_refs) == "evaluated" else "pending"
        history = [{"revision": 0, "source": "original", "annotation_status": base_status,
                    "fact_count": len(base.get("facts", base_refs))}] + [dict(row) for row in versions]
        revision = history[-1]["revision"]
        record = base
        if revision:
            row = conn.execute("SELECT record FROM revisions WHERE pmid=? AND base_hash=? AND revision=?",
                               (pmid, base_hash, revision)).fetchone()
            record = json.loads(row[0])
        return _view(record, base_hash, revision, history)

    def paper(self, pmid, base=None):
        with self._connection() as conn:
            return self._paper(conn, str(pmid), base)

    def annotation_history(self, pmid, base=None, *, revision):
        """Read the active view and a revision preview in the same SQLite snapshot."""
        if type(revision) is not int or revision < 0:
            raise ValueError("Choose a nonnegative annotation revision.")
        pmid = str(pmid)
        with self._connection() as conn:
            base = self._base_record(conn, pmid, base)
            active = self._paper(conn, pmid, base)
            if revision > active["revision"]:
                raise KeyError("Unknown annotation revision")

            def snapshot(number):
                if number == 0:
                    return active["history"][0]["annotation_status"], base.get("facts", [])
                if number == active["revision"]:
                    record = active["record"]
                else:
                    row = conn.execute(
                        "SELECT record FROM revisions WHERE pmid=? AND base_hash=? AND revision=?",
                        (pmid, active["base_sha256"], number),
                    ).fetchone()
                    if not row:
                        raise KeyError("Unknown annotation revision")
                    record = json.loads(row["record"])
                if str(record.get("pmid")) != pmid or record.get("sections") != base.get("sections"):
                    raise ConflictError("This revision belongs to a different paper.")
                return _status(record["annotation_status"]), record["facts"]

            status, facts = snapshot(revision)
            previous_status, previous = snapshot(revision - 1) if revision else (None, [])
            return active, {"revision": revision, "annotation_status": status, "facts": facts,
                            "previous_status": previous_status,
                            "added": _fact_difference(facts, previous) if revision else [],
                            "removed": _fact_difference(previous, facts) if revision else []}

    def save_annotations(self, pmid, base=None, *, facts, annotation_status, expected_revision):
        with self._connection(write=True) as conn:
            current = self._paper(conn, str(pmid), base)
            _check_version(expected_revision, current["revision"], "Annotation revision")
            record = {**current["record"], "facts": _facts(facts), "annotation_status": _status(annotation_status)}
            view = _view(record, current["base_sha256"], current["revision"] + 1, current["history"])
            if current["record"].get("facts") == record["facts"] and current["annotation_status"] == annotation_status:
                return current
            when = _now()
            # A subsequent evaluation of this revision is itself a discoverable
            # paper snapshot. Keep the originating record as the workspace anchor.
            if base is not None:
                conn.execute("INSERT OR IGNORE INTO papers VALUES (?,?,?)", (str(pmid), _json(base), when))
            conn.execute("INSERT INTO revisions VALUES (?,?,?,?,?)", (str(pmid), current["base_sha256"],
                         view["revision"], _json(record), when))
            view["history"] = [*current["history"], {"revision": view["revision"], "created_at": when,
                               "annotation_status": annotation_status, "fact_count": len(record["facts"])}]
            return view

    def human_review(self, view, detail):
        scope = _scope(view, detail)
        with self._connection() as conn:
            return _read_review(conn, view, detail, scope)

    def save_verdict(self, view, detail, *, prediction_id, verdict, expected_version, ground_truth_id=None, reason=""):
        scope = _scope(view, detail)
        prediction = next((p for p in detail["predictions"] if p["prediction_id"] == prediction_id), None)
        if not prediction or prediction.get("category") not in SCORED_TASK1_CATEGORIES:
            raise ValueError("Select a prediction from a scored Task 1 category")
        if view["annotation_status"] != "complete":
            raise ValueError("Complete the reference annotation before reviewing matches")
        if verdict not in ("match", "no_match", "clear"):
            raise ValueError("verdict must be match, no_match or clear")
        reason = _string(reason, "reason", required=False)
        if verdict == "match":
            ref = next((r for r in view["references"] if r["ground_truth_id"] == ground_truth_id), None)
            _check_assignment(prediction, ref)
        elif ground_truth_id is not None:
            raise ValueError("Only a match can assign a reference")
        with self._connection(write=True) as conn:
            last = conn.execute("SELECT MAX(revision) FROM revisions WHERE pmid=? AND base_hash=?",
                                (view["pmid"], view["base_sha256"])).fetchone()[0] or 0
            _check_version(view["revision"], last, "Annotation revision")
            review = _read_review(conn, view, detail, scope)
            _check_version(expected_version, review["version"], "Human review")
            if verdict == "match" and any(
                d["ground_truth_id"] == ground_truth_id and d["prediction_id"] != prediction_id for d in review["decisions"]
            ):
                raise ConflictError("This reference is already assigned to another prediction")
            conn.execute("INSERT INTO verdicts VALUES (?,?,?,?,?,?,?)",
                         (scope, expected_version + 1, prediction_id, ground_truth_id, verdict, reason, _now()))
            return _read_review(conn, view, detail, scope)

    def export(self, view, detail=None, *, reviewer="", for_sharing=False):
        review = self.human_review(view, detail) if detail else None
        if for_sharing:
            view = {k: v for k, v in view.items() if k != "history"}
        if for_sharing and review is not None:
            # Keep both visible verdicts, leaving the local audit trail and
            # file locations on the originating machine.
            review.pop("history", None)
            detail = {**detail, "sources": {}}
            if "run" in detail:
                detail["run"] = {k: v for k, v in detail["run"].items()
                                 if k not in {"run_dir", "evaluation_dir"}}
                if "settings" in detail["run"]:
                    detail["run"]["settings"] = run_settings(detail["run"]["settings"])
            if "calls" in detail:
                detail["calls"] = call_details(detail["calls"], detail.get("quality", {}))
            if "quality" in detail:
                detail["quality"] = {k: v for k, v in detail["quality"].items()
                                     if k not in {"metadata_file", "parsed_file"}}
            if detail.get("received"):
                detail["received"] = {k: v for k, v in detail["received"].items() if k != "history"}
        snapshot = {"format": REVIEW_FORMAT, "exported_at": _now(), "reviewer": _reviewer(reviewer),
                    "paper": view, "run": detail, "human_review": review}
        snapshot["snapshot_sha256"] = _snapshot_hash(snapshot)
        return snapshot

    def export_markdown(self, view, detail=None, *, reviewer=""):
        return report_markdown(self.export(view, detail, reviewer=reviewer))


def _md(value):
    text = " ".join(str(value if value is not None else "").split())
    return re.sub(r"([\\`*_{}\[\]()#+!|])", r"\\\1", html.escape(text, quote=False))


def _run_markdown(run):
    descriptor = run.get("run", {})
    settings = run_settings(descriptor.get("settings", {}))
    cap = settings["max_new_tokens"]
    quality = run.get("quality", {})
    limit = f"{cap:,} tokens per call" if cap is not None else "unrecorded"
    total = quality.get("output_tokens")
    lines = ["", f"**Output limit** · {limit}"]
    if type(total) is int:
        lines[-1] += f" · **Output tokens for this paper** · {total:,}"
    judge = descriptor.get("judge_model")
    if judge:
        label = "Reported judge" if descriptor.get("received") else "Fact judge"
        lines.extend(["", f"**{label}** · {_md(judge)}"])
    if type(quality.get("hit_output_token_limit")) is bool:
        label = "Any call hit the limit" if run.get("track") == "A2" else "Output limit reached"
        lines.extend(["", f"**{label}** · " + ("Yes" if quality["hit_output_token_limit"] else "No")])
    labels = {"prompt_version": "Prompt", "section_mode": "Sections", "max_input_tokens": "Input limit",
              "temperature": "Temperature", "top_p": "Top p", "top_k": "Top k", "seed": "Seed",
              "reasoning_effort": "Reasoning", "qwen_enable_thinking": "Thinking", "service_tier": "Service tier",
              "repetition_penalty": "Repetition penalty", "no_repeat_ngram_size": "No-repeat n-gram size",
              "actual_device": "Device", "actual_dtype": "Data type"}
    fields = [f"{label} {_md(settings[key])}" for key, label in labels.items() if key in settings]
    if fields:
        lines.extend(["", "**Recorded settings** · " + " · ".join(fields)])
    calls = run.get("calls")
    if calls:
        lines.extend(["", "| Call | Target gene | Status | Input tokens | Output tokens | Limit reached |",
                      "|---:|---|---|---:|---:|---|"])
        for call in calls:
            cells = [call.get(k) for k in ("call_index", "target_gene", "status", "input_tokens", "output_tokens")]
            cells.append({True: "Yes", False: "No"}.get(call.get("hit_output_token_limit")))
            lines.append("| " + " | ".join(_md(v) if v is not None else "—" for v in cells) + " |")
    return lines


def report_markdown(export):
    """Render the same captured review snapshot returned by the JSON export."""
    view, run, review = export["paper"], export["run"], export["human_review"]
    record = view["record"]
    lines = [f"# {_md(record.get('title') or 'Paper review')}", "",
             f"PMID {_md(view['pmid'])} · annotation revision {view['revision']} · {view['annotation_status']}",
             "", f"Paper SHA-256 `{view['paper_sha256']}` · exported {export['exported_at']}", "",
             "## Reference annotations", "", "| ID | Gene | Category | Statement |", "|---|---|---|---|"]
    if export.get("reviewer"):
        lines[2] += " · reviewer " + _md(export["reviewer"])
    for row in view["references"]:
        lines.append("| " + " | ".join(_md(row.get(k)) for k in ("ground_truth_id", "gene", "category", "annotation")) + " |")
    if run:
        counts = review["counts"]
        source_id = run.get("run", {}).get("run_id", run.get("run_id"))
        lines.extend(["", "## Extraction and review", "",
                      f"{_md(run.get('model'))} · track {_md(run.get('track'))} · run {_md(source_id)}",
                      *_run_markdown(run),
                      "", f"Pipeline scoring stage · {_md(run.get('score_stage') or 'unspecified')}.",
                      "", f"Human review covered {counts['matched'] + counts['no_match']} of {counts['scorable']} "
                      f"scorable predictions. Reference scope covers all five Task 1 categories."])
        if review["references_changed"]:
            lines.extend(["", "The pipeline score uses the run's saved reference. Human decisions use the edited annotation."])
            lines.extend(["", "### Saved run reference", "",
                          "| Run reference ID | Gene | Category | Statement |", "|---|---|---|---|"])
            for row in run["references"]:
                lines.append("| " + " | ".join(_md(row.get(k)) for k in
                             ("ground_truth_id", "gene", "category", "annotation")) + " |")
        lines.extend(["", "| Source | TP | FP | FN | Precision | Recall | F1 |", "|---|---:|---:|---:|---:|---:|---:|"])
        baseline = run.get("exact_metrics") if run.get("run", {}).get("has_review") else None
        for label, scores in [("Exact (before judge)", baseline), ("Pipeline (run reference)", run.get("metrics")),
                              ("Human (active reference)", review["metrics"])]:
            if scores:
                lines.append("| " + label + " | " + " | ".join(_md(scores.get(k)) if scores.get(k) is not None else "—"
                             for k in ("TP", "FP", "FN", "precision", "recall", "f1")) + " |")
        decisions = {d["prediction_id"]: d for d in review["decisions"]}
        lines.extend(["", "| Prediction | Gene | Statement | Pipeline status | Method | Pipeline reference | Human verdict | Human reference | Human reason |",
                      "|---|---|---|---|---|---|---|---|---|"])
        for row in run["predictions"]:
            dec = decisions.get(row["prediction_id"], {})
            cells = [row["prediction_id"], row["gene"], row["statement"], row.get("status"),
                     row.get("match_method"), row.get("ground_truth_id"),
                     dec.get("verdict", "unreviewed") if row["category"] in SCORED_TASK1_CATEGORIES else "unscored",
                     dec.get("ground_truth_id"), dec.get("reason")]
            lines.append("| " + " | ".join(_md(v) for v in cells) + " |")
        if run.get("received"):
            peer = run["received"]
            by_id = {r["ground_truth_id"]: r for r in peer["references"]}
            lines.extend(["", "## Received review", "",
                          f"{_md(peer['reviewer'] or 'Unnamed reviewer')} · revision {peer['revision']} · "
                          f"exported {_md(peer['exported_at'])}", "",
                          "| Prediction | Verdict | Received reference | Reason |", "|---|---|---|---|"])
            for decision in peer["decisions"]:
                ref = by_id.get(decision.get("ground_truth_id"), {})
                cells = [decision["prediction_id"], decision["verdict"], ref.get("annotation"), decision.get("reason")]
                lines.append("| " + " | ".join(_md(value) for value in cells) + " |")
        candidates = [(p["prediction_id"], c) for p in run["predictions"] for c in p.get("candidates", [])]
        if candidates:
            lines.extend(["", "## Semantic judge comparisons", "",
                          "| Prediction | Run reference | Candidate term | Equivalent | Assignment | Judge reason |",
                          "|---|---|---|---|---|---|"])
            for pid, candidate in candidates:
                result = {True: "Yes", False: "No", None: "Pending"}.get(candidate.get("equivalent"), "Unknown")
                cells = [pid, candidate.get("ground_truth_id"), candidate.get("ground_truth_term"),
                         result, candidate.get("judge_assignment"), candidate.get("reason")]
                lines.append("| " + " | ".join(_md(v) for v in cells) + " |")
    return "\n".join(lines) + "\n"
