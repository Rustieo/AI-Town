"""Read-only presentation of a committed decision, role turn or memory review."""

import json

from .agents import PROMPT_VERSION, SYSTEM_PROMPT
from .encoding import encode
from .llm import OPENROUTER_REQUEST_VERSION, REQUEST_VERSION, chat_parameters
from .memory_reflection import REFLECTION_PROMPT, WORKSPACE_REFLECTION_PROMPT, source_ids
from .org.protocols import (
    FORUM_VERSION,
    PREAMBLES,
    PROTOCOL_PROMPTS,
    PROTOCOL_VERSION,
    ROLE_SYSTEM_PROMPT,
)
from .product_memory import MEMORY_VERSION
from .prompts import WEB_TOOL_GUIDANCE
from .real_agent import REAL_AGENT_VERSION


def historical_messages(event, view, audit, metadata):
    """Reconstruct only the first turn and label it separately from a recorded request."""
    if view is None or audit.get("model_request") not in (
        REQUEST_VERSION,
        OPENROUTER_REQUEST_VERSION,
    ):
        return None
    kind = event["kind"]
    if kind == "decision" and audit.get("prompt_version") == PROMPT_VERSION:
        system = SYSTEM_PROMPT
    elif (
        kind == "product_memory_reflected"
        and metadata.get("product_memory_version") == MEMORY_VERSION
    ):
        real_version = metadata.get("real_agent_version")
        if real_version not in (None, REAL_AGENT_VERSION):
            return None
        if real_version == REAL_AGENT_VERSION:
            system = WORKSPACE_REFLECTION_PROMPT
            view = {**view, "citable_source_ids": sorted(source_ids(view))}
        else:
            system = REFLECTION_PROMPT
    elif kind == "role_call" and audit.get("protocol_version") == PROTOCOL_VERSION:
        protocol = event["data"].get("protocol")
        if protocol not in PROTOCOL_PROMPTS or (
            event["actor"] == "forum" and metadata.get("forum_protocol_version") != FORUM_VERSION
        ):
            return None
        system = PREAMBLES.get(protocol, ROLE_SYSTEM_PROMPT) + "\n" + PROTOCOL_PROMPTS[protocol]
    else:
        return None
    content = encode(view)
    length_key = "view_chars" if kind == "role_call" else "observation_chars"
    if audit.get(length_key, len(content)) != len(content):
        return None
    if audit.get("request_chars", len(system) + len(content)) != len(system) + len(content):
        return None
    if metadata.get("web_search"):
        system += WEB_TOOL_GUIDANCE
    return [{"role": "system", "content": system}, {"role": "user", "content": content}]


def request_contexts(attempts, initial, audit, metadata):
    """One request per model attempt. Tool endpoint calls only extend the next input."""
    history = initial
    requests = []
    if attempts and "request_parameters" in attempts[0]:
        for attempt in attempts:
            if "tool" in attempt:
                continue
            if history is not None:
                history = [*history, *attempt.get("added_messages", [])]
            requests.append(
                {
                    "messages": history,
                    "parameters": attempt["request_parameters"],
                    "reconstructed": "input_messages" not in attempts[0],
                }
            )
        return requests

    tool_count = 0
    supported = audit.get("model_request") in (REQUEST_VERSION, OPENROUTER_REQUEST_VERSION)
    for attempt in attempts:
        if "tool" in attempt:
            if attempt.get("error_type") != "parallel_tool_rejected":
                tool_count += 1
            # Older archives kept successful tool returns in parsed form.
            if history is not None and "result" in attempt and attempt.get("tool_call_id"):
                history = [
                    *history,
                    {
                        "role": "tool",
                        "tool_call_id": attempt["tool_call_id"],
                        "content": json.dumps(attempt["result"], ensure_ascii=False),
                    },
                ]
            else:
                history = None
            continue
        params = None
        provider = audit.get("provider")
        if (
            supported
            and "model_max_tokens" in metadata
            and "web_search" in metadata
            and audit.get("model")
            and "thinking" in audit
            and provider in ("openrouter", "deepseek")
            and (provider != "openrouter" or "model_routing" in metadata)
            and (not metadata["web_search"] or "web_max_calls" in metadata)
        ):
            thinking = audit["thinking"]
            params = chat_parameters(
                audit["model"],
                provider,
                None if thinking == "provider_default" else thinking,
                metadata["model_max_tokens"],
                metadata.get("model_routing"),
                metadata["web_search"] and tool_count < metadata["web_max_calls"],
            )
        requests.append({"messages": history, "parameters": params, "reconstructed": True})
        choices = (attempt.get("response") or {}).get("choices") or []
        reply = choices[0].get("message", {}) if choices else {}
        if metadata.get("web_search") and reply.get("tool_calls"):
            if history is not None and supported and not attempt.get("error_type"):
                history = [*history, reply]
            else:
                history = None
    return requests


def journal_step(event, metadata):
    data = event["data"]
    workspace = event["kind"] == "workspace_call"
    audit = data if workspace else data.get("audit", {})
    attempts = audit.get("attempts", [])
    view = data.get("view") if event["kind"] == "role_call" else data.get("observation")
    messages = attempts[0].get("input_messages") if attempts else None
    reconstructed = False
    if not messages and audit.get("model"):
        messages = historical_messages(event, view, audit, metadata)
        reconstructed = messages is not None
    if messages:
        # Prefer the encoded user message, including exactly the memory fields it received.
        view = json.loads(messages[1]["content"])
    calls = []
    for attempt in attempts:
        entry = {
            key: attempt[key]
            for key in ("http_status", "error_type", "finish_reason", "tool", "request", "result")
            if key in attempt
        }
        choices = (attempt.get("response") or {}).get("choices") or []
        if choices:
            message = choices[0].get("message") or {}
            entry.update({k: message[k] for k in ("content", "tool_calls") if k in message})
        calls.append(entry)
    return {
        "week": event["week"],
        "kind": event["kind"],
        "role": data.get("role"),
        "protocol": data.get("protocol"),
        **(
            {key: data[key] for key in ("stage", "product_id", "revision", "resident_id")}
            if workspace
            else {}
        ),
        "driver": audit.get("model") or data.get("driver") or audit.get("provider"),
        "view": view,
        "output": data.get("proposal", data.get("output", data.get("lessons"))),
        "technical_failure": audit.get(
            "technical_failure", workspace and data.get("output") is None
        ),
        "source_check_failed": audit.get("source_check_failed", False),
        "requests": request_contexts(attempts, messages, audit, metadata),
        "messages": messages,
        "reconstructed": reconstructed,
        "calls": calls,
    }
