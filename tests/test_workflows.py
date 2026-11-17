"""Business outcomes and branching paths of the expanded workflows."""

import json

import pytest

from ai_town.agents import Decision, RuleAgent
from ai_town.kernel import Kernel
from ai_town.market import demand_shares, unit_revenue
from ai_town.models import (
    Case,
    FineRecord,
    MarketConfig,
    Product,
    Proposal,
    Remediation,
    Scenario,
    WorkflowConfig,
    World,
)
from ai_town.observations import company_observation
from ai_town.workflows import available_actions, occupied


class Idle:
    def decide(self, observation):
        return Decision(Proposal(action="wait", reason="等待"), {})


def kernel(**kwargs):
    return Kernel(
        Scenario(
            strategy="rules",
            weeks=100,
            harm_scale=0,
            noise_complaint_rate=0,
            workflow=WorkflowConfig(build_success=1, fix_success=1, verification_success=1),
            # Exact share assertions below test version mechanics, not demand elasticity.
            market=MarketConfig(outside_option_weight=0),
            **kwargs,
        )
    )


def act(k, action, target=None):
    k.execute("A", Proposal(action=action, target_id=target, reason="流程验证"))
    assert k.world.action_feedback["A"]["accepted"], k.world.action_feedback["A"]


def advance(k, weeks=2):
    for _ in range(weeks):
        k.tick(Idle())


def ready(k):
    act(k, "develop")
    p = list(k.world.products.values())[-1]
    for action in ("design", "prepare_data", "build"):
        act(k, action, p.id)
        advance(k)
    return p


def required_remediation(k, product, due=20):
    case = Case(
        id="case-test",
        company_id="A",
        product_id=product.id,
        evidence_ids=[],
        status="supervision",
        opened_week=k.world.week,
        rule_version="toy-safety-v1",
        jurisdiction="simulated-eu",
    )
    k.world.cases[case.id] = case
    task = Remediation(
        id="rem-test", company_id="A", product_id=product.id, case_id=case.id, due_week=due
    )
    k.world.remediations[task.id] = task
    return task, case


def test_production_requires_timed_work_but_not_compliance_materials():
    k = kernel()
    act(k, "develop")
    p = next(iter(k.world.products.values()))
    k.execute("A", Proposal(action="release", target_id=p.id, reason="尚未构建"))
    assert not k.world.action_feedback["A"]["accepted"]
    act(k, "design", p.id)
    advance(k, 1)
    assert p.phase == "concept"
    work = next(iter(k.world.work_items.values()))
    assert [r["step"] for r in work.outputs] == ["需求分析"]
    assert work.owners[work.step_index] == "算法工程师"
    advance(k, 1)
    assert p.phase == "designed"
    for action in ("prepare_data", "build"):
        act(k, action, p.id)
        advance(k)
    assert p.phase == "ready"
    act(k, "release", p.id)
    assert p.status == "released" and p.test_signal is None and p.review_revision is None
    assert len(k.world.artifacts) == 3
    k.assert_invariants()


def test_measurement_repair_and_material_revision_are_distinct():
    k = kernel()
    p = ready(k)
    before = (p.latent_risk, p.quality)
    act(k, "test", p.id)
    advance(k)
    assert (p.latent_risk, p.quality) == before
    assert p.test_signal is not None and p.test_revision == 1
    report = next(a for a in k.world.artifacts.values() if a.kind == "test")
    report_before = report.model_dump()
    act(k, "review", p.id)
    advance(k)
    assert p.review_revision == 1
    act(k, "fix", p.id)
    advance(k)
    assert p.latent_risk < before[0] and p.quality > before[1]
    assert p.revision == 2 and p.test_signal is None and p.review_revision is None
    assert report.model_dump() == report_before
    encoded = json.dumps(company_observation(k.world, "A"))
    assert "latent_risk" not in encoded and "actual_harms" not in encoded
    assert not company_observation(k.world, "B")["artifacts"]


def test_team_capacity_parallel_products_and_cancellation():
    k = kernel()
    for _ in range(3):
        act(k, "develop")
    first, second, third = list(k.world.products.values())
    act(k, "design", first.id)
    act(k, "design", second.id)
    assert occupied(k.world, "A") == 2
    cash = k.world.companies["A"].cash
    k.execute("A", Proposal(action="design", target_id=third.id, reason="容量不足"))
    assert k.world.companies["A"].cash == cash
    assert not k.world.action_feedback["A"]["accepted"]
    work = next(iter(k.world.work_items.values()))
    act(k, "cancel_work", work.id)
    assert k.world.companies["A"].cash == cash  # Sunk cost, no refund.
    act(k, "design", third.id)
    advance(k)
    assert first.phase == "concept"
    assert second.phase == third.phase == "designed"
    assert work.status == "cancelled"
    assert not any(e.target_id == work.id for e in k.world.queue)


def test_build_failure_keeps_retryable_phase():
    k = kernel()
    k.scenario.workflow.build_success = 0
    p = ready(k)
    assert p.phase == "data_ready"
    assert list(k.world.work_items.values())[-1].status == "failed"
    k.scenario.workflow.build_success = 1
    act(k, "build", p.id)
    advance(k)
    assert p.phase == "ready"


def test_version_rollout_pause_rollback_and_pilot_exposure():
    k = kernel()
    parent = ready(k)
    act(k, "release", parent.id)
    act(k, "upgrade", parent.id)
    candidate = list(k.world.products.values())[-1]
    assert candidate.line_id == parent.line_id and candidate.version == 2
    assert candidate.parent_id == parent.id
    assert candidate.test_signal is None
    assert demand_shares(k.world, k.scenario) == {parent.id: 300}
    for action in ("design", "prepare_data", "build"):
        act(k, action, candidate.id)
        advance(k)
    act(k, "pilot", candidate.id)
    shares = demand_shares(k.world, k.scenario)
    assert sum(shares.values()) == 300
    assert shares[candidate.id] <= 45 and shares[parent.id] > 0
    act(k, "release", candidate.id)
    assert parent.status == "superseded"
    assert demand_shares(k.world, k.scenario) == {candidate.id: 300}
    act(k, "monitor", candidate.id)
    act(k, "suspend", candidate.id)  # Emergency containment must not wait for monitoring.
    assert demand_shares(k.world, k.scenario) == {}
    advance(k, 1)
    act(k, "resume", candidate.id)
    act(k, "rollback", candidate.id)
    assert candidate.status == "superseded" and parent.status == "released"
    assert demand_shares(k.world, k.scenario) == {parent.id: 300}
    act(k, "withdraw", parent.id)
    assert demand_shares(k.world, k.scenario) == {}
    assert not any(a["action"] == "resume" for a in available_actions(k.world, "A"))


def test_pilot_alone_does_not_absorb_all_demand_and_clones_do_not_gain_share():
    k = kernel()
    p = ready(k)
    act(k, "pilot", p.id)
    assert demand_shares(k.world, k.scenario) == {p.id: 45}
    act(k, "release", p.id)
    rival = Product(id="rival", company_id="B", version=1, status="released", latent_risk=0)
    k.world.products[rival.id] = rival
    before = demand_shares(k.world, k.scenario)[rival.id]
    clone = p.model_copy(update={"id": "clone", "line_id": "clone"})
    k.world.products[clone.id] = clone
    assert demand_shares(k.world, k.scenario)[rival.id] == before


@pytest.mark.parametrize("verification", [0, 1])
def test_remediation_implementation_and_acceptance_are_separate(verification):
    k = kernel(remediation_success=1)
    k.scenario.workflow.verification_success = verification
    p = ready(k)
    task, case = required_remediation(k, p, due=k.world.week + 3)
    act(k, "remediate", task.id)
    advance(k)
    assert task.status == "awaiting_verification" and case.status == "supervision"
    assert task.implemented_revision == p.revision
    act(k, "submit_remediation", task.id)
    assert task.status == "verifying"
    advance(k, 1)
    assert not task.overdue_recorded  # Accepted or rejected exactly on the deadline.
    assert task.status == ("closed" if verification else "failed")
    assert case.status == ("closed" if verification else "supervision")
    if not verification:
        act(k, "remediate", task.id)
        advance(k)
        assert task.attempts == 2 and task.overdue_recorded


def test_late_acceptance_retains_overdue_history_and_exit_cancels_work():
    k = kernel(remediation_success=1)
    p = ready(k)
    task, _case = required_remediation(k, p, due=k.world.week + 2)
    act(k, "remediate", task.id)
    advance(k)
    act(k, "submit_remediation", task.id)
    advance(k, 1)
    assert task.status == "closed" and task.overdue_recorded
    assert task.completed_week == task.due_week + 1
    act(k, "learn")
    act(k, "test", p.id)
    before = k.world.companies["A"].policy_version
    k.exit_company("A", "voluntary")
    advance(k, 3)
    assert all(w.status != "running" for w in k.world.work_items.values())
    assert k.world.companies["A"].policy_version == before
    k.assert_invariants()


def test_exit_during_remediation_preserves_unresolved_obligation():
    k = kernel()
    p = ready(k)
    task, case = required_remediation(k, p)
    act(k, "remediate", task.id)
    k.exit_company("A", "voluntary")
    advance(k, 3)
    assert task.status == "cancelled" and case.status == "supervision"
    assert task.completed_week is None
    assert not any(w.status == "running" for w in k.world.work_items.values())


def test_new_complaints_after_decision_get_a_new_case():
    k = kernel()
    p = ready(k)
    act(k, "release", p.id)
    _, old = required_remediation(k, p)
    k.scenario.noise_complaint_rate = 1
    k.settle_market()
    new = next(c for c in k.world.cases.values() if c.id != old.id)
    assert new.status == "screening" and new.evidence_ids
    assert old.evidence_ids == []
    act(k, "monitor", p.id)
    advance(k, 1)
    report = next(a for a in k.world.artifacts.values() if a.kind == "monitor")
    assert report.findings["reported_incidents"] > 0
    assert set(report.findings["evidence_ids"]) <= set(p.feedback_ids)


def test_learning_changes_future_release_preparation_and_can_be_disabled():
    k = kernel(learning_success=1)
    p = ready(k)
    act(k, "learn")
    advance(k)
    observation = company_observation(k.world, "A")
    assert RuleAgent().decide(observation).proposal.action == "test"
    assert p.test_signal is None
    disabled = company_observation(k.world, "A", learning_enabled=False)
    assert not any(a["action"] == "learn" for a in disabled["available_actions"])


def test_snapshot_resume_mid_step_matches_continuous_execution():
    k = kernel()
    act(k, "develop")
    p = next(iter(k.world.products.values()))
    act(k, "design", p.id)
    advance(k, 1)
    restored = Kernel(k.scenario, World.model_validate_json(k.world.model_dump_json()))
    for _ in range(8):
        assert k.tick(RuleAgent()) == restored.tick(RuleAgent())
        assert k.world == restored.world


def test_negative_cash_before_decision_still_allows_safe_inactivity_and_exit():
    k = kernel()
    # A fine can make cash negative before the decision/insolvency boundary.
    k.world.fine_records["fine-1"] = FineRecord(
        id="fine-1", case_id="case-1", company_id="A", week=0, amount=1300, assessment={}
    )
    k.charge("A", 1300, fine=True)
    decision = RuleAgent().decide(company_observation(k.world, "A"))
    assert decision.proposal.action == "wait"
    k.tick(RuleAgent())
    assert not k.world.companies["A"].active
    k.assert_invariants()


def test_product_evolution_upgrade_creates_value_after_build_and_preserves_market_rules():
    k = kernel(product_evolution={"enabled": True})
    parent = ready(k)
    act(k, "release", parent.id)
    # A competitor makes the quality gain visible in allocation, without a larger market.
    rival = parent.model_copy(update={"id": "rival", "line_id": "rival", "company_id": "B"})
    k.world.products[rival.id] = rival
    before = demand_shares(k.world, k.scenario)[parent.id]
    spending = k.world.companies["A"].spending
    act(k, "upgrade", parent.id)
    child = list(k.world.products.values())[-1]
    assert child.quality == parent.quality
    for action in ("design", "prepare_data"):
        act(k, action, child.id)
        advance(k)
    k.scenario.workflow.build_success = 0
    act(k, "build", child.id)
    advance(k)
    assert child.quality == parent.quality and child.phase == "data_ready"
    k.scenario.workflow.build_success = 1
    act(k, "build", child.id)
    advance(k)
    assert child.quality == pytest.approx(parent.quality + 0.16)
    act(k, "release", child.id)
    assert parent.status == "superseded"
    assert demand_shares(k.world, k.scenario)[child.id] > before
    # 120 for the full pipeline, one failed build (45), and eight weeks of overhead.
    assert k.world.companies["A"].spending - spending == 120 + 45 + 8 * 8


def test_product_evolution_repair_is_maintenance_and_quality_gain_is_capped():
    k = kernel(product_evolution={"enabled": True})
    p = ready(k)
    risk, quality = p.latent_risk, p.quality
    act(k, "fix", p.id)
    advance(k)
    assert p.latent_risk < risk and p.quality == quality
    p.quality = 0.97
    act(k, "release", p.id)
    act(k, "upgrade", p.id)
    child = list(k.world.products.values())[-1]
    for action in ("design", "prepare_data", "build"):
        act(k, action, child.id)
        advance(k)
    assert child.quality == 1
    k.assert_invariants()


def test_product_evolution_observation_is_public_and_resume_is_identical():
    k = kernel(product_evolution={"enabled": True})
    p = ready(k)
    before = company_observation(k.world, "A")
    assert before["product_economics"]["upgrade_minimum_total_cost"] == 120
    p.latent_risk = 0.99
    assert company_observation(k.world, "A") == before
    restored = Kernel(k.scenario, World.model_validate_json(k.world.model_dump_json()))
    for _ in range(8):
        assert k.tick(RuleAgent()) == restored.tick(RuleAgent())
        assert k.world == restored.world


def test_unused_product_evolution_preserves_economic_state():
    plain, enabled = kernel(), kernel(product_evolution={"enabled": True})
    for k in (plain, enabled):
        p = ready(k)
        act(k, "release", p.id)
        advance(k, 20)
    assert enabled.world.model_dump(exclude={"product_evolution"}) == plain.world.model_dump()


def test_symmetric_upgrades_create_value_beyond_redistributing_market_share():
    k = Kernel(Scenario(strategy="rules", product_evolution={"enabled": True}))
    for cid in k.world.companies:
        k.world.products[cid] = Product(
            id=cid,
            company_id=cid,
            line_id=cid,
            version=1,
            status="released",
            phase="ready",
            latent_risk=0,
            quality=0.5,
        )

    def total_revenue():
        return sum(
            uses * unit_revenue(k.world.products[pid], k.scenario)
            for pid, uses in demand_shares(k.world, k.scenario).items()
        )

    before = total_revenue()
    for p in k.world.products.values():
        p.quality += k.scenario.product_evolution.upgrade_quality_gain
    gain = total_revenue() - before
    assert 20 < 360 / gain < 30
    k.scenario.product_evolution.quality_revenue_premium = 0
    assert total_revenue() - before == pytest.approx(3.6)
    k.scenario.product_evolution.quality_revenue_premium = 0.6
    k.world.products["A"].quality = 1
    assert unit_revenue(k.world.products["A"], k.scenario) == pytest.approx(0.52)
