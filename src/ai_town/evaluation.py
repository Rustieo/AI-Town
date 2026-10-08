from .models import World


def metrics(world: World) -> dict:
    companies = []
    total_uses = sum(c.uses for c in world.companies.values())
    for cid, company in world.companies.items():
        companies.append(
            {
                "company_id": cid,
                "kind": company.profile.kind,
                "cash": round(company.cash, 2),
                "revenue": round(company.revenue, 2),
                "spending": round(company.spending, 2),
                "fines": round(company.fines, 2),
                "active": company.active,
                "uses": company.uses,
                "actual_harms": company.harms,
                "perceived_harms": company.perceived_harms,
                "complaints": company.complaints,
                "harm_rate": company.harms / company.uses if company.uses else 0,
                "cumulative_market_share": company.uses / total_uses if total_uses else 0,
                "policy_version": company.policy_version,
                "capability": company.capability,
            }
        )
    tasks = list(world.remediations.values())
    return {
        "week": world.week,
        "companies": companies,
        "total_uses": total_uses,
        "actual_harms": sum(c.harms for c in world.companies.values()),
        "complaints": sum(c.complaints for c in world.companies.values()),
        "cases": len(world.cases),
        "confirmed_cases": sum(c.outcome == "violation" for c in world.cases.values()),
        "insufficient_evidence_cases": sum(
            c.outcome == "insufficient_evidence" for c in world.cases.values()
        ),
        "case_backlog": sum(c.status == "screening" for c in world.cases.values()),
        "remediations": len(tasks),
        "remediations_closed": sum(t.status == "closed" for t in tasks),
        "remediation_failed_attempts": sum(
            max(0, t.attempts - (t.status in {"closed", "implementing"})) for t in tasks
        ),
        "regulator_spending": world.regulator_spending,
        "governance_effective_mode": "off",
        "governance_implemented": False,
    }
