"""Export an exact, versioned JSONL subset of the prepared paper dataset.

Selected source lines are copied byte-for-byte. This lets a small committed
sample reproduce an experiment even when the full prepared dataset is local.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from .data_pipeline import atomic_json, normalize_pmid, sha256_file


EXPORT_SCHEMA_VERSION = "1.0"


def _selection_pmids(path: Path) -> list[str]:
    with path.open(encoding="utf-8") as handle:
        selection = json.load(handle)
    if not isinstance(selection, list) or not selection:
        raise ValueError("Selection must be a non-empty JSON array of PMIDs or PMID.json names")

    pmids = []
    for item in selection:
        if not isinstance(item, (str, int)) or isinstance(item, bool):
            raise ValueError(f"Invalid selection entry: {item!r}")
        pmid = normalize_pmid(item)
        if not pmid:
            raise ValueError(f"Invalid selection entry: {item!r}")
        pmids.append(pmid)
    if len(pmids) != len(set(pmids)):
        raise ValueError("Selection contains duplicate PMIDs")
    return pmids


def export_subset(
    *,
    dataset: str | Path,
    selection: str | Path,
    output: str | Path,
    manifest_path: str | Path | None = None,
    overwrite: bool = False,
) -> dict:
    """Copy selected prepared records exactly and record their provenance.

    Existing differing outputs are protected unless ``overwrite`` is explicit.
    The source dataset is never used as an output target.
    """
    dataset = Path(dataset)
    selection = Path(selection)
    output = Path(output)
    manifest_path = Path(manifest_path) if manifest_path else output.with_suffix(".manifest.json")
    paths = (dataset, selection, output, manifest_path)
    if len({path.resolve() for path in paths}) != len(paths):
        raise ValueError("Dataset, selection, output, and manifest must be distinct files")

    pmids = _selection_pmids(selection)
    wanted = set(pmids)
    found: dict[str, tuple[int, bytes, dict]] = {}
    with dataset.open("rb") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid JSONL at source line {line_number}: {exc}") from exc
            if not isinstance(record, dict):
                raise ValueError(f"Source line {line_number} is not a paper object")
            pmid = normalize_pmid(record.get("pmid"))
            if pmid not in wanted:
                continue
            if not line.endswith(b"\n"):
                raise ValueError(f"Selected source line {line_number} has no final newline")
            if pmid in found:
                raise ValueError(f"Source dataset contains duplicate selected PMID {pmid}")
            source_file_pmid = normalize_pmid(record.get("source_file"))
            if source_file_pmid and source_file_pmid != pmid:
                raise ValueError(f"Source line {line_number} has mismatched PMID and source_file")
            found[pmid] = (line_number, line, record)

    missing = sorted(wanted - set(found), key=int)
    if missing:
        raise ValueError(f"Selected PMIDs missing from source dataset: {', '.join(missing)}")

    exported_lines = [found[pmid][1] for pmid in pmids]
    exported_bytes = b"".join(exported_lines)
    exported_sha256 = hashlib.sha256(exported_bytes).hexdigest()
    manifest = {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "source": {
            "dataset": str(dataset),
            "dataset_sha256": sha256_file(dataset),
            "selection": str(selection),
            "selection_sha256": sha256_file(selection),
        },
        "output": {
            "dataset": str(output),
            "dataset_sha256": exported_sha256,
            "record_count": len(pmids),
        },
        "records": [
            {
                "pmid": pmid,
                "source_line": found[pmid][0],
                "source_file": found[pmid][2].get("source_file"),
                "jsonl_line_sha256": hashlib.sha256(found[pmid][1]).hexdigest(),
                "jsonl_line_bytes": len(found[pmid][1]),
            }
            for pmid in pmids
        ],
    }

    if output.exists() and sha256_file(output) != exported_sha256 and not overwrite:
        raise FileExistsError(f"Output differs from export; use --overwrite to replace: {output}")
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding="utf-8")) != manifest and not overwrite:
        raise FileExistsError(f"Manifest differs from export; use --overwrite to replace: {manifest_path}")

    if not output.exists() or sha256_file(output) != exported_sha256:
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("wb", dir=output.parent, delete=False) as handle:
            handle.write(exported_bytes)
            temporary = Path(handle.name)
        temporary.replace(output)
    if not manifest_path.exists() or json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
        atomic_json(manifest_path, manifest)
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="data/prepared/papers.jsonl")
    parser.add_argument("--selection", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--manifest", help="Default: output stem with .manifest.json suffix")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing differing export files")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    manifest = export_subset(
        dataset=args.dataset,
        selection=args.selection,
        output=args.output,
        manifest_path=args.manifest,
        overwrite=args.overwrite,
    )
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
