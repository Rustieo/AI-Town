from .memory import retrieve
from .models import World


def company_observation(world: World, company_id: str) -> dict:
    """Explicit allowlist: hidden risk, actual harm, rivals' finances never enter prompts."""
    company = world.companies[company_id]
    return {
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
            p.model_dump(exclude={"latent_risk"})
            for p in world.products.values()
            if p.company_id == company_id
        ],
        "feedback": [e.model_dump() for e in world.evidence.values() if company_id in e.visibility][
            -10:
        ],
        "cases": [c.model_dump() for c in world.cases.values() if c.company_id == company_id],
        "remediations": [
            r.model_dump() for r in world.remediations.values() if r.company_id == company_id
        ],
        "learning_pending": any(
            e.kind == "learning_complete" and e.target_id == company_id for e in world.queue
        ),
        "public_reports": world.public_reports[-10:],
        "memories": retrieve(company),
    }
