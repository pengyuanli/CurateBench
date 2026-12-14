"""Serve the local, paper-level CurateBench research workbench."""

import argparse
import json
import logging
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from curatebench.experiment import atomic_json, atomic_text, sha256_file
from curatebench.workbench_curation import ConflictError, CurationStore, report_markdown
from curatebench.workbench_data import WorkbenchData, comparison_row
from curatebench.workbench_inbox import read_json_text, sync_inbox
from curatebench.workbench_jobs import WorkbenchJobs, model_options
from curatebench_evaluation import SCORED_TASK1_CATEGORIES

ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).with_name("workbench_static")
ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/studies.js": ("studies.js", "text/javascript"),
          "/app.js": ("app.js", "text/javascript")}


def _request_json(body):
    try:
        return read_json_text(body.decode("utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON at line {exc.lineno}, column {exc.colno}. "
                         "Use one paper or review per upload. For multiple papers use data/inbox/.") from None
    except UnicodeError:
        raise ValueError("Save the input as UTF-8 text and try again.") from None
    except RecursionError:
        raise ValueError("The JSON file contains too many nested objects.") from None


class Workbench:
    def __init__(self, root=ROOT, state_dir=None):
        self.root = Path(root)
        state = Path(state_dir) if state_dir else self.root / "outputs/workbench"
        self.store = CurationStore(state / "curation.sqlite3")
        self.data = WorkbenchData(self.root, jobs_dir=state / "jobs")
        self.jobs = WorkbenchJobs(self.root, jobs_dir=state / "jobs")
        self.lock = threading.RLock()

    def catalog(self, *, refresh=True):
        with self.lock:
            if refresh:
                self.data.refresh()
            catalog = self.data.catalog()
            papers = list(catalog["papers"])
            warnings = list(catalog["warnings"])
            by_id = {p["pmid"]: p for p in papers}
            for record in self.store.list_papers():
                pmid = record["pmid"]
                item = by_id.get(pmid)
                if item is None:
                    papers.append({"pmid": pmid, "title": record["title"], "runs": [], "run_count": 0})
                    continue
                # Preserve the local paper if a separately prepared dataset reused its PMID.
                compatible = [run for run in item["runs"]
                              if self.data.record(pmid, run["id"])["sections"] == record["sections"]]
                if len(compatible) != len(item["runs"]):
                    warnings.append(f"Skipped results for PMID {pmid} with different article text.")
                    item.update(runs=compatible, run_count=len(compatible), title=record["title"])
            self.store.add_received_runs(papers)
            return {**catalog, "papers": papers, "warnings": warnings, "job_options": model_options(self.root), "can_sync": True,
                    "categories": SCORED_TASK1_CATEGORIES}

    def sync(self):
        with self.lock:
            new_runs = self.data.refresh()
            report = sync_inbox(self.root, self.store, base=self.base)
            return {**report, "new_runs": new_runs, "catalog": self.catalog(refresh=False)}

    def base(self, pmid):
        if not isinstance(pmid, str) or not pmid.isascii() or not pmid.isdigit():
            raise ValueError("Select a numeric PMID")
        # Imported papers retain their original identity when later evaluations create new snapshots.
        try:
            self.store.paper(pmid)
            return None
        except KeyError:
            with self.lock:
                return self.data.base_record(pmid)

    def selection(self, params):
        pmid = params.get("pmid", "")
        view = self.store.paper(pmid, self.base(pmid))
        run = params.get("run")
        if run and not isinstance(run, str):
            raise ValueError("Choose a saved run")
        if run and run.startswith("received-"):
            return view, self.store.received_detail(pmid, run)
        with self.lock:
            detail = self.data.detail(pmid, run) if run else None
        if detail and detail["paper"]["sections"] != view["record"]["sections"]:
            raise ConflictError("This result uses different article text for the same PMID. "
                                "Check the selected dataset before reviewing.")
        return view, detail

    def export_inputs(self, pmids, directory):
        """Freeze selected papers and current annotations for the batch notebooks."""
        if not isinstance(pmids, (list, tuple)) or not pmids:
            raise ValueError("Choose at least one PMID from the workbench.")
        ids = [str(pmid) for pmid in pmids]
        if len(ids) != len(set(ids)):
            raise ValueError("Select each PMID only once.")
        views = [self.selection({"pmid": pmid})[0] for pmid in ids]
        dest = self.root / directory
        if dest.exists():
            raise FileExistsError(f"Choose a new directory to preserve the existing inputs: {dest}")
        dest.mkdir(parents=True)
        dataset, selection = dest / "papers.jsonl", dest / "selection.json"
        atomic_text(dataset, "".join(json.dumps(v["record"], ensure_ascii=False) + "\n" for v in views))
        atomic_json(selection, ids)
        manifest = {
            "dataset_sha256": sha256_file(dataset), "selection_sha256": sha256_file(selection),
            "papers": [{key: view[key] for key in ("pmid", "revision", "annotation_status", "paper_sha256")}
                       for view in views],
        }
        atomic_json(dest / "manifest.json", manifest)
        return manifest

    def original_review(self, view, detail):
        """Look up local verdicts on the same archived predictions as a returned review."""
        if not detail or not detail.get("received"):
            return None
        with self.lock:
            for candidate in self.data.runs(view["pmid"]):
                if (candidate["run_id"] != detail["received"]["source_run_id"]
                        or candidate["model"] != detail["model"] or candidate["track"] != detail["track"]):
                    continue
                try:
                    original = self.data.detail(view["pmid"], candidate["id"])
                except (KeyError, ValueError, OSError):
                    continue
                if original["fingerprint"] == detail["fingerprint"]:
                    return self.store.human_review(view, original)
        return None

    def comparison(self, params):
        """Load this paper's system scores without returning every raw article."""
        pmid, run_id = params.get("pmid"), params.get("run")
        with self.lock:
            view, selected = self.selection(params)
            if selected is None:
                raise ValueError("Choose a result to compare.")
            self.check_view(params, view)
            if selected["fingerprint"] != params.get("fingerprint"):
                raise ConflictError("This result has changed. Reload before comparing scores.")
            scope = comparison_row(selected)["scope_sha256"]
            paper = {"pmid": pmid, "runs": self.data.runs(pmid)}
            self.store.add_received_runs([paper])
            rows = []
            skipped = {"different": 0, "incomplete": 0, "unavailable": 0}
            for run in paper["runs"]:
                try:
                    if run["id"] == run_id:
                        detail = selected
                    elif run.get("received"):
                        detail = self.store.received_detail(pmid, run["id"])
                    else:
                        detail = self.data.detail(pmid, run["id"])
                    row = comparison_row(detail)
                except (KeyError, ValueError, TypeError, OSError, IndexError, AttributeError):
                    skipped["unavailable"] += 1
                    continue
                if row["scope_sha256"] != scope:
                    skipped["different"] += 1
                    continue
                stage = row["score_stage"]
                if stage == "deterministic_pre_judge":
                    row["mode"] = "exact"
                elif stage in ("judge_adjusted_complete", "no_candidates_for_review") and not row["fact_review"]["remaining"]:
                    row["mode"] = "reviewed"
                else:
                    skipped["incomplete"] += 1
                    continue
                if row["metrics"]["TP"] is None or not detail.get("paper_available"):
                    skipped["incomplete"] += 1
                    continue
                rows.append(row)
            return {"rows": rows, "skipped": skipped}

    def get(self, path, params):
        if path == "/api/catalog":
            return self.catalog()
        if path == "/api/studies":
            from curatebench.workbench_reports import reports
            return reports(self.root)
        if path == "/api/jobs":
            return self.jobs.get(params["id"]) if "id" in params else self.jobs.list()
        if path == "/api/comparison":
            return self.comparison(params)
        if path == "/api/annotation-history":
            pmid = params.get("pmid", "")
            revision = str(params.get("revision", ""))
            if not revision.isascii() or not revision.isdigit():
                raise ValueError("Choose a nonnegative annotation revision.")
            active, preview = self.store.annotation_history(pmid, self.base(pmid), revision=int(revision))
            self.check_view(params, active)
            return preview
        if path == "/api/paper":
            view, detail = self.selection(params)
            human = self.store.human_review(view, detail) if detail else None
            return {"view": view, "detail": detail, "human": human,
                    "original_review": self.original_review(view, detail)}
        raise KeyError("Unknown endpoint")

    @staticmethod
    def check_view(payload, view):
        if payload.get("paper_sha256") != view["paper_sha256"]:
            raise ConflictError("This paper has a newer annotation revision. Reload to see the latest changes.")

    def post(self, path, payload):
        if path == "/api/sync":
            if payload != {}:
                raise ValueError("Sync uses the project's data/inbox folder.")
            return self.sync()
        if path == "/api/papers":
            with self.lock:
                known = {p["pmid"] for p in self.catalog()["papers"]}
                if isinstance(payload, dict) and payload.get("format") == "curatebench.paper-review.v1":
                    return self.store.import_review(payload, base=self.base)
                view = self.store.import_paper(payload, existing_pmid=known.__contains__)
                return {"pmid": view["pmid"]}
        if not isinstance(payload, dict):
            raise ValueError("Expected an object")
        if path == "/api/annotations":
            pmid = payload.get("pmid", "")
            base = self.base(pmid)
            view = self.store.paper(pmid, base)
            self.check_view(payload, view)
            return self.store.save_annotations(pmid, base, facts=payload.get("facts"),
                                               annotation_status=payload.get("annotation_status"),
                                               expected_revision=payload.get("expected_revision"))
        if path in {"/api/decisions", "/api/jobs"}:
            view, detail = self.selection(payload)
            self.check_view(payload, view)
            if path == "/api/decisions":
                if not detail:
                    raise ValueError("Select an evaluated run")
                review = self.store.human_review(view, detail)
                if payload.get("scope_id") != review["scope_id"]:
                    raise ConflictError("This review has changed. Reload before saving.")
                return self.store.save_verdict(view, detail, prediction_id=payload.get("prediction_id"),
                                               ground_truth_id=payload.get("ground_truth_id"),
                                               verdict=payload.get("verdict"), reason=payload.get("reason", ""),
                                               expected_version=payload.get("expected_version"))
            action = payload.get("action")
            if action == "extract" or payload.get("semantic") is True:
                if not isinstance(payload.get("connection_revision"), str):
                    raise ValueError("Reload the page to select a configured model.")
                if {"backend", "base_url", "api_key", "judge_model"}.intersection(payload):
                    raise ValueError("Model connections must be configured locally.")
            source = None
            if action == "evaluate":
                source = (detail or {}).get("sources", {}).get("run_dir")
                if not source:
                    raise ValueError("Choose a run with saved extraction artifacts")
                source = self.root / source
            return self.jobs.start(view["record"], action=action, track=payload.get("track"),
                                   connection_revision=payload.get("connection_revision"), model=payload.get("model"),
                                   max_completion_tokens=payload.get("max_completion_tokens"),
                                   semantic=payload.get("semantic") is True,
                                   confirm_live=payload.get("confirm_live") is True, run_dir=source,
                                   annotation_revision=view["revision"], annotation_base_sha256=view["base_sha256"])
        raise KeyError("Unknown endpoint")


class Handler(BaseHTTPRequestHandler):
    server_version = "CurateBench"
    sys_version = ""

    def handle_request(self, write=False):
        try:
            port = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if self.headers.get("Host") not in hosts:
                return self.respond(403, {"error": "Use the local workbench address"})
            url = urlsplit(self.path)
            path = url.path
            params = {k: v[-1] for k, v in parse_qs(url.query).items()}
            app = self.server.app
            if write:
                if self.headers.get("Origin") not in {None, *(f"http://{host}" for host in hosts)}:
                    return self.respond(403, {"error": "Cross-origin requests are disabled"})
                if self.headers.get_content_type() != "application/json":
                    return self.respond(415, {"error": "Use application/json"})
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 12 * 1024 * 1024:
                    return self.respond(413, {"error": "Use one paper up to 12 MiB"})
                payload = _request_json(self.rfile.read(size))
                result = app.post(path, payload)
                return self.respond(202 if path == "/api/jobs" else 200, result)
            if path in ASSETS:
                filename, mime = ASSETS[path]
                return self.respond(200, (STATIC / filename).read_bytes(), mime)
            if path == "/api/export":
                view, detail = app.selection(params)
                form = params.get("format", "md")
                if form not in ("json", "md"):
                    raise ValueError("Select Markdown or JSON")
                if "paper_sha256" in params:
                    app.check_view(params, view)
                snapshot = app.store.export(view, detail, reviewer=params.get("reviewer", ""), for_sharing=True)
                if "version" in params and detail and str(snapshot["human_review"]["version"]) != params["version"]:
                    raise ConflictError("The human review changed. Reload before exporting.")
                body = snapshot if form == "json" else report_markdown(snapshot).encode()
                track = detail["track"] if detail else "annotation"
                suffix = f'-{detail["fingerprint"][:8]}' if detail else ""
                filename = f'CurateBench-{view["pmid"]}-{track}{suffix}-r{view["revision"]}.{form}'
                return self.respond(200, body, "application/json" if form == "json" else "text/markdown", filename)
            self.respond(200, app.get(path, params))
        except ConflictError as exc:
            self.respond(409, {"error": str(exc)})
        except (KeyError, FileNotFoundError):
            self.respond(404, {"error": "This paper, run, or artifact is unavailable"})
        except (ValueError, TypeError) as exc:
            self.respond(400, {"error": str(exc)})
        except (ConnectionResetError, BrokenPipeError):
            pass
        except Exception:
            logging.exception("Workbench request failed")
            self.respond(500, {"error": "The workbench could not read this selection. See the server terminal."})

    def respond(self, status, value, mime="application/json", filename=None):
        data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request(write=True)

    def log_request(self, code="-", size="-"):
        if isinstance(code, int) and code >= HTTPStatus.BAD_REQUEST:
            logging.warning("Workbench HTTP %s %s", code, urlsplit(self.path).path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--state-dir", type=Path, help="Directory for local annotations, verdicts and job receipts")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.app = Workbench(state_dir=args.state_dir)
        print(f"CurateBench workbench: http://127.0.0.1:{server.server_address[1]}  (Ctrl-C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
