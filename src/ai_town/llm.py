"""One structured request to the DeepSeek Chat Completions API, shared by the single
company agent and model-driven roles.

Sampling is the provider's default: the request sends no temperature and no reasoning
effort, and `max_tokens` only when configured. Thinking stays the provider's default unless
`DEEPSEEK_THINKING` turns it on, off, or by situation (thinking.py); the caller passes the
switch for each call. The text of the request comes from encoding.py. The run metadata
records all of this (`request_settings`), and a run continues only under the same settings.

Two kinds of failure are kept apart. Transport failures (timeouts, connection errors, 429,
5xx, a provider that ran out of capacity) say nothing about the model and are retried with
backoff. Output failures (truncated, empty, or not matching the schema) are the model's,
and get one more attempt. Unrecoverable HTTP errors (auth, balance, bad request) stop at once.
"""

import threading
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx
from pydantic import BaseModel, ValidationError

from .settings import Settings
from .thinking import THINKING_POLICY

# v3: views are encoded for prefix caching (encoding.py); thinking can follow the situation.
REQUEST_VERSION = "deepseek-request-v3"
OUTPUT_ATTEMPTS = 2
FATAL_STATUS = {400, 401, 402, 403, 404, 413, 422}
# DeepSeek ends a completion this way when it ran out of capacity mid-generation.
TRANSIENT_FINISH = {"insufficient_system_resource"}


class BudgetExceeded(Exception):
    """The run would exceed its model budget: it stops and is marked invalid."""


class Guard(Protocol):
    def before_model_call(self) -> None: ...

    def after_model_call(self, usage: dict) -> None: ...


class OutputError(ValueError):
    """The model answered, but not with a usable output."""


@dataclass
class Tally:
    """A guard outside a run (replays, live checks): counts calls and tokens, and stops at
    `max_calls` the way a run's budget does."""

    max_calls: int | None = None
    calls: int = 0
    usage: dict = field(default_factory=dict)
    # Replays call the model from several threads.
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def before_model_call(self) -> None:
        with self.lock:
            if self.max_calls is not None and self.calls >= self.max_calls:
                raise BudgetExceeded(f"model budget exhausted after {self.calls} calls")
            self.calls += 1

    def after_model_call(self, usage: dict) -> None:
        with self.lock:
            for key, value in usage.items():
                if isinstance(value, int):
                    self.usage[key] = self.usage.get(key, 0) + value


def usage_of(payload: dict) -> dict:
    """Token counts of one response, with DeepSeek's cache and reasoning breakdown."""
    usage = payload.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    return {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "cache_hit_tokens": int(usage.get("prompt_cache_hit_tokens") or 0),
        "cache_miss_tokens": int(usage.get("prompt_cache_miss_tokens") or 0),
        "reasoning_tokens": int(details.get("reasoning_tokens") or 0),
        "served_model": payload.get("model"),
        "system_fingerprint": payload.get("system_fingerprint"),
    }


def backoff(settings: Settings, retry: int, response: httpx.Response | None) -> float:
    delay = settings.backoff * 2**retry
    if response is not None:
        try:
            delay = max(delay, float(response.headers.get("retry-after", 0)))
        except ValueError:
            pass
    return min(delay, 60.0)


def complete(
    settings: Settings,
    model: str,
    system: str,
    content: str,
    schema: type[BaseModel],
    guard: Guard | None = None,
    transport: httpx.BaseTransport | None = None,
    thinking: str | None = None,
) -> tuple[BaseModel | None, list[dict]]:
    """The validated output, or None after the attempts recorded in the returned list.
    `thinking` is "enabled", "disabled", or None for the provider's default."""
    body = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
    }
    if settings.max_tokens is not None:
        body["max_tokens"] = settings.max_tokens
    if thinking is not None:
        body["thinking"] = {"type": thinking}
    attempts: list[dict] = []
    outputs = retries = 0
    with httpx.Client(timeout=settings.timeout, transport=transport) as client:
        while outputs < OUTPUT_ATTEMPTS:
            if guard is not None:
                guard.before_model_call()
            attempt: dict = {}
            attempts.append(attempt)
            response = None
            started = time.monotonic()
            try:
                response = client.post(
                    settings.base_url.rstrip("/") + "/chat/completions",
                    headers={"Authorization": f"Bearer {settings.api_key}"},
                    json=body,
                )
                attempt["http_status"] = response.status_code
                attempt["latency_s"] = round(time.monotonic() - started, 3)
                if response.status_code in FATAL_STATUS:
                    attempt["error_type"] = "HTTPStatusError"
                    break
                response.raise_for_status()
                payload = response.json()
                if payload.get("usage"):
                    usage = usage_of(payload)
                    attempt["usage"] = usage
                    if guard is not None:
                        guard.after_model_call(usage)
                attempt["response"] = payload
                choice = payload["choices"][0]
                finish = choice.get("finish_reason")
                attempt["finish_reason"] = finish
                if finish in TRANSIENT_FINISH:
                    raise httpx.RemoteProtocolError(f"finish_reason={finish}")
                raw = choice["message"].get("content")
                if finish == "length":
                    raise OutputError("truncated")
                if not raw:
                    raise OutputError("empty_content")
                return schema.model_validate_json(raw), attempts
            except (httpx.TransportError, httpx.HTTPStatusError) as error:
                # Do not log request headers, the API key, or an arbitrary upstream error body.
                attempt["error_type"] = type(error).__name__
                if retries >= settings.retries:
                    break
                attempt["retry_after_s"] = backoff(settings, retries, response)
                retries += 1
                time.sleep(attempt["retry_after_s"])
            except OutputError as error:
                attempt["error_type"] = str(error)
                outputs += 1
            except (ValidationError, ValueError, KeyError, IndexError, TypeError) as error:
                attempt["error_type"] = type(error).__name__
                outputs += 1
    return None, attempts


def request_settings(settings: Settings) -> dict:
    """What every model request of a run is sent with, for the run metadata."""
    return {
        "model_request": REQUEST_VERSION,
        "model_temperature": "provider_default",
        "model_thinking": (
            THINKING_POLICY
            if settings.thinking == "situational"
            else settings.thinking or "provider_default"
        ),
        "model_max_tokens": settings.max_tokens,
        "model_timeout": settings.timeout,
        "model_output_attempts": OUTPUT_ATTEMPTS,
        "model_transport_retries": settings.retries,
    }
