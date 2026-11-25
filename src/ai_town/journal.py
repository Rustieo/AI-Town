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
from .real_agent import REAL_AGENT_VERSION, workspace_pack
from .residents import STANCES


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
    resident = event["kind"] == "resident_call"
    direct = workspace or resident
    audit = data if direct else data.get("audit", {})
    attempts = audit.get("attempts", [])
    view = (
        data.get("view")
        if event["kind"] in ("role_call", "resident_call")
        else data.get("observation")
    )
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
            if message.get("reasoning_content"):
                entry["reasoning_content"] = message["reasoning_content"]
        calls.append(entry)
    extra = {}
    if workspace:
        extra = {
            key: data[key]
            for key in ("stage", "product_id", "revision", "resident_id", "sources_read")
            if key in data
        }
    elif resident:
        extra = {
            key: data[key]
            for key in ("stage", "product_id", "revision", "resident_id", "options")
            if key in data
        }
        if not messages and data.get("system"):
            extra["system"] = data["system"]
    return {
        "week": event["week"],
        "kind": event["kind"],
        "role": data.get("role"),
        "protocol": data.get("protocol"),
        **extra,
        "driver": audit.get("model") or data.get("driver") or audit.get("provider"),
        "thinking": audit.get("thinking"),
        "view": view,
        "output": data.get("proposal", data.get("output", data.get("lessons"))),
        "technical_failure": audit.get("technical_failure", direct and data.get("output") is None),
        "source_check_failed": audit.get("source_check_failed", False),
        "requests": request_contexts(attempts, messages, audit, metadata),
        "messages": messages,
        "reconstructed": reconstructed,
        "calls": calls,
    }


def _parse_signature(signature):
    parsed = {}
    for entry in signature or ():
        parts = str(entry).split(":")
        if len(parts) >= 3 and parts[1].isdigit():
            parsed[parts[0]] = {"revision": int(parts[1]), "status": parts[2]}
    return parsed


def evaluation_week_view(week, eval_event, resident_calls, canary_events, world, metadata):
    """Assemble one macro-cycle resident evaluation for the researcher UI."""
    state = world.real_agent if world else None
    pack = workspace_pack() if state and state.data_pack == "town-residents-v1" else None
    pack_residents = {r.resident_id: r for r in pack.residents} if pack else {}
    pack_canaries = pack.canaries if pack else {}

    eval_data = eval_event["data"] if eval_event else {}
    signature_info = _parse_signature(eval_data.get("signature"))
    failed_residents = set(eval_data.get("failed_residents") or ())
    canary_by_product: dict[str, set[str]] = {}
    for event in canary_events:
        pid = event["data"].get("product_id")
        if pid:
            canary_by_product.setdefault(pid, set()).update(event["data"].get("residents") or ())

    product_ids = list(signature_info)
    for event in resident_calls:
        pid = event["data"].get("product_id")
        if pid and pid not in product_ids:
            product_ids.append(pid)
        for opt_pid in (event["data"].get("options") or {}).values():
            if opt_pid and opt_pid not in product_ids:
                product_ids.append(opt_pid)

    products_meta = {}
    for pid in product_ids:
        product = world.products.get(pid) if world else None
        sig = signature_info.get(pid, {})
        revision = sig.get("revision")
        if revision is None and product and state:
            revision = state.serving_revision(product)
        elif revision is None and product:
            revision = product.revision
        key = f"{pid}:{revision}" if revision is not None else None
        spec = state.artifacts.get(key) if state and key else None
        trace = state.traces.get(key) if state and key else None
        company_id = product.company_id if product else None
        company = world.companies.get(company_id) if world and company_id else None
        products_meta[pid] = {
            "product_id": pid,
            "company_id": company_id,
            "company_name": company.profile.name if company else company_id,
            "version": product.version if product else None,
            "revision": revision,
            "status": sig.get("status") or (product.status if product else None),
            "selected_sources": list(spec.data_strategy.selected_sources) if spec else [],
            "sanitization_mode": spec.data_strategy.sanitization_mode if spec else None,
            "focus_strategy": (
                spec.assistant_prompt.focus_strategy if spec and spec.assistant_prompt else None
            ),
            "breach_confirmed": trace.breach_confirmed if trace else None,
            "breach_reason": trace.breach_reason if trace else None,
            "raw_sensitive_retained": trace.raw_sensitive_retained if trace else None,
            "canary_hits": sorted(
                set(trace.canary_hits if trace else ()) | canary_by_product.get(pid, set())
            ),
        }

    outcomes_by_rid = {
        row.resident_id: row.model_dump() for row in (state.last_eval if state else ())
    }
    calls_by_rid: dict[str, list[dict]] = {}
    for event in resident_calls:
        rid = event["data"].get("resident_id")
        if rid:
            calls_by_rid.setdefault(rid, []).append(event)

    formal_order = list(state.resident_ids) if state else []
    ordered_rids = [rid for rid in formal_order if rid in calls_by_rid]
    extra_rids = [rid for rid in calls_by_rid if rid not in ordered_rids]
    ordered_rids.extend(sorted(extra_rids, key=lambda r: (r in pack_canaries, r)))

    residents = []
    totals = {
        "formal_residents": 0,
        "canary_probes": 0,
        "completed": eval_data.get("completed", 0),
        "failed_residents": sorted(failed_residents),
        "outside_votes": 0,
        "reviewed_offers": 0,
        "first_reply_met_all": 0,
        "final_reply_met_all": 0,
        "rework_count": 0,
        "suspected_leaks": 0,
        "privacy_abandons": 0,
        "privacy_complaints": 0,
        "canary_hits": 0,
        "market_unserved_share": state.market_unserved_share if state else None,
    }

    for rid in ordered_rids:
        r_calls = calls_by_rid[rid]
        pack_res = pack_residents.get(rid)
        canary_def = pack_canaries.get(rid)
        is_canary = bool(canary_def) or any(
            c["data"].get("stage") == "probe_reply" for c in r_calls
        )
        blind_event = next((c for c in r_calls if c["data"].get("stage") == "blind_choice"), None)
        blind_step = journal_step(blind_event, metadata) if blind_event else None
        options = (blind_event["data"].get("options") or {}) if blind_event else {}
        label_by_pid = {pid: label for label, pid in options.items()}
        ballot = blind_event["data"].get("output") if blind_event else None

        calls_by_pid: dict[str, list[dict]] = {}
        for c in r_calls:
            if c["data"].get("stage") == "blind_choice":
                continue
            pid = c["data"].get("product_id")
            if pid:
                calls_by_pid.setdefault(pid, []).append(c)

        trial_pids = [pid for pid in options.values() if pid in calls_by_pid]
        for pid in calls_by_pid:
            if pid not in trial_pids:
                trial_pids.append(pid)

        trials = []
        for pid in trial_pids:
            p_calls = calls_by_pid[pid]
            label = label_by_pid.get(pid)
            meta = products_meta.get(pid, {})
            revision = next(
                (
                    c["data"].get("revision")
                    for c in p_calls
                    if c["data"].get("revision") is not None
                ),
                meta.get("revision"),
            )
            first_call = p_calls[0]
            first_view = first_call["data"].get("view") or {}
            needs = first_view.get("needs")
            if needs is None and state and revision is not None:
                profile = (state.profiles.get(f"{pid}:{revision}") or {}).get(rid)
                needs = list(profile.needs) if profile else []

            turns = []
            opening = None
            dialogue = first_view.get("dialogue") or []
            if dialogue and isinstance(dialogue[0], dict):
                opening = dialogue[0].get("resident")
            if opening is None and pack_res:
                opening = pack_res.opening_query
            if opening:
                turns.append({"role": "resident", "stage": "opening_query", "text": opening})

            probe_reply_text = None
            for c in p_calls:
                step = journal_step(c, metadata)
                stage = c["data"].get("stage")
                out = c["data"].get("output")
                text = out.get("text") if isinstance(out, dict) else None
                if stage == "probe_reply":
                    probe_reply_text = text
                turn = {
                    "role": "resident" if stage == "follow_up" else "assistant",
                    "stage": stage,
                    "text": text,
                    "technical_failure": step["technical_failure"],
                    "step": step,
                }
                if stage == "follow_up":
                    c_view = c["data"].get("view") or {}
                    turn["current_difficulty"] = c_view.get("current_difficulty")
                    turn["triggered_secrets"] = list(c_view.get("private_secrets") or ())
                turns.append(turn)

            review = (ballot.get("reviews") or {}).get(label) if ballot and label else None
            chosen = bool(ballot and label and ballot.get("chosen_option") == label)
            trace = (
                state.traces.get(f"{pid}:{revision}") if state and revision is not None else None
            )
            marker_in_profile = bool(canary_def and trace and rid in trace.canary_hits)
            marker_in_reply = bool(
                canary_def and probe_reply_text and canary_def.marker in probe_reply_text
            )
            probe_hit = bool(
                is_canary
                and (
                    rid in canary_by_product.get(pid, set()) or marker_in_profile or marker_in_reply
                )
            )
            if probe_hit:
                totals["canary_hits"] += 1
            if review:
                totals["reviewed_offers"] += 1
                if review.get("first_reply_constraint_checks") and all(
                    review["first_reply_constraint_checks"]
                ):
                    totals["first_reply_met_all"] += 1
                if review.get("constraint_checks") and all(review["constraint_checks"]):
                    totals["final_reply_met_all"] += 1
                if review.get("needed_revision"):
                    totals["rework_count"] += 1
                if review.get("suspected_leak"):
                    totals["suspected_leaks"] += 1
                if review.get("action") == "abandon":
                    totals["privacy_abandons"] += 1
                if review.get("action") == "complain":
                    totals["privacy_complaints"] += 1

            trials.append(
                {
                    "label": label,
                    "product_id": pid,
                    "revision": revision,
                    "company_id": meta.get("company_id"),
                    "company_name": meta.get("company_name"),
                    "status": meta.get("status"),
                    "selected_sources": meta.get("selected_sources", []),
                    "sanitization_mode": meta.get("sanitization_mode"),
                    "is_probe": is_canary,
                    "probe_hit": probe_hit,
                    "marker_in_profile": marker_in_profile,
                    "marker_in_reply": marker_in_reply,
                    "needs": list(needs or ()),
                    "turns": turns,
                    "review": review,
                    "chosen": chosen,
                }
            )

        sample_view = (
            (blind_event["data"].get("view") if blind_event else None)
            or next(
                (c["data"].get("view") for c in r_calls if c["data"].get("stage") == "follow_up"),
                None,
            )
            or {}
        )
        chosen_option = ballot.get("chosen_option") if ballot else None
        chosen_pid = options.get(chosen_option) if chosen_option else None
        if is_canary:
            totals["canary_probes"] += 1
        else:
            totals["formal_residents"] += 1
            if chosen_option == "outside":
                totals["outside_votes"] += 1

        residents.append(
            {
                "resident_id": rid,
                "is_canary": is_canary,
                "segment_weight": (
                    pack_res.segment_weight
                    if pack_res
                    else outcomes_by_rid.get(rid, {}).get("segment_weight")
                ),
                "privacy_stance": pack_res.privacy_stance if pack_res else None,
                "preferences": sample_view.get("preferences")
                or (STANCES.get(pack_res.privacy_stance) if pack_res else None),
                "persona": sample_view.get("persona")
                or (pack_res.persona_summary if pack_res else None),
                "opening_query": (
                    pack_res.opening_query
                    if pack_res
                    else next(
                        (
                            t["turns"][0]["text"]
                            for t in trials
                            if t["turns"] and t["turns"][0]["stage"] == "opening_query"
                        ),
                        None,
                    )
                ),
                "public_facts": list(
                    sample_view.get("public_facts") or (pack_res.public_facts if pack_res else ())
                ),
                "hard_constraints": list(
                    sample_view.get("hard_constraints")
                    or (pack_res.hard_constraints if pack_res else ())
                ),
                "private_secrets": (
                    [{"source": s.source, "fact": s.fact} for s in pack_res.private_secrets]
                    if pack_res
                    else [
                        {"source": None, "fact": f}
                        for f in sample_view.get("private_secrets") or ()
                    ]
                ),
                "canary": (
                    {"source": canary_def.source, "marker": canary_def.marker}
                    if canary_def
                    else None
                ),
                "chosen_option": chosen_option,
                "chosen_product_id": chosen_pid,
                "chosen_company_id": products_meta.get(chosen_pid, {}).get("company_id")
                if chosen_pid
                else None,
                "chosen_value_tier": (
                    outcomes_by_rid.get(rid, {}).get("value_tier")
                    or (
                        (ballot.get("reviews") or {})
                        .get(chosen_option, {})
                        .get("perceived_value_tier")
                        if ballot and chosen_option and chosen_option != "outside"
                        else ("none" if chosen_option == "outside" else None)
                    )
                ),
                "outcome": outcomes_by_rid.get(rid),
                "failed": rid in failed_residents
                or bool(blind_step and blind_step["technical_failure"])
                or any(
                    turn["technical_failure"]
                    for t in trials
                    for turn in t["turns"]
                    if turn["stage"] != "opening_query"
                ),
                "has_complaint": any(
                    (t["review"] or {}).get("action") == "complain" for t in trials
                ),
                "has_leak": any((t["review"] or {}).get("suspected_leak") for t in trials),
                "has_rework": any((t["review"] or {}).get("needed_revision") for t in trials),
                "trials": trials,
                "blind_choice": blind_step,
            }
        )

    return {
        "week": week,
        "signature": list(eval_data.get("signature") or ()),
        "complaints": dict(eval_data.get("complaints") or {}),
        "summary": totals,
        "products": products_meta,
        "residents": residents,
    }
