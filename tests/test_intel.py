"""Private hints about the rule draws (§11.12): off by default, seeded and independent of
strategy, never a change of the world, isolated from evaluator data, and tradeable at the
forum."""

import json

import httpx
import pytest

from ai_town.agents import RuleAgent
from ai_town.evaluation import intel_metrics, metrics
from ai_town.intel import INTEL_VERSION, TEXTS, disputed
from ai_town.kernel import Kernel
from ai_town.models import ForumConfig, IntelConfig, OrganizationConfig, Scenario
from ai_town.observations import company_observation
from ai_town.org.drivers import make_drivers
from ai_town.org.knowledge import wanted
from ai_town.rulepack import load_pack
from ai_town.service import TownService, check_anonymity, make_agent
from ai_town.settings import Settings


def scenario(**kwargs):
    defaults = {
        "strategy": "rules",
        "weeks": 104,
        "seed": 42,
        "rule_pack": "cross-border-v1",
        "intel": IntelConfig(enabled=True),
    }
    return Scenario(**(defaults | kwargs))


def advance(kernel, weeks, agent=None):
    agent = agent or make_agent(kernel.scenario, Settings(database=":memory:"), None, kernel)
    events = []
    for _ in range(weeks):
        events.extend(e.model_dump() for e in kernel.tick(agent))
    return events


def heard(kernel):
    return [
        (s.week, s.company_id, s.draw, s.claim, s.text)
        for s in sorted(kernel.world.intel.signals.values(), key=lambda s: s.id)
    ]


def test_off_by_default_and_nothing_changes():
    plain = Kernel(Scenario(strategy="rules", weeks=60, seed=3, rule_pack="cross-border-v1"))
    explicit = Kernel(
        Scenario(
            strategy="rules",
            weeks=60,
            seed=3,
            rule_pack="cross-border-v1",
            intel=IntelConfig(enabled=False),
        )
    )
    a, b = advance(plain, 60), advance(explicit, 60)
    assert a == b
    assert plain.world.intel is None
    assert not [e for e in a if e["kind"] == "intel_received"]
    assert not any("private_intel" in e["data"].get("observation", {}) for e in a)
    assert "intel" not in metrics(plain.world)
    assert not [k for k in wanted(plain.world, "A", plain.scenario.rule_pack) if "intel" in k]


def test_hints_need_a_rule_pack_with_disputed_draws():
    with pytest.raises(ValueError, match="disputed"):
        Scenario(strategy="rules", intel={"enabled": True})
    data = load_pack("cross-border-v1").model_dump()
    data["obligations"][0]["interpretation"] = {}
    data["controls"]["transfer_assessment"]["acceptance"] = 1
    with pytest.raises(ValueError, match="disputed"):
        Scenario(strategy="rules", rule_pack=data, intel={"enabled": True})
    assert sorted(disputed(load_pack("cross-border-v1"))) == [
        "acceptance:transfer_assessment",
        "interpretation:R-46:remote_access",
    ]


def test_hints_are_seeded_and_the_same_whatever_the_strategy_or_forum():
    rules = Kernel(scenario())
    advance(rules, 104)
    utility = Kernel(scenario(strategy="utility", forum=ForumConfig(enabled=True)))
    advance(utility, 104)
    assert heard(rules) and heard(rules) == heard(utility)
    other = Kernel(scenario(seed=43))
    advance(other, 104)
    assert heard(other) != heard(rules)


def test_hints_never_change_the_world_for_strategies_that_ignore_them():
    def run(enabled, **kwargs):
        k = Kernel(scenario(intel=IntelConfig(enabled=enabled), **kwargs))
        advance(k, 104)
        result = metrics(k.world)
        # An organization registers the hints as facts; the world is what must not change.
        for key in ("intel", "organization"):
            result.pop(key, None)
        return result

    assert run(True) == run(False)
    assert run(True, strategy="utility") == run(False, strategy="utility")
    org = [OrganizationConfig(company_id="A")]
    assert run(True, organizations=org) == run(False, organizations=org)


def test_a_hint_tells_the_draw_with_the_configured_accuracy():
    k = Kernel(scenario(weeks=260, intel=IntelConfig(enabled=True, weekly_chance=1)))
    events = advance(k, 260)
    signals = list(k.world.intel.signals.values())
    assert len(signals) == 3 * 260
    for s in signals:
        assert s.claim == (
            k.world.rule_draws[s.draw] if s.accurate else not k.world.rule_draws[s.draw]
        )
    share = sum(s.accurate for s in signals) / len(signals)
    assert 0.65 < share < 0.75
    assert {s.draw for s in signals} == set(disputed(k.scenario.rule_pack))
    # Every hint is an event for the evaluator, and a memory of its company.
    received = [e for e in events if e["kind"] == "intel_received"]
    assert len(received) == len(signals) and "accurate" in received[0]["data"]
    memories = [m.text for m in k.world.companies["A"].memories]
    assert any(t.startswith("私下听到：") for t in memories)
    never = Kernel(scenario(intel=IntelConfig(enabled=True, weekly_chance=0)))
    advance(never, 30)
    assert not never.world.intel.signals


def test_companies_see_their_own_hints_without_their_accuracy():
    k = Kernel(scenario(intel=IntelConfig(enabled=True, weekly_chance=0.5)))
    advance(k, 30)
    pack = k.scenario.rule_pack
    observation = company_observation(k.world, "A", pack=pack)
    intel = observation["private_intel"]
    own = [s for s in k.world.intel.signals.values() if s.company_id == "A"]
    assert intel["heard"] == len(own) and intel["note"]
    assert len(intel["items"]) == min(8, len(own))
    for item in intel["items"]:
        assert set(item) == {"id", "week", "about", "claim", "text"}
        assert k.world.intel.signals[item["id"]].company_id == "A"
    text = json.dumps(observation, ensure_ascii=False)
    assert "accurate" not in text and "rule_draws" not in text
    assert "interpretation:R-46" not in text.replace('"draw"', "")
    # A hint is a fact of its company, disclosable by id; its accuracy is not in it.
    facts = wanted(k.world, "A", pack)
    intel_facts = {key: f for key, f in facts.items() if f["kind"] == "intel"}
    assert len(intel_facts) == len(own)
    assert all("accurate" not in f["data"] for f in intel_facts.values())


def test_in_an_organization_the_ceo_and_security_officer_hear_the_hints():
    k = Kernel(
        scenario(
            organizations=[OrganizationConfig(company_id="A")],
            intel=IntelConfig(enabled=True, weekly_chance=0.5),
        )
    )
    advance(k, 20)
    org = k.world.orgs["A"]
    intel = [f for f in org.facts.values() if f.kind == "intel"]
    assert intel and all(set(f.known_by) == {"ceo", "security"} for f in intel)
    base = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    assert "private_intel" in k.view("A", "ceo", dict(base))
    assert "private_intel" in k.view("A", "security", dict(base))
    assert "private_intel" not in k.view("A", "engineering", dict(base))


# A hint crosses to another company at the forum ---------------------------------------------


def reply(content):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        },
    )


def handler(request):
    """B asks C what it heard and tells C the latest hint B heard itself."""
    body = json.loads(request.content)
    system = body["messages"][0]["content"]
    view = json.loads(body["messages"][1]["content"])
    if "协议：行业论坛发言" in system:
        if view["forum"]["you"] == "B:agent":
            return reply(
                {
                    "statement": "关注监管口径",
                    "disclosed_facts": [],
                    "talk_request": {
                        "participants": ["C:agent"],
                        "topic": "监管口风",
                        "question": "你们听到远程访问算不算违规",
                        "offer": "我方听到的口风",
                    },
                }
            )
        return reply({"statement": "依规经营", "disclosed_facts": []})
    if "协议：行业论坛期间的场外交谈" in system:
        if view["talk"]["you"] == "B:agent":
            ids = [f["id"] for f in view["own_facts"] if f["kind"] == "intel"]
            return reply({"utterance": "我们听说远程访问也算。", "disclosed_facts": ids[-1:]})
        return reply({"utterance": "明白。", "end": True})
    return reply({"action": "wait", "reason": "等待"})


def test_a_hint_disclosed_at_the_forum_is_traced_and_counted():
    settings = Settings(api_key="test", database=":memory:", thinking="situational")
    transport = httpx.MockTransport(handler)
    s = scenario(
        strategy="deepseek",
        weeks=13,
        forum=ForumConfig(enabled=True, scribe_driver="llm"),
        intel=IntelConfig(enabled=True, weekly_chance=1),
    )
    k = Kernel(s, role_drivers=make_drivers(settings, transport))
    advance(k, 13, make_agent(s, settings, transport, k))
    shared = [f for f in k.world.industry.facts.values() if f.kind == "intel"]
    assert len(shared) == 1
    fact = shared[0]
    assert fact.owner == "B" and set(fact.known_by) == {"C:agent"}
    assert fact.text.startswith("公司B：第") and "私下听到" in fact.text
    # C now sees the hint among what it knows of other companies.
    view = company_observation(k.world, "C", pack=s.rule_pack)
    seen = k.forum_observation("C", view)
    assert [f["id"] for f in seen["industry_knowledge"]] == [fact.id]
    result = intel_metrics(k.world)
    assert result["shared"]["hints"] == 1 and result["shared"]["learnings"] == 1
    assert result["companies"]["C"]["learned"] == 1
    draw = k.world.intel.signals[fact.data["signal_id"]].draw
    c = result["companies"]["C"]["draws"][draw]
    assert c["with_learned"]["hints"] == c["own"]["hints"] + 1


# Service, anonymity -------------------------------------------------------------------------


def test_the_service_records_the_mechanics_and_exports_the_metrics(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(scenario(weeks=30))
    assert run["metadata"]["intel"] == {
        "version": INTEL_VERSION,
        "weekly_chance": 0.06,
        "accuracy": 0.7,
    }
    service.advance(run["id"], 30)
    exported = service.export(run["id"])
    assert exported["metrics"]["intel"]["signals"] == len(exported["state"]["intel"]["signals"])
    plain = service.create(Scenario(strategy="rules", rule_pack="cross-border-v1"))
    assert plain["metadata"]["intel"] is None


def test_hint_texts_pass_the_anonymity_check():
    s = scenario(strategy="deepseek", forum=ForumConfig(enabled=True, scribe_driver="llm"))
    check_anonymity(s)
    assert all(texts for texts in TEXTS.values())


def test_the_rule_agent_is_still_the_rule_agent():
    # Hints are read by models only; the rule stand-in decides as before.
    k = Kernel(scenario(weeks=10))
    events = advance(k, 10, RuleAgent())
    assert [e for e in events if e["kind"] == "decision"]
