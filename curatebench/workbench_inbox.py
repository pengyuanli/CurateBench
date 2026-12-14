"""Import local papers from data/inbox on an explicit library refresh."""

from __future__ import annotations

import json
import math
import os
import re
import stat
from pathlib import Path

from .workbench_curation import REVIEW_FORMAT, _import_record

INBOX = "data/inbox"
MAX_BYTES = 12 * 1024 * 1024
MAX_RECORDS = 1_000


def _unique_fields(items):
    record = {}
    for name, value in items:
        if name in record:
            raise ValueError(f"Duplicate JSON field {name[:80]!r}. Keep one value for each field.")
        record[name] = value
    return record


def _finite_number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Use finite numbers in the JSON file.")
    return number


def read_json_text(text):
    value = json.loads(text, object_pairs_hook=_unique_fields,
                       parse_constant=_finite_number, parse_float=_finite_number)
    # Reject lone surrogate escapes before any text reaches SQLite.
    json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value


def _read_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Use a regular file, not a directory or symbolic link.")
    if path.suffix.lower() not in {".txt", ".json", ".jsonl"}:
        raise ValueError("Expected a .txt, .json or .jsonl file.")
    if info.st_size > MAX_BYTES:
        raise ValueError("Each file must be at most 12 MiB.")
    # Check the opened file as well, in case a copy or rename raced the scan.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or not stat.S_ISREG(opened.st_mode):
            raise ValueError("The file changed during import. Retry after copying finishes.")
        data = stream.read(MAX_BYTES + 1)
    if len(data) != info.st_size or len(data) > MAX_BYTES:
        raise ValueError("The file changed during import. Retry after copying finishes.")
    text = data.decode("utf-8-sig")
    if not text.strip() or "\x00" in text:
        raise ValueError("Use nonempty UTF-8 text.")
    return text


def _records(path, text):
    suffix = path.suffix.lower()
    if suffix == ".txt":
        if not re.fullmatch(r"[1-9][0-9]*", path.stem):
            raise ValueError("Name the text file with its numeric PMID, for example 12345678.txt.")
        yield None, {"pmid": path.stem, "title": text.strip().splitlines()[0][:150], "text": text}
    elif suffix == ".json":
        yield None, text
    else:
        lines = text.splitlines()
        if sum(bool(line.strip()) for line in lines) > MAX_RECORDS:
            raise ValueError("Split the JSONL file into at most 1,000 papers per file.")
        for line_number, line in enumerate(lines, 1):
            if line.strip():
                yield line_number, line


def _add(payload, store, base, originals, report):
    if isinstance(payload, str):
        payload = read_json_text(payload)
    if isinstance(payload, dict) and payload.get("format") == REVIEW_FORMAT:
        raise ValueError("Open a review package through Import paper or review.")
    record = _import_record(payload)
    pmid = record["pmid"]
    original = originals.get(pmid)
    if original is None and base is not None:
        try:
            original = base(pmid)
        except KeyError:
            pass
    if original is not None:
        # Compare the original import, so human edits never cause a duplicate
        # or a reset when the unchanged input file is scanned again.
        if _import_record(original) != record:
            raise ValueError(f"PMID {pmid} already has different data. The existing paper was kept.")
        report["skipped"].append(pmid)
        return
    saved = store.import_paper(record)
    originals[pmid] = saved["record"]
    report["imported"].append(pmid)


def sync_inbox(root, store, *, base=None):
    """Import the fixed inbox without modifying source files or launching jobs.

    Existing archived papers are resolved through the server's base callback.
    A malformed JSONL row is reported separately from its valid neighbours.
    """
    report = {"folder": INBOX, "imported": [], "skipped": [], "errors": []}
    folder = Path(root).resolve() / INBOX
    if folder.parent.is_symlink() or folder.is_symlink():
        raise ValueError("Use a local data/inbox directory without symbolic links.")
    if not folder.exists():
        return report
    if not folder.is_dir():
        raise ValueError("data/inbox must be a directory.")
    originals = {record["pmid"]: record for record in store.list_papers()}
    errors = report["errors"]
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or path.name == "README.md":
            continue
        try:
            for line, payload in _records(path, _read_file(path)):
                try:
                    _add(payload, store, base, originals, report)
                except json.JSONDecodeError as exc:
                    errors.append({"file": path.name, "line": line or exc.lineno,
                                   "message": f"Invalid JSON at column {exc.colno}."})
                except (ValueError, TypeError, RecursionError) as exc:
                    errors.append({"file": path.name, "line": line, "message": str(exc)})
        except (OSError, UnicodeDecodeError):
            errors.append({"file": path.name, "line": None, "message": "Use a readable UTF-8 file."})
        except ValueError as exc:
            errors.append({"file": path.name, "line": None, "message": str(exc)})
    return report
