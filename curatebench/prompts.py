"""Shared CurateBench Task 1 schema and prompts."""

from __future__ import annotations

import json


CATEGORIES = (
    "biological_processes",
    "molecular_functions",
    "interactions",
    "pathways",
    "modifiers",
    "gene_expression",
    "relevance_to_disease",
)

OUTPUT_SCHEMA = {
    "gene_name": "<C. elegans gene name>",
    "species": "Caenorhabditis elegans",
    "properties": {
        category: [
            {
                "statement": "<ontology-aligned statement>",
                "evidence_sentences": ["<verbatim supporting sentence>"],
            }
        ]
        for category in CATEGORIES
    },
}

SYSTEM_PROMPT = (
    "You are a biomedical curator extracting structured C. elegans gene facts. "
    "Return only valid JSON and never invent evidence sentences."
)


def sections_to_text(sections: list[dict], mode: str = "full") -> str:
    if mode == "results_methods":
        allowed = {"TITLE", "ABSTRACT", "RESULT", "RESULTS", "METHOD", "METHODS", "FIG", "FIGURE"}
        sections = [section for section in sections if section.get("section_type") in allowed]
    return "\n\n".join(
        f"[{section.get('section_type', 'UNKNOWN')}]\n{section.get('text', '')}"
        for section in sections
        if section.get("text")
    )


def build_task1_prompt(record: dict, *, test: str = "A", section_mode: str = "full") -> str:
    test = test.upper()
    if test not in {"A", "B"}:
        raise ValueError("test must be A (targeted) or B (open)")
    text = sections_to_text(record["sections"], section_mode)
    if test == "A":
        genes = record.get("target_genes") or []
        scope = f"Focus only on these C. elegans genes: {', '.join(genes)}."
    else:
        scope = (
            "Identify all C. elegans genes for which this paper reports direct "
            "experimental findings. Ignore genes mentioned only as background."
        )

    schema = json.dumps([OUTPUT_SCHEMA], ensure_ascii=False, indent=2)
    return f"""Extract ontology-aligned gene facts from the paper below.
{scope}

Return a JSON array with one object per gene using this schema:
{schema}

Rules:
- Include every property for every gene; use [] when no supported fact is available.
- Use Gene Ontology, Disease Ontology, or WormBase Anatomy terms where applicable.
- Copy each gene_name exactly from the requested target-gene list in Test A.
- Each fact must contain exactly one evidence sentence: choose the strongest direct support.
- evidence_sentences must be an exact, verbatim sentence from the supplied paper.
- Never repeat a statement or evidence sentence within the same gene.
- Do not include facts supported only by general background or prior work.
- Do not add markdown fences, commentary, descriptions, or instructions.

Paper:
{text}
"""
