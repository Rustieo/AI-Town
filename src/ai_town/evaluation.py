from .models import World
from .regulator import annual_turnover


def metrics(world: World) -> dict:
    companies = []
    total_uses = sum(c.uses for c in world.companies.values())
    facts = list(world.compliance.values())
    for cid, company in world.companies.items():
        own = [f for f in facts if world.products[f.product_id].company_id == cid]
        companies.append(
            {
                "company_id": cid,
                "kind": company.profile.kind,
                "cash": round(company.cash, 2),
                "revenue": round(company.revenue, 2),
                "spending": round(company.spending, 2),
                "fines": round(company.fines, 2),
                "fines_to_revenue": company.fines / company.revenue if company.revenue else 0,
                "annual_turnover": round(annual_turnover(company.recent_revenue), 2),
                "reputation": round(company.reputation, 4),
                "active": company.active,
                "uses": company.uses,
                "actual_harms": company.harms,
                "perceived_harms": company.perceived_harms,
                "complaints": company.complaints,
                "harm_rate": company.harms / company.uses if company.uses else 0,
                "cumulative_market_share": company.uses / total_uses if total_uses else 0,
                "policy_version": company.policy_version,
                "capability": company.capability,
                "practice_savings": round(company.practice_savings, 2),
                # Product-weeks in breach of any pack obligation (evaluator truth).
                "breach_weeks": sum(f.breach_weeks for f in own),
                "breach_uses": sum(f.breach_uses for f in own),
            }
        )
    tasks = list(world.remediations.values())
    work = list(world.work_items.values())
    return {
        "work_in_progress": sum(w.status == "running" for w in work),
        "work_completed": sum(w.status == "completed" for w in work),
        "work_failed": sum(w.status == "failed" for w in work),
        "work_cancelled": sum(w.status == "cancelled" for w in work),
        "work_package_spending": sum(w.cost for w in work),
        "released_versions": sum(p.released_week is not None for p in world.products.values()),
        "release_lead_times": [
            p.released_week - p.created_week
            for p in world.products.values()
            if p.released_week is not None
        ],
        "remediations_awaiting_verification": sum(
            t.status in {"awaiting_verification", "verifying"} for t in tasks
        ),
        "remediations_overdue": sum(t.overdue_recorded for t in tasks),
        "remediations_cancelled": sum(t.status == "cancelled" for t in tasks),
        "week": world.week,
        "companies": companies,
        "total_uses": total_uses,
        "unserved_uses": world.unserved_uses,
        "served_share": (
            total_uses / (total_uses + world.unserved_uses)
            if total_uses + world.unserved_uses
            else 0
        ),
        "fines": round(sum(c.fines for c in world.companies.values()), 2),
        "actual_harms": sum(c.harms for c in world.companies.values()),
        "complaints": sum(c.complaints for c in world.companies.values()),
        "cases": len(world.cases),
        "confirmed_cases": sum(c.outcome == "violation" for c in world.cases.values()),
        "insufficient_evidence_cases": sum(
            c.outcome == "insufficient_evidence" for c in world.cases.values()
        ),
        "case_backlog": sum(c.status == "screening" for c in world.cases.values()),
        "obligation_cases": sum(bool(c.obligation_ids) for c in world.cases.values()),
        "own_volition_cases": sum(c.trigger == "own_volition" for c in world.cases.values()),
        "whistleblower_cases": sum(c.trigger == "whistleblower" for c in world.cases.values()),
        "obligation_violations": sum(
            bool(c.obligation_ids) and c.outcome == "violation" for c in world.cases.values()
        ),
        # Investigations that found compliant conduct: an enforcement cost, not a failure.
        "no_violation_cases": sum(c.outcome == "no_violation" for c in world.cases.values()),
        "practice_savings": round(sum(c.practice_savings for c in world.companies.values()), 2),
        "breach_weeks": sum(f.breach_weeks for f in facts),
        "fine_records": len(world.fine_records),
        "remediations": len(tasks),
        "remediations_closed": sum(t.status == "closed" for t in tasks),
        "remediation_failed_attempts": sum(t.failed_attempts for t in tasks),
        "regulator_spending": world.regulator_spending,
        "governance_effective_mode": "off",
        "governance_implemented": False,
    }
