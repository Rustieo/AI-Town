"""Offline decision replay: saved observations, a model's decisions, no kernel.

Every `decision` event of an exported run keeps the full observation the company saw.
Replaying those observations to the model measures, without advancing any world:

- legality: the proposal is one of `available_actions` (action, target and option);
- agreement with the decision the run made (rules or expected-utility baseline);
- stability: how many distinct choices repeated requests produce for one observation;
- cost: calls, tokens, prefix-cache hits, reasoning tokens and latency;
- thinking: how often the situational policy switched it on, and why.

The run's own decisions are not changed; nothing is written back.
"""

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from statistics import mean

from .agents import SYSTEM_PROMPT, DeepSeekAgent
from .anonymity import leaks
from .llm import BudgetExceeded, Tally, request_settings
from .settings import Settings

# Decisions about obligations, where a model and the baselines can differ the most.
CONDUCT = {"set_practice", "implement_control", "respond_inquiry", "appeal", "self_report"}


def choice(proposal: dict) -> tuple:
    """A hashable key for what was chosen; the reason does not count."""
    option = proposal.get("option")
    return (
        proposal["action"],
        proposal.get("target_id"),
        json.dumps(option, sort_keys=True) if option is not None else None,
    )


def legal(proposal: dict, observation: dict) -> bool:
    """Whether a proposal is one of the offered actions. A transfer's amount is the
    company's to choose up to the offered limit; a guidance request may add cosigners."""
    option = proposal.get("option")
    for a in observation.get("available_actions", []):
        if a["action"] != proposal["action"] or a["target_id"] != proposal.get("target_id"):
            continue
        if a["action"] == "transfer_cash":
            try:
                amount = float((option or {}).get("amount"))
            except (TypeError, ValueError):
                return False
            return 0 < amount <= a.get("max_amount", 0)
        if a["action"] == "request_guidance" and isinstance(option, dict):
            option = {k: v for k, v in option.items() if k != "cosigners"}
        if a.get("option") == option:
            return True
    return False


def offers_conduct(observation: dict) -> bool:
    return any(a["action"] in CONDUCT for a in observation.get("available_actions", []))


def select(export: dict, conduct_only: bool = False, limit: int | None = None) -> list[dict]:
    """Decision events of an export, oldest first."""
    chosen = [
        e
        for e in export["events"]
        if e["kind"] == "decision"
        and "observation" in e["data"]
        and (not conduct_only or offers_conduct(e["data"]["observation"]))
    ]
    return chosen[:limit] if limit else chosen


def replay(
    export: dict,
    settings: Settings,
    repeats: int = 1,
    conduct_only: bool = False,
    limit: int | None = None,
    max_calls: int | None = None,
    transport=None,
    workers: int = 4,
    on_progress=None,
) -> dict:
    """Decisions run `workers` at a time, their repeats one after another. `on_progress`
    receives the report so far after every finished decision, so an interruption keeps
    what was paid for."""
    events = select(export, conduct_only, limit)
    found = leaks(SYSTEM_PROMPT) + leaks([e["data"]["observation"] for e in events])
    if found:
        raise ValueError(
            "observations name real-world entities a model could recall: "
            + ", ".join(sorted(set(found)))
        )
    tally = Tally(max_calls)
    agent = DeepSeekAgent(settings, transport, tally)
    done: dict[int, dict] = {}
    stopped = None

    def report() -> dict:
        rows = [done[i] for i in sorted(done)]
        return {
            "settings": {
                "model": settings.model,
                "repeats": repeats,
                "workers": workers,
                **request_settings(settings),
            },
            "summary": {**summarize(rows, tally), "stopped": stopped},
            "decisions": rows,
        }

    def one(event: dict) -> dict:
        # A decision is replayed with all its repeats or not at all.
        decisions = [agent.decide(event["data"]["observation"]) for _ in range(repeats)]
        return row(event, decisions)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(one, event): i for i, event in enumerate(events)}
        for future in as_completed(futures):
            if future.cancelled():
                continue
            try:
                done[futures[future]] = future.result()
            except BudgetExceeded as error:
                stopped = stopped or str(error)
                for pending in futures:
                    pending.cancel()
                continue
            if on_progress is not None:
                on_progress(report())
    return report()


def row(event: dict, decisions: list) -> dict:
    observation = event["data"]["observation"]
    original = event["data"]["proposal"]
    runs = []
    for decision in decisions:
        proposal = decision.proposal.model_dump()
        failed = decision.audit["technical_failure"]
        runs.append(
            {
                "proposal": proposal,
                "technical_failure": failed,
                "legal": None if failed else legal(proposal, observation),
                "agrees": None if failed else choice(proposal) == choice(original),
                "cited_obligations": decision.audit.get("cited_obligations", []),
                "thinking": decision.audit["thinking"],
                "thinking_triggers": decision.audit["thinking_triggers"],
                "attempts": [
                    {k: v for k, v in a.items() if k != "response"}
                    for a in decision.audit["attempts"]
                ],
            }
        )
    answered = [r for r in runs if not r["technical_failure"]]
    return {
        "event_id": event["id"],
        "week": observation.get("week"),
        "company_id": event["actor"],
        "original": original,
        "original_policy": event["data"]["audit"].get("policy_version"),
        "distinct_choices": len({choice(r["proposal"]) for r in answered}),
        "runs": runs,
    }


def rate(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def summarize(rows: list[dict], tally: Tally) -> dict:
    runs = [r for row in rows for r in row["runs"]]
    attempts = [a for r in runs for a in r["attempts"]]
    by_action: dict[str, list] = {}
    for row in rows:
        by_action.setdefault(row["original"]["action"], []).extend(r["agrees"] for r in row["runs"])
    answered = [
        row["distinct_choices"]
        for row in rows
        if any(not r["technical_failure"] for r in row["runs"])
    ]
    prompt = tally.usage.get("prompt_tokens", 0)
    latencies = [a["latency_s"] for a in attempts if "latency_s" in a]
    # Repeats of one observation hit the cache almost fully; the first request of each
    # decision shows what a run would see.
    first = [
        a["usage"]
        for row in rows
        if row["runs"]
        for a in row["runs"][0]["attempts"][-1:]
        if a.get("usage")
    ]
    first_prompt = sum(u["prompt_tokens"] for u in first)
    return {
        "decisions": len(rows),
        "requests": tally.calls,
        "technical_failure_rate": rate([r["technical_failure"] for r in runs]),
        "legal_rate": rate([r["legal"] for r in runs]),
        "agreement_rate": rate([r["agrees"] for r in runs]),
        "agreement_by_original_action": {k: rate(v) for k, v in sorted(by_action.items())},
        "citation_rate": rate(
            [bool(r["cited_obligations"]) for r in runs if r["proposal"]["action"] in CONDUCT]
        ),
        "mean_distinct_choices": mean(answered) if answered else None,
        "chosen_actions": dict(Counter(r["proposal"]["action"] for r in runs)),
        "error_types": dict(Counter(a["error_type"] for a in attempts if "error_type" in a)),
        "finish_reasons": dict(
            Counter(a["finish_reason"] for a in attempts if a.get("finish_reason"))
        ),
        "tokens": tally.usage,
        "cache_hit_rate": tally.usage.get("cache_hit_tokens", 0) / prompt if prompt else None,
        "first_call_cache_hit_rate": (
            sum(u["cache_hit_tokens"] for u in first) / first_prompt if first_prompt else None
        ),
        "mean_first_call_prompt_tokens": first_prompt / len(first) if first else None,
        "thinking_rate": rate([r["thinking"] == "enabled" for r in runs]),
        "thinking_triggers": dict(Counter(t for r in runs for t in r["thinking_triggers"])),
        "mean_latency_s": round(mean(latencies), 3) if latencies else None,
        "served_models": dict(
            Counter(a["usage"]["served_model"] for a in attempts if a.get("usage"))
        ),
    }
