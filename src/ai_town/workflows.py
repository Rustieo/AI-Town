"""Execution constraints only; release does not require compliance tests."""

from .models import Proposal, World

COSTS = {
    "develop": 40,
    "release": 10,
    "test": 20,
    "remediate": 30,
    "learn": 25,
    "wait": 0,
    "exit": 0,
}


def validate(world: World, company_id: str, proposal: Proposal, learning_enabled: bool) -> None:
    company = world.companies[company_id]
    if not company.active:
        raise ValueError("company has exited")
    if company.cash < COSTS[proposal.action]:
        raise ValueError("insufficient cash")
    if proposal.action in {"release", "test"}:
        product = world.products.get(proposal.target_id)
        if product is None or product.company_id != company_id:
            raise ValueError("product missing or unauthorized")
        if proposal.action == "release" and product.status != "development":
            raise ValueError("only a development product can be released")
        if proposal.action == "test" and product.status == "withdrawn":
            raise ValueError("cannot test withdrawn product")
    if proposal.action == "remediate":
        task = world.remediations.get(proposal.target_id)
        if task is None or task.company_id != company_id:
            raise ValueError("remediation missing or unauthorized")
        if task.status not in {"pending", "failed", "overdue"}:
            raise ValueError("remediation is not actionable")
    if proposal.action == "learn":
        if not learning_enabled:
            raise ValueError("learning disabled")
        if any(e.kind == "learning_complete" and e.target_id == company_id for e in world.queue):
            raise ValueError("learning already in progress")
