"""Shared CurateBench Task 1 contract and prompt builder.

The contract uses the benchmark category definitions and statement templates.
Every model runner should import this module rather than keep a
provider-specific copy.
"""

from __future__ import annotations

import hashlib
import json


PROMPT_VERSION = "task1-professor-contract-v1.1"
PROMPT_VERSION_V12 = "task1-contract-v1.2"
PROMPT_VERSIONS = (PROMPT_VERSION, PROMPT_VERSION_V12)

V12_TRAILING_REMINDER = (
    "Task reminder (not part of the paper):\n"
    "{scope}\n"
    "Return only a compact JSON array with the seven required properties for each output gene. "
    "Include only claims directly supported by this paper's experiments and mapped to "
    "the appropriate ontology category; do not turn protein identity or a general "
    "description into a GO term or pathway. Keep one relation per gene-term claim, "
    "use verbatim evidence, and leave unsupported categories empty."
)

CATEGORIES = (
    "biological_processes",
    "molecular_functions",
    "interactions",
    "pathways",
    "modifiers",
    "gene_expression",
    "relevance_to_disease",
)

FACT_SCHEMA = {
    "statement": "<statement following an allowed category template>",
    "evidence_sentences": ["<strongest verbatim supporting sentence>"],
}

OUTPUT_SCHEMA = {
    "gene_name": "<C. elegans gene name>",
    "species": "Caenorhabditis elegans",
    "properties": {category: [] for category in CATEGORIES},
}

CATEGORY_CONTRACT = {
    "biological_processes": {
        "ontology": "Gene Ontology Biological Process",
        "description": "Biological processes or programs in which the gene is involved.",
        "templates": (
            "[Gene] is involved in the [GO Biological Process term]",
            "[Gene] acts upstream of or within [GO Biological Process term]",
            "[Gene] is predicted to be involved in [GO Biological Process term]",
        ),
    },
    "molecular_functions": {
        "ontology": "Gene Ontology Molecular Function",
        "description": "Molecular-level activities enabled by the gene product.",
        "templates": (
            "[Gene] enables the [GO Molecular Function term]",
            "[Gene] contributes to [GO Molecular Function term]",
            "[Gene] is predicted to enable [GO Molecular Function term]",
            "[Gene] is predicted to contribute to [GO Molecular Function term]",
        ),
    },
    "interactions": {
        "ontology": "gene or protein names",
        "description": (
            "Direct physical association with another gene product. RNA, DNA, siRNA, "
            "transcripts, tissues, and processes are not gene/protein interaction partners."
        ),
        "templates": (
            "[Gene] interacts with [Gene/Protein]",
            "[Gene] is predicted to interact with [Gene/Protein]",
        ),
    },
    "pathways": {
        "ontology": "recognized biological pathway names; use GO terms where applicable",
        "description": (
            "Named genetic or molecular pathways of which the gene is a component; do not "
            "turn every biological process into a pathway."
        ),
        "templates": (
            "[Gene] is part of [biological pathway]",
            "[Gene] predicted to be part of [biological pathway]",
        ),
    },
    "modifiers": {
        "ontology": "WormBase Phenotype Ontology where applicable",
        "description": "Genetic or chemical modifiers of disease phenotypes.",
        "templates": (
            "[Modifier] ameliorates the [disease phenotype]",
            "[Modifier] exacerbates the [disease phenotype]",
        ),
    },
    "gene_expression": {
        "ontology": "WormBase Anatomy Ontology for tissues; GO Cellular Component for subcellular locations",
        "description": "Tissue expression and subcellular localization.",
        "templates": (
            "[Gene] is expressed in [tissue]",
            "[Gene] is predicted to be expressed in [tissue]",
            "[Gene] is located in [subcellular location]",
            "[Gene] predicted to be located in [subcellular location]",
        ),
    },
    "relevance_to_disease": {
        "ontology": "Disease Ontology",
        "description": "Diseases for which the gene is directly used as an experimental model.",
        "templates": (
            "[Gene] is used to study [Disease Ontology term]",
        ),
    },
}

SYSTEM_PROMPT = (
    "You are a biomedical curator extracting structured C. elegans gene facts. "
    "Follow the supplied ontology and statement-template contract exactly. "
    "Return only valid JSON and never invent evidence sentences."
)


def prompt_contract_payload(prompt_version: str = PROMPT_VERSION) -> dict:
    """Return the versioned, model-independent Task 1 contract."""
    if prompt_version not in PROMPT_VERSIONS:
        raise ValueError(f"Unsupported prompt version: {prompt_version}")
    payload = {
        "prompt_version": prompt_version,
        "system_prompt": SYSTEM_PROMPT,
        "categories": CATEGORY_CONTRACT,
        "output_schema": OUTPUT_SCHEMA,
        "fact_schema": FACT_SCHEMA,
    }
    if prompt_version == PROMPT_VERSION_V12:
        payload["trailing_reminder_template"] = V12_TRAILING_REMINDER
    return payload


def prompt_contract_sha256(prompt_version: str = PROMPT_VERSION) -> str:
    encoded = json.dumps(
        prompt_contract_payload(prompt_version), ensure_ascii=False, sort_keys=True
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def select_sections(sections: list[dict], mode: str = "full") -> list[dict]:
    """Select the paper sections visible to both the model and validator."""
    if mode == "full":
        return sections
    if mode == "results_methods":
        allowed = {"TITLE", "ABSTRACT", "RESULT", "RESULTS", "METHOD", "METHODS", "FIG", "FIGURE"}
        return [section for section in sections if section.get("section_type") in allowed]
    if mode == "results_only":
        return [
            section for section in sections
            if str(section.get("section_type") or "").upper() in {"TITLE", "ABSTRACT"}
            or str(section.get("section_type") or "").upper().startswith(("RESULT", "FIG"))
        ]
    raise ValueError(f"Unsupported section mode: {mode}")


def sections_to_text(sections: list[dict], mode: str = "full") -> str:
    sections = select_sections(sections, mode)
    return "\n\n".join(
        f"[{section.get('section_type', 'UNKNOWN')}]\n{section.get('text', '')}"
        for section in sections
        if section.get("text")
    )


def _contract_text() -> str:
    blocks = []
    for category in CATEGORIES:
        spec = CATEGORY_CONTRACT[category]
        templates = "\n".join(f"  - {template}" for template in spec["templates"])
        blocks.append(
            f"{category}\n"
            f"Description: {spec['description']}\n"
            f"Terminology: {spec['ontology']}\n"
            f"Allowed statement templates (use exactly):\n{templates}"
        )
    return "\n\n".join(blocks)


def build_task1_prompt(
    record: dict,
    *,
    test: str = "A",
    section_mode: str = "full",
    prompt_version: str = PROMPT_VERSION,
) -> str:
    if prompt_version not in PROMPT_VERSIONS:
        raise ValueError(f"Unsupported prompt version: {prompt_version}")
    test = test.upper()
    if test not in {"A", "B"}:
        raise ValueError("test must be A (targeted) or B (open)")
    text = sections_to_text(record["sections"], section_mode)
    if test == "A":
        genes = record.get("target_genes") or []
        scope = (
            "Focus only on these C. elegans genes: " + ", ".join(genes) + ". "
            "Return one object for every listed gene and copy each gene_name exactly."
        )
    else:
        scope = (
            "Identify all C. elegans genes for which this paper reports direct experimental findings. "
            "Ignore genes mentioned only as background or prior work."
        )

    schema = json.dumps([OUTPUT_SCHEMA], ensure_ascii=False, indent=2)
    prompt = f"""CurateBench Task 1: Ontology-Aligned Gene Fact Extraction
Prompt version: {prompt_version}

Extract structured information from the experimental results of the paper below.
{scope}

Category definitions and required statement templates:
{_contract_text()}

Return a JSON array with one object per gene using this structure:
{schema}

Each non-empty property array contains objects with this structure:
{json.dumps(FACT_SCHEMA, ensure_ascii=False, indent=2)}

Rules:
- Include all seven properties for every gene; use [] when no supported fact is available.
- Use actual GO, Disease Ontology, and WormBase Anatomy Ontology terms where required.
- Extract only claims directly about the requested gene and supported by this paper's experimental results.
- Use a predicted template only when the paper explicitly labels the claim as a prediction or author suggestion; uncertainty is not by itself a prediction.
- A fact is one distinct normalized gene-relation-term assertion. Merge paraphrases and synonymous terms instead of listing both.
- Choose only the single best-supported relation for a gene-term pair. Never emit parallel enables/contributes or direct/predicted variants for the same claim.
- Put each fact in only its most appropriate category. RNA or transcript binding is not a gene/protein interaction unless a gene or protein partner is explicitly identified.
- For relevance_to_disease, ignore predictions and author suggestions without direct evidence.
- evidence_sentences must contain the minimum evidence needed: normally exactly one strongest verbatim sentence, and never more than two.
- Do not treat general background or cited prior work as a result of this paper.
- Do not repeat the same statement or evidence sentence for a gene.
- When evidence or ontology mapping is uncertain, leave the category empty rather than speculate.
- Return compact JSON. Do not output description, instructions, ontology commentary, markdown fences, or prose outside the JSON array.

Paper:
{text}
"""
    if prompt_version == PROMPT_VERSION_V12:
        prompt += "\n" + V12_TRAILING_REMINDER.format(scope=scope) + "\n"
    return prompt


def build_task1_single_gene_prompt(
    record: dict,
    gene: str,
    *,
    section_mode: str = "full",
    prompt_version: str = PROMPT_VERSION,
) -> str:
    """Build the targeted Task 1 prompt for exactly one labelled gene.

    This is deliberately a thin projection onto the existing Test A contract:
    ontology rules, output schema, paper text, and prompt version are unchanged.
    Only the target-list cardinality differs from the all-genes baseline.
    """
    targets = record.get("target_genes") or []
    if gene not in targets:
        raise ValueError(f"Single-gene target {gene!r} is not in record target_genes")
    projected = {**record, "target_genes": [gene]}
    return build_task1_prompt(
        projected, test="A", section_mode=section_mode, prompt_version=prompt_version
    )
