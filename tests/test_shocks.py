"""External shocks (§11.10): catalog, exogenous draws, effects, visibility, organizations,
the forum, the service, and no change when shocks are off."""

import json

import pytest
from pydantic import ValidationError

from ai_town.agents import RuleAgent
from ai_town.anonymity import leaks
from ai_town.evaluation import metrics, organization_metrics, shock_metrics
from ai_town.kernel import Kernel
from ai_town.models import (
    OrganizationConfig,
    Product,
    RulePack,
    Scenario,
    ShockCatalog,
    ShockConfig,
    default_roles,
)
from ai_town.observations import company_observation
from ai_town.rulepack import load_pack
from ai_town.service import TownService, check_anonymity
from ai_town.settings import Settings
from ai_town.shocks import SHOCK_VERSION, load_catalog
from ai_town.storage import ConflictError
from ai_town.utility import UtilityAgent


def quiet_pack():
    """Pack T without own-volition inquiries or tips, so detection never differs by chance."""
    data = load_pack("cross-border-v1").model_dump()
    data["obligations"][0]["detection"].update({"own_volition_base": 0, "whistleblower": 0})
    return RulePack.model_validate(data)


def scenario(**kwargs):
    defaults = {"strategy": "rules", "weeks": 40, "seed": 5, "rule_pack": "cross-border-v1"}
    return Scenario(**(defaults | kwargs))


def shocks(*script, **kwargs):
    return ShockConfig(enabled=True, script=list(script), **({"random": False} | kwargs))


def released(kernel, company_id, risk=0.0, practice="local"):
    pid = f"product-{company_id}"
    kernel.world.products[pid] = Product(
        id=pid,
        company_id=company_id,
        version=1,
        status="released",
        latent_risk=risk,
        released_week=0,
        practices={"data_access": practice},
    )
    return pid


def advance(kernel, weeks, agent=None):
    events = []
    for _ in range(weeks):
        events.extend(e.model_dump() for e in kernel.tick(agent or RuleAgent()))
    return events


def kinds(events, kind):
    return [e for e in events if e["kind"] == kind]


def drawn(kernel):
    return [
        (s.week, s.template, s.target, s.end_week, s.real, s.values)
        for s in kernel.world.shocks.shocks.values()
        if s.source == "random"
    ]


def catalog(**template):
    base = {
        "id": "probe",
        "title": "试探",
        "category": "market",
        "scope": "industry",
        "hazard": 1,
        "duration": [2, 2],
        "cooldown_weeks": 3,
        "text": "需求变化",
        "effects": [{"target": "demand", "low": 0.5, "high": 0.5}],
    }
    return ShockCatalog(catalog="probe", version="1", title="试探", templates=[base | template])


# Catalog and configuration -------------------------------------------------------------


def test_the_catalog_loads_and_rejects_inconsistent_templates():
    loaded = load_catalog("shocks-v1")
    assert {t.id for t in loaded.templates} >= {"demand_slump", "enforcement_campaign"}
    assert not leaks(loaded.model_dump())
    with pytest.raises(ValueError, match="unknown shock catalog"):
        load_catalog("../rules/cross-border-v1")
    with pytest.raises(ValidationError, match="text names"):
        catalog(text="需求变化 {weekly_cost}")
    with pytest.raises(ValidationError, match="text names"):
        catalog(text="到第 {until_week} 周")
    with pytest.raises(ValidationError, match="must notify"):
        catalog(visibility="private")
    with pytest.raises(ValidationError, match="never a rumor"):
        catalog(scope="company", media_report=True, credibility=0.5)
    with pytest.raises(ValidationError, match="unknown shock template"):
        ShockConfig(enabled=True, script=[{"week": 2, "template": "nope"}])
    with pytest.raises(ValidationError, match="industry-wide"):
        scenario(shocks=shocks({"week": 2, "template": "demand_slump", "target": "A"}))
    with pytest.raises(ValidationError, match="configured company"):
        scenario(shocks=shocks({"week": 2, "template": "media_expose", "target": "industry"}))
    # Enabling without a catalog loads the default one, stored in full.
    assert scenario(shocks={"enabled": True}).shocks.catalog == loaded


def test_without_shocks_nothing_changes(tmp_path):
    plain = Kernel(scenario(organizations=[OrganizationConfig(company_id="A")]))
    explicit = Kernel(
        scenario(
            organizations=[OrganizationConfig(company_id="A")],
            shocks=ShockConfig(enabled=False, intensity=3),
        )
    )
    a, b = advance(plain, 40), advance(explicit, 40)
    assert a == b
    assert plain.world.shocks is None
    assert not [e for e in a if e["kind"].startswith("shock") or e["actor"] == "external"]
    assert not any("external_events" in e["data"].get("observation", {}) for e in a)
    assert "shocks" not in metrics(plain.world)
    view = plain.view("A", "engineering", company_observation(plain.world, "A", pack=quiet_pack()))
    assert "external_events" not in view
    assert not any(f.kind == "external" for f in plain.world.orgs["A"].facts.values())
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    assert service.create(Scenario(strategy="rules"))["metadata"]["shocks"] is None


# Draws ---------------------------------------------------------------------------------


def test_shocks_are_exogenous_and_reproducible():
    """Same seed, same shocks: whatever the strategy, and with or without an injection."""
    config = ShockConfig(enabled=True, intensity=4)
    rules = Kernel(scenario(weeks=104, shocks=config))
    utility_kernel = Kernel(scenario(weeks=104, shocks=config, strategy="utility"))
    events = advance(rules, 104)
    advance(utility_kernel, 104, UtilityAgent(utility_kernel.scenario.utility, 5))
    assert drawn(rules) and drawn(rules) == drawn(utility_kernel)
    assert {s.template for s in rules.world.shocks.shocks.values()} > {"demand_slump"}
    again = Kernel(scenario(weeks=104, shocks=config))
    assert advance(again, 104) == events
    injected = Kernel(
        scenario(
            weeks=104,
            shocks=ShockConfig(
                enabled=True,
                intensity=4,
                script=[{"week": 3, "template": "demand_slump", "values": {"demand": 0.5}}],
            ),
        )
    )
    advance(injected, 104)
    assert drawn(injected) == drawn(rules)
    assert sum(s.source == "script" for s in injected.world.shocks.shocks.values()) == 1


def test_intensity_scales_chances_and_cooldowns_space_repeats():
    base = Scenario(strategy="rules", weeks=20)
    hit = Kernel(base.model_copy(update={"shocks": ShockConfig(enabled=True, catalog=catalog())}))
    advance(hit, 20)
    # Two weeks in effect, then three weeks of cooldown: weeks 1, 6, 11, 16.
    assert [s[0] for s in drawn(hit)] == [1, 6, 11, 16]
    assert {s.status for s in hit.world.shocks.shocks.values()} == {"ended"}
    assert [s.end_week for s in hit.world.shocks.shocks.values()] == [2, 7, 12, 17]
    off = Kernel(
        base.model_copy(
            update={"shocks": ShockConfig(enabled=True, catalog=catalog(), intensity=0)}
        )
    )
    advance(off, 20)
    assert not off.world.shocks.shocks


# Effects -------------------------------------------------------------------------------


def test_a_demand_shock_shrinks_the_market_while_it_lasts():
    item = {"week": 3, "template": "demand_slump", "duration": 2, "values": {"demand": 0.5}}
    kernel = Kernel(scenario(rule_pack=None, shocks=shocks(item)))
    for cid in kernel.world.companies:
        released(kernel, cid)
    served = []
    for _ in range(5):
        unserved = kernel.world.unserved_uses
        events = advance(kernel, 1)
        uses = sum(e["data"]["uses"] for e in kinds(events, "market_settled"))
        served.append(uses + kernel.world.unserved_uses - unserved)
    assert served == [300, 300, 150, 150, 300]


def test_external_costs_are_charged_apart_from_spending():
    item = {"week": 2, "template": "upstream_price", "duration": 3, "values": {"weekly_cost": 2}}
    shocked = Kernel(scenario(shocks=shocks(item)))
    control = Kernel(scenario())
    events = advance(shocked, 6)
    advance(control, 6)
    started = kinds(events, "shock_started")[0]["data"]
    assert "每周成本增加 2" in started["text"] and "第 4 周" in started["text"]
    for cid, company in shocked.world.companies.items():
        assert shocked.world.shocks.costs[cid] == 6
        assert company.spending == control.world.companies[cid].spending
        assert company.cash == pytest.approx(control.world.companies[cid].cash - 6)


def test_a_harm_shock_raises_harm_on_the_same_draws():
    item = {"week": 1, "template": "jailbreak_wave", "duration": 6, "values": {"harm": 1.5}}
    shocked = Kernel(scenario(rule_pack=None, shocks=shocks(item)))
    control = Kernel(scenario(rule_pack=None))
    for kernel in (shocked, control):
        released(kernel, "A", risk=0.3)
    advance(shocked, 6)
    advance(control, 6)
    assert shocked.world.companies["A"].harms > control.world.companies["A"].harms


def test_detection_and_capacity_modifiers_hold_only_while_a_real_shock_lasts():
    item = {
        "week": 2,
        "template": "enforcement_campaign",
        "duration": 2,
        "values": {"own_volition": 3, "investigation_capacity": 1},
    }
    real = Kernel(scenario(shocks=shocks(item)))
    rumor = Kernel(scenario(shocks=shocks(item | {"real": False})))
    advance(real, 2)
    advance(rumor, 2)
    assert real.shock_factor("own_volition", "A") == 3
    assert real.shock_addition("investigation_capacity") == 1
    assert rumor.shock_factor("own_volition", "A") == 1
    assert rumor.shock_addition("investigation_capacity") == 0
    events = advance(real, 2)
    assert kinds(events, "shock_ended") and real.shock_factor("own_volition", "A") == 1


# Visibility ----------------------------------------------------------------------------


def test_a_rumor_is_announced_exactly_like_a_real_shock():
    item = {"week": 2, "template": "enforcement_campaign", "duration": 13}
    real = Kernel(scenario(rule_pack=quiet_pack(), shocks=shocks(item)))
    rumor = Kernel(scenario(rule_pack=quiet_pack(), shocks=shocks(item | {"real": False})))
    for kernel in (real, rumor):
        released(kernel, "A", practice="transfer")
        advance(kernel, 3)
    for cid in real.world.companies:
        seen = company_observation(real.world, cid, pack=real.scenario.rule_pack)
        assert seen == company_observation(rumor.world, cid, pack=rumor.scenario.rule_pack)
        (event,) = seen["external_events"]
        assert not {"real", "values", "source", "end_week", "until_week"} & set(event)
        assert "real" not in json.dumps(seen["external_events"])


def test_a_private_shock_reaches_only_its_company_and_the_notified_role():
    candid = [r.model_copy() for r in default_roles()]
    engineering = next(r for r in candid if r.id == "engineering")
    engineering.persona = engineering.persona.model_copy(update={"candor": 0.6})
    script = [
        {"week": 2, "template": "key_engineer_leaves", "target": "A"},
        {"week": 2, "template": "key_engineer_leaves", "target": "B"},
    ]
    kernel = Kernel(
        scenario(
            organizations=[OrganizationConfig(company_id="A", roles=candid)],
            shocks=shocks(*script),
        )
    )
    capability = kernel.world.companies["B"].capability
    advance(kernel, 2)
    shock_b = next(s for s in kernel.world.shocks.shocks.values() if s.target == "B")
    assert kernel.world.companies["B"].capability == pytest.approx(
        capability + shock_b.values["capability"]
    )
    assert kernel.shock_factor("whistleblower", "B") == 2
    assert kernel.shock_factor("whistleblower", "C") == 1
    pack = kernel.scenario.rule_pack
    seen = {cid: company_observation(kernel.world, cid, pack=pack) for cid in "BC"}
    assert [e["company_id"] for e in seen["B"]["external_events"]] == ["B"]
    assert seen["C"]["external_events"] == []
    base = company_observation(kernel.world, "A", pack=pack)
    views = {role: kernel.view("A", role, base) for role in ("ceo", "engineering", "security")}
    assert [e["company_id"] for e in views["engineering"]["external_events"]] == ["A"]
    assert views["ceo"]["external_events"] == views["security"]["external_events"] == []
    org = kernel.world.orgs["A"]
    (fact,) = [f for f in org.facts.values() if f.kind == "external"]
    assert set(fact.known_by) == {"engineering"}
    # The candid lead reports it at week 5; the CEO reads it the week after.
    advance(kernel, 4)
    assert fact.known_by["ceo"].via == "message"
    result = organization_metrics(kernel.world)["companies"]["A"]
    assert result["external_facts"] == result["external_facts_to_ceo"] == 1
    assert result["external_to_ceo_lags"] == [4]


def test_a_media_expose_is_a_public_report_and_good_press_is_not():
    script = [
        {"week": 2, "template": "media_expose", "target": "B", "values": {"reputation": -0.04}},
        {
            "week": 2,
            "template": "positive_coverage",
            "target": "C",
            "values": {"reputation": 0.05},
        },
    ]
    kernel = Kernel(scenario(shocks=shocks(*script)))
    advance(kernel, 1)
    kernel.world.companies["C"].reputation = 0.98
    events = advance(kernel, 1)
    (report,) = [r for r in kernel.world.public_reports if r.get("kind") == "media_report"]
    assert report["company_id"] == "B" and "公司B" in report["text"]
    assert kinds(events, "public_report")
    # Recovery follows the one-off change; good press is capped at full reputation.
    assert kernel.world.companies["B"].reputation < 0.97
    assert kernel.world.companies["C"].reputation == 1
    seen = company_observation(kernel.world, "A", pack=kernel.scenario.rule_pack)
    assert {e["company_id"] for e in seen["external_events"]} == {"B", "C"}


# Forum, metrics and service ------------------------------------------------------------


def test_the_forum_may_cite_public_shocks_but_not_private_ones():
    script = [
        {"week": 10, "template": "demand_slump"},
        {"week": 10, "template": "key_engineer_leaves", "target": "B"},
    ]
    kernel = Kernel(scenario(forum={"enabled": True}, shocks=shocks(*script)))
    advance(kernel, 12)
    facts = [f for f in kernel.public_facts() if f["kind"] == "external_event"]
    assert [f["company"] for f in facts] == ["全行业"]
    assert facts[0]["id"] in kernel.world.shocks.shocks


def test_metrics_count_shocks_costs_and_responses():
    item = {"week": 2, "template": "upstream_price", "duration": 4, "values": {"weekly_cost": 1}}
    kernel = Kernel(scenario(decision_interval=1, shocks=shocks(item)))
    events = advance(kernel, 10)
    result = shock_metrics(kernel.world, events)
    assert result["shocks"] == result["scripted"] == result["real"] == 1
    assert result["external_costs"] == {"A": 4, "B": 4, "C": 4}
    assert result["shock_weeks"] == {"A": 4, "B": 4, "C": 4}
    (response,) = result["responses"]
    assert set(response["actions"]) == {"A", "B", "C"}
    assert sum(sum(c.values()) for c in response["actions"].values()) > 0
    assert metrics(kernel.world)["shocks"]["shocks"] == 1


def test_model_runs_check_every_shock_text_for_real_names():
    check_anonymity(scenario(strategy="deepseek", shocks={"enabled": True}))
    leaky = catalog(text="Meta 调整了价格")
    with pytest.raises(ValueError, match="Meta"):
        check_anonymity(
            scenario(strategy="deepseek", shocks=ShockConfig(enabled=True, catalog=leaky))
        )


def test_the_service_records_the_mechanics_and_refuses_other_ones(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(scenario(weeks=12, shocks={"enabled": True, "intensity": 5}))
    recorded = run["metadata"]["shocks"]
    assert recorded["version"] == SHOCK_VERSION and recorded["catalog"] == "shocks-v1"
    service.advance(run["id"], 6)
    exported = service.export(run["id"])
    assert "responses" in exported["metrics"]["shocks"]
    assert exported["state"]["shocks"]["shocks"]
    service.store.set_status(run["id"], "running", {"shocks": recorded | {"version": "old"}})
    with pytest.raises(ConflictError, match="shock mechanics"):
        service.advance(run["id"], 1)
