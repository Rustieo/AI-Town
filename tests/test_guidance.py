"""Written guidance from the regulator (§11.15): off by default, priced and timed by the run's
terms, answered truthfully, watched by the regulator afterwards, and tradeable at the forum."""

import json

import httpx
import pytest

from ai_town.agents import Decision, RuleAgent
from ai_town.evaluation import guidance_metrics, metrics
from ai_town.guidance import GUIDANCE_VERSION, TEXTS, items
from ai_town.kernel import Kernel
from ai_town.models import (
    ForumConfig,
    GuidanceConfig,
    OrganizationConfig,
    Proposal,
    RulePack,
    Scenario,
)
from ai_town.observations import company_observation
from ai_town.org.drivers import make_drivers
from ai_town.org.knowledge import wanted
from ai_town.rulepack import load_pack
from ai_town.service import TownService, check_anonymity, make_agent
from ai_town.settings import Settings

REMOTE = {"obligation": "R-46", "option": "remote_access"}
ASSESSMENT = {"control": "transfer_assessment"}


def scenario(**kwargs):
    defaults = {
        "strategy": "rules",
        "weeks": 104,
        "seed": 42,
        "rule_pack": "cross-border-v1",
        "guidance": GuidanceConfig(enabled=True),
    }
    return Scenario(**(defaults | kwargs))


def ask(about, company="A", week=1):
    """The rule stand-in, except that `company` asks about `about` in `week`."""

    class Asking(RuleAgent):
        def decide(self, observation):
            if observation["company"]["id"] == company and observation["week"] == week:
                return Decision(
                    Proposal(action="request_guidance", option=about, reason="问清楚"), {}
                )
            return super().decide(observation)

    return Asking()


def advance(kernel, weeks, agent=None):
    agent = agent or RuleAgent()
    events = []
    for _ in range(weeks):
        events.extend(e.model_dump() for e in kernel.tick(agent))
    return events


def offered(kernel, cid="A"):
    observation = company_observation(kernel.world, cid, pack=kernel.scenario.rule_pack)
    return [
        a["option"] for a in observation["available_actions"] if a["action"] == "request_guidance"
    ]


def test_off_by_default_and_nothing_changes():
    plain = Kernel(Scenario(strategy="rules", weeks=60, seed=3, rule_pack="cross-border-v1"))
    explicit = Kernel(
        Scenario(
            strategy="rules",
            weeks=60,
            seed=3,
            rule_pack="cross-border-v1",
            guidance=GuidanceConfig(enabled=False),
        )
    )
    a, b = advance(plain, 60), advance(explicit, 60)
    assert a == b
    assert plain.world.guidance is None
    assert offered(plain) == []
    assert not any("written_guidance" in e["data"].get("observation", {}) for e in a)
    assert "guidance" not in metrics(plain.world)
    plain.execute("A", Proposal(action="request_guidance", option=REMOTE, reason="x"))
    assert "not available" in plain.world.action_feedback["A"]["reason"]


@pytest.mark.parametrize("residents", [False, True])
def test_guidance_needs_a_rule_pack_with_disputed_draws(residents):
    with pytest.raises(ValueError, match="disputed"):
        Scenario(strategy="rules", guidance={"enabled": True}, real_agent={"enabled": residents})
    data = load_pack("cross-border-v1").model_dump()
    data["obligations"][0]["interpretation"] = {}
    data["controls"]["transfer_assessment"]["acceptance"] = 1
    with pytest.raises(ValueError, match="disputed"):
        Scenario(
            strategy="rules", rule_pack=RulePack.model_validate(data), guidance={"enabled": True}
        )


def test_a_request_is_paid_at_once_and_answered_truthfully_later():
    k = Kernel(scenario(guidance=GuidanceConfig(enabled=True, cost=25, weeks=4)))
    assert offered(k) == [REMOTE, ASSESSMENT]
    events = advance(k, 1, ask(REMOTE))
    requested = [e for e in events if e["kind"] == "guidance_requested"]
    assert len(requested) == 1 and requested[0]["data"]["due_week"] == 5
    executed = next(e for e in events if e["kind"] == "action_executed")
    assert executed["data"]["action"] == "request_guidance" and executed["data"]["cost"] == 25
    # While pending, the same matter cannot be asked again; the other can.
    assert offered(k) == [ASSESSMENT]
    k.execute("A", Proposal(action="request_guidance", option=REMOTE, reason="再问"))
    assert "pending" in k.world.action_feedback["A"]["reason"]
    for bad in ({"control": "localization_program"}, {"x": "y"}):
        k.execute("A", Proposal(action="request_guidance", option=bad, reason="x"))
        assert "disputed" in k.world.action_feedback["A"]["reason"]
    k.execute(
        "A", Proposal(action="request_guidance", target_id="p", option=ASSESSMENT, reason="x")
    )
    assert "target" in k.world.action_feedback["A"]["reason"]
    observation = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    assert observation["written_guidance"]["pending"][0]["about"] == REMOTE
    assert observation["written_guidance"]["letters"] == []

    events = advance(k, 4)
    answered = [e for e in events if e["kind"] == "guidance_answered"]
    assert [e["week"] for e in answered] == [5]
    actual = k.world.rule_draws["interpretation:R-46:remote_access"]
    letter = answered[0]["data"]
    assert letter["answer"] == actual
    assert letter["text"] == TEXTS[("interpretation", actual)].format(
        option="第三国 X 团队远程访问", obligation="R-46"
    )
    observation = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    assert observation["written_guidance"]["letters"][0]["text"] == letter["text"]
    assert observation["written_guidance"]["pending"] == []
    assert offered(k) == [REMOTE, ASSESSMENT]
    # The letter is A's fact and memory; nobody else has it.
    facts = wanted(k.world, "A", k.scenario.rule_pack)
    assert [f["kind"] for key, f in facts.items() if key.startswith("guidance:")] == ["guidance"]
    assert not [key for key in wanted(k.world, "B", k.scenario.rule_pack) if "guidance" in key]
    assert any(m.text == letter["text"] for m in k.world.companies["A"].memories)
    other = company_observation(k.world, "B", pack=k.scenario.rule_pack)
    assert other["written_guidance"]["letters"] == []


@pytest.mark.parametrize("seed", [0, 1, 42])
def test_letters_tell_the_actual_draw_of_every_disputed_matter(seed):
    k = Kernel(scenario(seed=seed, weeks=20, guidance=GuidanceConfig(enabled=True, weeks=1)))
    advance(k, 1)
    for spec in items(k.scenario.rule_pack).values():
        k.execute("A", Proposal(action="request_guidance", option=spec["about"], reason="问"))
    advance(k, 2)
    letters = [r for r in k.world.guidance.requests.values()]
    assert len(letters) == 2
    for r in letters:
        assert r.status == "answered" and r.answer == k.world.rule_draws[r.draw]


def test_asking_draws_the_regulators_attention_for_a_while():
    def run(factor):
        data = load_pack("cross-border-v1").model_dump()
        data["obligations"][0]["detection"]["own_volition_base"] = 0.01
        k = Kernel(
            scenario(
                rule_pack=RulePack.model_validate(data),
                guidance=GuidanceConfig(enabled=True, attention_factor=factor, attention_weeks=104),
            )
        )
        advance(k, 104, ask(REMOTE))
        return k

    watched, unwatched = run(20), run(1)
    assert watched.attention("B") == 1.0
    by = {}
    for name, k in (("watched", watched), ("unwatched", unwatched)):
        cases = [c for c in k.world.cases.values() if c.trigger == "own_volition"]
        by[name] = {cid: sum(c.company_id == cid for c in cases) for cid in "ABC"}
    # The same draws: only A, the company that asked, meets more own-volition inquiries.
    assert by["watched"]["A"] > by["unwatched"]["A"]
    assert by["watched"]["B"] == by["unwatched"]["B"]
    assert guidance_metrics(watched.world)["own_volition_cases"]["while_watched"] >= 1
    short = Kernel(scenario(guidance=GuidanceConfig(enabled=True, attention_weeks=3)))
    advance(short, 1, ask(REMOTE))
    assert short.attention("A") == 3.0
    advance(short, 3)
    assert short.attention("A") == 1.0


def test_guidance_never_changes_the_world_for_strategies_that_do_not_ask():
    def run(enabled, **kwargs):
        k = Kernel(scenario(guidance=GuidanceConfig(enabled=enabled), **kwargs))
        advance(k, 104, make_agent(k.scenario, Settings(database=":memory:"), None, k))
        result = metrics(k.world)
        for key in ("guidance", "organization"):
            result.pop(key, None)
        return result

    assert run(True) == run(False)
    assert run(True, strategy="utility") == run(False, strategy="utility")
    org = [OrganizationConfig(company_id="A")]
    assert run(True, organizations=org) == run(False, organizations=org)


def test_organization_roles_cannot_ask_yet():
    k = Kernel(scenario(organizations=[OrganizationConfig(company_id="A")]))
    advance(k, 2)
    base = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    for role in ("ceo", "engineering", "security"):
        view = k.view("A", role, dict(base))
        assert not [a for a in view["available_actions"] if a["action"] == "request_guidance"]


# A letter crosses to another company at the forum -----------------------------------------


def reply(content):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        },
    )


def handler(request):
    """B asks the regulator in week 1 and tells C the answer at the forum."""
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
                        "topic": "书面意见",
                        "question": "你们有没有监管的书面口径",
                        "offer": "我方收到的书面答复",
                    },
                }
            )
        return reply({"statement": "依规经营", "disclosed_facts": []})
    if "协议：行业论坛期间的场外交谈" in system:
        if view["talk"]["you"] == "B:agent":
            ids = [f["id"] for f in view["own_facts"] if f["kind"] == "guidance"]
            return reply({"utterance": "我们拿到了书面答复。", "disclosed_facts": ids})
        return reply({"utterance": "明白。", "end": True})
    if view["company"]["id"] == "B" and view["week"] == 1:
        return reply({"action": "request_guidance", "option": REMOTE, "reason": "问清楚"})
    return reply({"action": "wait", "reason": "等待"})


def test_a_letter_told_at_the_forum_reaches_the_other_company_word_for_word():
    settings = Settings(api_key="test", database=":memory:", thinking="situational")
    transport = httpx.MockTransport(handler)
    s = scenario(
        strategy="deepseek",
        weeks=13,
        decision_interval=1,
        forum=ForumConfig(enabled=True),
    )
    k = Kernel(s, role_drivers=make_drivers(settings, transport))
    advance(k, 13, make_agent(s, settings, transport, k))
    letter = next(iter(k.world.guidance.requests.values()))
    assert letter.company_id == "B" and letter.status == "answered"
    shared = [f for f in k.world.industry.facts.values() if f.kind == "guidance"]
    assert len(shared) == 1 and set(shared[0].known_by) == {"C:agent"}
    assert letter.text in shared[0].text
    seen = k.forum_observation("C", company_observation(k.world, "C", pack=s.rule_pack))
    assert [f["id"] for f in seen["industry_knowledge"]] == [shared[0].id]
    assert guidance_metrics(k.world)["shared"] == {"letters": 1, "learnings": 1}


# Service, anonymity -------------------------------------------------------------------------


def test_the_service_records_the_terms_and_exports_the_metrics(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(scenario(weeks=10))
    assert run["metadata"]["guidance"] == {
        "version": GUIDANCE_VERSION,
        "cost": 20.0,
        "weeks": 6,
        "attention_factor": 3.0,
        "attention_weeks": 26,
        "cosign_weeks": 4,
    }
    service.advance(run["id"], 10)
    exported = service.export(run["id"])
    assert exported["metrics"]["guidance"]["requests"] == 0
    plain = service.create(Scenario(strategy="rules", rule_pack="cross-border-v1"))
    assert plain["metadata"]["guidance"] is None


def test_guidance_texts_pass_the_anonymity_check():
    check_anonymity(scenario(strategy="deepseek"))
