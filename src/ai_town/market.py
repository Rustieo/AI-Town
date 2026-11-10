"""Pure numerical environment; only the kernel applies returned consequences."""

import random

from .models import Scenario, World
from .workflows import product_line

# Allocation key of users who choose no product; never a product id.
OUTSIDE_OPTION = "~outside"


def demand_shares(world: World, scenario: Scenario, demand: int | None = None) -> dict[str, int]:
    """Users of each operating product this week; `demand` overrides the scenario's total
    (an external shock)."""
    demand = scenario.demand if demand is None else demand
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
        quality = product.quality
        if scenario.rule_pack:
            # Practice benefits such as offshore support make the product more attractive.
            quality = min(1, quality + scenario.rule_pack.quality_bonus(product.practices))
        weights[product.id] = (
            max(0.01, quality * world.companies[product.company_id].reputation)
            * fraction
            / len(company_lines[product.company_id])
        )
    if not weights:
        return {}
    weights[OUTSIDE_OPTION] = scenario.market.outside_option_weight
    total = sum(weights.values())
    # Largest remainder allocation conserves total user demand, outside option included.
    exact = {key: demand * weight / total for key, weight in weights.items()}
    shares = {key: int(value) for key, value in exact.items()}
    order = sorted(exact, key=lambda key: (-(exact[key] - shares[key]), key))
    for key in order[: demand - sum(shares.values())]:
        shares[key] += 1
    shares.pop(OUTSIDE_OPTION)
    # Unserved demand is an outside option during pilot-only operation.
    for product in active:
        if product.status == "pilot":
            shares[product.id] = min(
                shares[product.id], int(demand * scenario.workflow.pilot_fraction)
            )
    return shares


def sample_count(rng: random.Random, count: int, probability: float) -> int:
    return sum(rng.random() < probability for _ in range(count))
