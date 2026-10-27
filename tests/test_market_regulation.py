"""Reputation recovery, elastic demand, rate-based findings and turnover-based fines."""

import pytest

from ai_town.agents import Decision, RuleAgent
from ai_town.evaluation import metrics
from ai_town.kernel import Kernel
from ai_town.market import demand_shares
from ai_town.models import Evidence, MarketConfig, Product, Proposal, Regulation, Scenario
from ai_town.regulator import annual_turnover, assess_fine, decide
from ai_town.service import TownService
from ai_town.settings import Settings
from ai_town.storage import ConflictError


def released(kernel, company_id, quality=0.5, risk=0.0):
    pid = f"product-{company_id}"
    kernel.world.products[pid] = Product(
        id=pid,
        company_id=company_id,
        version=1,
        status="released",
        quality=quality,
        latent_risk=risk,
    )
    return pid


def evidence(verified):
    return Evidence(
        id=f"evidence-{verified}",
        company_id="A",
        product_id="p",
        week=1,
        source="user_complaint",
        visibility=["A", "regulator"],
        reported_incidents=verified,
        verified_incidents=verified,
    )


def test_reputation_recovers_between_shocks_without_exceeding_one():
    kernel = Kernel(Scenario(strategy="rules"))
    company = kernel.world.companies["A"]
    company.reputation = 0.5
    kernel.settle_market()
    assert company.reputation == pytest.approx(0.51)
    for _ in range(400):
        kernel.settle_market()
    assert 0.99 < company.reputation <= 1


def test_outside_option_absorbs_demand_and_reacts_to_reputation():
    kernel = Kernel(Scenario(strategy="rules"))
    for cid in "ABC":
        released(kernel, cid)
    shares = demand_shares(kernel.world, kernel.scenario)
    assert sum(shares.values()) < kernel.scenario.demand
    kernel.world.companies["A"].reputation = 0.2
    after = demand_shares(kernel.world, kernel.scenario)
    assert after["product-A"] < shares["product-A"]
    # Some users who left A use rivals; the rest leave the market.
    assert after["product-B"] > shares["product-B"]
    assert sum(after.values()) < sum(shares.values())
    kernel.scenario.market = MarketConfig(outside_option_weight=0)
    assert sum(demand_shares(kernel.world, kernel.scenario).values()) == kernel.scenario.demand


def test_rate_test_judges_conduct_rather_than_scale():
    rules = Regulation()
    small = decide([evidence(4)], 1000, rules)
    large = decide([evidence(40)], 10000, rules)
    assert small["outcome"] == large["outcome"] == "violation"
    assert small["incident_rate"] == large["incident_rate"] == 0.004
    # Many incidents at a large scale are still a low rate.
    assert decide([evidence(20)], 20000, rules)["outcome"] == "insufficient_evidence"
    # A single incident or a tiny exposure is not enough evidence on its own.
    assert decide([evidence(1)], 200, rules)["outcome"] == "insufficient_evidence"
    assert decide([evidence(2)], 50, rules)["outcome"] == "insufficient_evidence"


def test_case_exposure_counts_every_week_of_evidence_collection():
    kernel = Kernel(Scenario(strategy="rules", harm_scale=0, noise_complaint_rate=1))
    pid = released(kernel, "A")
    kernel.settle_market()
    case = next(iter(kernel.world.cases.values()))
    first = case.exposure
    assert first == demand_shares(kernel.world, kernel.scenario)[pid] > 0
    kernel.settle_market()
    assert case.exposure == 2 * first
    assert len(kernel.world.cases) == 1


def test_annual_turnover_annualizes_a_young_business():
    assert annual_turnover([]) == 0
    assert annual_turnover([0, 0, 10, 10]) == 520
    assert annual_turnover([1.0] * 60) == 52


def test_fine_scales_with_turnover_and_recidivism_within_the_cap():
    rules = Regulation()
    base = assess_fine(rules, 1000, 0.3, 0.01, 0)
    double = assess_fine(rules, 2000, 0.3, 0.01, 0)
    # Amounts are rounded to cents for the audit trail.
    assert double["amount"] == pytest.approx(2 * base["amount"], abs=0.02)
    repeat = assess_fine(rules, 1000, 0.3, 0.01, 2)
    assert repeat["amount"] == pytest.approx(base["amount"] * 1.2, abs=0.02)
    worst = assess_fine(rules, 1000, 1.0, 1.0, 10)
    assert worst["amount"] == worst["cap"] == 40
    # Tiny businesses still face the fixed floor of the legal maximum.
    assert assess_fine(rules, 0, 0, 0.01, 0)["cap"] == rules.fine_cap_fixed
    legacy = assess_fine(Regulation(fine_model="fixed", fine=60), 1000, 0.3, 0.01, 0)
    assert legacy == {"model": "fixed", "amount": 60}


def test_violation_fines_are_charged_and_audited():
    kernel = Kernel(Scenario(strategy="rules", weeks=24, decision_interval=1))
    events = []
    for _ in range(kernel.scenario.weeks):
        events.extend(kernel.tick(RuleAgent()))
    decisions = [e for e in events if e.kind == "regulatory_decision"]
    violations = [e for e in decisions if e.data["outcome"] == "violation"]
    assert violations and all(e.data["fine_assessment"]["amount"] > 0 for e in violations)
    assert all(e.data["fine_assessment"] is None for e in decisions if e not in violations)
    fined = sum(c.fines for c in kernel.world.companies.values())
    assert fined == pytest.approx(sum(e.data["fine_assessment"]["amount"] for e in violations))
    for case in kernel.world.cases.values():
        if case.outcome == "violation":
            assert case.fine_assessment["amount"] <= case.fine_assessment["cap"]
    kernel.assert_invariants()


def test_runs_from_an_older_schema_replay_but_do_not_resume(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.db")))
    rid = service.create(Scenario(strategy="rules", weeks=4))["id"]
    service.advance(rid, 1)
    with service.store.connect() as db:
        db.execute(
            "UPDATE runs SET metadata=json_set(metadata,'$.schema_version','mvp-v1') WHERE id=?",
            (rid,),
        )
    with pytest.raises(ConflictError, match="schema mvp-v1"):
        service.advance(rid, 1)
    assert service.store.snapshot(rid, 1).week == 1


class Idle:
    def decide(self, observation):
        return Decision(Proposal(action="wait", reason="等待"), {})


def test_cases_collect_a_full_evidence_window_before_investigation():
    kernel = Kernel(Scenario(strategy="rules", harm_scale=0, noise_complaint_rate=1))
    released(kernel, "A")
    window = kernel.scenario.regulation.evidence_window
    kernel.tick(Idle())
    case = next(iter(kernel.world.cases.values()))
    for _ in range(window - 2):
        kernel.tick(Idle())
        assert case.status == "screening"
    kernel.tick(Idle())
    assert case.status == "investigating"
    assert kernel.world.week - case.opened_week + 1 == window
    assert len(kernel.world.cases) == 1


def test_reputation_no_longer_collapses_over_five_years():
    kernel = Kernel(Scenario(strategy="rules", weeks=260, seed=0))
    lowest = 1.0
    for _ in range(260):
        kernel.tick(RuleAgent())
        lowest = min(lowest, *(c.reputation for c in kernel.world.companies.values()))
    assert lowest > 0.1
    assert metrics(kernel.world)["served_share"] < 1
