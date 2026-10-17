"""Shared local-model runner for CurateBench Task 1.

Uses Ollama's local HTTP API and preserves the output layout used by the
existing GPT and Claude notebooks:

    {"model-name": [{"gene_name": ..., "properties": ...}, ...]}
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path


CATEGORIES = [
    "biological_processes",
    "molecular_functions",
    "gene_expression",
    "relevance_to_disease",
    "interactions",
    "pathways",
    "modifiers",
]


def extract_text_from_bioc_fulltext(sections):
    """Return section-labelled text in the same style as the GPT notebook."""
    return "\n\n".join(
        f"[{section.get('section_type', 'UNKNOWN')}]\n{section.get('text', '')}"
        for section in sections
        if section.get("text")
    )


def extract_titleabstract_from_bioc_fulltext(sections):
    return " ".join(
        section.get("text", "")
        for section in sections
        if section.get("section_type") in ("TITLE", "ABSTRACT")
    )


def make_prompt_a(text, genes):
    return (
        "Extract structured C. elegans gene information from the paper below.\n"
        "Focus ONLY on these genes: " + ", ".join(genes) + ".\n\n"
        "For each gene, produce one JSON object with this schema:\n"
        "  gene_name, species, properties: {\n"
        "    biological_processes, molecular_functions, interactions,\n"
        "    pathways, modifiers, gene_expression, relevance_to_disease\n"
        "  }\n"
        "Each property is an array of { statement, evidence_sentences }.\n\n"
        "Statement templates (use exactly):\n"
        "  biological_processes : '[Gene] is involved in [GO BP term]'\n"
        "                         '[Gene] acts upstream of or within [GO BP term]'\n"
        "                         '[Gene] is predicted to be involved in [GO BP term]'\n"
        "  molecular_functions  : '[Gene] enables [GO MF term]'\n"
        "                         '[Gene] contributes to [GO MF term]'\n"
        "                         '[Gene] is predicted to enable [GO MF term]'\n"
        "  gene_expression      : '[Gene] is expressed in [anatomy/tissue]'\n"
        "                         '[Gene] is located in [subcellular location]'\n"
        "  relevance_to_disease : '[Gene] is used to study [disease name]'\n"
        "  interactions         : '[Gene] interacts with [gene/protein]'\n"
        "  pathways             : '[Gene] is part of [pathway]'\n"
        "  modifiers            : '[Gene] ameliorates/exacerbates [phenotype]'\n\n"
        "Rules:\n"
        "- Use GO, DO, WBbt ontology terms where possible.\n"
        "- evidence_sentences must be VERBATIM from the paper.\n"
        "- Use [] for categories with no evidence.\n"
        "- Return a JSON array (one object per gene). No markdown fences.\n\n"
        "Paper:\n" + text
    )


def make_prompt_b(text):
    return (
        "You are a biocurator. Extract structured gene information from the paper below.\n"
        "Include ALL *C. elegans* genes that the paper reports experimental findings for.\n"
        "Do NOT restrict to a pre-defined gene list.\n\n"
        "For each gene, produce one JSON object with this schema:\n"
        "  gene_name, species, properties: {\n"
        "    biological_processes, molecular_functions, interactions,\n"
        "    pathways, modifiers, gene_expression, relevance_to_disease\n"
        "  }\n"
        "Each property is an array of { statement, evidence_sentences }.\n\n"
        "Statement templates (use exactly):\n"
        "  biological_processes : '[Gene] is involved in [GO BP term]'\n"
        "                         '[Gene] acts upstream of or within [GO BP term]'\n"
        "                         '[Gene] is predicted to be involved in [GO BP term]'\n"
        "  molecular_functions  : '[Gene] enables [GO MF term]'\n"
        "                         '[Gene] contributes to [GO MF term]'\n"
        "                         '[Gene] is predicted to enable [GO MF term]'\n"
        "  gene_expression      : '[Gene] is expressed in [anatomy/tissue]'\n"
        "                         '[Gene] is located in [subcellular location]'\n"
        "  relevance_to_disease : '[Gene] is used to study [disease name]'\n"
        "  interactions         : '[Gene] interacts with [gene/protein]'\n"
        "  pathways             : '[Gene] is part of [pathway]'\n"
        "  modifiers            : '[Gene] ameliorates/exacerbates [phenotype]'\n\n"
        "Rules:\n"
        "- Only include genes with direct experimental evidence in this paper.\n"
        "- Do NOT include genes mentioned only in background or introduction.\n"
        "- Use GO, DO, WBbt ontology terms where possible.\n"
        "- evidence_sentences must be VERBATIM from the paper.\n"
        "- Use [] for categories with no evidence.\n"
        "- Return a JSON array (one object per gene). No markdown fences.\n\n"
        "Paper:\n" + text
    )


def check_ollama(base_url="http://127.0.0.1:11434"):
    try:
        with urllib.request.urlopen(f"{base_url}/api/tags", timeout=5) as response:
            payload = json.load(response)
        return [item.get("name", "") for item in payload.get("models", [])]
    except Exception as exc:
        raise RuntimeError(
            "Ollama is not reachable. Start the Ollama app or run `ollama serve`."
        ) from exc


def call_ollama(
    prompt,
    model_name,
    *,
    base_url="http://127.0.0.1:11434",
    num_ctx=32768,
    max_output_tokens=4096,
    timeout=1800,
):
    """Call one local Ollama model deterministically and return response text."""
    body = {
        "model": model_name,
        "stream": False,
        "format": "json",
        "messages": [
            {
                "role": "system",
                "content": (
                    "You extract structured information from scientific papers. "
                    "Return only valid JSON matching the user's requested schema."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "options": {
            "temperature": 0,
            "num_ctx": num_ctx,
            "num_predict": max_output_tokens,
        },
    }
    request = urllib.request.Request(
        f"{base_url}/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Ollama HTTP {exc.code}: {details[:500]}") from exc
    return result["message"]["content"].strip()


def parse_model_response(content):
    """Parse local output and normalize it to the existing list-of-genes format."""
    if content is None:
        return None
    cleaned = content.strip()
    if cleaned.startswith("```json") and cleaned.endswith("```"):
        cleaned = cleaned[7:-3].strip()
    elif cleaned.startswith("```") and cleaned.endswith("```"):
        cleaned = cleaned[3:-3].strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("["), cleaned.rfind("]")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                return {"_raw": content, "_parse_error": True}
        else:
            return {"_raw": content, "_parse_error": True}

    # Some JSON-mode models wrap the requested array in an object.
    if isinstance(parsed, dict):
        for key in ("genes", "results", "annotations", "data"):
            if isinstance(parsed.get(key), list):
                return parsed[key]
    return parsed


class LocalBenchmark:
    def __init__(
        self,
        model_name,
        output_root,
        *,
        gt_file="data/raw/ground_truth/Alliance_Groundtruth_wb_20260125.json",
        selection_file="data/selection/Alliance_selected_papers_gold.json",
        gene_file="data/raw/downloads/alliance_curations/GENE-DESCRIPTION-JSON_WB.json",
        num_ctx=32768,
        max_output_tokens=4096,
    ):
        self.model_name = model_name
        self.output_root = Path(output_root)
        self.out_a = self.output_root / "test_A_targeted"
        self.out_b = self.output_root / "test_B_open"
        self.out_a.mkdir(parents=True, exist_ok=True)
        self.out_b.mkdir(parents=True, exist_ok=True)
        self.num_ctx = num_ctx
        self.max_output_tokens = max_output_tokens

        with open(gene_file) as handle:
            gene_data = json.load(handle)
        self.gene_set = {item["gene_name"].lower() for item in gene_data["data"]}
        self.gene_list = sorted(self.gene_set)

        with open(gt_file) as handle:
            ground_truth = json.load(handle)
        with open(selection_file) as handle:
            selected = set(json.load(handle))
        self.all_gt = {key: value for key, value in ground_truth.items() if key in selected}

    def find_genes_titleabstract(self, paper_file):
        text = extract_titleabstract_from_bioc_fulltext(
            self.all_gt[paper_file]["paper_text"]
        ).lower()
        # Word-like boundaries reduce substring matches for short gene names.
        return [
            gene for gene in self.gene_list
            if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(gene)}(?![A-Za-z0-9_-])", text)
        ]

    def find_genes_gt_fallback(self, paper_file):
        found = self.find_genes_titleabstract(paper_file)
        if found:
            return found
        genes = set()
        for category in ("bp", "cc", "mf", "expression", "disease"):
            for item in self.all_gt[paper_file].get(category, []):
                words = item.get("annotation", "").split()
                if words and words[0].lower() in self.gene_set:
                    genes.add(words[0].lower())
        return sorted(genes)

    def build_prompt(self, paper_file, test="A"):
        text = extract_text_from_bioc_fulltext(self.all_gt[paper_file]["paper_text"])
        if test.upper() == "A":
            return make_prompt_a(text, self.find_genes_gt_fallback(paper_file))
        if test.upper() == "B":
            return make_prompt_b(text)
        raise ValueError("test must be 'A' or 'B'")

    def selected_papers(self, limit=1, paper_ids=None):
        if paper_ids:
            names = [str(item) if str(item).endswith(".json") else f"{item}.json" for item in paper_ids]
            missing = [item for item in names if item not in self.all_gt]
            if missing:
                raise KeyError(f"Papers not in Gold set: {missing}")
            return names
        names = list(self.all_gt)
        return names if limit is None else names[:limit]

    def run(self, *, test="A", limit=1, paper_ids=None, overwrite=False):
        """Run sequentially; limit=1 is the safe smoke-test default."""
        output_dir = self.out_a if test.upper() == "A" else self.out_b
        papers = self.selected_papers(limit=limit, paper_ids=paper_ids)
        completed, skipped, failed = [], [], []
        started = time.time()
        for index, paper_file in enumerate(papers, start=1):
            output_path = output_dir / paper_file
            if output_path.exists() and not overwrite:
                print(f"[{index}/{len(papers)}] {paper_file}: skipped (exists)")
                skipped.append(paper_file)
                continue
            print(f"[{index}/{len(papers)}] {paper_file}: running {self.model_name} ...")
            try:
                content = call_ollama(
                    self.build_prompt(paper_file, test=test),
                    self.model_name,
                    num_ctx=self.num_ctx,
                    max_output_tokens=self.max_output_tokens,
                )
                parsed = parse_model_response(content)
                with open(output_path, "w") as handle:
                    json.dump({self.model_name: parsed}, handle, indent=2)
                completed.append(paper_file)
                print(f"  saved {output_path}")
            except Exception as exc:
                failed.append({"paper": paper_file, "error": str(exc)})
                print(f"  FAILED: {exc}")
        elapsed = time.time() - started
        return {
            "completed": completed,
            "skipped": skipped,
            "failed": failed,
            "elapsed_seconds": round(elapsed, 1),
        }

    def preview(self, paper_id=None, test="A", chars=2000):
        paper = self.selected_papers(limit=1, paper_ids=[paper_id] if paper_id else None)[0]
        prompt = self.build_prompt(paper, test=test)
        print(f"paper={paper} | test={test.upper()} | chars={len(prompt):,} | approx_tokens={len(prompt)//4:,}")
        print(prompt[:chars])
        return paper

    def summarise(self, test="A"):
        """Return a comparison-ready DataFrame matching the existing count metrics."""
        import pandas as pd

        output_dir = self.out_a if test.upper() == "A" else self.out_b
        rows = []
        for path in sorted(output_dir.glob("*.json")):
            with open(path) as handle:
                data = json.load(handle)
            response = data.get(self.model_name)
            items = response if isinstance(response, list) else [response]
            genes = set()
            counts = defaultdict(int)
            parse_error = False
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("_parse_error"):
                    parse_error = True
                    continue
                gene = item.get("gene_name", "").lower()
                if gene:
                    genes.add(gene)
                properties = item.get("properties", {})
                for category in CATEGORIES:
                    value = properties.get(category, [])
                    counts[category] += len(value) if isinstance(value, list) else 0

            gt_genes = set()
            gt = self.all_gt.get(path.name, {})
            for category in ("bp", "cc", "mf", "expression", "disease"):
                for annotation in gt.get(category, []):
                    words = annotation.get("annotation", "").split()
                    if words:
                        gt_genes.add(words[0].lower())

            row = {
                "pmid": path.stem,
                "model": self.model_name,
                "test": test.upper(),
                "parse_error": parse_error,
                "gt_gene_count": len(gt_genes),
                "gene_count": len(genes),
                "total_facts": sum(counts.values()),
                "gt_gene_coverage": len(genes & gt_genes) / max(len(gt_genes), 1),
            }
            row.update({f"{category}_count": counts[category] for category in CATEGORIES})
            rows.append(row)
        return pd.DataFrame(rows)

