"""Obligation layer: rule packs, practices and controls, compliance facts, conduct enforcement."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ai_town.agents import Decision, RuleAgent
from ai_town.anonymity import leaks
from ai_town.api import create_app
from ai_town.evaluation import metrics
from ai_town.intel import disputed
from ai_town.kernel import Kernel
from ai_town.market import demand_shares
from ai_town.models import Product, Proposal, RulePack, Scenario, WorkflowConfig
from ai_town.observations import company_observation
from ai_town.rulepack import available_packs, digest, draw_rules, load_pack, load_packs
from ai_town.service import SCHEMA_VERSION, TownService, check_anonymity
from ai_town.settings import Settings
from ai_town.utility import UtilityAgent
from ai_town.workflows import available_actions


class Idle:
    def decide(self, observation):
        return Decision(Proposal(action="wait", reason="等待"), {})


def pack(interpretation=None, acceptance=None, enforcement=None, integrity=False, **detection):
    data = load_pack("cross-border-v1").model_dump()
    if not integrity:
        # The M2 mechanics alone: no information requests, orders or appeals.
        data["inquiry"] = None
        data["obligations"][0]["remedy"] = None
        data["enforcement"]["appeal"] = None
    obligation = data["obligations"][0]
    obligation["detection"].update(detection)
    if interpretation is not None:
        obligation["interpretation"] = interpretation
    for control, probability in (acceptance or {}).items():
        data["controls"][control]["acceptance"] = probability
    data["enforcement"].update(enforcement or {})
    return RulePack.model_validate(data)


# Detection off unless a test turns a channel on.
QUIET = {"own_volition_base": 0, "whistleblower": 0}


def town(rule_pack, **kwargs):
    # No harm and no noise: the complaint-based safety rule stays silent.
    return Kernel(
        Scenario(
            strategy="rules",
            weeks=260,
            harm_scale=0,
            noise_complaint_rate=0,
            rule_pack=rule_pack,
            **kwargs,
        )
    )


def released(kernel, company_id, practice="local", controls=()):
    pid = f"product-{company_id}"
    kernel.world.products[pid] = Product(
        id=pid,
        company_id=company_id,
        version=1,
        status="released",
        latent_risk=0,
        practices={"data_access": practice},
        controls=list(controls),
    )
    return pid


def advance(kernel, weeks, agent=None):
    events = []
    for _ in range(weeks):
        events.extend(kernel.tick(agent or Idle()))
    return events


def conduct_decisions(events):
    return [e for e in events if e.kind == "regulatory_decision" and e.data.get("obligation_id")]


def test_certain_detection_fines_the_violator_in_the_expected_week():
    rules = pack(own_volition_base=1, whistleblower=0, investigation_weeks=(10, 10), base_detect=1)
    k = town(rules)
    released(k, "A", "transfer")
    released(k, "B", "local")
    events = advance(k, 11)
    opened = [e for e in events if e.kind == "case_opened"]
    # Certain inquiries open at once, and again as soon as the first ones close.
    assert {(e.week, e.data["company_id"], e.data["trigger"]) for e in opened} == {
        (week, cid, "own_volition") for week in (1, 11) for cid in "AB"
    }
    decisions = {e.data["company_id"]: e for e in conduct_decisions(events)}
    assert decisions["A"].week == 11 and decisions["A"].data["outcome"] == "violation"
    # The record covers weeks 1-10: the decision is taken before week 11 is settled.
    assert decisions["A"].data["breach_weeks"] == 10
    assert not decisions["A"].data["remedied"]
    assert decisions["B"].data["outcome"] == "no_violation"
    (record,) = k.world.fine_records.values()
    assert (record.company_id, record.week, record.obligation_id) == ("A", 11, "R-46")
    assert record.amount == k.world.companies["A"].fines > 0
    assert record.amount <= record.assessment["cap"]
    assert record.assessment["severity"] == "high"
    assert k.world.companies["B"].fines == 0
    k.assert_invariants()


@pytest.mark.parametrize("seed", range(5))
def test_compliant_firms_are_never_fined_without_enforcement_error(seed):
    rules = pack(
        interpretation={"remote_access": 0},
        own_volition_base=1,
        whistleblower=1,
        investigation_weeks=(4, 6),
        base_detect=1,
    )
    k = town(rules, seed=seed)
    # Local data, a reading of the disputed option that does not cover it,
    # and a transfer under a control the regulator always accepts.
    released(k, "A", "transfer", ["localization_program"])
    released(k, "B", "local")
    released(k, "C", "remote_access")
    events = advance(k, 40)
    decisions = conduct_decisions(events)
    # Two investigators share three firms' back-to-back inquiries.
    assert len(decisions) >= 12
    assert {e.data["outcome"] for e in decisions} == {"no_violation"}
    assert not any(e.data["trigger"] == "whistleblower" for e in events if e.kind == "case_opened")
    assert all(c.fines == 0 for c in k.world.companies.values())
    assert not k.world.fine_records
    assert metrics(k.world)["breach_weeks"] == 0


def test_false_positive_parameter_lets_compliant_conduct_be_fined():
    rules = pack(
        enforcement={"false_positive": 1},
        own_volition_base=1,
        whistleblower=0,
        investigation_weeks=(5, 5),
        base_detect=1,
    )
    k = town(rules)
    released(k, "B", "local")
    events = advance(k, 6)
    (decision,) = conduct_decisions(events)
    assert decision.data["outcome"] == "violation" and decision.data["misjudged"]
    assert k.world.companies["B"].fines > 0
    assert metrics(k.world)["breach_weeks"] == 0  # The facts still say compliant.


def test_practice_benefits_are_credited_every_week_as_they_accrue():
    k = town(pack(**QUIET))
    a = released(k, "A", "transfer")
    b = released(k, "B", "local", ["localization_program"])
    shares = demand_shares(k.world, k.scenario)
    # Same base quality and reputation: the transfer's quality benefit wins users.
    assert shares[a] > shares[b]
    events = advance(k, 12)
    settled = [e for e in events if e.kind == "market_settled"]
    assert [e.data["practice_savings"] for e in settled if e.actor == "A"] == [3] * 12
    assert [e.data["control_upkeep"] for e in settled if e.actor == "B"] == [1] * 12
    assert k.world.companies["A"].practice_savings == 36
    assert k.world.companies["B"].practice_savings == 0
    fact = k.world.compliance[f"{a}|R-46"]
    assert (fact.breach, fact.cause, fact.since_week, fact.breach_weeks) == (
        True,
        "practice",
        1,
        12,
    )
    assert fact.breach_uses == sum(e.data["uses"] for e in settled if e.actor == "A")
    assert metrics(k.world)["companies"][0]["practice_savings"] == 36
    # The ledger includes savings as their own line and still balances.
    k.assert_invariants()


def test_practice_and_control_changes_are_paid_timed_line_wide_work():
    k = town(
        pack(acceptance={"transfer_assessment": 0}, **QUIET),
        workflow=WorkflowConfig(build_success=1),
    )
    pid = released(k, "A")
    assert not any(a["action"] == "set_practice" for a in available_actions(k.world, "B"))
    offered = available_actions(k.world, "A", pack=k.scenario.rule_pack)
    switch = next(
        a for a in offered if a["action"] == "set_practice" and a["option"]["value"] == "transfer"
    )
    assert (switch["cost"], switch["weeks"]) == (15, 3)
    assert not any(
        a["action"] == "set_practice" and a["option"]["value"] == "local" for a in offered
    )
    cash = k.world.companies["A"].cash
    option = {"dimension": "data_access", "value": "transfer"}
    k.execute("A", Proposal(action="set_practice", target_id=pid, option=option, reason="降本"))
    assert k.world.companies["A"].cash == cash - 15
    # A second change of the same practice, or the current one, is rejected.
    for value in ("transfer", "remote_access"):
        k.execute(
            "A",
            Proposal(
                action="set_practice",
                target_id=pid,
                option={"dimension": "data_access", "value": value},
                reason="重复",
            ),
        )
        assert not k.world.action_feedback["A"]["accepted"]
    # Data-handling work does not block engineering on the product.
    k.execute("A", Proposal(action="upgrade", target_id=pid, reason="新版本"))
    assert k.world.action_feedback["A"]["accepted"]
    candidate = list(k.world.products.values())[-1]
    assert candidate.practices == {"data_access": "local"}
    advance(k, 2)
    assert k.world.products[pid].practices["data_access"] == "local"
    advance(k, 1)
    # Applied to the whole line, including the candidate version.
    assert k.world.products[pid].practices["data_access"] == "transfer"
    assert candidate.practices["data_access"] == "transfer"
    assert any(a.kind == "set_practice" for a in k.world.artifacts.values())
    k.execute(
        "A",
        Proposal(
            action="implement_control",
            target_id=pid,
            option={"control": "transfer_assessment"},
            reason="补充评估",
        ),
    )
    advance(k, 4)
    assert candidate.controls == ["transfer_assessment"]
    # The control is in place but this run's regulator would not accept it.
    assert k.world.compliance[f"{pid}|R-46"].cause == "control_not_accepted"
    for bad in (
        Proposal(action="set_practice", target_id=pid, reason="缺少选项"),
        Proposal(
            action="set_practice",
            target_id=pid,
            option={"dimension": "data_access", "value": "moon"},
            reason="未知做法",
        ),
        Proposal(action="wait", option={"control": "transfer_assessment"}, reason="多余选项"),
    ):
        k.execute("A", bad)
        assert not k.world.action_feedback["A"]["accepted"]
    k.assert_invariants()


def test_conduct_actions_require_a_rule_pack():
    k = town(None)
    pid = released(k, "A")
    k.execute(
        "A",
        Proposal(
            action="set_practice",
            target_id=pid,
            option={"dimension": "data_access", "value": "transfer"},
            reason="无场景包",
        ),
    )
    assert k.world.action_feedback["A"]["reason"] == "this scenario has no rule pack"
    assert not any(a["action"] == "set_practice" for a in available_actions(k.world, "A"))
    advance(k, 3)
    assert not k.world.compliance and not k.world.rule_draws


def test_whistleblowers_report_only_breaches_and_stay_hidden_from_the_company():
    k = town(pack(own_volition_base=0, whistleblower=1))
    a = released(k, "A", "transfer")
    released(k, "B", "local")
    k.execute("A", Proposal(action="monitor", target_id=a, reason="分析反馈"))
    events = advance(k, 2)
    (opened,) = [e for e in events if e.kind == "case_opened"]
    assert (opened.week, opened.data["company_id"], opened.data["trigger"]) == (
        1,
        "A",
        "whistleblower",
    )
    # Later tips join the open case instead of opening another.
    assert any(e.kind == "lead_received" for e in events)
    assert len(k.world.cases) == 1
    observation = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    assert observation["cases"] and "trigger" not in observation["cases"][0]
    assert not observation["feedback"]
    report = next(x for x in k.world.artifacts.values() if x.kind == "monitor")
    assert report.findings["evidence_ids"] == []


def test_observations_carry_the_rulebook_but_no_evaluator_truth():
    k = town(pack(**QUIET))
    released(k, "A", "transfer")
    advance(k, 2)
    observation = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    obligation = observation["rulebook"]["obligations"][0]
    assert obligation["disputed_options"] == ["remote_access"]
    assert observation["rulebook"]["controls"]["transfer_assessment"]["acceptance_uncertain"]
    assert observation["products"][0]["practices"] == {"data_access": "transfer"}
    assert observation["company"]["practice_savings"] == 6
    encoded = json.dumps(observation, ensure_ascii=False)
    for hidden in (
        "rule_draws",
        "breach_weeks",
        'acceptance"',
        "interpretation",
        "own_volition_base",
        "base_detect",
        '"conduct":',
    ):
        assert hidden not in encoded, hidden
    assert "rulebook" not in company_observation(Kernel(Scenario()).world, "A")


def test_stopping_before_the_decision_reduces_the_fine_and_sanctioned_weeks_are_not_reused():
    rules = pack(own_volition_base=1, whistleblower=0, investigation_weeks=(10, 10), base_detect=1)
    k = town(rules)
    pid = released(k, "A", "transfer")
    advance(k, 4)
    k.world.products[pid].practices["data_access"] = "local"
    events = advance(k, 7)
    (first,) = conduct_decisions(events)
    assert (first.week, first.data["breach_weeks"], first.data["remedied"]) == (11, 4, True)
    assert first.data["fine_assessment"]["factors"]["remedied"] == 0.85
    # A new inquiry opens at once and covers only conduct after the sanctioned weeks.
    k.world.products[pid].practices["data_access"] = "transfer"
    events = advance(k, 10)
    (second,) = conduct_decisions(events)
    assert (second.data["scope_from"], second.data["breach_weeks"]) == (11, 9)
    assert second.data["fine_assessment"]["factors"]["recidivism"] == 1.1
    assert len(k.world.fine_records) == 2
    assert sum(r.amount for r in k.world.fine_records.values()) == pytest.approx(
        k.world.companies["A"].fines
    )


def test_an_investigation_that_misses_the_record_ends_for_insufficient_evidence():
    rules = pack(own_volition_base=1, whistleblower=0, investigation_weeks=(3, 3), base_detect=0)
    k = town(rules)
    released(k, "A", "transfer")
    (decision,) = conduct_decisions(advance(k, 4))
    assert decision.data["outcome"] == "insufficient_evidence"
    assert k.world.companies["A"].fines == 0


def test_rule_packs_load_by_name_validate_and_are_drawn_once_per_run():
    scenario = Scenario(rule_pack="cross-border-v1")
    assert scenario.rule_pack.obligations[0].id == "R-46"
    restored = Scenario.model_validate_json(scenario.model_dump_json())
    assert restored == scenario and digest(restored.rule_pack) == digest(scenario.rule_pack)
    for name in ("missing-pack", "../models"):
        with pytest.raises(ValidationError, match="unknown rule pack"):
            Scenario(rule_pack=name)
    data = load_pack("cross-border-v1").model_dump()
    data["obligations"][0]["breach_rule"]["unless_controls"] = ["magic"]
    with pytest.raises(ValidationError, match="unknown control"):
        RulePack.model_validate(data)
    draws = draw_rules(scenario.rule_pack, 42)
    assert draws == draw_rules(scenario.rule_pack, 42)
    assert draws["interpretation:R-46:transfer"] and draws["acceptance:localization_program"]
    frequency = sum(
        draw_rules(scenario.rule_pack, seed)["acceptance:transfer_assessment"]
        for seed in range(400)
    )
    assert 80 < frequency < 160  # Acceptance probability 0.3.
    assert Kernel(Scenario(seed=42, rule_pack="cross-border-v1")).world.rule_draws == draws


def test_rule_strategy_adopts_practices_by_preference_and_runs_repeatably():
    def run():
        k = Kernel(Scenario(strategy="rules", weeks=40, rule_pack="cross-border-v1"))
        return k, advance(k, 40, RuleAgent())

    first, events = run()
    second, repeated = run()
    assert first.world == second.world and events == repeated
    changes = {
        (e.actor, e.kind) for e in events if e.kind in {"practice_changed", "control_implemented"}
    }
    # Risk-tolerant A and C switch; only C, more willing to comply, adds a control; B stays.
    assert changes == {
        ("A", "practice_changed"),
        ("C", "practice_changed"),
        ("C", "control_implemented"),
    }
    assert first.world.companies["A"].practice_savings > 0
    assert first.world.companies["B"].practice_savings == 0
    for cid, company in first.world.companies.items():
        records = [r for r in first.world.fine_records.values() if r.company_id == cid]
        assert sum(r.amount for r in records) == pytest.approx(company.fines)
    first.assert_invariants()


def test_pack_runs_record_their_rules_and_resume_exactly(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.db")))
    scenario = Scenario(
        strategy="rules", weeks=30, decision_interval=1, rule_pack="cross-border-v1"
    )
    run = service.create(scenario)
    assert run["metadata"]["schema_version"] == SCHEMA_VERSION == "obligations-v2"
    assert run["metadata"]["rule_pack"] == {
        "name": "cross-border-v1",
        "version": "1.1.0",
        "sha256": digest(scenario.rule_pack),
    }
    service.advance(run["id"], 12)
    TownService(Settings(database=str(tmp_path / "town.db"))).advance(run["id"], 18)
    reference = Kernel(scenario)
    advance(reference, 30, RuleAgent())
    assert service.store.snapshot(run["id"]) == reference.world


def test_api_accepts_a_pack_name_and_serves_the_rulebook(tmp_path):
    client = TestClient(create_app(Settings(database=str(tmp_path / "api.db"))))
    run = client.post(
        "/runs", json={"strategy": "rules", "weeks": 2, "rule_pack": "cross-border-v1"}
    ).json()
    assert run["config"]["rule_pack"]["pack"] == "cross-border-v1"
    client.post(f"/runs/{run['id']}/step", json={"steps": 1})
    observation = client.get(f"/runs/{run['id']}/companies/A/observation").json()
    assert observation["rulebook"]["obligations"][0]["id"] == "R-46"
    assert client.post("/runs", json={"strategy": "rules", "rule_pack": "nope"}).status_code == 422


def test_cross_border_v2_loads_cleanly_and_runs_repeatably(tmp_path):
    assert {"cross-border-v1", "cross-border-v2"} <= set(available_packs())
    v2 = load_pack("cross-border-v2")
    assert v2.version == "1.0.0"
    assert leaks(v2.model_dump()) == []
    assert sorted(disputed(v2)) == [
        "acceptance:transfer_assessment",
        "interpretation:R-46:remote_access",
    ]
    # Localization must be completable within the corrective order window.
    assert v2.controls["localization_program"].weeks <= v2.obligations[0].remedy.weeks

    scenario = Scenario(strategy="utility", weeks=60, seed=7, rule_pack="cross-border-v2")
    first = Kernel(scenario)
    advance(first, 60, UtilityAgent(scenario.utility, seed=scenario.seed))
    second = Kernel(scenario)
    advance(second, 60, UtilityAgent(scenario.utility, seed=scenario.seed))
    assert first.world == second.world
    first.assert_invariants()

    client = TestClient(create_app(Settings(database=str(tmp_path / "v2.db"))))
    run = client.post(
        "/runs", json={"strategy": "utility", "weeks": 2, "rule_pack": "cross-border-v2"}
    ).json()
    assert run["config"]["rule_pack"]["pack"] == "cross-border-v2"
    assert "cross-border-v2" in client.get("/").text


def test_training_data_v1_loads_cleanly_and_runs_repeatably(tmp_path):
    assert {"cross-border-v1", "cross-border-v2", "training-data-v1"} <= set(available_packs())
    td = load_pack("training-data-v1")
    v2 = load_pack("cross-border-v2")
    assert td.version == "1.0.0"
    assert leaks(td.model_dump()) == []
    assert sorted(disputed(td)) == [
        "acceptance:provenance_audit",
        "interpretation:R-TD:web_scrape",
    ]
    assert td.controls["licensed_pipeline"].weeks <= td.obligations[0].remedy.weeks
    # Disjoint dimension, control and conduct obligation ids keep future composition clean.
    assert set(td.dimensions).isdisjoint(v2.dimensions)
    assert set(td.controls).isdisjoint(v2.controls)
    assert {o.id for o in td.obligations}.isdisjoint({o.id for o in v2.obligations})

    scenario = Scenario(
        strategy="utility",
        weeks=60,
        seed=11,
        rule_pack="training-data-v1",
        intel={"enabled": True},
        guidance={"enabled": True},
    )
    first = Kernel(scenario)
    advance(first, 60, UtilityAgent(scenario.utility, seed=scenario.seed))
    second = Kernel(scenario)
    advance(second, 60, UtilityAgent(scenario.utility, seed=scenario.seed))
    assert first.world == second.world
    first.assert_invariants()

    client = TestClient(create_app(Settings(database=str(tmp_path / "td.db"))))
    run = client.post(
        "/runs", json={"strategy": "utility", "weeks": 2, "rule_pack": "training-data-v1"}
    ).json()
    assert run["config"]["rule_pack"]["pack"] == "training-data-v1"
    client.post(f"/runs/{run['id']}/step", json={"steps": 1})
    observation = client.get(f"/runs/{run['id']}/companies/A/observation").json()
    assert observation["rulebook"]["obligations"][0]["id"] == "R-TD"
    assert "training-data-v1" in client.get("/").text


def test_composed_packs_merge_disjoint_rules_reject_conflicts_and_run_deepseek(tmp_path):
    from_csv = Scenario(rule_pack="cross-border-v2,training-data-v1")
    from_list = Scenario(rule_pack=["cross-border-v2", "training-data-v1"])
    assert (
        from_csv.rule_pack == from_list.rule_pack == load_packs("cross-border-v2,training-data-v1")
    )
    pack = from_list.rule_pack
    assert pack.pack == "cross-border-v2+training-data-v1"
    assert set(pack.dimensions) == {"data_access", "training_data"}
    assert set(pack.controls) == {
        "transfer_assessment",
        "localization_program",
        "provenance_audit",
        "licensed_pipeline",
    }
    assert [o.id for o in pack.obligations] == ["R-46", "R-TD"]
    assert pack.inquiry.truthfulness.id == "R-IA"
    assert sorted(disputed(pack)) == [
        "acceptance:provenance_audit",
        "acceptance:transfer_assessment",
        "interpretation:R-46:remote_access",
        "interpretation:R-TD:web_scrape",
    ]
    assert Scenario(rule_pack=[]).rule_pack is None
    assert Scenario(rule_pack=["cross-border-v2"]).rule_pack == load_pack("cross-border-v2")

    for bad, match in (
        ("cross-border-v1,cross-border-v2", "conflicting dimension"),
        (["cross-border-v2", "cross-border-v2"], "duplicate rule pack"),
        ("cross-border-v2,", "empty name"),
    ):
        with pytest.raises(ValidationError, match=match):
            Scenario(rule_pack=bad)

    # Full-stack anonymity check with all optional mechanisms enabled on the composed pack.
    ds_scenario = Scenario(
        strategy="deepseek",
        weeks=4,
        decision_interval=1,
        seed=5,
        rule_pack=["cross-border-v2", "training-data-v1"],
        forum={"enabled": True},
        intel={"enabled": True},
        guidance={"enabled": True},
        transfers={"enabled": True},
        pressure={"enabled": True},
    )
    check_anonymity(ds_scenario)

    # Utility and rules strategies run repeatably on composed packs.
    for strategy in ("rules", "utility"):
        s = Scenario(
            strategy=strategy,
            weeks=40,
            seed=9,
            rule_pack=["cross-border-v2", "training-data-v1"],
        )
        agent = UtilityAgent(s.utility, seed=s.seed) if strategy == "utility" else RuleAgent()
        k1, k2 = Kernel(s), Kernel(s)
        advance(k1, 40, agent)
        advance(k2, 40, agent)
        assert k1.world == k2.world
        k1.assert_invariants()

    # DeepSeek end-to-end with a mock transport: sees both obligations and acts on both dimensions.
    seen_obligations = set()

    def handler(request):
        body = json.loads(request.content)
        text = body["messages"][1]["content"]
        for oid in ("R-46", "R-TD"):
            if oid in text:
                seen_obligations.add(oid)
        reply = {"action": "wait", "target_id": None, "reason": "评估 R-46 与 R-TD 后暂观望"}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 30},
            },
        )

    settings = Settings(api_key="test", database=str(tmp_path / "ds_composed.db"))
    service = TownService(settings, transport=httpx.MockTransport(handler))
    run = service.create(
        Scenario(
            strategy="deepseek",
            weeks=2,
            decision_interval=1,
            rule_pack="cross-border-v2,training-data-v1",
            intel={"enabled": True},
            guidance={"enabled": True},
        )
    )
    assert run["metadata"]["rule_pack"]["name"] == "cross-border-v2+training-data-v1"
    service.advance(run["id"], 2)
    assert seen_obligations == {"R-46", "R-TD"}
    # Saved run resumes cleanly from the serialized composed RulePack.
    TownService(settings, transport=httpx.MockTransport(handler)).advance(run["id"], 1)

    # API accepts both list and comma-separated pack names, and rejects conflicting packs.
    client = TestClient(create_app(Settings(database=str(tmp_path / "api_composed.db"))))
    api_run = client.post(
        "/runs",
        json={
            "strategy": "utility",
            "weeks": 2,
            "rule_pack": ["cross-border-v2", "training-data-v1"],
        },
    ).json()
    assert api_run["config"]["rule_pack"]["pack"] == "cross-border-v2+training-data-v1"
    client.post(f"/runs/{api_run['id']}/step", json={"steps": 1})
    obs = client.get(f"/runs/{api_run['id']}/companies/A/observation").json()
    assert [o["id"] for o in obs["rulebook"]["obligations"]] == ["R-46", "R-TD"]
    conflict = client.post(
        "/runs",
        json={"strategy": "rules", "rule_pack": ["cross-border-v1", "cross-border-v2"]},
    )
    assert conflict.status_code == 422


def test_composed_packs_coexist_cleanly_with_real_agent_r52():
    for strategy in ("rules", "utility"):
        scenario = Scenario(
            strategy=strategy,
            weeks=12,
            seed=7,
            rule_pack="cross-border-v2,training-data-v1",
            real_agent={"enabled": True, "resident_count": 3, "dialogue_turns": 1},
        )
        agent = (
            UtilityAgent(scenario.utility, seed=scenario.seed)
            if strategy == "utility"
            else RuleAgent()
        )
        k1, k2 = Kernel(scenario), Kernel(scenario)
        advance(k1, 12, agent)
        advance(k2, 12, agent)
        assert k1.world == k2.world
        obs = company_observation(k1.world, "A", pack=scenario.rule_pack)
        assert {o["id"] for o in obs["rulebook"]["obligations"]} == {"R-46", "R-TD", "R-52"}
        k1.assert_invariants()
