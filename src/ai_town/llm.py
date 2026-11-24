"""One structured request to a Chat Completions API, shared by the single company agent,
model-driven roles, forum representatives and the offline tools.

Two providers (settings.PROVIDERS): DeepSeek, and OpenRouter, which routes one model name
to upstream providers. They differ in three places: the thinking switch (DeepSeek
`thinking`, OpenRouter `reasoning`), the routing preferences OpenRouter takes (`provider`:
only upstreams that honour every parameter sent, no prompt retention unless allowed, and
optionally a fixed upstream order and quantizations), and how usage is reported (OpenRouter
reports cached tokens, the upstream that served and the cost). Each has its own request
version, so a run continues only with the provider it started with.

Sampling is the provider's default: the request sends no temperature and no reasoning
effort, and `max_tokens` only when configured. Thinking stays the provider's default unless
`<PROVIDER>_THINKING` turns it on, off, or by situation (thinking.py); the caller passes the
switch for each call. The text of the request comes from encoding.py. The run metadata
records all of this (`request_settings`), and a run continues only under the same settings.

Two kinds of failure are kept apart. Transport failures (timeouts, connection errors, 429,
5xx, a provider that ran out of capacity) say nothing about the model and are retried with
backoff. Output failures (truncated, empty, or not matching the schema) are the model's,
and get one more attempt. Unrecoverable HTTP errors (auth, balance, bad request) stop at once.
"""

import ipaddress
import json
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ValidationError

from .prompts import WEB_TOOL_GUIDANCE
from .settings import Settings
from .thinking import THINKING_POLICY

# v7: capability-only web guidance; decision policy belongs to the agent prompts.
REQUEST_VERSION = "deepseek-request-v7-agent-guidance"
# OpenRouter: reasoning switch, routing preferences, usage with the upstream and cost.
OPENROUTER_REQUEST_VERSION = "openrouter-request-v1"
OUTPUT_ATTEMPTS = 2
FATAL_STATUS = {400, 401, 402, 403, 404, 413, 422}
# DeepSeek ends a completion this way when it ran out of capacity mid-generation;
# OpenRouter, when the upstream failed mid-generation.
TRANSIENT_FINISH = {
    "deepseek": {"insufficient_system_resource"},
    "openrouter": {"error"},
}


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


def request_version(settings: Settings) -> str:
    return OPENROUTER_REQUEST_VERSION if settings.provider == "openrouter" else REQUEST_VERSION


def routing(settings: Settings) -> dict:
    """OpenRouter's provider preferences for every request of a run. Only upstreams that
    support every parameter sent (JSON output, the reasoning switch) may serve; a fixed
    order of upstreams allows no fallback to others."""
    preferences: dict = {"require_parameters": True, "data_collection": settings.data_collection}
    if settings.upstreams:
        preferences |= {"order": list(settings.upstreams), "allow_fallbacks": False}
    if settings.quantizations:
        preferences["quantizations"] = list(settings.quantizations)
    return preferences


def usage_of(payload: dict, provider: str = "deepseek") -> dict:
    """Token counts of one response, with the cache and reasoning breakdown. From
    OpenRouter also the upstream that served (in `served_model`, "model@upstream") and the
    cost it charged."""
    usage = payload.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    if provider == "openrouter":
        prompt = int(usage.get("prompt_tokens") or 0)
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        served = payload.get("model")
        if served and payload.get("provider"):
            served = f"{served}@{payload['provider']}"
        return {
            "prompt_tokens": prompt,
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "cache_hit_tokens": cached,
            "cache_miss_tokens": prompt - cached,
            "reasoning_tokens": int(details.get("reasoning_tokens") or 0),
            "served_model": served,
            "system_fingerprint": payload.get("system_fingerprint"),
            "cost": float(usage.get("cost") or 0),
        }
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


def chat_parameters(model, provider, thinking, max_tokens, model_routing, tools_enabled):
    """The non-message portion of the JSON request body."""
    params = {"model": model}
    if tools_enabled:
        params.update(tools=WEB_TOOLS, tool_choice="auto")
    else:
        params["response_format"] = {"type": "json_object"}
    if max_tokens is not None:
        params["max_tokens"] = max_tokens
    if provider == "openrouter":
        params["provider"] = model_routing
        if thinking is not None:
            params["reasoning"] = {"enabled": thinking == "enabled"}
    elif thinking is not None:
        params["thinking"] = {"type": thinking}
    return params


def complete(
    settings: Settings,
    model: str,
    system: str,
    content: str,
    schema: type[BaseModel],
    guard: Guard | None = None,
    transport: httpx.BaseTransport | None = None,
    thinking: str | None = None,
    *,
    attempts: list[dict] | None = None,
    validation_context: dict | None = None,
) -> tuple[BaseModel | None, list[dict]]:
    """The validated output, or None after the attempts recorded in the returned list.
    A caller-owned list retains paid attempts even if the guard stops a retry.
    `thinking` is "enabled", "disabled", or None for the provider's default."""
    openrouter = settings.provider == "openrouter"
    web = WebSession(settings, guard) if settings.web_search else None
    body = chat_parameters(
        model,
        settings.provider,
        thinking,
        settings.max_tokens,
        routing(settings) if openrouter else None,
        bool(web),
    )
    body["messages"] = [
        {"role": "system", "content": system + WEB_TOOL_GUIDANCE if web else system},
        {"role": "user", "content": content},
    ]
    recorded_messages = 0
    if attempts is None:
        attempts = []
    outputs = retries = 0
    with httpx.Client(timeout=settings.timeout, transport=transport) as client:
        while outputs < OUTPUT_ATTEMPTS:
            if guard is not None:
                guard.before_model_call()
            # Messages only grow between requests. Archive the new suffix, including tool
            # turns, and the actual options for this request (tools may have been removed).
            attempt = {"request_parameters": {k: v for k, v in body.items() if k != "messages"}}
            key = "input_messages" if not attempts else "added_messages"
            attempt[key] = body["messages"][recorded_messages:]
            recorded_messages = len(body["messages"])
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
                if openrouter and payload.get("error") and not payload.get("choices"):
                    # An upstream failure relayed with status 200.
                    raise httpx.RemoteProtocolError("upstream_error")
                if payload.get("usage"):
                    usage = usage_of(payload, settings.provider)
                    attempt["usage"] = usage
                    if guard is not None:
                        guard.after_model_call(usage)
                attempt["response"] = payload
                choice = payload["choices"][0]
                finish = choice.get("finish_reason")
                attempt["finish_reason"] = finish
                if finish in TRANSIENT_FINISH[settings.provider]:
                    raise httpx.RemoteProtocolError(f"finish_reason={finish}")
                message = choice["message"]
                if web and message.get("tool_calls"):
                    body["messages"].append(message)
                    for index, call in enumerate(message["tool_calls"]):
                        if index:
                            result = {"error": "只支持串行工具调用；请根据前一个结果继续。"}
                            attempts.append(
                                {
                                    "tool": call["function"]["name"],
                                    "tool_call_id": call["id"],
                                    "error_type": "parallel_tool_rejected",
                                }
                            )
                        else:
                            result = web.execute(client, call, attempts)
                        body["messages"].append(
                            {
                                "role": "tool",
                                "tool_call_id": call["id"],
                                "content": json.dumps(result, ensure_ascii=False),
                            }
                        )
                    if web.calls >= settings.web_max_calls:
                        body.pop("tools", None)
                        body.pop("tool_choice", None)
                        body["response_format"] = {"type": "json_object"}
                    continue
                raw = message.get("content")
                if finish == "length":
                    raise OutputError("truncated")
                if not raw:
                    raise OutputError("empty_content")
                return schema.model_validate_json(raw, context=validation_context), attempts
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
                if validation_context is not None and isinstance(error, ValidationError):
                    problems = error.errors(
                        include_input=False, include_context=False, include_url=False
                    )
                    body["messages"].extend(
                        [
                            {"role": "assistant", "content": raw},
                            {
                                "role": "user",
                                "content": "请根据校验结果修正上一次 JSON 输出："
                                + json.dumps(problems, ensure_ascii=False),
                            },
                        ]
                    )
                outputs += 1
    return None, attempts


def request_settings(settings: Settings) -> dict:
    """What every model request of a run is sent with, for the run metadata."""
    return {
        "web_search": settings.web_search,
        "web_max_calls": settings.web_max_calls,
        "web_content_chars": settings.web_content_chars,
        "model_request": request_version(settings),
        "model_provider": settings.provider,
        **({"model_routing": routing(settings)} if settings.provider == "openrouter" else {}),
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


WEB_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": (
                "检索公开技术、治理和风险评估资料，返回来源摘要。"
                "适合发现相关来源；查询须抽象化，不含仿真代号或内部细节。"
                "支持 site:、after: 等查询运算符，最长128字符；返回摘要与可供 open 的 ref_id。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 128},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open",
            "description": (
                "打开搜索 ref_id 或公开 HTTP(S) URL，核对关键来源的方法、适用条件和局限。"
                "拟依赖具体资料但尚未读到内容时使用；正文可能截断，只能引用实际返回的内容。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ref_id": {"type": "string"},
                },
                "required": ["ref_id"],
                "additionalProperties": False,
            },
        },
    },
]


def public_url(url: str) -> str:
    if not isinstance(url, str):
        raise TypeError("invalid public URL")
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (
        len(url) > 8192
        or parsed.scheme not in {"https", "http"}
        or not host
        or parsed.username
        or parsed.password
        or host == "localhost"
        or host.endswith((".localhost", ".local", ".internal"))
        or "." not in host
    ):
        raise ValueError("invalid public URL")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise ValueError("private URL")
    return url


class WebSession:
    """Decision-local references: no cross-company state or access to the world."""

    def __init__(self, settings: Settings, guard: Guard | None):
        self.settings, self.guard = settings, guard
        self.calls = 0
        self.refs: dict[str, str] = {}

    def execute(self, client: httpx.Client, call: dict, audit: list[dict]) -> dict:
        if self.calls >= self.settings.web_max_calls:
            raise OutputError("web_tool_limit")
        self.calls += 1
        entry = {"tool": call["function"]["name"], "tool_call_id": call["id"]}
        audit.append(entry)
        try:
            args = json.loads(call["function"]["arguments"])
            name = entry["tool"]
            if name == "search":
                query = args["query"]
                if not isinstance(query, str) or not query.strip() or len(query) > 128:
                    raise ValueError("invalid query")
                body = {"query": query, "count": 5, "need_content": False}
                endpoint = "search"
            elif name == "open":
                url = public_url(self.refs.get(args["ref_id"], args["ref_id"]))
                body, endpoint = {"url": url}, "fetch"
            else:
                raise ValueError("unknown tool")
            entry["request"] = body
        except (ValueError, KeyError, TypeError):
            entry["error_type"] = "invalid_tool_arguments"
            return {"error": entry["error_type"]}
        base = self.settings.base_url.rstrip("/").removesuffix("/v1")
        for retry in range(self.settings.retries + 1):
            if self.guard:
                self.guard.before_model_call()
            attempt = {"timestamp": datetime.now(UTC).isoformat()}
            entry.setdefault("attempts", []).append(attempt)
            started, response = time.monotonic(), None
            try:
                response = client.post(
                    base + "/v1/tools/" + endpoint,
                    headers={"Authorization": f"Bearer {self.settings.api_key}"},
                    json=body,
                )
                attempt["http_status"] = response.status_code
                if (
                    response.status_code >= 400
                    and response.status_code not in {408, 429}
                    and response.status_code < 500
                ):
                    attempt["error_type"] = "HTTPStatusError"
                    break
                response.raise_for_status()
                data = response.json()
                if endpoint == "search":
                    results = []
                    for item in data["results"][:5]:
                        ref = f"web{len(self.refs)}"
                        self.refs[ref] = item["url"]
                        results.append(
                            {
                                **{
                                    k: item.get(k)
                                    for k in ("title", "url", "date", "authority", "rerank_score")
                                },
                                "ref_id": ref,
                                "summary": str(item.get("summary", ""))[:2000],
                            }
                        )
                    result = {"results": results}
                    billable = bool(results)
                else:
                    text = data["content"]
                    result = {
                        "url": url,
                        "title": data["title"],
                        "content": text[: self.settings.web_content_chars],
                        "truncated": len(text) > self.settings.web_content_chars,
                    }
                    billable = bool(text)
                entry["result"] = result
                entry["billable"] = billable
                return result
            except (httpx.TransportError, httpx.HTTPStatusError) as error:
                attempt["error_type"] = type(error).__name__
                if retry < self.settings.retries:
                    time.sleep(backoff(self.settings, retry, response))
            except (ValueError, KeyError, TypeError):
                attempt["error_type"] = "invalid_tool_response"
                break
            finally:
                attempt["latency_s"] = round(time.monotonic() - started, 3)
        entry["error_type"] = entry["attempts"][-1]["error_type"]
        return {"error": entry["error_type"], "tool": name}
