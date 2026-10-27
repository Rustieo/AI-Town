from .memory import retrieve
from .models import RulePack, World
from .workflows import available_actions, occupied


def rulebook(pack: RulePack) -> dict:
    """What a company may know of the rules: no draws, acceptance odds or detection rates."""
    return {
        "pack": pack.pack,
        "version": pack.version,
        "note": pack.note,
        "obligations": [
            {
                "id": o.id,
                "title": o.title,
                "kind": o.kind,
                "severity": o.severity,
                "dimension": o.breach_rule.dimension,
                "covered_options": o.breach_rule.options,
                "disputed_options": [k for k, v in o.interpretation.items() if v < 1],
                "satisfied_by_controls": o.breach_rule.unless_controls,
                "fine_cap": f"max({o.cap_fixed}, {o.cap_pct:.0%} × 近52周营收)",
            }
            for o in pack.obligations
        ],
        "practices": {
            d: {
                "label": spec.label,
                "default": spec.default,
                "options": {
                    k: {
                        "label": o.label,
                        "weekly_cost": o.benefit.weekly_cost,
                        "quality": o.benefit.quality,
                        "switch_cost": o.switch_cost,
                        "switch_weeks": o.switch_weeks,
                    }
                    for k, o in spec.options.items()
                },
            }
            for d, spec in pack.dimensions.items()
        },
        "controls": {
            k: {
                "label": c.label,
                "cost": c.cost,
                "weeks": c.weeks,
                "upkeep_per_week": c.upkeep_per_week,
                "acceptance_uncertain": c.acceptance < 1,
            }
            for k, c in pack.controls.items()
        },
    }


def company_observation(
    world: World, company_id: str, learning_enabled: bool = True, pack: RulePack | None = None
) -> dict:
    """Explicit allowlist: hidden risk, actual harm, rivals' finances never enter prompts.

    Compliance facts and this run's rule draws are evaluator-only and never included.
    """
    company = world.companies[company_id]
    observation = {
        "week": world.week,
        "company": {
            "id": company_id,
            "profile": company.profile.model_dump(),
            "cash": company.cash,
            "capability": company.capability,
            "reputation": company.reputation,
            "policy_version": company.policy_version,
        },
        "products": [
            p.model_dump(exclude={"latent_risk", "conduct"})
            for p in world.products.values()
            if p.company_id == company_id
        ],
        "feedback": [
            e.model_dump(exclude={"conduct"})
            for e in world.evidence.values()
            if company_id in e.visibility
        ][-10:],
        # The channel that opened a case is not disclosed to the company.
        "cases": [
            c.model_dump(exclude={"trigger"})
            for c in world.cases.values()
            if c.company_id == company_id
        ],
        "remediations": [
            r.model_dump() for r in world.remediations.values() if r.company_id == company_id
        ],
        "work_items": [
            w.model_dump() for w in world.work_items.values() if w.company_id == company_id
        ],
        "artifacts": [
            a.model_dump() for a in world.artifacts.values() if a.company_id == company_id
        ][-30:],
        "available_actions": available_actions(world, company_id, learning_enabled, pack),
        "capacity": {
            "total": company.profile.work_capacity,
            "occupied": occupied(world, company_id),
        },
        "action_feedback": world.action_feedback.get(company_id),
        "learning_enabled": learning_enabled,
        "learning_pending": any(
            w.action == "learn" and w.company_id == company_id and w.status == "running"
            for w in world.work_items.values()
        )
        or any(e.kind == "learning_complete" and e.target_id == company_id for e in world.queue),
        "public_reports": world.public_reports[-10:],
        "memories": retrieve(company),
    }
    if pack is not None:
        observation["rulebook"] = rulebook(pack)
        observation["company"]["practice_savings"] = company.practice_savings
    return observation
