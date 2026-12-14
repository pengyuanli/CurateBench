"""Bounded SAIL transport for one study. The ledger never stores the API key or prompts."""

from __future__ import annotations

import json
import math
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from .experiment import append_jsonl, atomic_json, utc_now
from .review_provenance import canonical_sha256
from .sail_inference import BASE_URL

# USD per million uncached input and output tokens, 2026-12-14.
# https://docs.sailresearch.com/pricing . Only the Qwen batch uses Flex.
RATES = {
    "zai-org/GLM-5.3-Flash": (0.11, 0.50),
    "zai-org/GLM-5.3": (0.98, 3.08),
    "deepseek-ai/DeepSeek-V4.1-Flash-1017": (0.09, 0.30),
    "deepseek-ai/DeepSeek-V4-Flash-0731": (0.09, 0.18),
    "moonshotai/Kimi-K3.1-Pro": (1.50, 10.00),
    "moonshotai/Kimi-K3": (1.50, 10.00),
    "google/gemma-4-31B-it": (0.40, 0.60),
    "nvidia/Gemma-4-31B-IT-NVFP4": (0.14, 0.40),
    "thinkingmachines/Inkling-2-Mini": (0.08, 0.30),
    "Qwen/Qwen3.6-35B-A3B": (0.05, 0.40),
}
MAX_USD = 450
RESERVE_USD = 30
FACTOR = 1.25  # headroom for surcharges and pricing drift
USAGE = "https://api.sailresearch.com/v2/usage/summary?range=1h"
# Chat replies can use the provider slug instead of the model catalog ID.
# Keep this list explicit so a change to another checkpoint pauses the study.
REPLY_IDS = {"deepseek-ai/DeepSeek-V4-Flash-0731": "deepseek/deepseek-v4-flash-0731"}


class Pause(RuntimeError):
    """Stop submitting requests and leave existing work on disk."""


class _Timeout(Pause):
    """The result of a submitted request is uncertain."""


class _NotFound(Pause):
    """A 404 identifies an expired reply only when replaying the same request."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(key, url, payload=None, identity=None, *, before_retry=None, send_until=None):
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = Request(url, data=body, headers={"Content-Type": "application/json"})
    req.add_unredirected_header("Authorization", "Bearer " + key)
    if identity:
        req.add_header("Idempotency-Key", identity)
    # No new paid attempts after the cutoff. Limit socket waits and account
    # lookups during the remaining 15 minutes reserved for draining.
    def remaining():
        stop = send_until if body else send_until + 900
        return stop - time.time()

    for attempt in range(4):
        if attempt and before_retry is not None:
            before_retry()
        timeout = 900 if body else 30
        if send_until is not None:
            left = remaining()
            if left <= 0:
                raise Pause("Study time limit reached")
            timeout = min(480 if body else 30, left + (900 if body else 0))
        try:
            with build_opener(_NoRedirect).open(req, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            try:
                code = json.loads(exc.read(8192))["error"]["code"]
            except (KeyError, TypeError, ValueError):
                code = None
            refused = exc.code == 429 or (exc.code == 503 and code == "model_capacity_unavailable")
            # A replay may arrive while the provider is still generating.
            if exc.code == 409 and identity:
                refused = True
            delay = (exc.headers or {}).get("Retry-After", "0")
            exc.close()
            if attempt < 3 and (refused or (not body and exc.code >= 500)) and delay.isdigit() and int(delay) <= 120:
                wait = max(int(delay), 5 * 2**attempt)
                if send_until is not None and wait >= remaining():
                    raise Pause("Study time limit reached during backoff") from None
                time.sleep(wait)
                continue
            failure = _NotFound if body and exc.code == 404 else Pause
            raise failure(f"SAIL HTTP {exc.code}, inspect the stopped stage before resuming") from None
        except (OSError, ValueError) as exc:
            if not body and attempt < 2:
                wait = 3 * (attempt + 1)
                if send_until is not None and wait >= remaining():
                    raise Pause("Study time limit reached during backoff") from None
                time.sleep(wait)
                continue
            failure = _Timeout if body and isinstance(getattr(exc, "reason", exc), TimeoutError) else Pause
            raise failure(f"SAIL {type(exc).__name__}, check submission status before resuming") from None


def estimate(model, inputs, outputs):
    if type(inputs) is not int or type(outputs) is not int or inputs <= 0 or outputs < 0:
        raise Pause("Missing or invalid usage counts")
    a, b = RATES[model]
    return (a * inputs + b * outputs) / 1e6


def _batch_ids(items):
    if not isinstance(items, list) or not items:
        raise Pause("Missing SAIL batch items")
    ids = [item.get("custom_id") if isinstance(item, dict) else None for item in items]
    if any(not isinstance(i, str) or not i.strip() for i in ids) or len(set(ids)) != len(ids):
        raise Pause("Missing or duplicate SAIL batch item IDs")
    return canonical_sha256(sorted(ids))


def reservation(path, payload):
    if path == "chat/completions":
        rows = [payload]
    elif path == "batches" and payload.get("endpoint") == "/v1/responses":
        _batch_ids(payload.get("requests"))
        rows = [item["params"] for item in payload["requests"]]
    else:
        raise Pause("Unrecognized paid endpoint")
    model = rows[0]["model"]
    flex = path == "batches"
    if model not in RATES or flex != (model == "Qwen/Qwen3.6-35B-A3B"):
        raise Pause("No matching rate for the requested model and tier")
    total = 0
    for row in rows:
        cap = row["max_output_tokens" if flex else "max_completion_tokens"]
        if row["model"] != model or type(cap) is not int or not 1 <= cap <= 8192:
            raise Pause("Unexpected model or completion cap")
        if (not flex and row.get("service_tier") != "asap") or row.get("n", 1) != 1:
            raise Pause("Unexpected service tier or output count")
        # One token per UTF-8 byte plus chat overhead. Settle from actual
        # token counts after the call, ignoring prompt-cache discounts.
        size = sum(len(m["content"].encode()) for m in row["input" if flex else "messages"])
        total += estimate(model, size + 2048, cap)
    return model, len(rows), total


class Budget:
    """One locked runner at a time. Keep reservations for unresolved submissions."""

    def __init__(self, folder, key, limit, *, send=fetch, retry_chat=False, send_until=None):
        if not key or not 0 < limit <= MAX_USD:
            raise ValueError("Missing key or invalid spend limit")
        if send_until is not None and (type(send_until) not in (int, float) or not math.isfinite(send_until)):
            raise ValueError("Expected an absolute Unix time for send_until")
        self.retry_chat, self.send_until = retry_chat, send_until
        self.recoveries = 0
        self.key, self.limit, self.send = key, limit, send
        self.folder = Path(folder)
        self.folder.mkdir(exist_ok=True, parents=True)
        self.lock = threading.RLock()
        self.stopped = threading.Event()
        self.first_pause = None
        self.db = sqlite3.connect(self.folder / "usage.sqlite3", check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS calls (
            id TEXT PRIMARY KEY, started TEXT, model TEXT, count INTEGER, usd REAL,
            status TEXT, batch TEXT, purpose TEXT, inputs INTEGER, outputs INTEGER)""")
        # Keep the original calls table readable by earlier study runners.
        self.db.execute("""CREATE TABLE IF NOT EXISTS flex_bindings (
            id TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL, ids_sha256 TEXT NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS account_guard (
            id INTEGER PRIMARY KEY, peak_drop_usd REAL NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS chat_bindings (
            id TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS chat_replacements (
            original TEXT PRIMARY KEY, replacement TEXT UNIQUE NOT NULL)""")
        self.resume = {}
        for ident, started, digest in self.db.execute("""SELECT id,started,payload_sha256 FROM calls
                JOIN chat_bindings USING(id) WHERE status='held'"""):
            self.resume.setdefault(digest, []).append((ident, started))
        self.last = None
        self.balance = None
        try:
            self.refresh()
        except BaseException:
            self.db.close()
            raise

    def _send(self, url, payload=None, identity=None):
        if payload is not None:
            self._check_stop()
        if self.send is fetch:
            return fetch(self.key, url, payload, identity,
                         before_retry=self._retry_paid if payload is not None else self._check_stop,
                         send_until=self.send_until)
        if payload is None:
            return self.send(self.key, url)
        return self.send(self.key, url, payload, identity)

    def refresh(self):
        with self.lock:
            self._refresh()

    def _refresh(self):
        info = self._send(USAGE)
        cents = info.get("balance")
        if (info.get("available") is not True or info.get("balance_unavailable") is not False
                or type(cents) not in (float, int) or not math.isfinite(cents)):
            raise Pause("SAIL balance unavailable")
        self.balance = cents / 100
        path = self.folder / "opening.json"
        if not path.exists():
            if self.db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]:
                raise Pause("Missing opening balance")
            atomic_json(path, {"balance_usd": self.balance, "at": utc_now(), "rates": RATES})
        opening = json.loads(path.read_text())
        if opening["rates"] != {k: list(v) for k, v in RATES.items()}:
            raise Pause("Rates changed since study start")
        self.opening = opening["balance_usd"]
        drop = max(0, self.opening - self.balance)
        # Recover the last observation when upgrading an existing study.
        previous = self.folder / "usage.json"
        if self.last is None and previous.is_file():
            last = json.loads(previous.read_text())
            drop = max(drop, self.opening - last["balance_last_seen_usd"], last.get("peak_drop_usd", 0))
        with self.db:
            self.db.execute("""INSERT INTO account_guard VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET peak_drop_usd=MAX(peak_drop_usd, excluded.peak_drop_usd)""",
                (drop,))
        self.peak_drop = self.db.execute("SELECT peak_drop_usd FROM account_guard WHERE id=1").fetchone()[0]
        self.last = time.monotonic()
        self.report()

    def report(self):
        with self.lock:
            rows = self.db.execute("SELECT status, SUM(count), SUM(usd) FROM calls GROUP BY status")
            amounts = {status: (n, total) for status, n, total in rows}
            n, used = amounts.get("done", (0, 0))
            outstanding, pending = amounts.get("held", (0, 0))
            # A confirmed expired response has no recoverable usage. Keep
            # its original ceiling without treating it as an active request.
            expired, allowance = amounts.get("expired", (0, 0))
            reserved = max((used + allowance) * FACTOR, self.peak_drop) + pending * FACTOR
            available = min(self.limit, self.opening - RESERVE_USD) - reserved
            data = dict(as_of=utc_now(), opening_usd=self.opening, balance_last_seen_usd=self.balance,
                        peak_drop_usd=round(self.peak_drop, 6),
                        completed_calls=n, reserved_calls=outstanding, list_cost_usd=round(used, 6),
                        expired_calls=expired, expired_allowance_usd=round(allowance, 6),
                        held_usd=round(pending, 6), cap_usd=self.limit, remaining_guard_usd=round(available, 6))
            atomic_json(self.folder / "usage.json", data)
            return available

    def _check_stop(self):
        if self.stopped.is_set() or (self.folder / "STOP").exists():
            raise Pause("Stop requested")
        if self.send_until is not None and time.time() >= self.send_until:
            raise Pause("Study time limit reached")
        if shutil.disk_usage(self.folder).free < 5 * 1024**3:
            raise Pause("Less than 5 GiB free")

    def check(self):
        with self.lock:
            self._check_stop()
            if time.monotonic() - self.last >= 60:
                self.refresh()
                self._check_stop()

    def _retry_paid(self):
        with self.lock:
            self.check()
            # This request already has a hold. Do not charge it twice.
            if self.report() < 0:
                raise Pause("Study limit or account reserve reached during backoff")

    def _reserve(self, path, payload, identity, purpose, *, replacing=None):
        model, count, usd = reservation(path, payload)
        with self.lock, self.db:
            self.check()
            existing = self.db.execute("""SELECT calls.batch, flex_bindings.payload_sha256
                FROM calls LEFT JOIN flex_bindings USING(id) WHERE calls.id=?""", (identity,)).fetchone()
            if existing:
                batch, digest = existing
                if path != "batches" or digest != canonical_sha256(payload):
                    raise Pause("Cannot reuse a submission ID with a changed or unverified payload")
                if not batch:
                    raise Pause("Unresolved Flex submission. Reconcile the existing hold before resuming.")
                return batch
            if self.report() < usd * FACTOR:
                raise Pause("Study limit or account reserve reached")
            self.db.execute("INSERT INTO calls VALUES (?,?,?,?,?,'held',NULL,?,NULL,NULL)",
                            (identity, utc_now(), model, count, usd, purpose))
            if path == "batches":
                self.db.execute("INSERT INTO flex_bindings VALUES (?,?,?)",
                                (identity, canonical_sha256(payload), _batch_ids(payload["requests"])))
            else:
                self.db.execute("INSERT INTO chat_bindings VALUES (?,?)",
                                (identity, canonical_sha256(payload)))
                if replacing:
                    original = self.db.execute("""UPDATE calls SET status='expired' WHERE id=?
                        AND status='held' AND id IN (SELECT id FROM chat_bindings WHERE payload_sha256=?)
                        AND id NOT IN (SELECT replacement FROM chat_replacements)""",
                        (replacing, canonical_sha256(payload)))
                    if original.rowcount != 1:
                        raise Pause("Cannot replace this request again")
                    self.db.execute("INSERT INTO chat_replacements VALUES (?,?)", (replacing, identity))
        return None

    def _settle(self, identity, replies, flex):
        with self.lock, self.db:
            model, count, held, status = self.db.execute(
                "SELECT model,count,usd,status FROM calls WHERE id=?", (identity,)).fetchone()
            if status == "done":
                return
            if len(replies) != count:
                raise Pause("Missing batch replies")
            inputs = outputs = 0
            for item in replies:
                if not item.get("model") or item["model"] not in (model, REPLY_IDS.get(model)):
                    raise Pause("Resolved model differs from the frozen model ID")
                usage = item.get("usage") or {}
                x = usage.get("input_tokens" if flex else "prompt_tokens")
                y = usage.get("output_tokens" if flex else "completion_tokens")
                estimate(model, x, y)
                inputs += x
                outputs += y
            actual = estimate(model, inputs, outputs)
            self.db.execute("UPDATE calls SET status='done',usd=?,inputs=?,outputs=? WHERE id=?",
                            (actual, inputs, outputs, identity))
        if actual > held:
            raise Pause("Usage exceeded the call reservation")

    def request(self, path, _key, payload=None, *, idempotency_key=None, purpose="extract"):
        try:
            return self._request(path, payload, idempotency_key, purpose)
        except BaseException as error:
            # A peer can finish first after seeing the stop event. Preserve the
            # initiating error, without recording payloads or provider messages.
            with self.lock:
                if not self.stopped.is_set():
                    self.first_pause = (str(error)[:240] if isinstance(error, Pause)
                                        else type(error).__name__)
                self.stopped.set()
            raise
        finally:
            with self.lock:
                self.report()

    def _recover(self, identity, action):
        with self.lock:
            self._retry_paid()
            if self.recoveries >= 2:
                raise Pause("Chat recovery limit reached")
            self.recoveries += 1
            append_jsonl(self.folder / "recovery.jsonl",
                         {"at": utc_now(), "request_sha256": canonical_sha256(identity), "action": action})

    def _chat(self, payload, identity, purpose, replay):
        url = BASE_URL + "/chat/completions"
        try:
            return identity, self._send(url, payload, identity)
        except _NotFound:
            if not replay:
                raise
            self._recover(identity, "resumed_reply_expired")
        except (_Timeout, TimeoutError):
            if replay:
                raise Pause("Repeated chat timeout on resume") from None
            self._recover(identity, "timeout_retry_same_key")
            try:
                return identity, self._send(url, payload, identity)
            except _NotFound:
                pass
        # Only a 404 on the same idempotency key can reach this point.
        # Keep the old allowance and reserve a separate replacement before sending.
        original = identity
        identity = str(uuid4())
        self._reserve("chat/completions", payload, identity, purpose, replacing=original)
        with self.lock:
            append_jsonl(self.folder / "recovery.jsonl", {
                "at": utc_now(), "request_sha256": canonical_sha256(original),
                "replacement_sha256": canonical_sha256(identity), "action": "expired_reply_replacement",
            })
        return identity, self._send(url, payload, identity)

    def _request(self, path, payload, identity, purpose):
        if payload is None:
            if not re.fullmatch(r"batches/[A-Za-z0-9_.-]+", path):
                raise Pause("Unexpected polling URL")
            with self.lock:
                self.check()
                batch = path.split("/")[1]
                row = self.db.execute("""SELECT calls.id, flex_bindings.ids_sha256
                    FROM calls JOIN flex_bindings USING(id) WHERE calls.batch=?""", (batch,)).fetchone()
                if not row:
                    raise Pause("No verified batch binding in the study ledger")
                identity, ids = row
            result = self._send(BASE_URL + "/" + path)
            if result.get("id", batch) != batch:
                raise Pause("SAIL returned a different batch")
            if result["status"] == "completed":
                if _batch_ids(result.get("results")) != ids:
                    raise Pause("SAIL batch result IDs differ from the submitted requests")
                replies = []
                for item in result["results"]:
                    reply = item.get("response")
                    if (item.get("error") or not isinstance(reply, dict)
                            or not isinstance(reply.get("body"), dict)):
                        raise Pause("Missing batch replies")
                    replies.append(reply["body"])
                self._settle(identity, replies, True)
            return result
        identity = identity or str(uuid4())
        replay = False
        if path == "chat/completions" and self.resume:
            with self.lock:
                pending = self.resume.get(canonical_sha256(payload))
                if pending:
                    self._retry_paid()
                    identity, started = pending.pop()
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(started)
                    if not 0 <= age.total_seconds() < 23 * 3600:
                        raise Pause("Reconcile the old chat submission before starting new work")
                    replay = True
        saved = None if replay else self._reserve(path, payload, identity, purpose)
        if saved is not None:
            return {"id": saved}
        self.report()
        if path == "chat/completions" and self.retry_chat:
            identity, result = self._chat(payload, identity, purpose, replay)
        else:
            result = self._send(BASE_URL + "/" + path, payload, identity)
        if path == "batches":
            with self.lock, self.db:
                batch = result.get("id")
                if (not isinstance(batch, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", batch)
                        or self.db.execute("SELECT 1 FROM calls WHERE batch=?", (batch,)).fetchone()):
                    raise Pause("Invalid or repeated batch ID")
                self.db.execute("UPDATE calls SET batch=? WHERE id=?", (batch, identity))
        else:
            try:
                self._settle(identity, [result], False)
            except Exception:
                # Preserve a mismatched result locally for inspection before any reissue.
                atomic_json(self.folder / "quarantine" / f"{identity}.json", {
                    "payload_sha256": canonical_sha256(payload),
                    "reply": {k: result.get(k) for k in ("id", "model", "choices", "usage", "created")},
                })
                raise
        return result

    def judge(self, payload):
        return self.request("chat/completions", None, payload, purpose="judge")
