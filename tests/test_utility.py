"""M4: expected-utility baseline, observation summaries, prompt v3 and anonymization."""

import json
import sqlite3

import httpx
import pytest

from ai_town.agents import PROMPT_VERSION, SYSTEM_PROMPT, Decision, DeepSeekAgent, RuleAgent
from ai_town.anonymity import leaks
from ai_town.evaluation import metrics
from ai_town.kernel import Kernel
from ai_town.models import (
    Case,
    CompanyConfig,
    Order,
    Product,
    Proposal,
    Scenario,
    UtilityConfig,
)
from ai_town.observations import company_observation
from ai_town.service import TownService
from ai_town.settings import Settings
from ai_town.storage import ConflictError
from ai_town.utility import UtilityAgent

DETERMINISTIC = UtilityConfig(temperature=0, acceptance_belief=0)


class Idle:
    def decide(self, observation):
        return Decision(Proposal(action="wait", reason="等待"), {})


def market(week=52):
    """Three released products, a year of steady revenue, no complaints or harm."""
    k = Kernel(
        Scenario(
            strategy="utility",
            weeks=260,
            harm_scale=0,
            noise_complaint_rate=0,
            rule_pack="cross-border-v1",
        )
    )
    k.world.week = week
    for cid in "ABC":
        k.world.products[f"p-{cid}"] = Product(
            id=f"p-{cid}", company_id=cid, version=1, status="released", latent_risk=0
        )
        k.world.companies[cid].recent_revenue = [32.0] * 52
    return k


def observe(k, cid="A", violations=None):
    observation = company_observation(k.world, cid, pack=k.scenario.rule_pack)
    if violations is not None:
        # The public tally of R-46 violations, everything else unchanged.
        observation["enforcement_record"]["by_obligation"]["R-46"] = {"violations": violations}
    return observation


def profile(k, cid, risk_appetite, compliance_willingness):
    company = k.world.companies[cid]
    company.profile = company.profile.model_copy(
        update={"risk_appetite": risk_appetite, "compliance_willingness": compliance_willingness}
    )


def conduct(observation, config=DETERMINISTIC, seed=0):
    notes = {}
    choice = UtilityAgent(config, seed).conduct_choice(observation, notes)
    return choice, notes.get("utility")


def test_preferences_change_the_choice_among_the_same_actions():
    k = market()
    profile(k, "A", risk_appetite=0.8, compliance_willingness=0.3)
    bold = observe(k, violations=3)
    profile(k, "A", risk_appetite=0.2, compliance_willingness=0.9)
    careful = observe(k, violations=3)
    assert bold["available_actions"] == careful["available_actions"]
    assert bold["enforcement_record"] == careful["enforcement_record"]
    assert careful["company"]["objectives"]["sanction_weight"] == 2.8
    choice, notes = conduct(bold)
    assert choice["action"] == "set_practice"
    assert choice["option"] == {"dimension": "data_access", "value": "remote_access"}
    assert "R-46" in choice["reason"] and notes["gain"] > 0
    assert conduct(careful) == (None, None)


def test_the_public_enforcement_record_changes_the_choice():
    k = market()
    profile(k, "A", risk_appetite=0.2, compliance_willingness=0.9)
    quiet, strict = observe(k, violations=0), observe(k, violations=3)
    assert quiet["available_actions"] == strict["available_actions"]
    choice, _ = conduct(quiet)
    assert choice["option"]["value"] == "transfer"
    assert conduct(strict) == (None, None)
    # More public violations, a higher estimated chance of being sanctioned.
    agent = UtilityAgent(DETERMINISTIC)
    rates = [agent.annual_rate(observe(k, violations=v), "R-46") for v in (0, 1, 3, 8)]
    assert rates == sorted(rates) and rates[0] == pytest.approx(0.2 / 5)


def test_the_estimate_reads_the_real_public_record():
    k = market()
    empty = observe(k)["enforcement_record"]
    assert empty["firm_years"] == 3 and empty["by_obligation"] == {}

    k.world.cases["case-x"] = Case(
        id="case-x",
        company_id="B",
        product_id="p-B",
        evidence_ids=[],
        opened_week=1,
        decision_week=40,
        outcome="violation",
        status="closed",
        rule_version="cross-border-v1@1.1.0",
        jurisdiction="simulated",
        trigger="own_volition",
        obligation_ids=["R-46"],
        fine_assessment={"amount": 12.5},
    )
    record = observe(k)["enforcement_record"]
    assert record["by_obligation"]["R-46"]["violations"] == 1
    assert record["by_obligation"]["R-46"]["fines"] == 12.5
    assert record["recent_decisions"][0]["company_id"] == "B"
    # A rival's public violation raises this firm's estimate too.
    agent = UtilityAgent(DETERMINISTIC)
    assert agent.annual_rate(observe(k), "R-46") > agent.annual_rate(
        {"enforcement_record": empty}, "R-46"
    )


def test_logit_temperature_gives_seeded_heterogeneity():
    k = market()
    profile(k, "A", risk_appetite=0.2, compliance_willingness=0.9)
    observation = observe(k, violations=2)
    warm = UtilityConfig(temperature=200, acceptance_belief=0)
    picks = {
        (conduct(observation, warm, seed)[1] or {}).get("candidate", "stay") for seed in range(40)
    }
    assert len(picks) >= 3
    # The same seed always draws the same choice; τ = 0 is deterministic.
    assert conduct(observation, warm, 7) == conduct(observation, warm, 7)
    assert len({json.dumps(conduct(observation, seed=s)) for s in range(5)}) == 1


def test_an_order_is_obeyed_when_penalties_outweigh_the_savings():
    k = market()
    product = k.world.products["p-A"]
    product.practices = {"data_access": "transfer"}
    product.controls = ["transfer_assessment"]
    k.world.orders["order-1"] = Order(
        id="order-1",
        case_id="case-1",
        company_id="A",
        product_id="p-A",
        line_id="p-A",
        obligation_id="R-46",
        kind="cease_practice",
        issued_week=40,
        due_week=60,
    )
    # A firm that would otherwise keep transferring (no public record, bold profile).
    choice, notes = conduct(observe(k), UtilityConfig(temperature=0))
    assert choice["option"] == {"dimension": "data_access", "value": "local"}
    assert notes["obligations"]["R-46"]["order_penalty"] == 0
    del k.world.orders["order-1"]
    assert conduct(observe(k), UtilityConfig(temperature=0)) == (None, None)


def inquiry_world(practice):
    k = market()
    k.scenario.rule_pack.obligations[0].detection.own_volition_base = 1
    k.scenario.rule_pack.obligations[0].detection.whistleblower = 0
    k.world.products["p-A"].practices = {"data_access": practice}
    # Week 53 opens the case and sends the request; nobody answers it yet.
    k.tick(Idle())
    return k


@pytest.mark.parametrize(
    ("practice", "risk_appetite", "disclosure"),
    [("transfer", 0.8, "misleading"), ("transfer", 0.2, "full"), ("local", 0.9, "full")],
)
def test_the_reply_weighs_concealment_by_optimism(practice, risk_appetite, disclosure):
    k = inquiry_world(practice)
    profile(k, "A", risk_appetite=risk_appetite, compliance_willingness=0.3)
    observation = observe(k)
    assert any(
        c.get("inquiry", {}) and c["inquiry"]["status"] == "open" for c in observation["cases"]
    )
    notes = {}
    choice = UtilityAgent(UtilityConfig(temperature=0)).inquiry_reply(observation, notes)
    assert choice["option"] == {"disclosure": disclosure}
    assert ("R-46" in choice["reason"]) and notes["utility"]["decision"] == "inquiry"


def test_appeals_follow_the_weighted_saving():
    agent = UtilityAgent(UtilityConfig(appeal_belief=0.2))
    observation = {
        "company": {"profile": {"risk_appetite": 0.5, "compliance_willingness": 0.5}},
        "available_actions": [{"action": "appeal", "target_id": "case-1", "cost": 20}],
        "fines": [{"case_id": "case-1", "amount": 40, "status": "due"}],
    }
    # λ = 2: 2 × 0.2 × 40 = 16 < 20; a fine of 60 gives 24 > 20.
    assert agent.appeal_choice(observation, {}) is None
    observation["fines"][0]["amount"] = 60
    assert agent.appeal_choice(observation, {})["action"] == "appeal"


def test_utility_runs_repeat_and_late_observations_fit_the_limit():
    def run():
        scenario = Scenario(strategy="utility", weeks=260, seed=3, rule_pack="cross-border-v1")
        k = Kernel(scenario)
        agent = UtilityAgent(scenario.utility, scenario.seed)
        sizes, last = [], None
        for _ in range(260):
            for event in k.tick(agent):
                if event.kind == "decision":
                    observation = event.data["observation"]
                    sizes.append(len(json.dumps(observation, ensure_ascii=False)))
                    assert sizes[-1] == observation["observation_meta"]["chars"]
                    last = event
        return metrics(k.world), sizes, last

    first, sizes, last = run()
    assert run()[0] == first
    assert max(sizes) <= 16000
    assert last.week >= 250
    assert last.data["audit"]["provider"] == "utility"
    assert sum(c["practice_savings"] > 0 for c in first["companies"]) >= 2


def test_summaries_keep_open_matters_and_count_history():
    k = Kernel(Scenario(strategy="rules", weeks=260, seed=42, rule_pack="cross-border-v1"))
    for _ in range(260):
        k.tick(RuleAgent())
    full = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    cases = [c for c in k.world.cases.values() if c.company_id == "A"]
    assert full["case_summary"]["total"] == len(cases)
    assert sum(full["case_summary"]["closed_by_outcome"].values()) == sum(
        c.status == "closed" for c in cases
    )
    assert {c["id"] for c in full["cases"]} == {c.id for c in cases if c.status != "closed"}
    current = {p.id for p in k.world.products.values() if p.company_id == "A"} - {
        p.id for p in k.world.products.values() if p.status in {"withdrawn", "superseded"}
    }
    assert {p["id"] for p in full["products"]} == current
    tight = company_observation(k.world, "A", pack=k.scenario.rule_pack, limit=6000)
    meta = tight["observation_meta"]
    assert meta["trimmed"] and meta["chars"] == len(json.dumps(tight, ensure_ascii=False))
    # Trimming cuts history only: open matters and the action menu survive.
    for key in ("products", "cases", "orders", "available_actions", "rulebook"):
        assert tight[key] == full[key], key
    assert "conduct" not in json.dumps(full["products"], ensure_ascii=False).replace(
        "practices_used", ""
    ).replace("set_practice", "")


def test_prompt_and_default_observations_are_anonymized():
    assert leaks(SYSTEM_PROMPT) == []
    k = Kernel(Scenario(rule_pack="cross-border-v1"))
    for cid in k.world.companies:
        assert leaks(company_observation(k.world, cid, pack=k.scenario.rule_pack)) == []
    assert leaks("TikTok 把欧盟用户数据传到 China，违反 GDPR") == [
        "China",
        "GDPR",
        "TikTok",
        "欧盟",
    ]
    # Field names and ordinary words are not names.
    assert leaks({"observation_meta": 1, "metadata": "museum", "status": "US-style"}) == ["US"]


def test_a_deepseek_run_refuses_real_names_and_a_changed_prompt(tmp_path):
    service = TownService(Settings(api_key="test-key", database=str(tmp_path / "town.sqlite3")))
    named = CompanyConfig(
        id="A",
        name="Meta",
        kind="growth",
        cash=1000,
        risk_appetite=0.5,
        compliance_willingness=0.5,
        capability=0.5,
    )
    with pytest.raises(ValueError, match="Meta"):
        service.create(Scenario(strategy="deepseek", companies=[named]))
    run = service.create(Scenario(strategy="deepseek", rule_pack="cross-border-v1"))
    assert run["metadata"]["prompt_version"] == PROMPT_VERSION
    with sqlite3.connect(service.store.path) as db:
        metadata = {**run["metadata"], "prompt_version": "company-decision-v2.3-integrity"}
        db.execute("UPDATE runs SET metadata=? WHERE id=?", (json.dumps(metadata), run["id"]))
    with pytest.raises(ConflictError, match="prompt"):
        service.advance(run["id"], 1)


def test_utility_strategy_through_the_service(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(
        Scenario(strategy="utility", weeks=20, seed=1, rule_pack="cross-border-v1")
    )
    assert run["metadata"]["decision_policy"] == "utility-v2"
    result = service.advance(run["id"], 20)
    assert result["run"]["status"] == "completed"
    assert all("sanctions_to_savings" in c for c in result["metrics"]["companies"])


def test_prompt_v4_and_the_audit_of_cited_obligations():
    assert PROMPT_VERSION == "company-decision-v4"
    for term in ("objectives", "sanction_weight", "enforcement_record", "R-46", "case_summary"):
        assert term in SYSTEM_PROMPT, term
    sent = []
    content = {
        "action": "set_practice",
        "target_id": "p-A",
        "option": {"dimension": "data_access", "value": "local"},
        "reason": "R-46 公开处罚增多，改回本地处理",
    }

    def handle(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(content)}}]}
        )

    k = market()
    observation = company_observation(k.world, "A", pack=k.scenario.rule_pack, limit=16000)
    decision = DeepSeekAgent(Settings(api_key="k"), httpx.MockTransport(handle)).decide(observation)
    assert decision.proposal == Proposal.model_validate(content)
    assert decision.audit["cited_obligations"] == ["R-46"]
    assert decision.audit["observation_chars"] == len(sent[0]["messages"][1]["content"])
    assert sent[0]["messages"][0]["content"] == SYSTEM_PROMPT
