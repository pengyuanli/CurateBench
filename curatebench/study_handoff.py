"""Pack or restore the local data needed by the published 24-paper Task 1 study."""

import argparse
import csv
import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from .experiment import sha256_file
from .export_subset import _selection_pmids
from .publish_experiment import CALL_FILES, EVALUATION_FILES, JUDGED_FILES, PAPER_FILES

STUDY = Path("results/experiments/task1_multimodel_gold24_20261117/three-track")
DEFAULT_PACKAGE = Path("outputs/handoff/task1_gold24_20261117.zip")
INDEX = "outputs/handoff/task1_gold24_20261117.index.json"
PRIVATE_FIELDS = {"sail_response_id", "sail_batch_id", "codex_thread_id"}
PRIVATE_TEXT = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:sk-|ghp_|hf_)[A-Za-z0-9_-]{24,}"
    rb"|Bearer [A-Za-z0-9_=.-]{20,}|/Users/[^/]+/|/private/var/folders/"
)


def _clean_fields(obj):
    return {k: v for k, v in obj.items() if k not in PRIVATE_FIELDS}


def _portable(path, data):
    if path.name == "metadata.json" or path.parent.name == "metadata":
        obj = json.loads(data, object_hook=_clean_fields)
        data = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()
    if PRIVATE_TEXT.search(data) or any(f'"{k}"'.encode() in data for k in PRIVATE_FIELDS):
        raise ValueError(f"Private data detected in {path}")
    return data


def _local(path):
    if path.is_absolute() or ".." in path.parts or path.resolve() != Path.cwd() / path:
        raise ValueError(f"Expected a repository-relative file without symlinks: {path}")
    return path


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _include_run(evaluation, track, model, pin, dataset_dir, include):
    # The original eight-paper Qwen extraction ships in the repository.
    if evaluation.parts[0] == "results":
        bundled = evaluation.parent.parent / "inference" / track
        if sha256_file(bundled / "manifest.json") != pin["run_manifest_sha256"]:
            raise ValueError(f"Changed bundled run: {bundled}")
        return None
    for name in EVALUATION_FILES:
        include(evaluation / name, pin["sha256"] if name == "evaluation_state.json" else None)
    source = json.loads(include(evaluation / "evaluation_manifest.json"))["source"]
    run = Path(source["run_dir"])
    if (len(run.parts) != 5 or run.parts[:2] != ("outputs", "inference")
            or run.parts[3] != "runs" or run.name != source["run_id"]):
        raise ValueError(f"Invalid study run: {run}")
    manifest = json.loads(include(run / "manifest.json", pin["run_manifest_sha256"]))
    if manifest["run_id"] != run.name or manifest["model"]["id"] != model:
        raise ValueError(f"Incorrect extraction identity: {run}")
    for path, digest in [(source["ground_truth"], pin["ground_truth_sha256"]),
                         (manifest["data"]["dataset"], manifest["data"]["dataset_sha256"])]:
        if Path(path).parent == dataset_dir:
            include(path, digest)
        elif Path(path).parts[:2] != ("data", "samples") or sha256_file(_local(Path(path))) != digest:
            raise ValueError(f"Changed bundled dataset: {path}")
    return run


def _paper_calls(run, pmid, track, include):
    for folder, suffix in PAPER_FILES:
        include(run / folder / (pmid + suffix))
    metadata = json.loads(include(run / "metadata" / (pmid + ".json")))
    if metadata["run_id"] != run.name or str(metadata["pmid"]) != pmid:
        raise ValueError(f"Wrong paper in {run}: {pmid}")
    artifacts = {"raw_file": f"raw/{pmid}.txt", "parsed_file": f"parsed/{pmid}.json",
                 "prompt_file": f"prompts/{pmid}.txt"}
    for field, name in artifacts.items():
        if metadata.get(field) != name:
            raise ValueError(f"Unexpected {field} in {run}: {pmid}")
    if track != "A2":
        yield (run.name, pmid, 1), run / artifacts["prompt_file"], run / artifacts["raw_file"]
        return
    for call in metadata["calls"]:
        directory = run / call["call_dir"]
        if directory.parent != run / "calls" / pmid:
            raise ValueError(f"Unexpected gene call directory: {directory}")
        for name in CALL_FILES:
            include(directory / name)
        yield (run.name, pmid, call["call_index"]), directory / "prompt.txt", directory / "raw.txt"


def _collect(read):
    """Derive the transfer list from the receiver's tracked plan and archived content hashes."""
    receipt = json.loads((STUDY / "comparison_manifest.json").read_bytes())
    for name in ("run_plan.json", "call_audit.csv"):
        if sha256_file(STUDY / name) != receipt["published_tables"][name]:
            raise ValueError(f"Changed published study input: {name}")
    plan = json.loads((STUDY / "run_plan.json").read_bytes())
    expected = {}
    with (STUDY / "call_audit.csv").open(newline="", encoding="utf-8") as handle:
        audit = {(r["run_id"], r["pmid"], int(r["call_index"])): r for r in csv.DictReader(handle)}
    seen_calls = set()

    def include(path, pin=None):
        path = _local(Path(path))
        if path.parts[:2] not in {("outputs", "benchmark_inputs"), ("outputs", "evaluation"),
                                  ("outputs", "inference")}:
            raise ValueError(f"Unexpected study input: {path}")
        data = read(path)
        digest = _digest(data)
        if pin and digest != pin:
            raise ValueError(f"Archive fingerprint mismatch: {path}")
        expected[path.as_posix()] = digest
        return data

    for cohort, group in plan["cohorts"].items():
        selected = _selection_pmids(Path(group["selection"]))
        for track, aliases in group["evaluations"].items():
            for alias, folder in aliases.items():
                pin = receipt["sources"][f"{cohort}:{track}:{alias}"]
                evaluation = Path(folder)
                run = _include_run(evaluation, track, plan["models"][alias]["id"], pin,
                                   Path(plan["dataset"]).parent, include)
                if run:
                    for pmid in selected:
                        for key, prompt, raw in _paper_calls(run, pmid, track, include):
                            recorded = audit[key]
                            if (expected[prompt.as_posix()] != recorded["prompt_sha256"]
                                    or expected[raw.as_posix()] != recorded["raw_sha256"]):
                                raise ValueError(f"Changed extraction transcript: {key}")
                            seen_calls.add(key)
                review = Path(group["review_locations"][track][alias])
                include(review / "manifest.json")
                for name in JUDGED_FILES:
                    include(review / alias / track / name)
                include(review / alias / track / "decisions.jsonl", pin["decisions_sha256"])
    if any(key not in seen_calls and not (row["cohort"] == "anchor8" and row["model"] == "qwen")
           for key, row in audit.items()):
        raise ValueError("Some recorded calls are missing from the transfer")
    return expected


def pack(destination=DEFAULT_PACKAGE):
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(f"Choose a new handoff archive: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        archive = Path(temp) / "study.zip"
        with ZipFile(archive, mode="x", compression=ZIP_DEFLATED) as package:
            added = set()

            def read(path):
                data = _portable(path, path.read_bytes())
                if path not in added:
                    package.writestr(path.as_posix(), data)
                    added.add(path)
                return data

            files = _collect(read)
            package.writestr(INDEX, json.dumps(files, sort_keys=True))
        # A link publishes the finished file only if the chosen name is still available.
        destination.hardlink_to(archive)
    return len(files)


def restore(archive):
    """Preflight every path and fingerprint before writing any missing artifacts."""
    with ZipFile(archive) as package:
        entries = package.infolist()
        if len(entries) > 6000 or sum(e.file_size for e in entries) > 200 * 1024 * 1024:
            raise ValueError("Archive exceeds the frozen study size")
        names = set(package.namelist())
        if len(entries) != len(names) or INDEX not in names:
            raise ValueError("Missing index or duplicate files in the handoff archive")

        def read(path):
            content = package.read(path.as_posix())
            if _portable(path, content) != content:
                raise ValueError(f"Unexpected private metadata: {path}")
            return content

        files = _collect(read)
        if names != set(files) | {INDEX} or files != json.loads(package.read(INDEX)):
            raise ValueError("Files differ from the transfer index or frozen study inputs")
        missing = []
        for name, digest in files.items():
            path = Path(name)
            if not path.exists():
                missing.append(path)
            elif _digest(_portable(path, path.read_bytes())) != digest:
                raise FileExistsError(f"Local file differs from the study archive: {path}")
        if missing:
            Path("outputs").mkdir(exist_ok=True)
            with TemporaryDirectory(dir="outputs") as staging:
                for index, path in enumerate(missing):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    complete = Path(staging) / str(index)
                    complete.write_bytes(package.read(path.as_posix()))
                    path.hardlink_to(complete)
        return len(missing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["pack", "restore"])
    parser.add_argument("archive", nargs="?", default=DEFAULT_PACKAGE, type=Path)
    args = parser.parse_args()
    if args.action == "pack":
        count = pack(args.archive)
        print(f"Packed {count} files in {args.archive}. SHA-256 {sha256_file(args.archive)}")
    else:
        print(f"Restored {restore(args.archive)} missing study files.")


if __name__ == "__main__":
    main()
