"""SAIL transport for model-blind, batched semantic review.

The study supplies a budget-checked Chat Completions function. This adapter
does not read credentials, make its own retries or bypass that function.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .experiment import utc_now


@dataclass(frozen=True, slots=True)
class SailJudgeEndpoint:
    judge_model: str
    complete: Callable[[dict], dict] = field(repr=False)
    max_completion_tokens: int = 8192
    tier: str = "asap"
    reasoning_effort: str = "minimal"

    def __post_init__(self):
        if not isinstance(self.judge_model, str) or not self.judge_model.strip():
            raise ValueError("Select a judge model.")
        if not callable(self.complete):
            raise TypeError("Supply a budget-checked completion function.")
        if type(self.max_completion_tokens) is not int or self.max_completion_tokens < 1:
            raise ValueError("The judge completion limit must be a positive integer.")
        if self.tier not in ("asap", "balanced"):
            raise ValueError("Use an interactive SAIL tier for shared review.")
        if self.reasoning_effort not in ("none", "minimal", "low", "default"):
            raise ValueError("Unsupported judge reasoning effort.")

    def judge_settings(self) -> dict:
        """Settings bound to the case cache and comparison protocol."""
        return {
            "provider": "sail_chat_completions",
            "model": self.judge_model,
            "service_tier": self.tier,
            "max_completion_tokens": self.max_completion_tokens,
            "reasoning_effort": self.reasoning_effort,
        }

    def judge(self, prompt: str, model: str) -> tuple[str, dict]:
        if model != self.judge_model or not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Expected a nonempty prompt for the configured judge.")
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_completion_tokens": self.max_completion_tokens,
            "service_tier": self.tier,
        }
        if self.reasoning_effort != "default":
            payload["reasoning_effort"] = self.reasoning_effort
        started_at, start = utc_now(), time.monotonic()
        reply = self.complete(payload)
        choices = reply.get("choices") if isinstance(reply, dict) else None
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise RuntimeError("Expected one SAIL judge response.")
        message = choices[0].get("message")
        finish = choices[0].get("finish_reason")
        text = message.get("content") if isinstance(message, dict) else None
        if text is None and finish == "length":
            text = ""
        if not isinstance(text, str) or finish not in ("stop", "length"):
            raise RuntimeError("Unexpected SAIL judge response format or finish reason.")
        usage = reply.get("usage") or {}

        def count(key, field_name=None):
            row = usage.get(field_name) if field_name and isinstance(usage, dict) else usage
            value = row.get(key) if isinstance(row, dict) else None
            return value if type(value) is int and value >= 0 else None

        return text, {
            "resolved_model": reply.get("model"),
            "response_id": reply.get("id"),
            "started_at": started_at,
            "completed_at": utc_now(),
            "elapsed_seconds": round(time.monotonic() - start, 3),
            "finish_reason": finish,
            "hit_output_token_limit": finish == "length",
            "input_tokens": count("prompt_tokens"),
            "output_tokens": count("completion_tokens"),
            "reasoning_output_tokens": count("reasoning_tokens", "completion_tokens_details"),
            "cached_input_tokens": count("cached_tokens", "prompt_tokens_details"),
        }
