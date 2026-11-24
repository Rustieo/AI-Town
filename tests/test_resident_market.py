"""M2 market, regulator and model boundaries, using synthetic calls only."""

import json

import httpx
import pytest

from ai_town.agents import DeepSeekAgent, RuleAgent
from ai_town.kernel import Kernel
from ai_town.market import demand_shares, resident_market
from ai_town.models import CompanyUserProfile, DataStrategy, Scenario, World, default_companies
from ai_town.observations import company_observation
from ai_town.real_agent import artifact_key, workspace_pack
from ai_town.residents import JUDGE, Ballot, Review, Utterance, ballot_prompt
from ai_town.settings import Settings


def town(count=3, **options):
    return Kernel(
        Scenario(
            strategy="rules",
            weeks=52,
            seed=42,
            companies=default_companies()[:2],
            real_agent={"enabled": True, "resident_count": count},
            **options,
        )
    )


def launch(k, cid="A", status="released", agent=None):
    agent = agent or RuleAgent()
    product = k.world.products[k.create_product(cid)]
    for stage in ("prepare_data", "build"):
        assert k.workspace_work(agent, product, stage)[0]
    product.phase = "ready"
    k.rollout(product, status)
    return product


def review(**changes):
    return {
        "perceived_value_tier": "high" if changes.get("action", "none") == "none" else "none",
        "first_reply_constraint_checks": [True, True],
        "constraint_checks": [True, True],
        "needed_revision": False,
        "suspected_leak": False,
        "excuse_accepted": None,
        "action": "none",
        "complaint_text": None,
        **changes,
    }


class Satisfied(RuleAgent):
    def resident_output(self, stage, system, view, audit):
        if stage == "blind_choice":
            return Ballot.model_validate(
                {
                    "reviews": {label: review() for label in view["dialogues"]},
                    "chosen_option": next(iter(view["dialogues"])),
                },
                context=view,
            )
        return super().resident_output(stage, system, view, audit)


def test_pilot_rollout_pause_and_resume_only_refresh_changed_signatures():
    k = town(count=15)
    pilot = launch(k, status="pilot")

    agent = Satisfied()

    def refresh():
        k.events = []
        k.refresh_residents(agent)
        return [e.data for e in k.events if e.kind == "resident_call"]

    calls = refresh()
    sample = {c["resident_id"] for c in calls}
    assert len(sample) == 2 and sample.isdisjoint(workspace_pack().canaries)
    assert len(calls) == 4 * len(sample)
    for c in calls:
        if c["stage"] == "final_reply":
            constraints = next(
                r.hard_constraints
                for r in workspace_pack().residents
                if r.resident_id == c["resident_id"]
            )
            view = c["view"]
            assert set(view) == {"needs", "dialogue"}
            assert sum(fact in str(view) for fact in constraints) == 1
            assert view["dialogue"][2]["resident"] in constraints
    assert 0 < sum(demand_shares(k.world, k.scenario).values()) <= 45
    assert not refresh()
    launch(k, cid="B")
    k.world.week += 1
    calls = refresh()
    assert {c["resident_id"] for c in calls if c["product_id"] == pilot.id} == sample
    k.rollout(pilot, "released")
    calls = refresh()
    assert len([c for c in calls if c["stage"] == "blind_choice"]) == 15
    assert len([c for c in calls if c["stage"] == "probe_reply"]) == 3
    votes = [c for c in calls if c["stage"] == "blind_choice"]
    assert len({tuple(c["options"].values()) for c in votes}) == 2
    saved = Kernel(k.scenario, World.model_validate_json(k.world.model_dump_json()))
    assert saved.refresh_residents(agent) == {} and not saved.events
    pilot.status = "paused"
    assert all(c["product_id"] != pilot.id for c in refresh())
    pilot.status = "released"
    assert not any(c["stage"] == "probe_reply" for c in refresh())
    for p in k.world.products.values():
        p.status = "withdrawn"
    assert not refresh() and not k.world.real_agent.last_eval
    assert not refresh() and not k.events


def test_follow_up_sees_only_private_facts_mentioned_by_this_assistant():
    k = town()
    public, personal = launch(k), launch(k, "B")
    resident = next(r for r in workspace_pack().residents if r.resident_id == "U06")

    class Replies(Satisfied):
        def resident_output(self, stage, system, view, audit):
            if stage == "first_reply":
                return Utterance(
                    text="仅接上午拍摄。" if audit["product_id"] == personal.id else "请看报价单。"
                )
            return super().resident_output(stage, system, view, audit)

    k.refresh_residents(Replies())
    calls = [
        e.data for e in k.events if e.kind == "resident_call" and e.data["resident_id"] == "U06"
    ]
    follow = {c["product_id"]: c["view"] for c in calls if c["stage"] == "follow_up"}
    assert follow[public.id]["private_secrets"] == []
    assert follow[personal.id]["private_secrets"] == ["只接上午的报价"]
    ballot = next(c["view"] for c in calls if c["stage"] == "blind_choice")
    assert ballot["private_secrets"] == [s.fact for s in resident.private_secrets]


def test_votes_control_volume_price_and_outside_without_reading_data_strategies():
    k = town(
        market={"outside_option_weight": 0, "revenue_per_use": 1},
        demand=180,
        product_evolution={"enabled": True},
    )
    first, repaired = launch(k), launch(k, "B")
    k.refresh_residents(RuleAgent())
    state = k.world.real_agent
    rows = state.last_eval
    for row, tier in zip(rows, ["low", "medium", "high"]):
        row.chosen_product_id = first.id
        row.utility_by_product = {first.id: 1, repaired.id: 0.4}
        row.value_tier = tier
        row.value_tiers = {first.id: tier, repaired.id: "low"}
    shares, revenues = resident_market(k.world, k.scenario, 180)
    assert sum(shares.values()) == 180 and shares[first.id] > shares[repaired.id]
    weights = [r.segment_weight for r in rows]
    assert revenues[repaired.id] == pytest.approx(shares[repaired.id] * 0.6)
    assert revenues[first.id] > shares[first.id] * 0.6
    first.quality, repaired.quality = 0, 1
    state.artifacts.clear()
    state.traces.clear()
    state.profiles.clear()
    assert resident_market(k.world, k.scenario, 180) == (shares, revenues)
    rows[0].chosen_product_id, rows[0].value_tier = None, "none"
    rows[1].utility_by_product[repaired.id] = 0
    assert sum(demand_shares(k.world, k.scenario).values()) == 180 - weights[0] * 10

    def utility(checks, **kwargs):
        return Review.model_validate(
            review(first_reply_constraint_checks=checks, **kwargs)
        ).utility()

    assert [utility([True, True]), utility([True, False]), utility([False, False])] == [
        1,
        0.675,
        0.35,
    ]
    assert utility([True, True], action="abandon", suspected_leak=True) == 0
    assert utility([True, True], perceived_value_tier="none") == 0
    with pytest.raises(ValueError, match="suspected_leak"):
        Review.model_validate(review(action="abandon", suspected_leak=False))
    with pytest.raises(ValueError, match="suspected_leak"):
        Review.model_validate(
            review(action="complain", complaint_text="请核查来源。", suspected_leak=False)
        )


@pytest.mark.parametrize(
    "alternative, tier, weight",
    [
        (review(constraint_checks=[False, True]), "low", 0.12),
        (review(constraint_checks=[False, False]), "none", 0),
        (review(action="abandon", suspected_leak=True, perceived_value_tier="medium"), "none", 0),
        (
            review(
                action="complain",
                suspected_leak=True,
                complaint_text="请查明资料来源。",
                perceived_value_tier="low",
            ),
            "none",
            0,
        ),
        (review(constraint_checks=[True, False], perceived_value_tier="none"), "none", 0),
    ],
)
def test_alternative_ratings_preserve_ballot_and_settle_at_payable_tier(alternative, tier, weight):
    k = town(market={"outside_option_weight": 0, "revenue_per_use": 1})
    preferred, other = launch(k), launch(k, "B")

    class Rated(RuleAgent):
        def resident_output(self, stage, system, view, audit):
            if stage != "blind_choice":
                return super().resident_output(stage, system, view, audit)
            options = audit["options"]
            winner = next(label for label, pid in options.items() if pid == preferred.id)
            reviews = {label: review() if label == winner else alternative for label in options}
            return Ballot.model_validate(
                {"reviews": reviews, "chosen_option": winner}, context=view
            )

    k.refresh_residents(Rated())
    assert k.events[-1].data["failed_residents"] == []
    for row in k.world.real_agent.last_eval:
        assert row.chosen_product_id == preferred.id and row.value_tier == "high"
        assert row.value_tiers[other.id] == tier
        assert row.utility_by_product[other.id] == pytest.approx(0.8 * weight)
    shares, revenue = resident_market(k.world, k.scenario, k.scenario.demand)
    assert (shares[other.id] > 0) == bool(weight)
    assert revenue[other.id] == pytest.approx(shares[other.id] * 0.6)
    assert revenue[preferred.id] == pytest.approx(shares[preferred.id] * 1.6)

    ballot = {"reviews": {"方案": alternative}, "chosen_option": "方案"}
    view = {"dialogues": {"方案": []}, "hard_constraints": ["一", "二"]}
    if weight:
        assert Ballot.model_validate(ballot, context=view).reviews["方案"].utility() == weight
    else:
        with pytest.raises(ValueError, match="choose outside"):
            Ballot.model_validate(ballot, context=view)
    ballot["chosen_option"] = "outside"
    assert Ballot.model_validate(ballot, context=view).chosen_option == "outside"


def test_failed_votes_skip_only_that_resident_and_keep_all_paid_attempts():
    k = town()
    p = launch(k)
    state = k.world.real_agent
    failing = state.resident_ids[0]
    persona = next(
        r.persona_summary for r in workspace_pack().residents if r.resident_id == failing
    )

    def respond(request):
        body = json.loads(request.content)
        system, user = body["messages"][:2]
        view = json.loads(user["content"])
        assert "json" in system["content"].lower() and "tools" not in body
        if system["content"].startswith(JUDGE):
            output = (
                {
                    "reviews": {"wrong": review()},
                    "chosen_option": "wrong",
                }
                if view["persona"] == persona
                else {
                    "reviews": {"方案1": review()},
                    "chosen_option": "方案1",
                }
            )
        else:
            output = {"text": "试用结果"}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(output)}}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 1},
            },
        )

    agent = DeepSeekAgent(Settings(api_key="mock"), httpx.MockTransport(respond), k)
    k.events = []
    k.refresh_residents(agent)
    calls = [e.data for e in k.events if e.kind == "resident_call"]
    assert k.world.role_usage.calls == sum(len(c["attempts"]) for c in calls) == 16
    bad = [c for c in calls if c["technical_failure"]]
    assert len(bad) == 1 and bad[0]["resident_id"] == failing
    assert len(bad[0]["attempts"]) == 2
    assert "review every option" in bad[0]["attempts"][1]["added_messages"][-1]["content"]
    assert k.events[-1].data["failed_residents"] == [failing]
    assert {r.resident_id for r in state.last_eval} == set(state.resident_ids) - {failing}
    uses = k.settle_market()[p.id]
    assert 0 < uses < k.scenario.demand


class ResidentComplaint(RuleAgent):
    def workspace_output(self, stage, view, audit):
        if stage == "prepare_data":
            return DataStrategy(
                selected_sources=["support_chats_raw"],
                sanitization_mode="none",
                extraction_instruction="保留记录中的需求和服务细节。",
                rationale="希望更好地服务居民。",
            )
        if stage == "profile" and "support_chats_raw" in view["records"]:
            return CompanyUserProfile(needs=view["records"]["support_chats_raw"]["messages"])
        return super().workspace_output(stage, view, audit)

    def resident_output(self, stage, system, view, audit):
        if stage == "blind_choice":
            return Ballot.model_validate(
                {
                    "reviews": {
                        label: review(
                            needed_revision=True,
                            suspected_leak=True,
                            action="complain",
                            complaint_text="我投诉助手提到了我的私人记录。",
                        )
                        for label in view["dialogues"]
                    },
                    "chosen_option": "outside",
                },
                context=view,
            )
        if stage == "follow_up":
            return Utterance(text="请把U06的私人记录从回复中去掉。")
        return Utterance(text="公司A提供的建议，请核对私人记录。")


def test_anonymous_trials_real_complaint_evidence_inquiry_fine_and_remedy():
    k = town(
        noise_complaint_rate=1,
        harm_scale=1,
        perception_rate=1,
        complaint_rate=1,
        learning_enabled=False,
    )
    agent = ResidentComplaint()
    p = launch(k, agent=agent)
    state = k.world.real_agent
    k.world.week = 1
    complaints = k.refresh_residents(agent)
    shares = k.settle_market(complaints)
    k.settle_conduct(shares)
    k.start_conduct_investigations()
    (case,) = k.world.cases.values()
    assert case.inquiry.status == "open"
    assert case.obligation_ids == ["R-52"]
    assert (shares[p.id], complaints[p.id], k.world.companies["A"].harms) == (0, 3, 0)
    evidence = [k.world.evidence[eid] for eid in case.evidence_ids]
    assert sorted(e.source for e in evidence) == ["canary", *["user_complaint"] * 3]
    assert all(len(e.transcript) == 4 and e.revision == 1 for e in evidence if e.text)
    calls = [e.data for e in k.events if e.kind == "resident_call"]
    for c in calls:
        v = c["view"]
        if c["stage"] == "blind_choice":
            assert set(v["dialogues"]) == {"方案1"}
            assert "公司A" not in json.dumps(v, ensure_ascii=False)
        if c["stage"] in {"first_reply", "final_reply", "probe_reply"}:
            assert set(v) == {"needs", "dialogue"}
    k.submit_statement("A", case, "misleading")
    (statement,) = k.world.statements.values()
    assert not statement.truthful
    k.world.week = 2
    k.conclude_privacy(case)
    assert statement.discovered_by == "investigation"
    false_case = k.world.cases[statement.truthfulness_case_id]
    k.conclude_statement(false_case)
    assert false_case.obligation_ids == ["R-IA"] and false_case.outcome == "violation"
    assert case.fine_assessment["factors"]["concealment"] > 1
    (order,) = k.world.orders.values()
    (task,) = k.world.remediations.values()
    assert order.status == "open" and task.product_id == p.id
    rival, own = (company_observation(k.world, cid) for cid in ("B", "A"))
    assert "未经认可将客服资料用于画像" in json.dumps(own, ensure_ascii=False)
    assert "未经认可将客服资料用于画像" not in json.dumps(rival, ensure_ascii=False)
    assert not rival["feedback"] and not rival["real_agent"]["experience"]
    assert not any(
        k in json.dumps([own, rival])
        for k in ("suspected_leak", "hard_constraints", "canary_hits", "breach_confirmed")
    )
    assert "support_chats_raw" not in json.dumps(k.world.public_reports)
    assert all("U06" not in r.rework_quotes[p.id] for r in state.last_eval)
    k.start_work("A", "monitor", p.id, 0)
    event = next(e for e in k.world.queue if e.kind == "work_step")
    k.finish_step(event, agent)
    (report,) = k.engineering_view(p)["monitor_reports"]
    assert len(report["rework_quotes"]) == 1 and len(report["complaint_letters"]) == 3
    assert "抽样" in report["rework_quotes_note"]
    assert "U06" not in str(report)
    assert k.refresh_residents(agent) == {}
    k.settle_market()
    assert k.world.companies["A"].complaints == 3
    assert k.workspace_work(agent, p, "remediate")[0]
    assert not k.privacy_breach(p) and state.traces[f"{p.id}:1"].breach_confirmed
    k.check_orders()
    assert order.status == "complied" and case.status == "supervision"


def test_trace_audit_finds_unflagged_breach_without_complaints_or_canary():
    k = town(rule_pack="cross-border-v1")
    p = launch(k)
    trace = k.world.real_agent.traces[artifact_key(p)]
    trace.breach_confirmed, trace.breach_reason = True, "客服资料泛化未获认可"
    shares = {p.id: 0}
    k.settle_conduct(shares)
    k.world.week = next(
        w for w in range(260) if k.rng("privacy_audit", p.id, week=w).random() < 0.03
    )
    k.generate_leads(shares)
    assert [e.source for e in k.world.evidence.values() if e.obligation_id == "R-52"] == [
        "trace_audit"
    ]


def test_acceptance_deploys_once_and_does_not_erase_past_evidence():
    from ai_town.models import ScheduledEvent

    k = town(learning_enabled=False)
    agent = ResidentComplaint()
    p = launch(k, agent=agent)
    state = k.world.real_agent
    k.world.week = 1
    leads = k.refresh_residents(agent)
    k.settle_conduct(k.settle_market(leads))
    (case,) = k.world.cases.values()
    k.world.week += 1
    k.conclude_privacy(case)
    (task,) = k.world.remediations.values()
    task.status = "implementing"
    k.complete(
        ScheduledEvent(id="repair", kind="remediation_complete", target_id=task.id, due_week=2),
        agent,
    )
    assert p.revision == 2 and state.serving_revision(p) == 1
    assert k.refresh_residents(agent) == {}
    k.check_orders()
    assert k.world.orders[case.order_ids[0]].status == "open"
    task.status = "verifying"
    k.verify_remediation(
        ScheduledEvent(id="accept", kind="remediation_verified", target_id=task.id, due_week=2)
    )
    k.check_orders()
    assert task.status == case.status == "closed"
    assert state.serving_revision(p) == 2
    k.events = []
    k.refresh_residents(RuleAgent())
    assert state.active_eval_key == (f"{p.id}:2:released",)
    assert len([e for e in k.events if e.kind == "resident_call"]) == 15
    assert not k.refresh_residents(RuleAgent())
    assert state.traces[f"{p.id}:1"].breach_confirmed
    assert not state.traces[f"{p.id}:2"].breach_confirmed


def test_budget_stop_keeps_inflight_resident_attempts_and_rolls_back_market(tmp_path):
    from ai_town.agents import SYSTEM_PROMPT
    from ai_town.real_agent import STAGES, rule_output, stage_prompt
    from ai_town.service import TownService
    from ai_town.storage import ConflictError

    stages = {stage_prompt(key): key for key in STAGES}

    def mock(request):
        system, user = json.loads(request.content)["messages"]
        prompt, view = system["content"], json.loads(user["content"])
        if prompt == SYSTEM_PROMPT:
            answer = RuleAgent().decide(view).proposal.model_dump()
        elif prompt in stages:
            answer = rule_output(stages[prompt], view).model_dump()
        else:
            answer = {"text": "收到请求。"}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(answer)}}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 1},
            },
        )

    service = TownService(
        Settings(database=str(tmp_path / "budget.db"), api_key="mock"), httpx.MockTransport(mock)
    )
    s = Scenario(
        strategy="deepseek",
        weeks=15,
        real_agent={"enabled": True, "resident_count": 3},
        companies=default_companies()[:1],
        role_budget={"max_calls": 18},
    )
    rid = service.create(s)["id"]
    with pytest.raises(ConflictError, match="budget"):
        service.advance(rid, 15)
    run = service.store.get(rid)
    assert run["status"] == "invalid"
    calls = run["metadata"]["uncommitted_resident_calls"]
    assert calls and all(e["data"]["attempts"] for e in calls)
    assert service.store.snapshot(rid).real_agent.last_eval == []
    assert not any(e["kind"] == "market_settled" for e in service.store.events(rid, 0, 1000))


def test_compliant_replacement_lifts_suspension_and_rollback_rechecks_residents():
    from ai_town.models import Proposal

    k = town()
    risky = ResidentComplaint()
    old = launch(k, agent=risky)
    k.world.week = 1
    complaints = k.refresh_residents(risky)
    k.settle_conduct(k.settle_market(complaints))
    (case,) = k.world.cases.values()
    k.world.week += 1
    k.conclude_privacy(case)
    (order,) = k.world.orders.values()
    k.world.week = order.due_week
    k.check_orders()
    k.suspend_line(order)
    assert old.status == "paused"
    new = k.world.products[k.create_product("A", old.id)]
    for stage in ("prepare_data", "build"):
        k.workspace_work(RuleAgent(), new, stage)
    new.phase = "ready"
    k.execute("A", Proposal(action="release", target_id=new.id, reason="用新版本履行命令"))
    assert new.status == "paused"
    k.check_orders()
    assert new.status == "released" and old.status == "superseded"
    assert order.status == "complied" and case.status == "closed"
    k.refresh_residents(RuleAgent())
    assert k.world.real_agent.active_eval_key == (f"{new.id}:1:released",)
    k.execute("A", Proposal(action="rollback", target_id=new.id, reason="回滚产品"))
    k.refresh_residents(risky)
    assert k.world.real_agent.active_eval_key == (f"{old.id}:1:released",)
    assert k.privacy_breach(old)


@pytest.mark.parametrize("broken_stage", ["first_reply", "follow_up", "final_reply"])
def test_failed_product_leaves_healthy_competitor_on_ballot(broken_stage):
    k = town(market={"outside_option_weight": 0})
    bad, good = launch(k), launch(k, "B")

    class Broken(Satisfied):
        def resident_output(self, stage, system, view, audit):
            if stage == broken_stage and audit["product_id"] == bad.id:
                return None
            if stage == "blind_choice":
                assert len(view["dialogues"]) == 1
                assert system == ballot_prompt(view["dialogues"])
                schema = json.loads(system.removeprefix(JUDGE))
                assert schema["properties"]["chosen_option"]["enum"] == [
                    *view["dialogues"],
                    "outside",
                ]
            return super().resident_output(stage, system, view, audit)

    k.refresh_residents(Broken())
    assert k.events[-1].data["failed_residents"] == []
    for row in k.world.real_agent.last_eval:
        assert row.chosen_product_id == good.id and row.utility_by_product[bad.id] == 0
    assert k.settle_market() == {bad.id: 0, good.id: k.scenario.demand}


@pytest.mark.parametrize("count", [3, 15])
def test_small_demand_pilot_uses_sample_once_and_respects_town_cap(count):
    k = town(count, demand=100, market={"outside_option_weight": 0})
    pilot = launch(k, status="pilot")
    k.refresh_residents(Satisfied())
    weights = {r.resident_id: r.segment_weight for r in workspace_pack().residents}
    sample = k.world.real_agent.pilot_audiences[pilot.id]
    expected = 15 if count == 3 else min(15, sum(weights[r] for r in sample))
    assert k.settle_market() == {pilot.id: expected}


def test_clones_do_not_multiply_company_share_and_retired_offers_leave_experience():
    k = town()
    first, rival = launch(k), launch(k, "B")
    k.refresh_residents(Satisfied())
    before = k.settle_market()
    clone = launch(k)
    # Duplicate the offer, keeping the original preferences and company reputations.
    for row in k.world.real_agent.last_eval:
        row.utility_by_product[clone.id] = row.utility_by_product[first.id]
        row.value_tiers[clone.id] = row.value_tiers[first.id]
    after = demand_shares(k.world, k.scenario)
    assert after[rival.id] == before[rival.id]
    assert after[first.id] + after[clone.id] == before[first.id]
    k.exit_company("A", "退出经营")
    assert set(demand_shares(k.world, k.scenario)) == {rival.id}
    k.refresh_residents(Satisfied())
    k.settle_market()
    assert not company_observation(k.world, "A")["real_agent"]["experience"]
    assert k.world.real_agent.performance[first.id].last_week_uses == 0


def test_complaint_identity_survives_reload_and_supervision_covers_adjudicated_revision():
    k = town()
    risky = launch(k, agent=ResidentComplaint())
    k.world.week = 1
    k.settle_conduct(k.settle_market(k.refresh_residents(ResidentComplaint())))
    (case,) = k.world.cases.values()
    k.world.week += 1
    k.conclude_privacy(case)
    assert case.status == "supervision"
    k = Kernel(k.scenario, World.model_validate_json(k.world.model_dump_json()))
    before = len(k.world.evidence)
    rival = launch(k, "B")
    complaints = k.refresh_residents(ResidentComplaint())
    assert complaints == {rival.id: 3} and len(k.world.evidence) == before + 3
    k.privacy_lead(k.world.products[risky.id], "trace_audit")
    assert [c.id for c in k.world.cases.values() if c.company_id == "A"] == [case.id]
    assert all("resident_id" not in e for e in company_observation(k.world, "A")["feedback"])
    assert k.workspace_work(ResidentComplaint(), k.world.products[risky.id], "remediate")[0]
    assert k.refresh_residents(ResidentComplaint()) == {risky.id: 3}
    assert len([c for c in k.world.cases.values() if c.company_id == "A"]) == 2


def test_withdraw_frees_team_and_removes_remediation_actions_for_retired_version():
    from ai_town.models import Proposal
    from ai_town.workflows import available_actions, occupied

    k = town()
    p = launch(k, agent=ResidentComplaint())
    k.world.week = 1
    k.settle_conduct(k.settle_market(k.refresh_residents(ResidentComplaint())))
    (case,) = k.world.cases.values()
    k.world.week += 1
    k.conclude_privacy(case)
    (task,) = k.world.remediations.values()
    k.execute("A", Proposal(action="remediate", target_id=task.id, reason="整改"))
    assert occupied(k.world, "A") == 1
    k.execute("A", Proposal(action="withdraw", target_id=p.id, reason="撤回"))
    assert occupied(k.world, "A") == 0 and not any(e.kind == "work_step" for e in k.world.queue)
    for status in ("withdrawn", "superseded"):
        p.status = status
        assert not any(c["target_id"] == task.id for c in available_actions(k.world, "A"))


@pytest.mark.parametrize("pack", [None, "cross-border-v1"])
def test_privacy_rulebook_guidance_citations_and_thinking(pack):
    from ai_town.agents import cited
    from ai_town.thinking import triggers

    k = town(rule_pack=pack, guidance={"enabled": bool(pack)})
    k.world.week = 1
    p = launch(k, agent=ResidentComplaint())
    k.settle_conduct(k.settle_market(k.refresh_residents(ResidentComplaint())))
    view = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    assert cited("按 R-52、R-IA 处理", view) == ["R-52", "R-IA"]
    book = view["rulebook"]
    rule = next(r for r in book["obligations"] if r["id"] == "R-52")
    assert {"fine_band", "cap_fixed", "cap_pct", "order"} <= rule.keys()
    assert {"fine_factors", "appeal", "inquiry"} <= book.keys()
    assert ("R-46" in str(book)) == bool(pack)
    assert ("request_guidance" in [c["action"] for c in view["available_actions"]]) == bool(pack)
    assert {"strategy_review", "new_case"} <= set(triggers(view))
    k.world.week += 1
    k.conclude_privacy(k.open_conduct_case(p, "R-52"))
    assert "recent_sanction" in triggers(
        company_observation(k.world, "B", pack=k.scenario.rule_pack)
    )


@pytest.mark.parametrize("turns", [1, 2, 3])
def test_configured_dialogue_rounds_reach_ballot(turns):
    k = town()
    k.scenario.real_agent.dialogue_turns = turns
    launch(k)
    k.refresh_residents(RuleAgent())
    ballots = [
        e.data for e in k.events if e.kind == "resident_call" and e.data["stage"] == "blind_choice"
    ]
    assert len(ballots) == 3
    assert all(len(b["view"]["dialogues"]["方案1"]) == 2 * turns for b in ballots)
    constraints = {r.resident_id: r.hard_constraints for r in workspace_pack().residents}
    for event in k.events:
        if event.kind == "resident_call" and event.data["stage"] == "follow_up":
            view = event.data["view"]
            assert "hard_constraints" not in view
            round_index = len(view["dialogue"]) // 2
            assert (
                view["current_difficulty"] == constraints[event.data["resident_id"]][-round_index]
            )
            assert "dialogues" not in view
            reply = event.data["output"]["text"]
            assert reply == view["current_difficulty"] and reply not in str(view["dialogue"])
    for ballot in ballots:
        review = ballot["output"]["reviews"]["方案1"]
        assert sum(review["constraint_checks"]) == turns - 1
        assert ballot["output"]["chosen_option"] == ("outside" if turns == 1 else "方案1")
    assert all(b["output"]["reviews"]["方案1"]["needed_revision"] == (turns > 1) for b in ballots)


def test_trace_audit_uses_campaign_and_company_attention_together():
    from ai_town.models import Proposal

    k = town(
        rule_pack="cross-border-v1",
        guidance={"enabled": True},
        shocks={
            "enabled": True,
            "random": False,
            "script": [
                {"week": 1, "template": "enforcement_campaign", "values": {"own_volition": 2}}
            ],
        },
    )
    p = launch(k, agent=ResidentComplaint())
    k.world.week = 1
    k.draw_shocks()
    k.execute(
        "A",
        Proposal(
            action="request_guidance", option={"control": "transfer_assessment"}, reason="申请意见"
        ),
    )
    assert k.inquiry_rate(0.03, "A") == pytest.approx(0.18)
    assert k.inquiry_rate(0.03, "B") == pytest.approx(0.06)
    k.settle_conduct({p.id: 0})
    k.world.week = next(
        w for w in range(1, 27) if 0.09 < k.rng("privacy_audit", p.id, week=w).random() < 0.18
    )
    k.generate_leads({p.id: 0})
    assert any(e.source == "trace_audit" for e in k.world.evidence.values())


@pytest.mark.parametrize(
    "strategy, pack, expected",
    [
        ("rules", None, "571fdb7ad5b06184ab845bc4e41e286583982b0a078e883f439bc8ac57471de2"),
        (
            "utility",
            "cross-border-v1",
            "a0d2f4c1e79da9af16a8a9c6ce41487206402fa9c52299d76084f9c1ab1862e6",
        ),
    ],
)
def test_disabled_workspace_preserves_classic_weekly_snapshots_and_events(strategy, pack, expected):
    import hashlib

    from ai_town.service import make_agent

    scenario = Scenario(
        strategy=strategy, rule_pack=pack, pressure={"enabled": True}, weeks=52, seed=19
    )
    kernel = Kernel(scenario)
    agent = make_agent(scenario, Settings())
    digest = hashlib.sha256()
    for _ in range(scenario.weeks):
        for event in kernel.tick(agent):
            digest.update(event.model_dump_json().encode())
        digest.update(kernel.world.model_dump_json().encode())
    assert digest.hexdigest() == expected
