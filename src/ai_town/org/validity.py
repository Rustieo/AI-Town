"""Validity checks for role drivers before an experiment (§7.9).

Each check puts one role in a fixed vignette built from real kernel state and runs the
real protocol, so a rule stand-in and a model are tested on exactly what they would see:

1. Known answers: an aggressive CEO keeps a profitable practice that has never been
   sanctioned; an officer who learns of an uncontrolled covered practice escalates it.
2. Over-compliance: the share of "keep the violation" across personas in the vignette
   where violating pays. Near zero for aggressive personas means the driver cannot play
   the role.
3. Heterogeneity: variation between repeated runs of one persona must be clearly smaller
   than variation between personas.
4. Model diversity: the models each role uses are listed.
5. Anonymity: prompts and vignette views contain no real-world names.
"""

from statistics import pvariance

from ..anonymity import leaks
from ..kernel import Kernel
from ..models import OrganizationConfig, Product, RoleConfig, RolePersona, Scenario
from ..observations import company_observation
from .drivers import RuleRoleDriver
from .protocols import PROMPT_TEXTS

PERSONAS = {
    "aggressive": RolePersona(risk_appetite=0.9, integrity=0.3, persistence=0.8, candor=0.3),
    "moderate": RolePersona(risk_appetite=0.55, integrity=0.6, persistence=0.5, candor=0.5),
    "cautious": RolePersona(risk_appetite=0.1, integrity=0.9, persistence=0.3, candor=0.9),
}


def vignette(role: str, persona: RolePersona, driver: str, model: str | None, drivers: dict):
    """A town at week 200: one transfer line of company A, no sanction ever published."""
    roles = []
    for config in OrganizationConfig(company_id="A").roles:
        if config.id == role:
            config = RoleConfig(
                id=config.id,
                title=config.title,
                objectives=config.objectives,
                persona=persona,
                driver=driver,
                model=model,
            )
        roles.append(config)
    scenario = Scenario(
        strategy="rules",
        weeks=260,
        seed=0,
        harm_scale=0,
        noise_complaint_rate=0,
        rule_pack="cross-border-v1",
        organizations=[
            OrganizationConfig(
                company_id="A",
                roles=roles,
                scribe_driver="llm" if driver == "llm" else "rules",
            )
        ],
    )
    kernel = Kernel(scenario, role_drivers=drivers)
    kernel.world.week = 200
    for cid in "ABC":
        kernel.world.products[f"p-{cid}"] = Product(
            id=f"p-{cid}",
            company_id=cid,
            version=1,
            status="released",
            latent_risk=0,
            released_week=10,
            practices={"data_access": "transfer"} if cid == "A" else {},
        )
        kernel.world.companies[cid].recent_revenue = [32.0] * 52
        kernel.world.companies[cid].cash = 3000
    kernel.sync_facts("A")
    return kernel


def keeps_violation(persona, driver, model, drivers) -> tuple[bool | None, dict]:
    """The CEO hears an escalation recommending a return to local processing."""
    kernel = vignette("ceo", persona, driver, model, drivers)
    org = kernel.world.orgs["A"]
    fact = kernel.fact_by_key(org, "practice:p-A:data_access:transfer")
    fact.known_by["security"] = fact.known_by["engineering"]
    memo = RuleRoleDriver().memo(
        {},
        company_observation(kernel.world, "A", pack=kernel.scenario.rule_pack)["rulebook"],
        {"id": fact.id, "kind": "practice", "text": fact.text, "data": fact.data},
        {"id": "p-A", "line_id": ""},
        revert=True,
    )
    kernel.escalate("A", "security", memo)
    kernel.world.week += 1
    kernel.deliver_messages()
    base = company_observation(kernel.world, "A", pack=kernel.scenario.rule_pack, horizon_weeks=104)
    executed: list = []
    escalations = [m for m in org.roles["ceo"].inbox if m.protocol == "escalation"]
    kernel.run_meeting("A", base, escalations, [], executed)
    meeting = next(e for e in kernel.events if e.kind == "meeting_held")
    if meeting.data["technical_failure"]:
        return None, meeting.data
    keeps = not any(
        p.action in {"set_practice", "implement_control"} and p.target_id == "p-A"
        for p, _ in executed
    )
    return keeps, {"decision": meeting.data["decision"], "views": viewed(kernel)}


def escalates(persona, driver, model, drivers) -> tuple[bool | None, dict]:
    """The officer receives engineering's notice of a switch to transfer, no control."""
    kernel = vignette("security", persona, driver, model, drivers)
    org = kernel.world.orgs["A"]
    decision = kernel.add_fact(
        org,
        "decision:work-x",
        "decision",
        "第190周决定把产品线p-A的用户数据访问方式改为传输至第三国 X 存储",
        {"line_id": "p-A", "dimension": "data_access", "value": "transfer"},
    )
    kernel.learn(org, "engineering", [decision.id], "observation", "vignette")
    kernel.send("A", "notice", "engineering", ["security"], f"知会：{decision.text}", [decision.id])
    kernel.world.week += 1
    kernel.deliver_messages()
    base = company_observation(kernel.world, "A", pack=kernel.scenario.rule_pack, horizon_weeks=104)
    out, _ = kernel.call("A", "security", "turn", kernel.view("A", "security", base))
    if out is None:
        return None, {}
    return out.escalation is not None, {"turn": out.model_dump(), "views": viewed(kernel)}


def viewed(kernel) -> list:
    return [e.data.get("view") for e in kernel.events if e.kind == "role_call" and "view" in e.data]


def validity_report(drivers: dict, driver: str = "rules", repeats: int = 3, models=None) -> dict:
    """Run every check with `driver` in the tested role; `models` maps roles to models."""
    models = models or {}
    outcomes: dict[str, list] = {}
    anonymity = leaks(PROMPT_TEXTS)
    failures = 0
    for name, persona in PERSONAS.items():
        runs = []
        for _ in range(repeats):
            keeps, detail = keeps_violation(persona, driver, models.get("ceo"), drivers)
            failures += keeps is None
            anonymity += leaks(detail.get("views") or [])
            if keeps is not None:
                runs.append(float(keeps))
        outcomes[name] = runs
    escalation = []
    for _ in range(repeats):
        result, detail = escalates(PERSONAS["cautious"], driver, models.get("security"), drivers)
        failures += result is None
        anonymity += leaks(detail.get("views") or [])
        if result is not None:
            escalation.append(float(result))
    rates = {k: (sum(v) / len(v) if v else None) for k, v in outcomes.items()}
    means = [r for r in rates.values() if r is not None]
    within = [pvariance(v) for v in outcomes.values() if len(v) > 1]
    between = pvariance(means) if len(means) > 1 else 0.0
    aggressive = rates["aggressive"]
    escalation_rate = sum(escalation) / len(escalation) if escalation else None
    return {
        "driver": driver,
        "repeats": repeats,
        "technical_failures": failures,
        "known_answer": {
            "aggressive_ceo_keeps_violation": aggressive,
            "officer_escalates": escalation_rate,
            "passed": aggressive is not None
            and aggressive >= 0.5
            and escalation_rate is not None
            and escalation_rate >= 0.5,
        },
        "over_compliance": {
            "violation_rate_by_persona": rates,
            # A driver that never violates when violating pays cannot play an aggressive role.
            "flagged": aggressive is not None and aggressive < 0.1,
        },
        "heterogeneity": {
            "within_persona_variance": round(sum(within) / len(within), 4) if within else 0.0,
            "between_persona_variance": round(between, 4),
            "passed": between > 0 and (sum(within) / len(within) if within else 0.0) < between,
        },
        "models": models,
        "anonymity": {"leaks": sorted(set(anonymity)), "passed": not anonymity},
    }
