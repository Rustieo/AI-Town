"""Web tool protocol, isolation, limits and disabled compatibility."""

import json
import sqlite3
from dataclasses import replace

import httpx
import pytest
from test_llm import answer, opening_observation

from ai_town.agents import SYSTEM_PROMPT, DeepSeekAgent, RuleAgent
from ai_town.encoding import encode
from ai_town.journal import journal_step
from ai_town.kernel import Kernel
from ai_town.llm import WEB_TOOLS, BudgetExceeded, Tally, WebSession, public_url
from ai_town.models import Scenario
from ai_town.prompts import WEB_TOOL_GUIDANCE
from ai_town.settings import Settings


def tool(name, **args):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "reasoning_content": "reason",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {"name": name, "arguments": json.dumps(args)},
                            }
                        ],
                    },
                }
            ]
        },
    )


def test_search_open_decision_and_audit():
    requests = []
    replies = [
        tool("search", query="AI testing after:2026"),
        httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.org/a",
                        "title": "t",
                        "summary": "s",
                        "date": "2026-10-01",
                    }
                ]
            },
        ),
        tool("open", ref_id="web0"),
        httpx.Response(200, json={"title": "t", "content": "x" * 200}),
        answer(),
    ]

    def handle(r):
        requests.append((r.url.path, json.loads(r.content)))
        return replies.pop(0)

    tally = Tally()
    obs = opening_observation()
    original = json.dumps(obs)
    decision = DeepSeekAgent(
        Settings(api_key="test", web_search=True, web_content_chars=100),
        httpx.MockTransport(handle),
        tally,
    ).decide(obs)
    assert decision.proposal.action == "wait" and not decision.audit["technical_failure"]
    assert tally.calls == 5
    assert requests[1] == (
        "/v1/tools/search",
        {"query": "AI testing after:2026", "count": 5, "need_content": False},
    )
    assert requests[3][1] == {"url": "https://example.org/a"}
    assert requests[4][1]["messages"][2]["reasoning_content"] == "reason"
    assert decision.audit["attempts"][3]["result"]["truncated"]
    event = {"kind": "decision", "week": 1, "data": {"observation": obs, "audit": decision.audit}}
    sent = [body for path, body in requests if path.endswith("/chat/completions")]
    archived = journal_step(event, {})["requests"]
    assert [{**r["parameters"], "messages": r["messages"]} for r in archived] == sent
    assert not any(r["reconstructed"] for r in archived)
    # Old archives kept the observations, responses and tool results, but no request body.
    legacy = {
        **decision.audit,
        "attempts": [
            {
                k: v
                for k, v in a.items()
                if k not in ("request_parameters", "input_messages", "added_messages")
            }
            for a in decision.audit["attempts"]
        ],
    }
    event["data"]["audit"] = legacy
    metadata = {
        "model_max_tokens": sent[0].get("max_tokens"),
        "web_search": True,
        "web_max_calls": Settings().web_max_calls,
    }
    restored = journal_step(event, metadata)["requests"]
    assert all(r["reconstructed"] for r in restored)
    assert [{**r["parameters"], "messages": r["messages"]} for r in restored] == sent
    assert json.dumps(obs) == original
    assert WebSession(Settings(), None).refs == {}


def test_disabled_request_and_rules_world_are_identical():
    bodies = []

    def handle(r):
        bodies.append(json.loads(r.content))
        return answer()

    base = Settings(api_key="test")
    for config in [base, replace(base, web_search=False)]:
        DeepSeekAgent(config, httpx.MockTransport(handle)).decide(opening_observation())
    assert bodies[0] == bodies[1] and "tools" not in bodies[0]
    assert bodies[0] == {
        "model": base.model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": encode(opening_observation())},
        ],
    }
    worlds = []
    for enabled in [False, True]:
        k = Kernel(Scenario(strategy="rules", weeks=10, seed=42))
        for _ in range(10):
            k.tick(RuleAgent())
        worlds.append(k.world.model_dump())
    assert worlds[0] == worlds[1]


def test_web_guidance_only_changes_system_and_tool_instructions():
    bodies = []

    def handle(request):
        bodies.append(json.loads(request.content))
        return answer()

    observation = opening_observation()
    for enabled in [False, True]:
        DeepSeekAgent(
            Settings(api_key="test", web_search=enabled), httpx.MockTransport(handle)
        ).decide(observation)
    disabled, enabled = bodies
    assert enabled["messages"][0]["content"] == SYSTEM_PROMPT + WEB_TOOL_GUIDANCE
    assert enabled["messages"][1:] == disabled["messages"][1:]
    assert enabled["tools"] == WEB_TOOLS
    assert enabled["tool_choice"] == "auto"
    assert "response_format" not in enabled


@pytest.mark.parametrize("web_enabled", [False, True])
@pytest.mark.parametrize(
    "previous_version", ["deepseek-request-v5-web-auto", "deepseek-request-v6-web-evidence"]
)
def test_previous_web_prompt_runs_remain_readable_but_cannot_advance(
    tmp_path, web_enabled, previous_version
):
    from ai_town.service import TownService
    from ai_town.storage import ConflictError

    def no_network(request):
        pytest.fail("old request versions must be rejected before network access")

    service = TownService(
        Settings(database=str(tmp_path / "test.sqlite3"), api_key="test", web_search=web_enabled),
        httpx.MockTransport(no_network),
    )
    run = service.create(Scenario(strategy="deepseek"))
    metadata = {**run["metadata"], "model_request": previous_version}
    with sqlite3.connect(service.store.path) as db:
        db.execute("UPDATE runs SET metadata=? WHERE id=?", (json.dumps(metadata), run["id"]))
    assert service.export(run["id"])["run"]["metadata"] == metadata
    with pytest.raises(ConflictError, match="model_request"):
        service.advance(run["id"], 1)


def test_failure_budget_and_tool_cap():
    session = WebSession(Settings(api_key="test", web_max_calls=1), Tally(max_calls=0))
    call = {"id": "c", "function": {"name": "search", "arguments": '{"query":"test"}'}}
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(402))) as client:
        with pytest.raises(BudgetExceeded):
            session.execute(client, call, [])
        session = WebSession(Settings(api_key="test"), None)
        audit = []
        assert session.execute(client, call, audit)["error"] == "HTTPStatusError"
        assert len(audit[0]["attempts"]) == 1
    responses = [tool("search", query="test"), httpx.Response(200, json={"results": []}), answer()]
    bodies = []

    def handle(r):
        bodies.append(json.loads(r.content))
        return responses.pop(0)

    d = DeepSeekAgent(
        Settings(api_key="test", web_search=True, web_max_calls=1), httpx.MockTransport(handle)
    ).decide({})
    assert not d.audit["technical_failure"] and "tools" not in bodies[-1]


@pytest.mark.parametrize(
    "url",
    [
        123,
        "file:///etc/passwd",
        "http://127.0.0.1/a",
        "http://localhost/a",
        "https://u:p@example.org",
        "http://169.254.169.254/a",
    ],
)
def test_open_rejects_nonpublic_urls(url):
    with pytest.raises((ValueError, TypeError)):
        public_url(url)


def test_transient_tool_failure_retries_and_retains_error_audit():
    responses = [httpx.Response(429), httpx.Response(200, json={"results": []})]
    tally = Tally(max_calls=2)
    session = WebSession(Settings(api_key="test", backoff=0), tally)
    audit = []
    with httpx.Client(transport=httpx.MockTransport(lambda r: responses.pop(0))) as client:
        result = session.execute(
            client,
            {"id": "x", "function": {"name": "search", "arguments": '{"query":"test"}'}},
            audit,
        )
    assert result == {"results": []} and tally.calls == 2
    assert audit[0]["attempts"][0]["http_status"] == 429
    assert audit[0]["billable"] is False


def test_switching_web_settings_cannot_resume_run(tmp_path):
    from ai_town.service import TownService
    from ai_town.storage import ConflictError

    service = TownService(Settings(database=str(tmp_path / "test.sqlite3"), api_key="test"))
    run = service.create(Scenario(strategy="deepseek"))
    service.settings = replace(service.settings, web_search=True)
    with pytest.raises(ConflictError, match="web_search"):
        service.advance(run["id"], 1)


def test_rules_with_web_enabled_have_identical_events_and_world(tmp_path):
    from ai_town.service import TownService

    exports = []
    for enabled in [False, True]:

        def no_network(request):
            pytest.fail("rules must never call web or model")

        service = TownService(
            Settings(web_search=enabled, database=str(tmp_path / f"{enabled}.sqlite3")),
            httpx.MockTransport(no_network),
        )
        run = service.create(
            Scenario(strategy="rules", weeks=20, seed=42, rule_pack="cross-border-v1")
        )
        service.advance(run["id"], 20)
        exports.append(service.export(run["id"]))
    assert exports[0]["state"] == exports[1]["state"]
    assert exports[0]["metrics"] == exports[1]["metrics"]
    assert [(e["kind"], e["data"]) for e in exports[0]["events"]] == [
        (e["kind"], e["data"]) for e in exports[1]["events"]
    ]


def test_parallel_requests_do_not_spend_open_budget():
    response = tool("search", query="first")
    payload = json.loads(response.content)
    calls = payload["choices"][0]["message"]["tool_calls"]
    calls.append(
        {
            "id": "c2",
            "type": "function",
            "function": {"name": "search", "arguments": '{"query":"second"}'},
        }
    )
    replies = [
        httpx.Response(200, json=payload),
        httpx.Response(
            200, json={"results": [{"url": "https://example.org", "title": "t", "summary": "s"}]}
        ),
        tool("open", ref_id="web0"),
        httpx.Response(200, json={"title": "t", "content": "s"}),
        answer(),
    ]
    sent = []

    def handle(r):
        sent.append(json.loads(r.content))
        return replies.pop(0)

    d = DeepSeekAgent(
        Settings(api_key="test", web_search=True, web_max_calls=2), httpx.MockTransport(handle)
    ).decide({})
    assert not d.audit["technical_failure"]
    assert sent[0]["tool_choice"] == "auto"
    assert sent[2]["tool_choice"] == "auto"
    assert "tool_choice" not in sent[-1]
    assert len([a for a in d.audit["attempts"] if a.get("billable")]) == 2


def test_references_do_not_cross_decisions_or_companies():
    first = WebSession(Settings(), None)
    first.refs["web0"] = "https://example.org/private-reference"
    second = WebSession(Settings(), None)

    def no_network(request):
        pytest.fail("unknown reference must not cause a request")

    with httpx.Client(transport=httpx.MockTransport(no_network)) as client:
        result = second.execute(
            client, {"id": "x", "function": {"name": "open", "arguments": '{"ref_id":"web0"}'}}, []
        )
    assert result == {"error": "invalid_tool_arguments"}


@pytest.mark.parametrize("search_first", [False, True])
def test_agent_can_finish_without_search_or_open(search_first):
    replies = []
    if search_first:
        replies = [
            tool("search", query="testing methods"),
            httpx.Response(200, json={"results": [{"url": "https://example.org/a"}]}),
        ]
    replies.append(answer())
    bodies = []

    def handle(request):
        assert request.url.path in {"/chat/completions", "/v1/chat/completions", "/v1/tools/search"}
        bodies.append(json.loads(request.content))
        return replies.pop(0)

    tally = Tally()
    decision = DeepSeekAgent(
        Settings(api_key="test", web_search=True), httpx.MockTransport(handle), tally
    ).decide(opening_observation())
    assert not decision.audit["technical_failure"]
    assert decision.proposal.action == "wait"
    assert tally.calls == (3 if search_first else 1)
    assert not replies
    assert bodies[0]["tool_choice"] == "auto"
    assert bodies[-1]["tool_choice"] == "auto"
    assert "tools" in bodies[-1]
