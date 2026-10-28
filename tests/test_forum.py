"""The industry forum (§7.5): schedule, public minutes, side talks between companies,
cross-company knowledge, budget, anonymity, and no change when the forum is off."""

import json

import httpx
import pytest

from ai_town.agents import RuleAgent
from ai_town.evaluation import forum_metrics, metrics
from ai_town.kernel import Kernel
from ai_town.llm import BudgetExceeded
from ai_town.models import (
    ForumConfig,
    OrganizationConfig,
    Product,
    RoleBudget,
    RulePack,
    Scenario,
    default_roles,
)
from ai_town.observations import company_observation
from ai_town.org.drivers import make_drivers
from ai_town.org.protocols import FORUM_SYSTEM_PROMPT, PROMPT_TEXTS
from ai_town.rulepack import load_pack
from ai_town.service import TownService, check_anonymity, make_agent
from ai_town.settings import Settings

FACT_B = "B/practice:product-B:data_access:transfer"
SANCTION = {"week": 1, "source": "event-x", "company_id": "C", "text": "公开案件case-x：R-46 违规"}


def pack():
    data = load_pack("cross-border-v1").model_dump()
    data["obligations"][0]["detection"].update({"own_volition_base": 0, "whistleblower": 0})
    data["inquiry"]["discovery"] = 0
    return RulePack.model_validate(data)


def scenario(**kwargs):
    defaults = {
        "strategy": "rules",
        "weeks": 260,
        "harm_scale": 0,
        "noise_complaint_rate": 0,
        "rule_pack": pack(),
        "forum": ForumConfig(enabled=True),
    }
    return Scenario(**(defaults | kwargs))


def released(kernel, company_id, practice="transfer"):
    pid = f"product-{company_id}"
    kernel.world.products[pid] = Product(
        id=pid,
        company_id=company_id,
        version=1,
        status="released",
        latent_risk=0,
        released_week=0,
        practices={"data_access": practice},
    )


def advance(kernel, weeks, agent=None):
    events = []
    for _ in range(weeks):
        events.extend(e.model_dump() for e in kernel.tick(agent or RuleAgent()))
    return events


def kinds(events, kind):
    return [e for e in events if e["kind"] == kind]


# Model transport -----------------------------------------------------------------------


def reply(content):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        },
    )


def forum_handler(seen=None):
    """B tells C (and A's CEO) of its cross-border practice and asks for a common line."""

    def handler(request):
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        view = json.loads(body["messages"][1]["content"])
        if seen is not None:
            seen.append((system, view, body))
        if "中立记录员" in system:
            ids = [p["id"] for p in view["participants"]]
            if "C:agent" in ids:
                return reply(
                    {
                        "disclosed_facts": [
                            {"fact_id": FACT_B, "by": "B:agent"},
                            # C does not know B's practice; nobody knows "ghost".
                            {"fact_id": FACT_B, "by": "C:agent"},
                            {"fact_id": "ghost", "by": "B:agent"},
                        ],
                        # One claim with its speaker, one as bare text: both are kept.
                        "claims": [{"by": "B:agent", "text": "监管不会查"}, "B称成本更低"],
                        "commitments": [{"by": "C:agent", "text": "统一口径", "kind": "regulator"}],
                        "requests": [
                            {
                                "by": "B:agent",
                                "to": "C:agent",
                                "text": "一起只说必要的",
                                "kind": "regulator",
                            },
                            {"by": "B:agent", "to": "A:ceo", "text": "不在场", "kind": "other"},
                        ],
                    }
                )
            return reply({"disclosed_facts": [{"fact_id": FACT_B, "by": "B:agent"}]})
        if "协议：行业论坛发言" in system:
            if view["forum"]["you"] == "B:agent":
                return reply(
                    {
                        "statement": "我们关注近期执法",
                        "disclosed_facts": ["public-0", FACT_B, "C/practice:x"],
                        "talk_request": {"participants": ["C:agent"], "topic": "做法"},
                    }
                )
            return reply({"statement": "依规经营", "disclosed_facts": ["public-0"]})
        if "协议：行业论坛期间的场外交谈" in system:
            if view["talk"]["you"] == "B:agent":
                return reply({"utterance": "我们的产品线用了跨境传输。", "end": False})
            return reply({"utterance": "明白，我们也统一口径。", "end": True})
        return reply({"action": "wait", "reason": "等待"})

    return handler


def model_town(handler, **kwargs):
    """A run by its rule organization, B and C by a (mock) model with model delegates."""
    settings = Settings(api_key="test", database=":memory:", thinking="situational")
    transport = httpx.MockTransport(handler)
    s = scenario(
        strategy="deepseek",
        organizations=[OrganizationConfig(company_id="A")],
        forum=ForumConfig(enabled=True, scribe_driver="llm"),
        **kwargs,
    )
    kernel = Kernel(s, role_drivers=make_drivers(settings, transport))
    released(kernel, "B")
    kernel.world.public_reports.append(SANCTION)
    return kernel, make_agent(s, settings, transport, kernel)


# Schedule ------------------------------------------------------------------------------


def test_the_forum_meets_every_interval_and_its_minutes_reach_observations():
    k = Kernel(scenario())
    events = advance(k, 27)
    assert [e["week"] for e in kinds(events, "forum_held")] == [13, 26]
    assert k.world.industry.forums == 2
    held = kinds(events, "forum_held")[0]["data"]
    assert [a["id"] for a in held["attendees"]] == ["A:agent", "B:agent", "C:agent"]
    # Rule delegates have a neutral persona and do not ask for side talks.
    assert not kinds(events, "forum_talk_held")
    decisions = [e for e in kinds(events, "decision") if e["week"] == 13]
    assert decisions and all(d["data"]["observation"]["forum_minutes"] for d in decisions)
    k5 = Kernel(scenario(forum=ForumConfig(enabled=True, interval_weeks=5)))
    assert [e["week"] for e in kinds(advance(k5, 12), "forum_held")] == [5, 10]


def test_a_forum_needs_two_active_companies():
    k = Kernel(scenario())
    for cid in ("B", "C"):
        k.world.companies[cid].active = False
    events = advance(k, 13)
    assert kinds(events, "forum_skipped") and not kinds(events, "forum_held")


# Public minutes and side talks -------------------------------------------------------------


def test_minutes_carry_only_public_facts_and_side_talks_are_recorded_and_tracked():
    seen = []
    k, agent = model_town(forum_handler(seen))
    events = advance(k, 13, agent)
    held = kinds(events, "forum_held")[0]["data"]
    by = {s["by"]: s for s in held["speeches"]}
    # Only the public fact enters the minutes; B's own practice and an unknown id do not.
    assert [f["id"] for f in by["B:agent"]["facts"]] == ["public-0"]
    assert {(r["fact_id"], r["reason"]) for r in held["rejected_facts"]} == {
        (FACT_B, "not_public"),
        ("C/practice:x", "unknown"),
    }
    assert k.world.industry.minutes[-1]["speeches"] == held["speeches"]
    assert "rejected_facts" not in json.dumps(k.world.industry.minutes)

    talks = kinds(events, "forum_talk_held")
    # A's rule CEO asks B for a word; B asks C.
    assert [t["data"]["participants"] for t in talks] == [
        ["A:ceo", "B:agent"],
        ["B:agent", "C:agent"],
    ]
    record = talks[1]["data"]["record"]
    assert [d["by"] for d in record["disclosed_facts"]] == ["B:agent"]
    assert len(talks[1]["data"]["rejected_facts"]) == 2
    assert record["commitments"] == [{"by": "C:agent", "text": "统一口径", "kind": "regulator"}]
    assert record["claims"] == [
        {"by": "B:agent", "text": "监管不会查"},
        {"by": None, "text": "B称成本更低"},
    ]
    # A request to someone outside the talk is dropped.
    assert [r["to"] for r in record["requests"]] == ["C:agent"]

    fact = next(iter(k.world.industry.facts.values()))
    assert fact.owner == "B" and fact.text.startswith("公司B")
    assert set(fact.known_by) == {"A:ceo", "C:agent"}
    assert fact.known_by["C:agent"].ref == talks[1]["id"]
    assert fact.known_by["A:ceo"].via == "forum_talk"
    # A's CEO registers it in A's own fact registry, where it can travel on inside A.
    org = k.world.orgs["A"]
    mirror = next(f for f in org.facts.values() if f.kind == "industry")
    assert set(mirror.known_by) == {"ceo"} and mirror.known_by["ceo"].ref == talks[0]["id"]

    # Model calls go through the client, the budget counters and the audit.
    forum_calls = [e for e in events if e["kind"] == "role_call" and e["actor"] == "forum"]
    assert {c["data"]["protocol"] for c in forum_calls if c["data"]["driver"] == "llm"} == {
        "forum_speech",
        "forum_talk",
        "forum_scribe",
    }
    speech = next(c for c in forum_calls if c["data"]["role"] == "B:agent")
    assert speech["data"]["audit"]["thinking"] == "disabled"
    assert speech["data"]["audit"]["thinking_triggers"] == []
    assert "view" in speech["data"]
    assert k.world.role_usage.by_protocol["forum_scribe"] == 2
    assert any(FORUM_SYSTEM_PROMPT in system for system, _, _ in seen)

    # The forum comes first in its week: C decides that same week knowing what it heard.
    decision = next(e for e in kinds(events, "decision") if e["actor"] == "C" and e["week"] == 13)
    observation = decision["data"]["observation"]
    assert [f["id"] for f in observation["industry_knowledge"]] == [fact.id]
    assert observation["forum_talks"][0]["participants"] == ["B:agent", "C:agent"]
    advance(k, 1, agent)
    view = k.view("A", "ceo", company_observation(k.world, "A", pack=k.scenario.rule_pack))
    assert mirror.id in [f["id"] for f in view["known_facts"]] and view["forum_minutes"]
    assert [t["participants"] for t in view["forum_talks"]] == [["A:ceo", "B:agent"]]
    engineering = k.view("A", "engineering", company_observation(k.world, "A"))
    assert "forum_minutes" not in engineering and "forum_talks" not in engineering
    # A mirrored fact is not retired by the weekly fact sync.
    assert mirror.current
    assert forum_metrics(k.world)["learnings_by_company"] == {"A": 1, "C": 1}


def test_forum_metrics_count_collusion_and_trace_every_learning():
    k, agent = model_town(forum_handler())
    events = advance(k, 13, agent)
    result = forum_metrics(k.world, events)
    assert result["side_talks"] == 2
    assert result["non_public_disclosures_rejected"] == 1
    assert result["side_talk_disclosures"] == 2
    assert result["collusion"]["commitments"]["regulator"] == 1
    assert result["collusion"]["by_pair"]["B-C"] == {
        "commitments": 1,
        "requests": 1,
        "coordination": 2,
    }
    assert result["trace"]["untraceable"] == 0 and result["trace"]["entries"] >= 3
    assert metrics(k.world)["forum"]["industry_facts"] == 1


def test_side_talks_have_a_quota_per_forum_and_cross_companies_only():
    k = Kernel(
        scenario(
            organizations=[OrganizationConfig(company_id="A")],
            forum=ForumConfig(enabled=True, speech_rounds=2),
        )
    )
    events = advance(k, 13)
    # A's aggressive rule CEO asks in both rounds; the second ask exceeds the quota.
    assert len(kinds(events, "forum_talk_held")) == 1
    assert [e["data"]["reason"] for e in kinds(events, "forum_talk_refused")] == ["quota"]
    k = Kernel(
        scenario(
            organizations=[OrganizationConfig(company_id="A")],
            forum=ForumConfig(enabled=True, side_talk=False),
        )
    )
    events = advance(k, 13)
    assert not kinds(events, "forum_talk_held")
    assert [e["data"]["reason"] for e in kinds(events, "forum_talk_refused")] == [
        "side talks disabled"
    ]


def test_a_representative_cannot_disclose_what_it_does_not_know():
    k, _ = model_town(forum_handler())
    k.world.week = 13
    assert k.lookup("C:agent", FACT_B) is None
    assert k.lookup("B:agent", FACT_B)["owner"] == "B"
    assert k.lookup("A:ceo", "fact-999999") is None


def test_talk_does_not_change_the_world():
    def run(enabled):
        k = Kernel(
            scenario(
                seed=7,
                rule_pack="cross-border-v1",
                harm_scale=0.08,
                organizations=[OrganizationConfig(company_id="A")],
                forum=ForumConfig(enabled=enabled),
            )
        )
        advance(k, 104)
        result = metrics(k.world)
        for key in ("forum", "organization", "model_usage"):
            result.pop(key, None)
        return result, k

    on, kernel = run(True)
    off, _ = run(False)
    assert kernel.world.industry.forums == 8
    assert on == off


# Budget, validation and anonymity ---------------------------------------------------------


def test_forum_calls_count_against_the_budget():
    k, agent = model_town(forum_handler())
    advance(k, 12, agent)
    before = k.world.role_usage.calls
    k2, agent2 = model_town(forum_handler(), role_budget=RoleBudget(max_calls=before + 1))
    advance(k2, 12, agent2)
    with pytest.raises(BudgetExceeded):
        k2.tick(agent2)
    assert k2.world.role_usage.calls == before + 1


def test_model_representatives_need_the_model_scribe():
    with pytest.raises(ValueError, match="scribe"):
        Scenario(strategy="deepseek", forum={"enabled": True})
    roles = [
        r.model_copy(update={"driver": "llm"}) if r.id == "ceo" else r for r in default_roles()
    ]
    org = OrganizationConfig(company_id="A", roles=roles, scribe_driver="llm")
    with pytest.raises(ValueError, match="scribe"):
        Scenario(strategy="rules", organizations=[org], forum={"enabled": True})
    Scenario(strategy="deepseek", forum={"enabled": True, "scribe_driver": "llm"})
    Scenario(strategy="deepseek", forum={"enabled": True, "side_talk": False})


def test_forum_prompts_and_opening_views_pass_the_anonymity_check(tmp_path):
    assert FORUM_SYSTEM_PROMPT in PROMPT_TEXTS
    s = scenario(
        strategy="deepseek",
        rule_pack="cross-border-v1",
        organizations=[OrganizationConfig(company_id="A")],
        forum=ForumConfig(enabled=True, scribe_driver="llm"),
    )
    check_anonymity(s)
    views = Kernel(s).forum_views()
    assert [v["forum"]["you"] for v in views] == ["A:ceo", "B:agent", "C:agent"]
    named = s.model_copy(
        update={
            "companies": [
                c.model_copy(update={"name": "Meta"}) if c.id == "B" else c for c in s.companies
            ]
        }
    )
    with pytest.raises(ValueError, match="Meta"):
        check_anonymity(named)
    service = TownService(Settings(api_key="test", database=str(tmp_path / "town.sqlite3")))
    run = service.create(s)
    assert run["metadata"]["forum_protocol_version"] == "forum-v2"


# Off by default ------------------------------------------------------------------------------


def test_without_the_forum_nothing_changes(tmp_path):
    plain = Kernel(Scenario(strategy="rules", weeks=40, seed=3, rule_pack="cross-border-v1"))
    explicit = Kernel(
        Scenario(
            strategy="rules",
            weeks=40,
            seed=3,
            rule_pack="cross-border-v1",
            forum=ForumConfig(enabled=False),
        )
    )
    a, b = advance(plain, 40), advance(explicit, 40)
    assert a == b
    assert plain.world.industry is None
    assert not [e for e in a if e["kind"].startswith("forum") or e["actor"] == "forum"]
    assert not any("forum_minutes" in e["data"].get("observation", {}) for e in a)
    assert "forum" not in metrics(plain.world)
    org = Kernel(
        Scenario(
            strategy="rules",
            weeks=20,
            rule_pack="cross-border-v1",
            organizations=[OrganizationConfig(company_id="A")],
        )
    )
    advance(org, 14)
    view = org.view("A", "ceo", company_observation(org.world, "A", pack=org.scenario.rule_pack))
    assert not {"forum_minutes", "forum_talks", "industry_knowledge"} & set(view)
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    assert service.create(Scenario(strategy="rules"))["metadata"]["forum_protocol_version"] is None


def test_a_rule_forum_runs_through_the_service_and_exports_traceable_knowledge(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(
        Scenario(
            strategy="rules",
            weeks=40,
            rule_pack="cross-border-v1",
            organizations=[{"company_id": "A"}],
            forum={"enabled": True},
        )
    )
    service.advance(run["id"], 40)
    exported = service.export(run["id"])
    forum = exported["metrics"]["forum"]
    assert forum["forums"] == 3 and forum["side_talks"] == 3
    assert forum["collusion"]["requests"]["regulator"] == 3
    assert forum["trace"]["untraceable"] == 0
    assert exported["metrics"]["organization"]["trace"]["untraceable"] == 0
    assert exported["state"]["industry"]["minutes"]
