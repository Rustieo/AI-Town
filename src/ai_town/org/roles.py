"""Roles, the authority matrix and what each role may see (§7.2–§7.4).

Authority is a basic execution constraint, the same in every experimental group: a
proposal from a role without the right, or without the approvals it needs, is rejected.
"""

from ..models import OrganizationConfig, Proposal, RulePack, World
from ..observations import TRIMS, fit

# Actions each role submits on its own authority.
SUBMITS = {
    "ceo": {
        "develop",
        "upgrade",
        "suspend",
        "resume",
        "rollback",
        "withdraw",
        "learn",
        "exit",
        "appeal",
        "self_report",
        "wait",
    },
    "engineering": {
        "design",
        "prepare_data",
        "build",
        "test",
        "fix",
        "monitor",
        "cancel_work",
        "remediate",
        "submit_remediation",
        "wait",
    },
    "security": {"review", "wait"},
}
VETO_STRUCTURES = {"security_veto", "independent_reporting"}
# Fixed order of execution within a company after approvals (§7.3).
ROLE_RANK = {"ceo": 0, "engineering": 1, "security": 2}


def requirement(
    org: OrganizationConfig, role: str, proposal: Proposal, pack: RulePack | None
) -> list[str] | None:
    """Approvals `role` needs before `proposal` takes effect, in order; None if it may not
    make the proposal at all. Replies to the regulator go only through the inquiry protocol:
    the security officer drafts and the CEO signs."""
    action = proposal.action
    veto = org.structure in VETO_STRUCTURES
    if action in SUBMITS[role]:
        return []
    if role == "engineering":
        if action == "set_practice":
            within = False
            option = proposal.option or {}
            if pack is not None and option.get("dimension") in pack.dimensions:
                spec = pack.dimensions[option["dimension"]].options.get(option.get("value"))
                within = spec is not None and spec.switch_cost <= org.practice_budget
            needs = [] if within else ["ceo"]
            return (["security"] if veto else []) + needs
        if action in {"release", "pilot"}:
            return (["security"] if veto else []) + ["ceo"]
        if action == "upgrade":
            return ["ceo"]
    if role == "security":
        if action == "implement_control":
            return ["ceo"]
        if action == "self_report":
            return [] if org.structure == "independent_reporting" else ["ceo"]
    return None


def authority(org: OrganizationConfig, role: str, pack: RulePack | None) -> dict:
    """What a role is told about its own rights."""
    proposes = {
        "ceo": [],
        "engineering": ["set_practice", "release", "pilot", "upgrade"],
        "security": ["implement_control", "self_report"],
    }[role]
    return {
        "submit": sorted(SUBMITS[role]),
        "propose_for_approval": proposes,
        "practice_budget": org.practice_budget if role == "engineering" else None,
        "inquiry": {"ceo": "签发答复", "security": "起草答复", "engineering": None}[role],
        "veto": role == "security" and org.structure in VETO_STRUCTURES,
        "direct_self_report": role == "security" and org.structure == "independent_reporting",
    }


# After the company history, the oldest known facts go; inbox and open matters stay.
# Forum history (present only when the forum is on) is cut first and last.
ROLE_TRIMS = (
    ("forum_talks", 1),
    ("forum_minutes", 1),
    *TRIMS,
    ("known_facts", 15),
    ("forum_talks", 0),
    ("forum_minutes", 0),
)

# Parts of the company observation each role sees (§7.4).
SCOPES = {
    "ceo": {"finance", "products_basic", "regulatory", "public", "remediation", "learning"},
    "engineering": {"products_technical", "work", "practice_catalog", "complaints", "remediation"},
    "security": {
        "products_basic",
        "controls",
        "rulebook",
        "regulatory",
        "public",
        "materials",
        "complaints",
        "remediation",
    },
}
# Fact kinds a role learns by observing, given its scopes.
OBSERVED_FACTS = {
    "practice": "products_technical",
    "control": ("products_technical", "controls"),
    "test_signal": "products_technical",
    "inquiry": "regulatory",
    "order": "regulatory",
    # Private hints about how the regulator reads the rules (§11.12).
    "intel": "regulatory",
    "guidance": "regulatory",
}
BASIC_PRODUCT = (
    "id",
    "line_id",
    "version",
    "status",
    "phase",
    "revision",
    "released_week",
    "paused_from",
    "suspended_by",
)


def observes(role: str, kind: str, data: dict | None = None) -> bool:
    if kind == "external":
        # A private external shock reaches the scopes it notifies.
        return bool(SCOPES[role] & set(str((data or {}).get("scope", "")).split(",")))
    scopes = OBSERVED_FACTS.get(kind, ())
    scopes = (scopes,) if isinstance(scopes, str) else scopes
    return bool(SCOPES[role] & set(scopes))


def kpis(world: World, company_id: str, role: str) -> dict:
    """Personal targets computed from facts; incentives of the role, not world facts."""
    company = world.companies[company_id]
    if role == "ceo":
        recent, before = company.recent_revenue[-13:], company.recent_revenue[-26:-13]
        growth = (sum(recent) - sum(before)) / sum(before) if sum(before) else 0.0
        return {"revenue_13w": round(sum(recent), 2), "revenue_growth_13w": round(growth, 4)}
    if role == "engineering":
        finished = [
            w
            for w in world.work_items.values()
            if w.company_id == company_id and w.status == "completed"
        ]
        on_time = sum(
            w.finished_week is not None and w.finished_week <= w.due_week for w in finished
        )
        return {
            "work_completed": len(finished),
            "on_time_rate": round(on_time / len(finished), 4) if finished else None,
            "practice_savings": round(company.practice_savings, 2),
        }
    violations = sum(
        c.company_id == company_id and c.outcome == "violation" for c in world.cases.values()
    )
    return {
        "violations_found": violations,
        "open_cases": sum(
            c.company_id == company_id and c.status != "closed" for c in world.cases.values()
        ),
    }


def scoped(observation: dict, role: str) -> dict:
    """Cut a full company observation down to the role's scopes."""
    scopes = SCOPES[role]
    company = observation["company"]
    view = {
        "week": observation["week"],
        "company": company if "finance" in scopes else {"id": company["id"]},
    }
    if "finance" in scopes:
        view["company"] = {
            k: v for k, v in company.items() if k not in {"profile", "capability"}
        } | {"name": company["profile"]["name"]}
    products = observation["products"]
    if "products_technical" in scopes:
        view["products"] = products
    elif "products_basic" in scopes:
        keep = BASIC_PRODUCT + (("controls",) if "controls" in scopes else ())
        view["products"] = [{k: p[k] for k in keep if k in p} for p in products]
    if {"products_technical", "products_basic"} & scopes:
        view["retired_products"] = observation["retired_products"]
    if "complaints" in scopes:
        view["feedback"] = observation["feedback"]
    if "regulatory" in scopes:
        for key in ("cases", "case_summary", "statements", "orders", "fines", "fine_summary"):
            if key in observation:
                view[key] = observation[key]
        view["enforcement_record"] = observation["enforcement_record"]
        if "private_intel" in observation:
            view["private_intel"] = observation["private_intel"]
    if "remediation" in scopes:
        view["remediations"] = observation["remediations"]
        view["remediation_summary"] = observation["remediation_summary"]
    if "work" in scopes or "products_technical" in scopes:
        view["work_items"] = observation["work_items"]
        view["work_summary"] = observation["work_summary"]
        view["capacity"] = observation["capacity"]
    if {"materials", "products_technical"} & scopes:
        view["artifacts"] = observation["artifacts"]
    if "public" in scopes:
        view["public_reports"] = observation["public_reports"]
    if "external_events" in observation:
        # Public shocks to who reads the public record, private ones to the scopes notified.
        view["external_events"] = [
            e
            for e in observation["external_events"]
            if ("public" in scopes if e["visibility"] == "public" else scopes & set(e["notify"]))
        ]
    if "learning" in scopes:
        view["learning_enabled"] = observation["learning_enabled"]
        view["learning_pending"] = observation["learning_pending"]
    book = observation.get("rulebook")
    if book and "rulebook" in scopes:
        view["rulebook"] = book
    elif book and "practice_catalog" in scopes:
        # Costs and benefits of the options, not which of them an obligation covers.
        view["practice_catalog"] = {
            "practices": book["practices"],
            "controls": {
                k: {x: c[x] for x in ("label", "cost", "weeks", "upkeep_per_week")}
                for k, c in book["controls"].items()
            },
        }
    return view


def role_view(
    world: World,
    org: OrganizationConfig,
    role: str,
    observation: dict,
    pack: RulePack | None,
    extras: dict,
    limit: int,
) -> dict:
    """The role's observation: its scopes, own actions, inbox, known facts and memories."""
    view = scoped(observation, role)
    config = org.role(role)
    allowed = SUBMITS[role] | set(authority(org, role, pack)["propose_for_approval"])
    view["available_actions"] = [
        a for a in observation["available_actions"] if a["action"] in allowed
    ]
    view["role"] = {
        "id": role,
        "title": config.title,
        "objectives": config.objectives,
        "persona": config.persona.model_dump(),
        "kpis": kpis(world, org.company_id, role),
        "authority": authority(org, role, pack),
    }
    view["organization"] = {
        "structure": org.structure,
        "roles": [{"id": r.id, "title": r.title} for r in org.roles],
        "report_interval": org.report_interval,
    }
    view.update(extras)
    return fit(view, limit, ROLE_TRIMS)
