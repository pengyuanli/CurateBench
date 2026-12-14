"""Locally configured Chat Completions transport for extraction and shared review."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from http.client import HTTPException
from ipaddress import ip_address
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .codex_pilot import ReplayBackend
from .experiment import sha256_text, utc_now
from .sail_inference import _prompt_messages


_JUDGE_TOKENS = 4096
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+-]*(?:/[A-Za-z0-9][A-Za-z0-9._:+-]*)*")


class _NoRedirect(HTTPRedirectHandler):
    # Neither the paper nor authorization should follow a redirect.
    def redirect_request(self, *args, **kwargs):
        return None


def _settings(root):
    names = ("BASE_URL", "API_KEY", "MODELS", "JUDGE_MODEL")
    settings = {"CURATEBENCH_" + name: "" for name in names}
    path = (Path(root) if root is not None else Path(__file__).resolve().parents[1]) / ".env"
    if path.is_file():
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError):
            raise ValueError("Cannot read the local model configuration.") from None
        for line in lines:
            key, sep, value = line.strip().removeprefix("export ").partition("=")
            if sep and key.strip() in settings:
                value = value.strip()
                if len(value) >= 2 and value[0] in {"'", '"'} and value[-1] == value[0]:
                    value = value[1:-1].strip()
                settings[key.strip()] = value
    return tuple(os.environ.get(key, value).strip() for key, value in settings.items())


def _validate_url(url: str) -> bool:
    """Return whether a request may omit authentication."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid CURATEBENCH_BASE_URL.") from None
    if (not host or parsed.username is not None or port == 0 or parsed.netloc.endswith(":")
            or any(ch in url for ch in ("?", "#", "\\"))
            or not re.fullmatch(r"[!-~]+", url) or "%" in host or url.endswith("/chat/completions")):
        raise ValueError("Use a base URL without credentials, query, fragment or /chat/completions.")
    try:
        local = ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
        raise ValueError("Use HTTPS for remote models or HTTP on loopback.")
    return local


def load_endpoint(root=None) -> Endpoint | None:
    """Read the four local settings. Environment variables override the project .env."""
    url, key, models, judge = _settings(root)
    if not any((url, key, models, judge)):
        return None
    url = url.rstrip("/")
    local = _validate_url(url)
    if not local and not key:
        raise ValueError("Set CURATEBENCH_API_KEY for the remote model endpoint.")
    if key and not re.fullmatch(r"[!-~]+", key):
        raise ValueError("Invalid CURATEBENCH_API_KEY.")
    ids = tuple(dict.fromkeys(m.strip() for m in models.split(","))) if models else ()
    if not ids and not judge:
        raise ValueError("Set CURATEBENCH_MODELS or CURATEBENCH_JUDGE_MODEL.")
    for model in (*ids, *((judge,) if judge else ())):
        if len(model) > 256 or not _MODEL.fullmatch(model) or model == key:
            raise ValueError("Invalid model ID in the local model configuration.")
    return Endpoint(url, key, ids, judge or None)


@dataclass(frozen=True, slots=True)
class Endpoint:
    _url: str = field(repr=False)
    _key: str = field(repr=False)
    models: tuple[str, ...]
    judge_model: str | None

    @property
    def identity(self) -> str:
        return sha256_text(self._url)

    def backend(self, max_tokens: int = 2048) -> ReplayBackend:
        if not self.models:
            raise ValueError("Configure an extraction model first.")
        if type(max_tokens) is not int or max_tokens < 1:
            raise ValueError("The completion limit must be a positive integer.")

        def extract(prompt, model):
            if model not in self.models:
                raise ValueError("Choose a configured extraction model.")
            return self._chat(_prompt_messages(prompt), model, max_tokens)

        return ReplayBackend(
            name="chat_completions", output_slug="Chat", extract=extract,
            generation={"max_new_tokens": max_tokens, "temperature": None, "top_p": None,
                        "top_k": None, "seed": None},
            transport="Task 1 system and user messages sent via Chat Completions.",
            provenance={"endpoint_sha256": self.identity},
        )

    def judge_settings(self) -> dict:
        if not self.judge_model:
            raise ValueError("Configure a judge model first.")
        return {"provider": "chat_completions", "model": self.judge_model,
                "endpoint_sha256": self.identity, "max_tokens": _JUDGE_TOKENS}

    def judge(self, prompt: str, model: str) -> tuple[str, dict]:
        if not self.judge_model or model != self.judge_model:
            raise ValueError("Choose the configured judge model.")
        return self._chat([{"role": "user", "content": prompt}], model, _JUDGE_TOKENS)

    def _chat(self, messages, model, max_tokens):
        payload = {"model": model, "messages": messages, "max_tokens": max_tokens}
        request = Request(self._url + "/chat/completions", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"})
        if self._key:
            request.add_unredirected_header("Authorization", "Bearer " + self._key)
        started_at = utc_now()
        start = time.monotonic()
        try:
            with build_opener(_NoRedirect()).open(request, timeout=180) as reply:
                result = json.load(reply)
        except HTTPError as error:
            error.close()
            raise RuntimeError(f"Model endpoint returned HTTP {error.code}. Check access and model settings.") from None
        except (OSError, HTTPException, ValueError):
            raise RuntimeError("Model request failed. Check the connection and response format.") from None

        choices = result.get("choices") if isinstance(result, dict) else None
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise RuntimeError("Expected one Chat Completions choice.")
        message = choices[0].get("message")
        raw = message.get("content") if isinstance(message, dict) else None
        if not isinstance(raw, str):
            raise RuntimeError("Expected an assistant text response.")
        if (self._key and self._key in raw) or self._url in raw:
            raise RuntimeError("The model response contained private connection details.")
        # Persist only known, typed fields. Some servers include connection details
        # in the returned metadata or their error messages.
        reason = choices[0].get("finish_reason")
        if reason not in ("stop", "length", "content_filter", "tool_calls", "function_call"):
            reason = None
        usage = result.get("usage")

        def count(name):
            value = usage.get(name) if isinstance(usage, dict) else None
            return value if type(value) is int and value >= 0 else None

        return raw, {
            "started_at": started_at, "completed_at": utc_now(),
            "elapsed_seconds": round(time.monotonic() - start, 3),
            "input_tokens": count("prompt_tokens"), "output_tokens": count("completion_tokens"),
            "finish_reason": reason, "hit_output_token_limit": reason == "length" if reason else None,
            "prompt_truncated": None,
        }
