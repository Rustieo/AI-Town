"""The shared DeepSeek client: provider-default sampling, retries, usage, budget, replay."""

import json
import sqlite3

import httpx
import pytest

from ai_town.agents import DeepSeekAgent
from ai_town.llm import (
    OPENROUTER_REQUEST_VERSION,
    REQUEST_VERSION,
    BudgetExceeded,
    Tally,
    complete,
    request_settings,
)
from ai_town.models import Proposal, RoleBudget, Scenario
from ai_town.replay import replay
from ai_town.service import TownService
from ai_town.settings import Settings
from ai_town.storage import ConflictError

WAIT = {"action": "wait", "target_id": None, "reason": "等待"}


def answer(content=WAIT, finish="stop", usage=None, model="deepseek-flash"):
    return httpx.Response(
        200,
        json={
            "model": model,
            "system_fingerprint": "fp-1",
            "choices": [
                {
                    "message": {
                        "content": content if isinstance(content, str) else json.dumps(content),
                        "reasoning_content": "……",
                    },
                    "finish_reason": finish,
                }
            ],
            "usage": usage
            or {
                "prompt_tokens": 1000,
                "completion_tokens": 300,
                "prompt_cache_hit_tokens": 800,
                "prompt_cache_miss_tokens": 200,
                "completion_tokens_details": {"reasoning_tokens": 250},
            },
        },
    )


def settings(**changes):
    return Settings(api_key="test", backoff=0, **changes)


def sequence(*responses):
    """A transport answering with each response in turn; exceptions are raised."""
    sent = []
    pending = list(responses)

    def handle(request):
        sent.append(json.loads(request.content))
        item = pending.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return httpx.MockTransport(handle), sent


def test_requests_leave_sampling_and_thinking_to_the_provider():
    transport, sent = sequence(answer(), answer())
    output, _ = complete(settings(), "m", "system", "{}", Proposal, None, transport)
    assert output.action == "wait"
    body = sent[0]
    assert body["response_format"] == {"type": "json_object"}
    for key in ("temperature", "top_p", "max_tokens", "thinking", "reasoning_effort"):
        assert key not in body
    complete(settings(max_tokens=4000), "m", "system", "{}", Proposal, None, transport)
    assert sent[1]["max_tokens"] == 4000


def test_thinking_is_switched_only_when_configured(monkeypatch):
    transport, sent = sequence(answer())
    decision = DeepSeekAgent(settings(thinking="disabled"), transport).decide({})
    assert sent[0]["thinking"] == {"type": "disabled"}
    assert decision.audit["thinking"] == "disabled"
    monkeypatch.setenv("DEEPSEEK_THINKING", "off")
    with pytest.raises(ValueError, match="DEEPSEEK_THINKING"):
        Settings.from_env()


def test_transport_failures_back_off_without_using_up_output_attempts():
    transport, sent = sequence(
        httpx.Response(429, headers={"retry-after": "0"}),
        httpx.Response(503, text="<html>busy</html>"),
        httpx.ConnectTimeout("slow"),
        answer(finish="insufficient_system_resource"),
        answer(),
    )
    output, attempts = complete(settings(), "m", "s", "{}", Proposal, None, transport)
    assert output is not None and len(sent) == 5
    assert [a.get("error_type") for a in attempts[:4]] == [
        "HTTPStatusError",
        "HTTPStatusError",
        "ConnectTimeout",
        "RemoteProtocolError",
    ]
    assert all("retry_after_s" in a for a in attempts[:4])

    transport, sent = sequence(*[httpx.Response(503)] * 3)
    output, attempts = complete(settings(retries=2), "m", "s", "{}", Proposal, None, transport)
    assert output is None and len(attempts) == 3


def test_truncated_empty_and_invalid_outputs_get_one_more_attempt():
    transport, _ = sequence(answer(finish="length"), answer(""))
    output, attempts = complete(settings(), "m", "s", "{}", Proposal, None, transport)
    assert output is None
    assert [a["error_type"] for a in attempts] == ["truncated", "empty_content"]

    transport, _ = sequence(answer("not json"), answer())
    output, attempts = complete(settings(), "m", "s", "{}", Proposal, None, transport)
    assert output is not None and attempts[0]["error_type"] == "ValidationError"

    transport, sent = sequence(httpx.Response(402), answer())
    output, attempts = complete(settings(), "m", "s", "{}", Proposal, None, transport)
    assert output is None and len(sent) == 1


def test_usage_records_cache_reasoning_and_the_served_model():
    tally = Tally()
    transport, _ = sequence(answer())
    _, attempts = complete(settings(), "m", "s", "{}", Proposal, tally, transport)
    usage = attempts[0]["usage"]
    assert usage["served_model"] == "deepseek-flash"
    assert usage["system_fingerprint"] == "fp-1"
    assert attempts[0]["finish_reason"] == "stop" and "latency_s" in attempts[0]
    assert tally.calls == 1
    assert tally.usage == {
        "prompt_tokens": 1000,
        "completion_tokens": 300,
        "cache_hit_tokens": 800,
        "cache_miss_tokens": 200,
        "reasoning_tokens": 250,
    }
    with pytest.raises(BudgetExceeded):
        DeepSeekAgent(settings(), transport, Tally(max_calls=0)).decide({})


def deepseek_run(tmp_path, transport, **scenario):
    service = TownService(
        Settings(api_key="test", backoff=0, database=str(tmp_path / "town.sqlite3")), transport
    )
    run = service.create(Scenario(strategy="deepseek", decision_interval=1, **scenario))
    return service, run


def test_the_single_agent_counts_against_the_run_budget(tmp_path):
    transport = httpx.MockTransport(lambda request: answer())
    service, run = deepseek_run(tmp_path, transport, weeks=10, role_budget=RoleBudget(max_calls=6))
    meta = run["metadata"]
    assert meta["model_request"] == REQUEST_VERSION
    assert meta["model_temperature"] == meta["model_thinking"] == "provider_default"
    result = service.advance(run["id"], 2)
    usage = result["metrics"]["model_usage"]
    # Three companies decide every week.
    assert usage["calls"] == 6 and usage["reasoning_tokens"] == 1500
    assert usage["cache_hit_rate"] == 0.8
    assert usage["served_models"] == {"deepseek-flash": 6}
    with pytest.raises(ConflictError, match="invalid"):
        service.advance(run["id"], 1)
    assert service.store.get(run["id"])["status"] == "invalid"


def test_a_run_with_other_request_settings_does_not_resume(tmp_path):
    service, run = deepseek_run(tmp_path, httpx.MockTransport(lambda request: answer()))
    with sqlite3.connect(service.store.path) as db:
        metadata = {**run["metadata"], "model_request": "temperature-0"}
        db.execute("UPDATE runs SET metadata=? WHERE id=?", (json.dumps(metadata), run["id"]))
    with pytest.raises(ConflictError, match="model requests"):
        service.advance(run["id"], 1)

    service, run = deepseek_run(tmp_path / "other", httpx.MockTransport(lambda r: answer()))
    assert run["metadata"]["model_thinking"] == "provider_default"
    service.settings = Settings(
        api_key="test", backoff=0, thinking="disabled", database=service.settings.database
    )
    with pytest.raises(ConflictError, match="model_thinking"):
        service.advance(run["id"], 1)


def test_replay_scores_saved_observations_without_touching_the_run(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(
        Scenario(strategy="rules", weeks=12, decision_interval=1, rule_pack="cross-border-v1")
    )
    service.advance(run["id"], 12)
    export = service.export(run["id"])

    def first_offered(request):
        observation = json.loads(json.loads(request.content)["messages"][1]["content"])
        # Prefer an action with an option: the replay must key and compare options.
        offered = observation["available_actions"]
        action = next((a for a in offered if a.get("option")), offered[0])
        keys = ("action", "target_id", "option")
        return answer({**{k: action.get(k) for k in keys}, "reason": "R-46 照抄第一项"})

    report = replay(
        export, settings(), repeats=2, limit=4, transport=httpx.MockTransport(first_offered)
    )
    summary = report["summary"]
    assert summary["decisions"] == 4 and summary["requests"] == 8
    assert summary["legal_rate"] == 1.0 and summary["technical_failure_rate"] == 0
    assert summary["mean_distinct_choices"] == 1
    assert summary["cache_hit_rate"] == 0.8 and summary["stopped"] is None
    assert report["settings"]["model_request"] == REQUEST_VERSION

    stopped = replay(
        export,
        settings(),
        repeats=2,
        limit=4,
        max_calls=3,
        workers=1,
        transport=httpx.MockTransport(first_offered),
    )["summary"]
    assert stopped["decisions"] == 1 and "budget" in stopped["stopped"]


# Encoding, situational thinking and concurrency ------------------------------------


def opening_observation():
    from ai_town.kernel import Kernel
    from ai_town.observations import company_observation

    k = Kernel(Scenario(strategy="rules", weeks=10, rule_pack="cross-border-v1"))
    k.world.week = 2
    return company_observation(k.world, "A", pack=k.scenario.rule_pack, limit=16000)


def test_model_text_puts_what_changes_least_first_and_drops_bookkeeping():
    from ai_town.encoding import encode

    observation = opening_observation()
    observation["feedback"] = [
        {"id": "e1", "company_id": "A", "visibility": ["A"], "version": "v1", "statement_id": None}
    ]
    text = encode(observation)
    sent = json.loads(text)
    keys = list(sent)
    assert keys[0] == "rulebook" and keys[1] == "company"
    assert keys[-2:] == ["available_actions", "week"]
    assert list(sent["company"])[:3] == ["id", "profile", "objectives"]
    assert "observation_meta" not in sent and ", " not in text[:200]
    assert sent["feedback"] == [{"id": "e1"}]
    assert all("steps" not in a for a in sent["available_actions"])
    # The kernel's observation itself is untouched.
    assert "observation_meta" in observation and "visibility" in observation["feedback"][0]


def test_thinking_follows_the_situation():
    from ai_town.thinking import THINKING_POLICY, thinking_for, triggers

    quiet = opening_observation()
    assert triggers(quiet) == []
    review = {**quiet, "week": 13}
    assert triggers(review) == ["strategy_review"]
    inquiry = {
        **quiet,
        "cases": [
            {"opened_week": 1, "obligation_ids": ["R-46"], "inquiry": {"status": "open"}},
            {"opened_week": 2, "obligation_ids": ["safety"]},
        ],
        "orders": [{"status": "open"}],
    }
    assert triggers(inquiry) == ["open_inquiry", "order_in_force", "new_case"]
    sanction = {
        **quiet,
        "enforcement_record": {
            "recent_decisions": [{"week": 1, "obligation_id": "R-46", "outcome": "violation"}]
        },
    }
    assert triggers(sanction) == ["recent_sanction"]
    assert triggers({"week": 3}, "draft") == ["protocol:draft"]
    assert triggers({"week": 13, "rulebook": {}}, "speech") == []
    situational = settings(thinking="situational")
    assert thinking_for(situational, []) == "disabled"
    assert thinking_for(situational, ["open_inquiry"]) == "enabled"
    assert thinking_for(settings(), ["open_inquiry"]) is None
    assert request_settings(situational)["model_thinking"] == THINKING_POLICY

    transport, sent = sequence(answer(), answer())
    agent = DeepSeekAgent(situational, transport)
    assert agent.decide(quiet).audit["thinking"] == "disabled"
    audit = agent.decide(review).audit
    assert audit["thinking"] == "enabled" and audit["thinking_triggers"] == ["strategy_review"]
    assert [b["thinking"] for b in sent] == [{"type": "disabled"}, {"type": "enabled"}]


def test_companies_are_asked_at_once_with_the_same_outcome():
    import threading
    import time

    from ai_town.kernel import Kernel

    lock = threading.Lock()
    active = peak = 0

    def handle(request):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        observation = json.loads(json.loads(request.content)["messages"][1]["content"])
        first = observation["available_actions"][0]
        return answer({"action": first["action"], "target_id": first["target_id"], "reason": "x"})

    def run(concurrent):
        agent = DeepSeekAgent(settings(), httpx.MockTransport(handle))
        agent.concurrent = concurrent
        k = Kernel(Scenario(strategy="deepseek", weeks=6, decision_interval=1, seed=3))
        events = [e for _ in range(6) for e in k.tick(agent)]
        return k.world.model_dump(), [(e.kind, e.actor) for e in events]

    sequential = run(False)
    assert peak == 1
    assert run(True) == sequential
    assert peak == 3


def test_replay_reports_progress_and_thinking():
    from ai_town.agents import RuleAgent
    from ai_town.kernel import Kernel

    k = Kernel(
        Scenario(strategy="rules", weeks=4, decision_interval=1, rule_pack="cross-border-v1")
    )
    events = [e.model_dump() for _ in range(4) for e in k.tick(RuleAgent())]
    seen = []
    report = replay(
        {"events": events},
        settings(thinking="situational"),
        limit=3,
        transport=httpx.MockTransport(lambda request: answer()),
        on_progress=lambda r: seen.append(r["summary"]["decisions"]),
    )
    assert sorted(seen) == [1, 2, 3]
    summary = report["summary"]
    # Week 1 is a strategy review for every company; the rest are quiet.
    assert summary["thinking_triggers"] == {"strategy_review": 3}
    assert summary["thinking_rate"] == 1.0
    assert summary["first_call_cache_hit_rate"] == 0.8


# OpenRouter --------------------------------------------------------------------------------


def openrouter(**changes):
    defaults = {
        "api_key": "test",
        "backoff": 0,
        "provider": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemma-4-31b-it",
    }
    return Settings(**(defaults | changes))


def routed(content=WAIT, finish="stop", upstream="Crusoe"):
    return httpx.Response(
        200,
        json={
            "model": "google/gemma-4-31b-it",
            "provider": upstream,
            "choices": [
                {
                    "message": {"content": json.dumps(content), "reasoning": "……"},
                    "finish_reason": finish,
                }
            ],
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 300,
                "prompt_tokens_details": {"cached_tokens": 600},
                "completion_tokens_details": {"reasoning_tokens": 120},
                "cost": 0.00034,
            },
        },
    )


def test_openrouter_requests_switch_reasoning_and_route_to_capable_upstreams():
    urls = []
    sent = []

    def handle(request):
        urls.append(str(request.url))
        sent.append(json.loads(request.content))
        return routed()

    transport = httpx.MockTransport(handle)
    output, _ = complete(
        openrouter(), "google/gemma-4-31b-it", "s", "{}", Proposal, None, transport
    )
    assert output.action == "wait"
    assert urls[0] == "https://openrouter.ai/api/v1/chat/completions"
    body = sent[0]
    assert body["response_format"] == {"type": "json_object"}
    # Only upstreams that honour every parameter sent, and none that keep the prompts.
    assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
    assert "thinking" not in body and "reasoning" not in body
    complete(openrouter(), "m", "s", "{}", Proposal, None, transport, "enabled")
    complete(openrouter(), "m", "s", "{}", Proposal, None, transport, "disabled")
    assert [b["reasoning"] for b in sent[1:]] == [{"enabled": True}, {"enabled": False}]
    pinned = openrouter(upstreams=("Crusoe", "Parasail"), quantizations=("bf16", "fp8"))
    complete(pinned, "m", "s", "{}", Proposal, None, transport)
    assert sent[-1]["provider"] == {
        "require_parameters": True,
        "data_collection": "deny",
        "order": ["Crusoe", "Parasail"],
        "allow_fallbacks": False,
        "quantizations": ["bf16", "fp8"],
    }


def test_openrouter_usage_records_cache_reasoning_upstream_and_cost():
    tally = Tally()
    transport, _ = sequence(routed())
    _, attempts = complete(openrouter(), "m", "s", "{}", Proposal, tally, transport)
    usage = attempts[0]["usage"]
    assert usage["served_model"] == "google/gemma-4-31b-it@Crusoe"
    assert usage["cost"] == 0.00034
    assert tally.usage == {
        "prompt_tokens": 1000,
        "completion_tokens": 300,
        "cache_hit_tokens": 600,
        "cache_miss_tokens": 400,
        "reasoning_tokens": 120,
    }


def test_openrouter_upstream_failures_are_retried_as_transport_failures():
    transport, sent = sequence(
        httpx.Response(200, json={"error": {"code": 502, "message": "upstream"}}),
        routed(finish="error"),
        routed(),
    )
    output, attempts = complete(openrouter(), "m", "s", "{}", Proposal, None, transport)
    assert output is not None and len(sent) == 3
    assert [a["error_type"] for a in attempts[:2]] == ["RemoteProtocolError"] * 2
    # Out of credits stops at once.
    transport, sent = sequence(httpx.Response(402), routed())
    output, _ = complete(openrouter(), "m", "s", "{}", Proposal, None, transport)
    assert output is None and len(sent) == 1


def test_the_agent_audits_the_provider_and_its_request_version():
    transport, _ = sequence(routed())
    decision = DeepSeekAgent(openrouter(), transport).decide({})
    assert decision.audit["provider"] == "openrouter"
    assert decision.audit["model"] == "google/gemma-4-31b-it"
    assert decision.audit["model_request"] == OPENROUTER_REQUEST_VERSION
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        DeepSeekAgent(openrouter(api_key=""), transport).decide({})
    meta = request_settings(openrouter(upstreams=("Crusoe",)))
    assert meta["model_provider"] == "openrouter"
    assert meta["model_request"] == OPENROUTER_REQUEST_VERSION
    assert meta["model_routing"]["order"] == ["Crusoe"]
    assert request_settings(settings())["model_provider"] == "deepseek"
    assert "model_routing" not in request_settings(settings())


def test_each_provider_reads_its_own_settings(monkeypatch):
    for name in ("THINKING", "MODEL", "PROVIDERS", "QUANTIZATIONS", "DATA_COLLECTION"):
        monkeypatch.delenv(f"OPENROUTER_{name}", raising=False)
    monkeypatch.setenv("AI_TOWN_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    monkeypatch.setenv("OPENROUTER_THINKING", "situational")
    monkeypatch.setenv("OPENROUTER_PROVIDERS", "Crusoe, Parasail,")
    loaded = Settings.from_env()
    assert loaded.provider == "openrouter" and loaded.api_key == "or-key"
    assert loaded.base_url == "https://openrouter.ai/api/v1"
    assert loaded.model == "google/gemma-4-31b-it"
    assert loaded.thinking == "situational" and loaded.key_name == "OPENROUTER_API_KEY"
    assert loaded.upstreams == ("Crusoe", "Parasail") and loaded.data_collection == "deny"
    # The provider can also be chosen explicitly; DeepSeek keeps its own variables.
    assert Settings.from_env("deepseek").provider == "deepseek"
    monkeypatch.setenv("OPENROUTER_THINKING", "maybe")
    with pytest.raises(ValueError, match="OPENROUTER_THINKING"):
        Settings.from_env()
    with pytest.raises(ValueError, match="provider"):
        Settings.from_env("other")
    with pytest.raises(ValueError, match="web tools"):
        openrouter(web_search=True)


def test_a_run_continues_only_with_the_provider_it_started_with(tmp_path):
    service, run = deepseek_run(tmp_path, httpx.MockTransport(lambda request: answer()))
    assert run["metadata"]["model_provider"] == "deepseek"
    # Runs saved before providers were recorded were DeepSeek's and still continue.
    with sqlite3.connect(service.store.path) as db:
        metadata = {k: v for k, v in run["metadata"].items() if k != "model_provider"}
        db.execute("UPDATE runs SET metadata=? WHERE id=?", (json.dumps(metadata), run["id"]))
    service.advance(run["id"], 1)
    service.settings = openrouter(model="deepseek-flash", database=service.settings.database)
    with pytest.raises(ConflictError, match="model_provider"):
        service.advance(run["id"], 1)


def test_journal_preserves_initial_messages_and_unsuccessful_replies():
    from ai_town.journal import journal_step

    view = opening_observation()
    transport, sent = sequence(answer("invalid"), answer(""))
    decision = DeepSeekAgent(settings(), transport).decide(view)
    event = {
        "kind": "decision",
        "week": 1,
        "data": {
            "observation": view,
            "proposal": decision.proposal.model_dump(),
            "audit": decision.audit,
        },
    }
    step = journal_step(event, {})
    assert step["messages"] == sent[0]["messages"]
    assert step["view"] == json.loads(sent[0]["messages"][1]["content"])
    assert not step["reconstructed"]
    assert [a["content"] for a in step["calls"]] == ["invalid", ""]
    assert step["technical_failure"] and step["output"]["action"] == "wait"
    del decision.audit["attempts"][0]["input_messages"]
    restored = journal_step(event, {})
    assert restored["reconstructed"] and restored["messages"] == sent[0]["messages"]
