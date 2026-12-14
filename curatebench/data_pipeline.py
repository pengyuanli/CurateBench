"""Build a deterministic, normalized CurateBench dataset from source files."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from collections import Counter, defaultdict
from pathlib import Path


SCHEMA_VERSION = "1.0"
CATEGORY_FILES = {
    "disease": "disease_annotations_wb_20260125.json",
    "bp": "biological_process_annotations_wb_20260125.json",
    "cc": "cellular_component_annotations_wb_20260125.json",
    "mf": "molecular_function_annotations_wb_20260125.json",
    "expression": "expression_annotations_wb_20260125.json",
}
CATEGORY_NAMES = {
    "disease": "relevance_to_disease",
    "bp": "biological_processes",
    "cc": "cellular_component",
    "mf": "molecular_functions",
    "expression": "gene_expression",
}
EXCLUDED_SECTIONS = {
    "REF",
    "REFERENCES",
    "BIBR",
    "BIBLIOGRAPHY",
    "SUPPL",
    "COMP_INT",
    "AUTH_CONT",
    "ACK_FUND",
}


def load_json(path: str | Path):
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def normalize_pmid(value) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^PMID\s*:\s*", "", text, flags=re.IGNORECASE)
    text = text.removesuffix(".json")
    return text if text.isdigit() else ""


def normalize_space(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def parse_mapping(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def extract_bioc_document(path: str | Path, *, exclude_references: bool = True) -> dict:
    """Extract clean, section-labelled text from one BioC JSON document."""
    payload = load_json(path)
    if isinstance(payload, str):
        payload = json.loads(payload)
    if isinstance(payload, list):
        payload = payload[0] if payload else {}
    if not isinstance(payload, dict):
        raise ValueError("BioC root must be an object or non-empty list")

    documents = payload.get("documents")
    if documents is None and isinstance(payload.get("collection"), dict):
        documents = payload["collection"].get("documents")
    if not documents:
        raise ValueError("BioC document list is missing or empty")
    document = documents[0]

    pmid = ""
    title = ""
    sections = []
    for passage in document.get("passages", []):
        infons = passage.get("infons") or {}
        section_type = normalize_space(infons.get("section_type")).upper() or "UNKNOWN"
        text = str(passage.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not pmid:
            pmid = normalize_pmid(infons.get("article-id_pmid"))
        if section_type == "TITLE" and infons.get("type") == "front" and text:
            title = text
        if not text or (exclude_references and section_type in EXCLUDED_SECTIONS):
            continue
        sections.append({"section_type": section_type, "text": text})

    return {
        "pmid": pmid,
        "pmc_id": normalize_space(document.get("id")),
        "title": title,
        "sections": sections,
    }


def item_pmids(item: dict) -> set[str]:
    values = list(item.get("refs") or [])
    for key in ("disease_meta", "bp_meta", "cc_meta", "mf_meta"):
        meta = parse_mapping(item.get(key))
        evidence = parse_mapping(meta.get("evidence"))
        publication = parse_mapping(evidence.get("publication"))
        values.append(publication.get("publicationId"))
        values.extend(evidence.get("has_supporting_reference") or [])
    expression = parse_mapping(item.get("expression_meta"))
    values.append(expression.get("Reference"))

    pmids = set()
    for value in values:
        match = re.search(r"PMID\s*:\s*(\d+)", str(value or ""), flags=re.IGNORECASE)
        if match:
            pmids.add(match.group(1))
    return pmids


def build_pmid_index(items: list[dict]) -> dict[str, list[dict]]:
    index: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        for pmid in item_pmids(item):
            index[pmid].append(item)
    return dict(index)


def canonical_ontology_id(item: dict, category: str) -> str:
    ontology = parse_mapping(item.get("ontology_meta"))
    value = normalize_space(ontology.get("id"))
    meta = parse_mapping(item.get(f"{category}_meta"))
    expression = parse_mapping(item.get("expression_meta"))
    if not value:
        if category == "disease":
            value = normalize_space(meta.get("DOid"))
        elif category in {"bp", "cc", "mf"}:
            value = normalize_space(parse_mapping(meta.get("object")).get("id"))
        elif category == "expression":
            value = normalize_space(
                expression.get("AnatomyTermID") or expression.get("CellularComponentID")
            )
    match = re.search(r"/([A-Za-z]+)_([A-Za-z0-9]+)$", value)
    return f"{match.group(1)}:{match.group(2)}" if match else value


def canonical_ontology_label(item: dict) -> str:
    ontology = parse_mapping(item.get("ontology_meta"))
    return normalize_space(
        ontology.get("label") or ontology.get("lbl") or ontology.get("name")
    )


def canonical_gene(item: dict, category: str) -> tuple[str, str]:
    meta = parse_mapping(item.get(f"{category}_meta"))
    expression = parse_mapping(item.get("expression_meta"))
    gene_id = gene_name = ""
    if category == "disease":
        gene_id = normalize_space(meta.get("objectId"))
        gene_name = normalize_space(meta.get("objectName"))
    elif category in {"bp", "cc", "mf"}:
        subject = parse_mapping(meta.get("subject"))
        gene_id = normalize_space(subject.get("id"))
        gene_name = normalize_space(subject.get("label"))
    elif category == "expression":
        gene_id = normalize_space(expression.get("GeneID"))
        gene_name = normalize_space(expression.get("GeneSymbol"))
    if not gene_name:
        gene_name = normalize_space(item.get("annotation")).split(" ", 1)[0]
    return gene_id, gene_name


def canonical_relation(item: dict, category: str) -> str:
    meta = parse_mapping(item.get(f"{category}_meta"))
    if category == "disease":
        return normalize_space(parse_mapping(meta.get("objectRelation")).get("associationType"))
    if category in {"bp", "cc", "mf"}:
        return normalize_space(parse_mapping(meta.get("relation")).get("id"))
    return "expressed_in" if category == "expression" else ""


def evidence_codes(item: dict, category: str) -> list[str]:
    codes = set()
    meta = parse_mapping(item.get(f"{category}_meta"))
    evidence = parse_mapping(meta.get("evidence"))
    if isinstance(evidence.get("evidenceCodes"), list):
        codes.update(str(x) for x in evidence["evidenceCodes"] if x)
    if evidence.get("type"):
        codes.add(str(evidence["type"]))
    for eco in item.get("ecos_meta") or []:
        if isinstance(eco, dict) and eco.get("id"):
            codes.add(str(eco["id"]))
    expression = parse_mapping(item.get("expression_meta"))
    if expression.get("AssayID"):
        codes.add(str(expression["AssayID"]))
    return sorted(codes)


def canonical_statement(category: str, gene: str, label: str) -> str:
    if category == "bp":
        return f"{gene} is annotated to the biological process {label}"
    if category == "cc":
        return f"{gene} is annotated to the cellular component {label}"
    if category == "mf":
        return f"{gene} is annotated to the molecular function {label}"
    if category == "expression":
        return f"{gene} is expressed in {label}"
    return f"{gene} is annotated to {label}"


def normalize_facts(annotation_groups: dict[str, list[dict]]) -> tuple[list[dict], Counter]:
    """Create unique canonical facts while retaining compact source provenance."""
    merged: dict[tuple, dict] = {}
    report = Counter()
    for category in CATEGORY_FILES:
        for item in annotation_groups.get(category, []):
            report[f"raw_{category}"] += 1
            gene_id, gene_name = canonical_gene(item, category)
            ontology_id = canonical_ontology_id(item, category)
            ontology_label = canonical_ontology_label(item)
            if not gene_name or not ontology_label:
                report[f"invalid_{category}"] += 1
                continue
            statement = canonical_statement(category, gene_name, ontology_label)
            raw_statement = normalize_space(item.get("annotation"))
            if raw_statement.casefold() != statement.casefold():
                report[f"statement_mismatch_{category}"] += 1
            relation = canonical_relation(item, category)
            key = (
                category,
                gene_id.casefold(),
                gene_name.casefold(),
                ontology_id.casefold(),
                ontology_label.casefold(),
                relation.casefold(),
            )
            if key not in merged:
                merged[key] = {
                    "category": CATEGORY_NAMES[category],
                    "source_category": category,
                    "gene_id": gene_id,
                    "gene_name": gene_name,
                    "ontology_id": ontology_id,
                    "ontology_label": ontology_label,
                    "relation": relation,
                    "statement": statement,
                    "evidence_codes": [],
                    "source_refs": [],
                    "raw_annotations": [],
                    "raw_record_count": 0,
                }
            fact = merged[key]
            fact["raw_record_count"] += 1
            fact["evidence_codes"] = sorted(set(fact["evidence_codes"]) | set(evidence_codes(item, category)))
            fact["source_refs"] = sorted(set(fact["source_refs"]) | set(str(x) for x in item.get("refs") or []))
            if raw_statement and raw_statement not in fact["raw_annotations"]:
                fact["raw_annotations"].append(raw_statement)

    facts = sorted(
        merged.values(),
        key=lambda x: (x["category"], x["gene_name"].casefold(), x["ontology_id"], x["statement"]),
    )
    report["unique_facts"] = len(facts)
    report["duplicates_merged"] = sum(f["raw_record_count"] - 1 for f in facts)
    return facts, report


def load_gene_names(path: str | Path | None) -> set[str]:
    if not path:
        return set()
    payload = load_json(path)
    rows = payload.get("data", []) if isinstance(payload, dict) else payload
    return {
        normalize_space(row.get("gene_name")).casefold()
        for row in rows
        if isinstance(row, dict) and normalize_space(row.get("gene_name"))
    }


def targeted_genes(sections: list[dict], gene_names: set[str], facts: list[dict]) -> tuple[list[str], str]:
    title_abstract = " ".join(
        section["text"] for section in sections if section["section_type"] in {"TITLE", "ABSTRACT"}
    ).casefold()
    tokens = set(re.findall(r"[a-z0-9_.-]+", title_abstract))
    found = sorted(gene_names & tokens)
    if found:
        return found, "title_abstract"
    fallback = sorted({fact["gene_name"].casefold() for fact in facts if fact["gene_name"]})
    return fallback, "ground_truth_fallback" if fallback else "none"


def paper_stats(record: dict, *, selection_mode: str = "raw") -> dict:
    if selection_mode == "unique":
        counts = Counter(fact["source_category"] for fact in record["facts"])
    else:
        counts = Counter(record["raw_annotation_counts"])
    stats = {
        "n_disease": counts["disease"],
        "n_bp": counts["bp"],
        "n_cc": counts["cc"],
        "n_mf": counts["mf"],
        "n_expr": counts["expression"],
    }
    stats["total"] = sum(stats.values())
    stats["num_cats"] = sum(
        stats[key] > 0 for key in ("n_disease", "n_bp", "n_cc", "n_mf", "n_expr")
    )
    stats["text_len"] = sum(len(section["text"]) for section in record["sections"])
    return stats


def select_papers(records: list[dict], *, selection_mode: str = "raw") -> tuple[list[str], list[str]]:
    stats = {record["source_file"]: paper_stats(record, selection_mode=selection_mode) for record in records}
    gold = [
        name for name, row in stats.items()
        if row["total"] >= 5 and row["num_cats"] >= 3 and row["n_expr"] <= 100
    ]
    balanced = [
        name for name, row in stats.items()
        if 3 <= row["total"] <= 50
        and row["num_cats"] >= 2
        and row["n_expr"] <= 100
        and row["text_len"] <= 80_000
    ]
    return sorted(gold), sorted(balanced)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_json(path: Path, payload, *, indent: int | None = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=indent)
        handle.write("\n")
        temporary = Path(handle.name)
    temporary.replace(path)


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        temporary = Path(handle.name)
    temporary.replace(path)


def prepare_dataset(
    *,
    annotations_dir: str | Path,
    papers_dir: str | Path,
    output_dir: str | Path,
    gene_file: str | Path | None = None,
    selection_mode: str = "raw",
    frozen_gold: str | Path | None = None,
    frozen_balanced: str | Path | None = None,
    limit: int | None = None,
    write_legacy_json: bool = False,
    strict: bool = False,
) -> dict:
    annotations_dir = Path(annotations_dir)
    papers_dir = Path(papers_dir)
    output_dir = Path(output_dir)

    indexes = {}
    input_files = {}
    for category, filename in CATEGORY_FILES.items():
        path = annotations_dir / filename
        rows = load_json(path)
        if not isinstance(rows, list):
            raise ValueError(f"{path} must contain a JSON list")
        indexes[category] = build_pmid_index(rows)
        input_files[category] = {"path": str(path), "bytes": path.stat().st_size}

    gene_names = load_gene_names(gene_file)
    paper_paths = sorted(
        path for path in papers_dir.glob("*.json")
        if not path.name.startswith("._") and not path.name.startswith(".")
    )
    if limit is not None:
        paper_paths = paper_paths[:limit]

    records = []
    aggregate = Counter()
    errors = []
    legacy = {}
    for path in paper_paths:
        try:
            document = extract_bioc_document(path)
            file_pmid = normalize_pmid(path.name)
            pmid = document["pmid"] or file_pmid
            if not pmid:
                raise ValueError("PMID missing from both BioC metadata and filename")
            if document["pmid"] and file_pmid and document["pmid"] != file_pmid:
                aggregate["pmid_mismatch"] += 1
                if strict:
                    raise ValueError(f"PMID mismatch: BioC={document['pmid']} filename={file_pmid}")

            groups = {category: indexes[category].get(pmid, []) for category in CATEGORY_FILES}
            facts, report = normalize_facts(groups)
            aggregate.update(report)
            targets, target_source = targeted_genes(document["sections"], gene_names, facts)
            record = {
                "schema_version": SCHEMA_VERSION,
                "pmid": pmid,
                "pmc_id": document["pmc_id"],
                "source_file": f"{pmid}.json",
                "title": document["title"],
                "sections": document["sections"],
                "target_genes": targets,
                "target_gene_source": target_source,
                "raw_annotation_counts": {category: len(groups[category]) for category in CATEGORY_FILES},
                "facts": facts,
            }
            records.append(record)
            if write_legacy_json:
                legacy[f"{pmid}.json"] = {**groups, "paper_text": document["sections"]}
        except Exception as exc:
            errors.append({"source_file": path.name, "error": str(exc)})
            if strict:
                raise

    duplicates = sorted(pmid for pmid, count in Counter(r["pmid"] for r in records).items() if count > 1)
    if duplicates:
        raise ValueError(f"Multiple BioC inputs resolve to the same PMID: {', '.join(duplicates)}")
    records.sort(key=lambda row: int(row["pmid"]))
    generated_gold, generated_balanced = select_papers(records, selection_mode=selection_mode)
    gold, balanced = generated_gold, generated_balanced
    selection_source = "generated"
    selection_differences = {}
    # A limited smoke build must only reference papers present in that build.
    if limit is None and frozen_gold and frozen_balanced:
        frozen_gold_rows = sorted(load_json(frozen_gold))
        frozen_balanced_rows = sorted(load_json(frozen_balanced))
        available = {record["source_file"] for record in records}
        missing = sorted((set(frozen_gold_rows) | set(frozen_balanced_rows)) - available)
        if missing:
            raise ValueError(f"Frozen selection contains {len(missing)} unavailable papers")
        gold, balanced = frozen_gold_rows, frozen_balanced_rows
        selection_source = "frozen_manifests"
        selection_differences = {
            "gold_frozen_only": sorted(set(gold) - set(generated_gold)),
            "gold_generated_only": sorted(set(generated_gold) - set(gold)),
            "balanced_frozen_only": sorted(set(balanced) - set(generated_balanced)),
            "balanced_generated_only": sorted(set(generated_balanced) - set(balanced)),
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    dataset_path = output_dir / "papers.jsonl"
    write_jsonl(dataset_path, records)
    atomic_json(output_dir / "gold.json", gold)
    atomic_json(output_dir / "balanced.json", balanced)
    atomic_json(output_dir / "generated_gold.json", generated_gold)
    atomic_json(output_dir / "generated_balanced.json", generated_balanced)
    if write_legacy_json:
        atomic_json(output_dir / "legacy_ground_truth.json", legacy, indent=None)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "selection_mode": selection_mode,
        "selection_source": selection_source,
        "paper_count": len(records),
        "gold_count": len(gold),
        "balanced_count": len(balanced),
        "generated_gold_count": len(generated_gold),
        "generated_balanced_count": len(generated_balanced),
        "selection_differences": selection_differences,
        "error_count": len(errors),
        "normalization": dict(sorted(aggregate.items())),
        "inputs": input_files,
        "papers_dir": str(papers_dir),
        "gene_file": str(gene_file) if gene_file else None,
        "outputs": {
            "papers_jsonl": str(dataset_path),
            "papers_sha256": sha256_file(dataset_path),
            "gold": str(output_dir / "gold.json"),
            "balanced": str(output_dir / "balanced.json"),
        },
        "errors": errors,
    }
    atomic_json(output_dir / "manifest.json", manifest)
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations-dir", default="data/raw/annotations")
    parser.add_argument("--papers-dir", default="data/raw/full_text/pmc_papers_selected")
    parser.add_argument("--gene-file", default="data/raw/downloads/alliance_curations/GENE-DESCRIPTION-JSON_WB.json")
    parser.add_argument("--output-dir", default="data/prepared")
    parser.add_argument("--selection-mode", choices=("raw", "unique"), default="raw")
    parser.add_argument("--frozen-gold", default="data/selection/Alliance_selected_papers_gold.json")
    parser.add_argument("--frozen-balanced", default="data/selection/Alliance_selected_papers_balanced.json")
    parser.add_argument(
        "--regenerate-selections",
        action="store_true",
        help="Ignore frozen benchmark manifests and use threshold-generated lists",
    )
    parser.add_argument("--limit", type=int, help="Process only the first N sorted papers")
    parser.add_argument("--write-legacy-json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    manifest = prepare_dataset(
        annotations_dir=args.annotations_dir,
        papers_dir=args.papers_dir,
        output_dir=args.output_dir,
        gene_file=args.gene_file,
        selection_mode=args.selection_mode,
        frozen_gold=None if args.regenerate_selections else args.frozen_gold,
        frozen_balanced=None if args.regenerate_selections else args.frozen_balanced,
        limit=args.limit,
        write_legacy_json=args.write_legacy_json,
        strict=args.strict,
    )
    print(json.dumps(manifest, indent=2))
    return 0 if not manifest["error_count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
