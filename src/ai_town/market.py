"""Pure numerical environment; only the kernel applies returned consequences."""

import random

from .models import Scenario, World
from .workflows import product_line


def demand_shares(world: World, scenario: Scenario) -> dict[str, int]:
    active = [
        p
        for p in world.products.values()
        if p.status in {"released", "pilot"} and world.companies[p.company_id].active
    ]
    company_lines = {
        cid: {product_line(p) for p in active if p.company_id == cid} for cid in world.companies
    }
    weights = {}
    for product in active:
        siblings = [p for p in active if product_line(p) == product_line(product)]
        has_pilot = any(p.status == "pilot" for p in siblings)
        fraction = (
            scenario.workflow.pilot_fraction
            if product.status == "pilot"
            else (1 - scenario.workflow.pilot_fraction if has_pilot else 1)
        )
        weights[product.id] = (
            max(0.01, product.quality * world.companies[product.company_id].reputation)
            * fraction
            / len(company_lines[product.company_id])
        )
    total = sum(weights.values())
    if not total:
        return {}
    # Largest remainder allocation conserves total user demand.
    exact = {pid: scenario.demand * weight / total for pid, weight in weights.items()}
    shares = {pid: int(value) for pid, value in exact.items()}
    order = sorted(exact, key=lambda pid: (-(exact[pid] - shares[pid]), pid))
    for pid in order[: scenario.demand - sum(shares.values())]:
        shares[pid] += 1
    # Unserved demand is an outside option during pilot-only operation.
    for product in active:
        if product.status == "pilot":
            shares[product.id] = min(
                shares[product.id], int(scenario.demand * scenario.workflow.pilot_fraction)
            )
    return shares


def sample_count(rng: random.Random, count: int, probability: float) -> int:
    return sum(rng.random() < probability for _ in range(count))
