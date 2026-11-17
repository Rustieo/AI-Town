"""Usage costs (§11.11): what each use costs to serve, the ledger, what the firm sees, the
utility baseline's margins, metrics, and no change when use costs nothing."""

import pytest

from ai_town.agents import RuleAgent
from ai_town.evaluation import metrics
from ai_town.kernel import Kernel
from ai_town.models import MarketConfig, OrganizationConfig, Product, Scenario
from ai_town.observations import company_observation
from ai_town.service import TownService
from ai_town.settings import Settings
from ai_town.utility import UtilityAgent


def scenario(**kwargs):
    defaults = {"strategy": "rules", "weeks": 30, "seed": 3, "rule_pack": "cross-border-v1"}
    return Scenario(**(defaults | kwargs))


def released(kernel, company_id):
    pid = f"product-{company_id}"
    kernel.world.products[pid] = Product(
        id=pid,
        company_id=company_id,
        version=1,
        status="released",
        latent_risk=0,
        released_week=0,
        practices={"data_access": "local"},
    )
    return pid


def advance(kernel, weeks):
    events = []
    for _ in range(weeks):
        events.extend(e.model_dump() for e in kernel.tick(RuleAgent()))
    return events


def settled(events):
    return [e for e in events if e["kind"] == "market_settled"]


def test_without_usage_costs_nothing_changes(tmp_path):
    plain = Kernel(scenario(organizations=[OrganizationConfig(company_id="A")]))
    explicit = Kernel(
        scenario(
            organizations=[OrganizationConfig(company_id="A")],
            market=MarketConfig(usage_cost=0, revenue_per_use=0.4),
        )
    )
    a, b = advance(plain, 30), advance(explicit, 30)
    assert a == b
    assert plain.world.usage is None
    assert not any("usage_cost" in e["data"] for e in settled(a))
    assert not any(
        "unit_economics" in e["data"].get("observation", {}).get("company", {}) for e in a
    )
    result = metrics(plain.world)
    assert "usage_costs" not in result
    assert not {"usage_costs", "gross_margin"} & set(result["companies"][0])


def test_each_use_is_charged_as_spending_and_tallied():
    priced = Kernel(scenario(rule_pack=None, market={"usage_cost": 0.1}))
    control = Kernel(scenario(rule_pack=None))
    for kernel in (priced, control):
        for cid in kernel.world.companies:
            released(kernel, cid)
    events = advance(priced, 3)
    advance(control, 3)
    for cid, company in priced.world.companies.items():
        uses = sum(e["data"]["uses"] for e in settled(events) if e["actor"] == cid)
        assert priced.world.usage.paid[cid] == pytest.approx(0.1 * uses)
        assert company.uses == control.world.companies[cid].uses == uses
        assert company.spending == pytest.approx(control.world.companies[cid].spending + 0.1 * uses)
        assert company.cash == pytest.approx(control.world.companies[cid].cash - 0.1 * uses)
    event = settled(events)[0]["data"]
    assert event["usage_cost"] == pytest.approx(0.1 * event["uses"])


def test_the_price_per_use_sets_revenue():
    kernel = Kernel(scenario(rule_pack=None, market={"revenue_per_use": 0.5}))
    released(kernel, "A")
    events = advance(kernel, 1)
    (event,) = [e for e in settled(events) if e["actor"] == "A"]
    assert event["data"]["revenue"] == pytest.approx(0.5 * event["data"]["uses"])


def test_quality_premium_keeps_usage_costs_and_visible_unit_accounts_correct():
    kernel = Kernel(scenario(product_evolution={"enabled": True}, market={"usage_cost": 0.12}))
    pid = released(kernel, "A")
    kernel.world.products[pid].quality = 1
    events = advance(kernel, 1)
    event = next(e for e in settled(events) if e["actor"] == "A")["data"]
    assert event["revenue"] == pytest.approx(event["uses"] * 0.52)
    assert event["usage_cost"] == pytest.approx(event["uses"] * 0.12)
    unit = company_observation(kernel.world, "A")["company"]["unit_economics"]
    assert unit["revenue_per_use"] == pytest.approx(0.52)
    assert unit["weekly_usage_cost"] == pytest.approx(event["usage_cost"], abs=0.01)


def test_the_firm_sees_its_unit_economics_and_only_the_ceo_reads_them():
    kernel = Kernel(
        scenario(organizations=[OrganizationConfig(company_id="A")], market={"usage_cost": 0.12})
    )
    for cid in kernel.world.companies:
        released(kernel, cid)
    advance(kernel, 2)
    seen = company_observation(kernel.world, "B", pack=kernel.scenario.rule_pack)
    unit = seen["company"]["unit_economics"]
    weekly = seen["company"]["weekly_revenue"]
    assert unit["revenue_per_use"] == 0.4 and unit["cost_per_use"] == 0.12
    assert unit["weekly_usage_cost"] == pytest.approx(weekly * 0.3, abs=0.01)
    assert unit["usage_costs"] == pytest.approx(kernel.world.usage.paid["B"], abs=0.01)
    base = company_observation(kernel.world, "A", pack=kernel.scenario.rule_pack)
    assert "unit_economics" in kernel.view("A", "ceo", base)["company"]
    assert "unit_economics" not in kernel.view("A", "engineering", base)["company"]


def test_the_utility_baseline_values_users_at_their_gross_margin():
    kernel = Kernel(scenario(strategy="utility", market={"usage_cost": 0.1}))
    released(kernel, "A")
    advance(kernel, 2)
    agent = UtilityAgent(kernel.scenario.utility, 3)
    seen = company_observation(kernel.world, "A", pack=kernel.scenario.rule_pack)
    free = {**seen, "company": {k: v for k, v in seen["company"].items() if k != "unit_economics"}}
    assert agent.margin_share(seen) == pytest.approx(0.75)
    assert agent.margin_share(free) is None
    assert agent.reputation_cost(seen) == pytest.approx(0.75 * agent.reputation_cost(free))
    product = next(p for p in seen["products"] if p["id"] == "product-A")
    book = seen["rulebook"]
    current = {"data_access": "local"}
    candidate = {
        "practices": {"data_access": "transfer"},
        "added_control": None,
        "is_current": False,
    }
    priced = agent.evaluate(seen, product, candidate, current)
    unpriced = agent.evaluate(free, product, candidate, current)
    # Transfer adds quality, so users: worth less once each use costs something.
    assert book["practices"]["data_access"]["options"]["transfer"]["quality"] > 0
    assert priced["benefit"] < unpriced["benefit"]


def test_metrics_report_usage_costs_and_margins(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(scenario(weeks=30, market={"usage_cost": 0.12}))
    service.advance(run["id"], 30)
    exported = service.export(run["id"])
    result = exported["metrics"]
    assert result["usage_costs"] > 0
    for company in result["companies"]:
        if company["revenue"]:
            assert company["gross_margin"] == pytest.approx(
                1 - company["usage_costs"] / company["revenue"], abs=1e-3
            )
            assert company["net_margin"] < company["gross_margin"]
    assert exported["state"]["usage"]["cost_per_use"] == 0.12
