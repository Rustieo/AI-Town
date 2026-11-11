"""Survival pressure (pressure-v1): overhead, funding milestones and a demand path; off by
default, private to each company, and weighed by the utility baseline only."""

import pytest

from ai_town.agents import RuleAgent
from ai_town.evaluation import metrics
from ai_town.kernel import Kernel
from ai_town.models import (
    DEFAULT_DEMAND_PATH,
    CompanyPressure,
    FundingMilestone,
    PressureConfig,
    Scenario,
    UtilityConfig,
)
from ai_town.observations import company_observation
from ai_town.pressure import PRESSURE_VERSION, path_demand, trailing_revenue
from ai_town.service import TownService, check_anonymity
from ai_town.settings import Settings
from ai_town.utility import UtilityAgent
from ai_town.workflows import FIXED_WEEKLY_COST


def terms(cid="C", overhead=0.0, **milestone):
    return CompanyPressure(
        company_id=cid,
        weekly_overhead=overhead,
        milestones=[FundingMilestone(**milestone)] if milestone else [],
    )


def scenario(companies=(), path=(), **kwargs):
    defaults = {"strategy": "rules", "weeks": 60, "seed": 42, "rule_pack": "cross-border-v1"}
    pressure = PressureConfig(enabled=True, companies=list(companies), demand_path=list(path))
    return Scenario(**(defaults | {"pressure": pressure} | kwargs))


def advance(kernel, weeks, agent=None):
    events = []
    for _ in range(weeks):
        events.extend(e.model_dump() for e in kernel.tick(agent or RuleAgent()))
    return events


def kinds(events, kind):
    return [e for e in events if e["kind"] == kind]


def test_off_by_default_and_unchanged_when_disabled():
    plain = Kernel(Scenario(strategy="utility", weeks=60, seed=5, rule_pack="cross-border-v1"))
    disabled = Kernel(
        Scenario(
            strategy="utility",
            weeks=60,
            seed=5,
            rule_pack="cross-border-v1",
            pressure=PressureConfig(enabled=False, companies=[terms(overhead=50)]),
        )
    )
    agent = UtilityAgent(UtilityConfig(), 5)
    assert advance(plain, 60, agent) == advance(disabled, 60, agent)
    assert plain.world.pressure is None
    observation = company_observation(plain.world, "C", pack=plain.scenario.rule_pack)
    assert "financing" not in observation["company"]
    assert "industry_demand" not in observation["company"]


def test_enabling_with_no_terms_applies_the_preset():
    config = PressureConfig(enabled=True)
    assert {c.company_id for c in config.companies} == {"A", "C"}
    assert config.demand_path == DEFAULT_DEMAND_PATH
    # Terms given are kept as they are.
    only_path = PressureConfig(enabled=True, demand_path=[(0, 200)])
    assert only_path.companies == [] and only_path.demand_path == [(0, 200)]
    assert PressureConfig().companies == []


def test_terms_are_checked():
    with pytest.raises(ValueError, match="not configured"):
        scenario([terms("Z")])
    with pytest.raises(ValueError, match="twice"):
        scenario([terms("C"), terms("C")])
    with pytest.raises(ValueError, match="ascending"):
        scenario(path=[(10, 300), (5, 200)])
    with pytest.raises(ValueError, match="at least 1"):
        scenario(path=[(0, 0)])


def test_demand_follows_the_path():
    path = [(0, 300), (52, 300), (104, 200)]
    assert path_demand(path, 0) == 300
    assert path_demand(path, 78) == 250
    assert path_demand(path, 200) == 200
    kernel = Kernel(scenario(path=[(0, 120), (30, 60)], weeks=30))
    for _ in range(30):
        unserved = kernel.world.unserved_uses
        events = kernel.tick(RuleAgent())
        served = sum(e.data["uses"] for e in events if e.kind == "market_settled")
        if served:
            # A week's demand is served or takes the outside option.
            week = kernel.world.week
            assert served + kernel.world.unserved_uses - unserved == 120 - 2 * week


def test_overhead_is_spending_and_the_ledger_holds():
    base = Kernel(scenario(weeks=20))
    loaded = Kernel(scenario([terms("B", overhead=5)], weeks=20))
    advance(base, 20)
    advance(loaded, 20)
    assert loaded.world.companies["B"].spending == pytest.approx(
        base.world.companies["B"].spending + 5 * 20
    )
    observation = company_observation(loaded.world, "B", pack=loaded.scenario.rule_pack)
    assert observation["company"]["financing"]["weekly_fixed_cost"] == FIXED_WEEKLY_COST + 5


def test_a_met_milestone_pays_financing_that_is_not_revenue():
    kernel = Kernel(scenario([terms("B", week=30, revenue_target=1, amount=250)], weeks=30))
    before = Kernel(scenario(weeks=30))
    events = advance(kernel, 30)
    advance(before, 30)
    (met,) = kinds(events, "milestone_met")
    assert met["actor"] == "B" and met["data"]["amount"] == 250
    b = kernel.world.companies["B"]
    assert b.revenue == before.world.companies["B"].revenue
    assert b.cash == pytest.approx(before.world.companies["B"].cash + 250)
    assert kernel.world.pressure.raised == {"B": 250}
    milestone = kernel.world.pressure.milestones[0]
    assert milestone.status == "met" and milestone.revenue == pytest.approx(
        sum(b.recent_revenue[-13:])
    )
    assert b.memories[-1].text.startswith("融资里程碑达成")


def test_a_missed_milestone_pays_nothing_and_may_wind_the_company_up():
    kept = Kernel(scenario([terms("A", week=20, revenue_target=10**6, amount=99)], weeks=25))
    events = advance(kept, 25)
    assert kinds(events, "milestone_missed")[0]["data"]["amount"] == 0
    assert kept.world.companies["A"].active and kept.world.pressure.raised == {}
    wound = Kernel(
        scenario([terms("C", week=20, revenue_target=10**6, amount=99, on_miss="exit")], weeks=25)
    )
    events = advance(wound, 25)
    (exited,) = kinds(events, "company_exited")
    assert exited["actor"] == "C" and exited["data"]["reason"] == "funding_withdrawn"
    assert exited["week"] == 20 and not wound.world.companies["C"].active


def test_a_milestone_of_a_company_that_left_lapses():
    kernel = Kernel(
        scenario(
            [
                CompanyPressure(
                    company_id="C",
                    milestones=[
                        FundingMilestone(week=10, revenue_target=10**6, on_miss="exit"),
                        FundingMilestone(week=20, revenue_target=1, amount=50),
                    ],
                )
            ],
            weeks=20,
        )
    )
    events = advance(kernel, 20)
    assert [m.status for m in kernel.world.pressure.milestones] == ["missed", "lapsed"]
    assert kinds(events, "milestone_lapsed") and kernel.world.pressure.raised == {}


def test_the_window_counts_the_settled_weeks_only():
    kernel = Kernel(scenario([terms("A", week=40, window_weeks=4, revenue_target=1)], weeks=40))
    advance(kernel, 30)
    a = kernel.world.companies["A"]
    assert trailing_revenue(kernel.world, "A", 4, 30) == pytest.approx(sum(a.recent_revenue[-4:]))
    assert trailing_revenue(kernel.world, "A", 4, 28) == pytest.approx(sum(a.recent_revenue[-6:-2]))
    # Before week 37 has been settled nothing of the window 37..40 has been earned.
    view = company_observation(kernel.world, "A", pack=kernel.scenario.rule_pack)
    (shown,) = view["company"]["financing"]["milestones"]
    assert shown["revenue_so_far"] == 0 and shown["weeks_left"] == 10


def test_a_company_sees_its_own_terms_only():
    kernel = Kernel(
        scenario(
            [terms("A", week=50, revenue_target=400, amount=10), terms("C", overhead=3)],
            path=[(0, 300), (104, 250)],
        )
    )
    advance(kernel, 5)
    seen = {
        cid: company_observation(kernel.world, cid, pack=kernel.scenario.rule_pack)["company"]
        for cid in "ABC"
    }
    assert [m["revenue_target"] for m in seen["A"]["financing"]["milestones"]] == [400]
    assert seen["B"]["financing"]["milestones"] == []
    assert seen["C"]["financing"]["weekly_fixed_cost"] == FIXED_WEEKLY_COST + 3
    assert "400" not in str(seen["C"]) and "400" not in str(seen["B"]["financing"])
    assert seen["B"]["industry_demand"]["this_week"] == path_demand([(0, 300), (104, 250)], 5)
    assert seen["B"]["industry_demand"]["year_ago"] == 300


def observation_with(weekly, milestone, quality_gain=0.08):
    """A minimal observation with one operating line and one pending milestone."""
    kernel = Kernel(scenario([terms("C", **milestone)], weeks=80))
    advance(kernel, 40)
    view = company_observation(kernel.world, "C", pack=kernel.scenario.rule_pack)
    view["company"]["weekly_revenue"] = weekly
    return view


def test_the_utility_baseline_weighs_the_chance_of_missing_a_milestone():
    agent = UtilityAgent(UtilityConfig(), 1)
    near = observation_with(30, {"week": 52, "revenue_target": 390, "amount": 500})
    (m,) = near["company"]["financing"]["milestones"]
    m["revenue_so_far"] = 0
    still, _ = agent.funding_risk(near, 0, 2)
    better, details = agent.funding_risk(near, 3, 2)
    # More revenue lowers the chance of missing; the risk is worth the amount at most.
    assert 0 < better < still < 500 and details[0]["label"] == "融资里程碑"
    m["on_miss"] = "exit"
    ruin, _ = agent.funding_risk(near, 0, 2)
    assert ruin > still
    # A met or distant milestone, and no terms at all, weigh nothing.
    m["status"] = "met"
    assert agent.funding_risk(near, 0, 2) == (0.0, [])
    del near["company"]["financing"]
    assert agent.funding_risk(near, 0, 2) == (0.0, [])


def test_metrics_and_the_service_record_pressure(tmp_path):
    kernel = Kernel(scenario([terms("B", week=30, revenue_target=1, amount=20)], weeks=30))
    advance(kernel, 30)
    result = metrics(kernel.world)["pressure"]
    assert result["milestones"]["B"] == {"met": 1, "missed": 0, "lapsed": 0, "pending": 0}
    assert result["raised"] == {"B": 20}
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(scenario(weeks=3))
    assert run["metadata"]["pressure"]["version"] == PRESSURE_VERSION
    service.advance(run["id"], 3)
    assert "pressure" in service.export(run["id"])["metrics"]
    check_anonymity(scenario(strategy="deepseek", pressure=PressureConfig(enabled=True)))
