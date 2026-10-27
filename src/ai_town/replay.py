"""Offline decision replay: saved observations, a model's decisions, no kernel.

Every `decision` event of an exported run keeps the full observation the company saw.
Replaying those observations to the model measures, without advancing any world:

- legality: the proposal is one of `available_actions` (action, target and option);
- agreement with the decision the run made (rules or expected-utility baseline);
- stability: how many distinct choices repeated requests produce for one observation;
- cost: calls, tokens, prefix-cache hits, reasoning tokens and latency.

The run's own decisions are not changed; nothing is written back.
"""

import json
from collections import Counter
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
    return any(
        a["action"] == proposal["action"]
        and a["target_id"] == proposal.get("target_id")
        and a.get("option") == proposal.get("option")
        for a in observation.get("available_actions", [])
    )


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
) -> dict:
    events = select(export, conduct_only, limit)
    found = leaks(SYSTEM_PROMPT) + leaks([e["data"]["observation"] for e in events])
    if found:
        raise ValueError(
            "observations name real-world entities a model could recall: "
            + ", ".join(sorted(set(found)))
        )
    tally = Tally(max_calls)
    agent = DeepSeekAgent(settings, transport, tally)
    rows = []
    stopped = None
    for event in events:
        observation = event["data"]["observation"]
        original = event["data"]["proposal"]
        runs = []
        try:
            decisions = [agent.decide(observation) for _ in range(repeats)]
        except BudgetExceeded as error:
            # A decision is replayed with all its repeats or not at all.
            stopped = str(error)
            break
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
                    "attempts": [
                        {k: v for k, v in a.items() if k != "response"}
                        for a in decision.audit["attempts"]
                    ],
                }
            )
        answered = [r for r in runs if not r["technical_failure"]]
        rows.append(
            {
                "event_id": event["id"],
                "week": observation.get("week"),
                "company_id": event["actor"],
                "original": original,
                "original_policy": event["data"]["audit"].get("policy_version"),
                "distinct_choices": len({choice(r["proposal"]) for r in answered}),
                "runs": runs,
            }
        )
    return {
        "settings": {"model": settings.model, "repeats": repeats, **request_settings(settings)},
        "summary": {**summarize(rows, tally), "stopped": stopped},
        "decisions": rows,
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
        "mean_latency_s": round(mean(latencies), 3) if latencies else None,
        "served_models": dict(
            Counter(a["usage"]["served_model"] for a in attempts if a.get("usage"))
        ),
    }
