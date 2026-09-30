"""Experiment provenance and Task 1 output validation helpers."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .prompts import CATEGORIES


EXPERIMENT_SCHEMA_VERSION = "1.0"
BACKGROUND_SECTIONS = {"BACKGROUND"}
INTRODUCTION_SECTIONS = {"INTRO", "INTRODUCTION"}
RESULT_SECTIONS = {"RESULT", "RESULTS", "DISCUSSION", "CONCLUSION", "CONCLUSIONS"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_snapshot(root: str | Path = "curatebench") -> dict:
    """Hash the runnable package, including files not yet committed to Git."""
    root = Path(root)
    files = {}
    aggregate = hashlib.sha256()
    if root.exists():
        for path in sorted(root.rglob("*.py")):
            relative = path.as_posix()
            digest = sha256_file(path)
            files[relative] = digest
            aggregate.update(relative.encode("utf-8"))
            aggregate.update(b"\0")
            aggregate.update(digest.encode("ascii"))
            aggregate.update(b"\n")
    return {
        "package_sha256": aggregate.hexdigest(),
        "files": files,
    }


def atomic_text(path: str | Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        handle.write(text)
        temporary = Path(handle.name)
    temporary.replace(path)


def atomic_json(path: str | Path, payload) -> None:
    atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def append_jsonl(path: str | Path, payload) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def make_run_id(experiment_name: str | None = None) -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    label = re.sub(r"[^A-Za-z0-9._-]+", "-", experiment_name or "task1").strip("-_")
    return f"{timestamp}_{label or 'task1'}"


def git_snapshot(workdir: str | Path = ".") -> dict:
    def run(*args):
        result = subprocess.run(
            ["git", *args], cwd=workdir, text=True, capture_output=True, check=False
        )
        return result.stdout.strip() if result.returncode == 0 else None

    commit = run("rev-parse", "HEAD")
    status = run("status", "--porcelain")
    return {
        "commit": commit,
        "dirty": bool(status) if status is not None else None,
        "status_porcelain": status.splitlines() if status else [],
    }


def software_snapshot() -> dict:
    versions = {}
    accelerator = {}
    for module_name in ("torch", "transformers", "accelerate", "huggingface_hub"):
        try:
            module = __import__(module_name)
            versions[module_name] = getattr(module, "__version__", "unknown")
            if module_name == "torch":
                accelerator = {
                    "mps_built": module.backends.mps.is_built(),
                    "mps_available": module.backends.mps.is_available(),
                    "cuda_available": module.cuda.is_available(),
                }
        except Exception as exc:  # pragma: no cover - environment dependent
            versions[module_name] = f"unavailable: {type(exc).__name__}"
    try:
        physical_memory_bytes = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):  # pragma: no cover - platform dependent
        physical_memory_bytes = None
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "physical_memory_bytes": physical_memory_bytes,
        "accelerator": accelerator,
        "packages": versions,
    }


def _statement_matches(category: str, gene: str, statement: str) -> bool:
    gene_pattern = re.escape(gene)
    term = r".+?"
    patterns = {
        "biological_processes": (
            rf"{gene_pattern} is involved in the {term}",
            rf"{gene_pattern} acts upstream of or within {term}",
            rf"{gene_pattern} is predicted to be involved in {term}",
        ),
        "molecular_functions": (
            rf"{gene_pattern} enables the {term}",
            rf"{gene_pattern} contributes to {term}",
            rf"{gene_pattern} is predicted to enable {term}",
            rf"{gene_pattern} is predicted to contribute to {term}",
        ),
        "interactions": (
            rf"{gene_pattern} interacts with {term}",
            rf"{gene_pattern} is predicted to interact with {term}",
        ),
        "pathways": (
            rf"{gene_pattern} is part of {term}",
            rf"{gene_pattern} predicted to be part of {term}",
        ),
        "modifiers": (
            rf"{term} ameliorates the {term}",
            rf"{term} exacerbates the {term}",
        ),
        "gene_expression": (
            rf"{gene_pattern} is expressed in {term}",
            rf"{gene_pattern} is predicted to be expressed in {term}",
            rf"{gene_pattern} is located in {term}",
            rf"{gene_pattern} predicted to be located in {term}",
        ),
        "relevance_to_disease": (
            rf"{gene_pattern} is used to study {term}",
        ),
    }
    candidate = statement.strip().rstrip(".")
    return any(re.fullmatch(pattern, candidate) for pattern in patterns[category])


def validate_task1_response(payload, record: dict, *, test: str = "A", raw_text: str | None = None) -> dict:
    """Validate raw parsed model output without silently repairing violations."""
    errors = []
    warnings = []
    fact_count = evidence_count = exact_evidence_count = background_evidence_count = 0
    evidence_sections = {}
    fact_counts_by_category = {category: 0 for category in CATEGORIES}
    checks = {
        "json_valid": True,
        "schema_valid": True,
        "target_genes_valid": True,
        "statement_templates_valid": True,
        "verbatim_evidence_valid": True,
    }

    def add_error(message: str, *failed_checks: str) -> None:
        errors.append(message)
        for check in failed_checks:
            checks[check] = False

    if raw_text is not None:
        try:
            strict_payload = json.loads(raw_text.strip())
        except json.JSONDecodeError:
            add_error(
                "raw_response_must_contain_only_valid_json_without_fences_or_commentary",
                "json_valid",
            )
        else:
            if strict_payload != payload:
                add_error(
                    "parsed_payload_differs_from_the_strict_raw_json_response",
                    "json_valid",
                )

    if isinstance(payload, dict) and payload.get("_parse_error"):
        add_error(
            "response_is_not_valid_json",
            "json_valid",
            "schema_valid",
            "target_genes_valid",
            "statement_templates_valid",
            "verbatim_evidence_valid",
        )
        return {
            "valid": False,
            "checks": checks,
            "errors": errors,
            "warnings": [],
            "error_count": len(errors),
            "warning_count": 0,
            "fact_count": 0,
            "fact_counts_by_category": fact_counts_by_category,
            "evidence_count": 0,
            "exact_evidence_count": 0,
            "exact_evidence_rate": 0.0,
            "background_evidence_count": 0,
            "evidence_sections": {},
        }
    if not isinstance(payload, list):
        add_error("top_level_must_be_a_json_array", "schema_valid")
        items = [payload] if isinstance(payload, dict) else []
    else:
        items = payload

    section_rows = record.get("sections", [])
    section_types = {str(section.get("section_type") or "UNKNOWN") for section in section_rows}
    # Some BioC records label every body paragraph INTRO. Treat INTRO as
    # background only when the same document has explicit result-like sections.
    background_sections = set(BACKGROUND_SECTIONS)
    if section_types & RESULT_SECTIONS:
        background_sections.update(INTRODUCTION_SECTIONS)
    target_genes = set(record.get("target_genes") or []) if test.upper() == "A" else set()
    observed_genes = set()
    seen_statements = set()

    for gene_index, gene_object in enumerate(items):
        location = f"genes[{gene_index}]"
        if not isinstance(gene_object, dict):
            add_error(f"{location}: must be an object", "schema_valid")
            continue
        gene = str(gene_object.get("gene_name") or "").strip()
        if not gene:
            add_error(f"{location}.gene_name: missing", "schema_valid", "target_genes_valid")
        else:
            if gene in observed_genes:
                add_error(
                    f"{location}.gene_name: duplicate gene object '{gene}'",
                    "target_genes_valid",
                )
            observed_genes.add(gene)
        gene_keys = set(gene_object)
        expected_gene_keys = {"gene_name", "species", "properties"}
        if gene_keys - expected_gene_keys:
            add_error(
                f"{location}: unexpected keys {sorted(gene_keys - expected_gene_keys)}",
                "schema_valid",
            )
        if gene_object.get("species") != "Caenorhabditis elegans":
            add_error(
                f"{location}.species: must equal 'Caenorhabditis elegans'",
                "schema_valid",
            )
        properties = gene_object.get("properties")
        if not isinstance(properties, dict):
            add_error(f"{location}.properties: must be an object", "schema_valid")
            continue
        missing = [category for category in CATEGORIES if category not in properties]
        extra = sorted(set(properties) - set(CATEGORIES))
        if missing:
            add_error(f"{location}.properties: missing categories {missing}", "schema_valid")
        if extra:
            add_error(f"{location}.properties: unexpected categories {extra}", "schema_valid")

        for category in CATEGORIES:
            facts = properties.get(category, [])
            if not isinstance(facts, list):
                add_error(
                    f"{location}.properties.{category}: must be an array",
                    "schema_valid",
                )
                continue
            for fact_index, fact in enumerate(facts):
                fact_location = f"{location}.properties.{category}[{fact_index}]"
                fact_count += 1
                fact_counts_by_category[category] += 1
                if not isinstance(fact, dict):
                    add_error(f"{fact_location}: must be an object", "schema_valid")
                    continue
                fact_keys = set(fact)
                expected_fact_keys = {"statement", "evidence_sentences"}
                if fact_keys - expected_fact_keys:
                    add_error(
                        f"{fact_location}: unexpected keys {sorted(fact_keys - expected_fact_keys)}",
                        "schema_valid",
                    )
                statement = str(fact.get("statement") or "").strip()
                if not statement:
                    add_error(
                        f"{fact_location}.statement: missing",
                        "schema_valid",
                        "statement_templates_valid",
                    )
                elif not gene or not _statement_matches(category, gene, statement):
                    add_error(
                        f"{fact_location}.statement: does not follow an allowed template",
                        "statement_templates_valid",
                    )
                statement_key = (gene, category, statement.casefold())
                if statement_key in seen_statements:
                    warnings.append(f"{fact_location}.statement: duplicate")
                seen_statements.add(statement_key)

                evidence = fact.get("evidence_sentences")
                if not isinstance(evidence, list) or not evidence:
                    add_error(
                        f"{fact_location}.evidence_sentences: must be a non-empty array",
                        "schema_valid",
                        "verbatim_evidence_valid",
                    )
                    continue
                fact_evidence = set()
                for evidence_index, sentence in enumerate(evidence):
                    evidence_location = f"{fact_location}.evidence_sentences[{evidence_index}]"
                    if not isinstance(sentence, str) or not sentence.strip():
                        add_error(
                            f"{evidence_location}: must be a non-empty string",
                            "schema_valid",
                            "verbatim_evidence_valid",
                        )
                        continue
                    sentence = sentence.strip()
                    evidence_count += 1
                    matches = [
                        section.get("section_type", "UNKNOWN")
                        for section in section_rows
                        if sentence in str(section.get("text") or "")
                    ]
                    evidence_sections[evidence_location] = matches
                    if matches:
                        exact_evidence_count += 1
                        if all(section in background_sections for section in matches):
                            background_evidence_count += 1
                            warnings.append(f"{evidence_location}: found only in a background section")
                    else:
                        add_error(
                            f"{evidence_location}: not found verbatim in the supplied paper",
                            "verbatim_evidence_valid",
                        )
                    evidence_key = (gene, sentence.casefold())
                    if evidence_key in fact_evidence:
                        warnings.append(f"{evidence_location}: duplicate within the same fact")
                    fact_evidence.add(evidence_key)

    if test.upper() == "A":
        missing_targets = sorted(target_genes - observed_genes)
        unexpected_targets = sorted(observed_genes - target_genes)
        if missing_targets:
            add_error(f"missing target genes: {missing_targets}", "target_genes_valid")
        if unexpected_targets:
            add_error(f"unexpected genes in Test A: {unexpected_targets}", "target_genes_valid")

    return {
        "valid": not errors,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "fact_count": fact_count,
        "fact_counts_by_category": fact_counts_by_category,
        "evidence_count": evidence_count,
        "exact_evidence_count": exact_evidence_count,
        "exact_evidence_rate": round(exact_evidence_count / evidence_count, 4) if evidence_count else 0.0,
        "background_evidence_count": background_evidence_count,
        "evidence_sections": evidence_sections,
    }
