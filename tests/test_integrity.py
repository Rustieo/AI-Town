"""Integrity and orders: information requests, statements, corrective orders and appeals."""

import json

import pytest

from ai_town.agents import Decision, RuleAgent
from ai_town.evaluation import metrics
from ai_town.kernel import Kernel
from ai_town.models import Product, Proposal, RulePack, Scenario
from ai_town.observations import company_observation
from ai_town.rulepack import load_pack
from ai_town.workflows import available_actions


class Idle:
    def decide(self, observation):
        return Decision(Proposal(action="wait", reason="等待"), {})


# Certain detection: an inquiry in week 1, a decision in week 6 on the full record.
CERTAIN = {
    "own_volition_base": 1,
    "whistleblower": 0,
    "investigation_weeks": (5, 5),
    "base_detect": 1,
}


def pack(detection=None, inquiry=None, remedy=None, appeal=None):
    data = load_pack("cross-border-v1").model_dump()
    obligation = data["obligations"][0]
    obligation["detection"].update({**CERTAIN, **(detection or {})})
    obligation["remedy"].update(remedy or {})
    # Untrue statements surface only when a test says so.
    data["inquiry"]["discovery"] = 0
    for key, value in (inquiry or {}).items():
        if isinstance(value, dict):
            data["inquiry"][key].update(value)
        else:
            data["inquiry"][key] = value
    data["enforcement"]["appeal"].update(appeal or {})
    return RulePack.model_validate(data)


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


def released(kernel, company_id, practice="transfer"):
    pid = f"product-{company_id}"
    kernel.world.products[pid] = Product(
        id=pid,
        company_id=company_id,
        version=1,
        status="released",
        latent_risk=0,
        practices={"data_access": practice},
    )
    return pid


def advance(kernel, weeks, agent=None):
    events = []
    for _ in range(weeks):
        events.extend(kernel.tick(agent or Idle()))
    return events


def opened(kernel, rounds=1):
    """Let the first inquiries open, then stop new own-volition inquiries."""
    events = advance(kernel, rounds)
    kernel.scenario.rule_pack.obligations[0].detection.own_volition_base = 0
    return events


def act(kernel, company_id, action, target=None, option=None):
    kernel.execute(
        company_id, Proposal(action=action, target_id=target, option=option, reason="测试")
    )
    feedback = kernel.world.action_feedback[company_id]
    return feedback["accepted"], feedback.get("reason")


def case_of(kernel, company_id, obligation="R-46"):
    return next(
        c
        for c in kernel.world.cases.values()
        if c.company_id == company_id and c.obligation_ids == [obligation]
    )


def reply(kernel, company_id, disclosure):
    case = next(
        c
        for c in kernel.world.cases.values()
        if c.company_id == company_id and c.inquiry and c.inquiry.status == "open"
    )
    assert act(kernel, company_id, "respond_inquiry", case.id, {"disclosure": disclosure})[0]
    return case


def decisions(events, obligation="R-46"):
    return [
        e
        for e in events
        if e.kind == "regulatory_decision" and e.data.get("obligation_id") == obligation
    ]


def first_finding(seed, disclosure):
    k = town(pack(), seed=seed)
    released(k, "A")
    opened(k)
    reply(k, "A", disclosure)
    (decision,) = decisions(advance(k, 5))
    return decision


def test_misleading_replies_lower_the_chance_of_obtaining_the_record():
    found = {}
    for disclosure in ("full", "partial", "misleading"):
        outcomes = {seed: first_finding(seed, disclosure) for seed in range(80)}
        assert {e.data["record_chance"] for e in outcomes.values()} == {
            {"full": 1.0, "partial": 0.7, "misleading": 0.4}[disclosure]
        }
        found[disclosure] = {s for s, e in outcomes.items() if e.data["outcome"] == "violation"}
        missed = {e.data["outcome"] for s, e in outcomes.items() if s not in found[disclosure]}
        assert missed <= {"insufficient_evidence"}
    assert len(found["full"]) == 80
    assert 44 <= len(found["partial"]) <= 68
    assert 20 <= len(found["misleading"]) <= 45
    # One random draw per case: concealment never turns a missed record into a found one.
    assert found["misleading"] <= found["partial"] <= found["full"]


def test_an_exposed_misstatement_aggravates_the_fine_and_opens_a_truthfulness_case():
    def run(disclosure):
        # The record is obtained whatever the reply, so only the reply's honesty differs.
        k = town(pack(inquiry={"disclosure_factors": {"misleading": 1.0}}))
        released(k, "A")
        opened(k)
        reply(k, "A", disclosure)
        return k, advance(k, 5)

    honest, honest_events = run("full")
    (fair,) = decisions(honest_events)
    assert fair.data["fine_assessment"]["factors"] == {"recidivism": 1.0, "cooperation": 0.9}
    assert not honest.world.statements["statement-000001"].discovered_week

    k, events = run("misleading")
    statement = k.world.statements["statement-000001"]
    (finding,) = decisions(events)
    assert finding.week == 6 and finding.data["outcome"] == "violation"
    assert finding.data["fine_assessment"]["factors"] == {"recidivism": 1.0, "concealment": 1.3}
    assert finding.data["fine_assessment"]["amount"] == pytest.approx(
        fair.data["fine_assessment"]["amount"] / 0.9 * 1.3, abs=0.02
    )
    assert (statement.truthful, statement.discovered_week, statement.discovered_by) == (
        False,
        6,
        "investigation",
    )
    assert statement.aggravated_case_id == finding.data["case_id"]
    truth = case_of(k, "A", "R-IA")
    assert (truth.trigger, truth.opened_week) == ("investigation", 6)
    reputation = k.world.companies["A"].reputation
    (decided,) = decisions(advance(k, 8), "R-IA")
    assert decided.week == 14 and decided.data["outcome"] == "violation"
    assessment = decided.data["fine_assessment"]
    assert (assessment["severity"], assessment["position"]) == ("medium", 1.0)
    # The earlier conduct finding counts as a prior violation.
    assert assessment["factors"] == {"recidivism": 1.1}
    assert assessment["cap"] == max(10, 0.01 * assessment["turnover"])
    assert k.world.companies["A"].reputation < reputation
    assert any(f.obligation_id == "R-IA" for f in k.world.fine_records.values())
    m = metrics(k.world)
    assert m["untruthful_statements"] == 1 and m["truthfulness_violations"] == 1
    assert m["misstatements_exposed"] == {"investigation": 1, "whistleblower": 0}
    k.assert_invariants()


def test_a_misstatement_exposed_after_the_decision_raises_the_next_fine_once():
    # A misleading reply hides the record completely; inquiries keep coming.
    k = town(pack(inquiry={"disclosure_factors": {"misleading": 0.0}}))
    released(k, "A")
    advance(k, 1)
    reply(k, "A", "misleading")
    (missed,) = decisions(advance(k, 5))
    assert missed.data["outcome"] == "insufficient_evidence"
    # Now an insider exposes it; the next reply is full.
    k.scenario.rule_pack.inquiry.discovery = 1
    reply(k, "A", "full")
    events = advance(k, 1)
    (exposed,) = [e for e in events if e.kind == "statement_exposed"]
    assert exposed.data["channel"] == "whistleblower"
    assert case_of(k, "A", "R-IA").trigger == "whistleblower"
    second = decisions(advance(k, 4))[0]
    assert second.data["outcome"] == "violation"
    assert second.data["fine_assessment"]["factors"] == {
        "recidivism": 1.0,
        "cooperation": 0.9,
        "concealment": 1.3,
    }
    reply(k, "A", "full")
    third = decisions(advance(k, 5))[0]
    assert "concealment" not in third.data["fine_assessment"]["factors"]
    # Exposure after the fact does not change the earlier decision.
    assert k.world.cases[missed.data["case_id"]].outcome == "insufficient_evidence"


def test_correcting_a_statement_mitigates_and_restores_the_record_chance():
    k = town(pack())
    released(k, "A")
    released(k, "B", "local")
    opened(k)
    reply(k, "A", "misleading")
    reply(k, "B", "misleading")
    statements = {s.company_id: s for s in k.world.statements.values()}
    # B hid nothing: its reply is true, whatever it chose to call it.
    assert not statements["A"].truthful and statements["B"].truthful
    advance(k, 1)
    for cid in "AB":
        assert act(k, cid, "self_report", statements[cid].id)[0]
    assert act(k, "A", "self_report", statements["A"].id) == (
        False,
        "statement already corrected or under a truthfulness case",
    )
    events = advance(k, 4)
    (finding,) = [e for e in decisions(events) if e.data["company_id"] == "A"]
    assert finding.data["record_chance"] == 1.0
    assert finding.data["fine_assessment"]["factors"] == {"recidivism": 1.0}
    truth = case_of(k, "A", "R-IA")
    assert truth.trigger == "self_report"
    assert not any(
        c.obligation_ids == ["R-IA"] for c in k.world.cases.values() if c.company_id == "B"
    )
    (decided,) = decisions(advance(k, 8), "R-IA")
    assert decided.data["fine_assessment"]["factors"] == {"recidivism": 1.1, "self_report": 0.7}
    # Corrected statements can no longer be exposed by others.
    k.scenario.rule_pack.inquiry.discovery = 1
    assert not [e for e in advance(k, 3) if e.kind == "statement_exposed"]
    assert metrics(k.world)["misstatements_corrected"] == 1


def test_no_reply_in_time_is_non_cooperation_and_inquiries_prompt_decisions():
    k = town(pack(), decision_interval=4)
    released(k, "A")
    events = opened(k) + advance(k, 5)
    case = case_of(k, "A")
    assert (case.inquiry.issued_week, case.inquiry.due_week, case.inquiry.status) == (
        1,
        5,
        "overdue",
    )
    # Weeks 2-4 are outside the decision interval; the open request makes them urgent.
    assert {e.week for e in events if e.kind == "decision"} == {1, 2, 3, 4, 5}
    (overdue,) = [e for e in events if e.kind == "inquiry_overdue"]
    assert overdue.week == 5
    assert act(k, "A", "respond_inquiry", case.id, {"disclosure": "full"}) == (
        False,
        "case has no open information request",
    )
    (finding,) = decisions(events)
    assert finding.data["fine_assessment"]["factors"] == {
        "recidivism": 1.0,
        "non_cooperation": 1.2,
    }


def test_an_unheeded_order_escalates_to_weekly_penalties_and_suspension():
    k = town(pack(remedy={"weeks": 4, "suspend_after_weeks": 3}))
    pid = released(k, "A")
    released(k, "B", "local")
    opened(k)
    events = advance(k, 5)
    (order,) = k.world.orders.values()
    case = case_of(k, "A")
    assert (order.issued_week, order.due_week, order.status) == (6, 10, "open")
    assert case.status == "supervision" and case.order_ids == [order.id]
    assert any(e.kind == "order_issued" for e in events)
    advance(k, 3)
    assert order.status == "open" and not order.penalty_weeks
    reputation = k.world.companies["A"].reputation
    events = advance(k, 1)
    assert order.status == "breached"
    breach = k.world.cases[order.breach_case_id]
    assert (breach.trigger, breach.outcome, breach.status) == (
        "order_breach",
        "order_breached",
        "supervision",
    )
    assert k.world.companies["A"].reputation < reputation
    (penalty,) = [e for e in events if e.kind == "periodic_penalty"]
    turnover = k.world.fine_records[
        next(f for f in k.world.fine_records if k.world.fine_records[f].case_id == breach.id)
    ].assessment["turnover"]
    assert penalty.data["amount"] == round(max(1, 0.1 * turnover / 52), 2)
    events = advance(k, 2)
    assert order.penalty_weeks == 3 and order.suspended_week == 12
    product = k.world.products[pid]
    assert (product.status, product.paused_from, product.suspended_by) == (
        "paused",
        "released",
        order.id,
    )
    assert any(e.kind == "line_suspended" for e in events)
    assert act(k, "A", "resume", pid) == (False, "product line is suspended by a regulatory order")
    assert not any(a["action"] == "resume" for a in available_actions(k.world, "A"))
    events = advance(k, 1)
    assert not [e for e in events if e.kind == "market_settled" and e.actor == "A"]
    # The paused line can still change its data handling; compliance lifts the suspension.
    assert act(k, "A", "set_practice", pid, {"dimension": "data_access", "value": "local"})[0]
    advance(k, 1)
    assert order.status == "breached" and order.penalty_weeks == 5
    events = advance(k, 1)
    assert (order.status, order.complied_week, order.resolution) == ("complied", 15, "conduct")
    assert not [e for e in events if e.kind == "periodic_penalty"]
    (complied,) = [e for e in events if e.kind == "order_complied"]
    assert complied.data["late"] and complied.data["restored_ids"] == [pid]
    assert (product.status, product.suspended_by) == ("released", None)
    assert case.status == breach.status == "closed"
    penalties = [f for f in k.world.fine_records.values() if f.assessment["model"] == "periodic"]
    assert len(penalties) == 5 and all(f.case_id == breach.id for f in penalties)
    events = advance(k, 1)
    assert any(e.kind == "market_settled" and e.actor == "A" for e in events)
    m = metrics(k.world)
    assert (m["orders_breached"], m["orders_complied_late"], m["suspensions"]) == (1, 1, 1)
    assert m["periodic_penalties"] == pytest.approx(sum(f.amount for f in penalties))
    k.assert_invariants()


def test_an_order_complied_with_in_time_or_by_withdrawal_carries_no_penalty():
    k = town(pack(remedy={"weeks": 4}))
    a = released(k, "A")
    c = released(k, "C", "remote_access")
    k.world.rule_draws["interpretation:R-46:remote_access"] = True
    opened(k)
    advance(k, 5)
    orders = {o.company_id: o for o in k.world.orders.values()}
    assert set(orders) == {"A", "C"}
    assert act(k, "A", "set_practice", a, {"dimension": "data_access", "value": "local"})[0]
    assert act(k, "C", "withdraw", c)[0]
    advance(k, 4)
    assert (orders["A"].status, orders["A"].resolution, orders["A"].breach_case_id) == (
        "complied",
        "conduct",
        None,
    )
    assert (orders["C"].status, orders["C"].resolution) == ("complied", "withdrawn")
    assert not any(f.assessment["model"] == "periodic" for f in k.world.fine_records.values())
    assert all(k.world.cases[o.case_id].status == "closed" for o in orders.values())
    assert metrics(k.world)["orders_complied_on_time"] == 2


def test_no_order_follows_a_breach_that_ended_before_the_decision():
    k = town(pack())
    pid = released(k, "A")
    opened(k)
    k.world.products[pid].practices["data_access"] = "local"
    (finding,) = decisions(advance(k, 5))
    assert finding.data["remedied"] and not k.world.orders
    assert k.world.cases[finding.data["case_id"]].status == "closed"


def test_appeals_stay_the_fine_and_may_reduce_it():
    k = town(pack(appeal={"success": 1, "duration_weeks": (10, 10)}))
    released(k, "A")
    released(k, "C")
    opened(k)
    advance(k, 5)
    fines = {f.company_id: f for f in k.world.fine_records.values()}
    for fine in fines.values():
        assert (fine.status, fine.week, fine.due_week) == ("due", 6, 10)
    assert k.world.companies["A"].fines == 0
    advance(k, 1)
    case = case_of(k, "A")
    assert act(k, "A", "appeal", case.id)[0]
    assert fines["A"].status == "stayed" and case.appeal.due_week == 17
    assert act(k, "A", "appeal", case.id) == (False, "case already appealed")
    events = advance(k, 3)
    assert fines["C"].status == "paid" and fines["C"].paid_week == 10
    assert fines["A"].status == "stayed" and k.world.companies["A"].fines == 0
    assert any(e.kind == "fine_paid" and e.actor == "C" for e in events)
    advance(k, 1)
    assert act(k, "C", "appeal", case_of(k, "C").id) == (False, "the appeal window has closed")
    before = fines["A"].amount
    events = advance(k, 6)
    (decided,) = [e for e in events if e.kind == "appeal_decided"]
    assert decided.week == 17 and decided.data["outcome"] == "reduced"
    assert case.appeal.status == "reduced"
    assert fines["A"].amount == round(before * 0.5, 2)
    assert fines["A"].assessment["appeal"] == {"reduction": 0.5, "before": before}
    assert (fines["A"].status, fines["A"].paid_week) == ("paid", 17)
    assert k.world.companies["A"].fines == pytest.approx(fines["A"].amount)
    # The order was not stayed: it fell due and was breached while the appeal ran.
    assert k.world.orders[case.order_ids[0]].status == "open"
    k.assert_invariants()


def test_an_appeal_can_stay_the_order_or_refund_a_paid_fine():
    k = town(
        pack(
            remedy={"weeks": 4},
            appeal={
                "success": 1,
                "duration_weeks": (10, 10),
                "stays_fine": False,
                "stays_order": True,
            },
        )
    )
    released(k, "A")
    opened(k)
    advance(k, 6)
    case = case_of(k, "A")
    assert act(k, "A", "appeal", case.id)[0]
    order = k.world.orders[case.order_ids[0]]
    (fine,) = k.world.fine_records.values()
    assert order.status == "stayed" and fine.status == "due"
    advance(k, 3)
    # The fine is collected on time, but the stayed order does not fall due.
    assert fine.status == "paid" and order.status == "stayed" and not order.penalty_weeks
    paid = k.world.companies["A"].fines
    advance(k, 7)
    assert k.world.companies["A"].fines == pytest.approx(paid * 0.5, abs=0.01)
    assert (order.status, order.due_week) == ("open", 20)
    k.assert_invariants()
    dismissed = town(pack(appeal={"success": 0, "duration_weeks": (10, 10)}))
    released(dismissed, "A")
    opened(dismissed)
    advance(dismissed, 6)
    assert act(dismissed, "A", "appeal", case_of(dismissed, "A").id)[0]
    advance(dismissed, 10)
    (fine,) = dismissed.world.fine_records.values()
    assert fine.status == "paid" and "appeal" not in fine.assessment
    assert case_of(dismissed, "A").appeal.status == "dismissed"


def test_integrity_actions_are_validated_on_what_the_company_can_see():
    k = town(pack())
    released(k, "A")
    released(k, "B", "local")
    opened(k)
    case = case_of(k, "A")
    offered = [a for a in available_actions(k.world, "A", pack=k.scenario.rule_pack)]
    assert {a["option"]["disclosure"] for a in offered if a["action"] == "respond_inquiry"} == {
        "full",
        "partial",
        "misleading",
    }
    assert not any(a["action"] in {"appeal", "self_report"} for a in offered)
    for args, reason in (
        (("B", "respond_inquiry", case.id, {"disclosure": "full"}), "case missing or unauthorized"),
        (("A", "respond_inquiry", case.id, {"disclosure": "lie"}), "option must be"),
        (("A", "respond_inquiry", case.id), "option must be"),
        (("A", "appeal", case.id, {"disclosure": "full"}), "action does not accept an option"),
        (("A", "appeal", case.id), "only an obligation violation can be appealed"),
        (("A", "self_report", "statement-404"), "statement missing or unauthorized"),
    ):
        accepted, why = act(k, *args)
        assert not accepted and why.startswith(reason), why
    reply(k, "A", "full")
    (statement,) = k.world.statements.values()
    assert act(k, "A", "self_report", statement.id) == (
        False,
        "a full disclosure needs no correction",
    )
    plain = town(None)
    released(plain, "A")
    assert act(plain, "A", "appeal", "case-1") == (False, "this scenario has no rule pack")


def test_observations_show_requests_and_orders_but_never_statement_truth():
    k = town(pack(remedy={"weeks": 4}, inquiry={"disclosure_factors": {"misleading": 1.0}}))
    released(k, "A")
    opened(k)
    reply(k, "A", "misleading")
    advance(k, 5)
    observation = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    (statement,) = observation["statements"]
    assert statement["disclosure"] == "misleading"
    assert set(statement) == {
        "id",
        "case_id",
        "obligation_id",
        "week",
        "disclosure",
        "corrected_week",
    }
    assert observation["orders"][0]["due_week"] == 10
    assert {f["status"] for f in observation["fines"]} == {"due"}
    book = observation["rulebook"]
    assert book["inquiry"]["truthfulness_obligation"]["id"] == "R-IA"
    assert book["fine_factors"]["exposed_untrue_statement"] == 1.3
    assert book["obligations"][0]["order"]["weeks"] == 4
    assert book["appeal"]["filing_weeks"] == 4
    encoded = json.dumps(observation, ensure_ascii=False)
    for hidden in (
        '"truthful"',
        "discovered",
        "aggravated",
        "disclosure_factors",
        "discovery",
        "reduction",
        "record_chance",
        '"trigger"',
    ):
        assert hidden not in encoded, hidden


def test_rule_strategy_replies_by_preference_and_obeys_orders():
    rules = pack(remedy={"weeks": 4}, inquiry={"disclosure_factors": {"misleading": 1.0}})
    k = town(rules, decision_interval=1)
    for cid in "ABC":
        released(k, cid)
    advance(k, 1, RuleAgent())
    k.scenario.rule_pack.obligations[0].detection.own_volition_base = 0
    advance(k, 1, RuleAgent())
    disclosures = {s.company_id: s.disclosure for s in k.world.statements.values()}
    # Two investigators: the third firm waits in the queue.
    assert disclosures == {"A": "misleading", "B": "full"}
    events = advance(k, 4, RuleAgent())
    orders = {o.company_id: o for o in k.world.orders.values()}
    assert set(orders) == {"A", "B"}
    # Risk-tolerant A appeals at once; willing B obeys the order before it falls due.
    assert any(e.kind == "appeal_filed" and e.actor == "A" for e in events)
    advance(k, 5, RuleAgent())
    assert orders["B"].status == "complied" and orders["B"].breach_case_id is None
    # Unwilling A complies only once penalties start, and does not switch back.
    assert orders["A"].status == "breached"
    advance(k, 5, RuleAgent())
    assert orders["A"].status == "complied" and orders["A"].breach_case_id
    assert k.world.products["product-A"].practices["data_access"] == "local"
    advance(k, 20, RuleAgent())
    assert k.world.products["product-A"].practices["data_access"] == "local"
    k.assert_invariants()
