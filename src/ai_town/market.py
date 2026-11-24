"""Pure numerical environment; only the kernel applies returned consequences."""

import random

from .models import Scenario, World
from .workflows import product_line

# Allocation key of users who choose no product; never a product id.
OUTSIDE_OPTION = "~outside"


def unit_revenue(product, scenario: Scenario) -> float:
    """Higher-value tasks monetize native product quality, not regulatory status or memory.

    The synthetic premium is capped by quality <= 1: default maximum +30%. At the first
    +0.16 upgrade, all three symmetric firms recover 120 each in about 26 operating weeks,
    rather than 100 weeks of merely reallocating a fixed revenue pool. This is an assumed
    value-per-task schedule, not a price-choice model or empirically estimated demand curve.
    """
    premium = 0
    if scenario.product_evolution.enabled:
        premium = scenario.product_evolution.quality_revenue_premium * max(0, product.quality - 0.5)
    return scenario.market.revenue_per_use * (1 + premium)


def demand_shares(world: World, scenario: Scenario, demand: int | None = None) -> dict[str, int]:
    """Users of each operating product this week; `demand` overrides the scenario's total
    (an external shock)."""
    demand = scenario.demand if demand is None else demand
    if world.real_agent is not None:
        return resident_market(world, scenario, demand)[0]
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
    shares = apportion(demand, weights)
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


def apportion(demand, weights):
    total = sum(weights.values())
    # Largest remainder allocation conserves total user demand, outside option included.
    exact = {key: demand * weight / total for key, weight in weights.items()}
    shares = {key: int(value) for key, value in exact.items()}
    order = sorted(exact, key=lambda key: (-(exact[key] - shares[key]), key))
    for key in order[: demand - sum(shares.values())]:
        shares[key] += 1
    return shares


TIER_MULTIPLIERS = {"low": 0.6, "medium": 1.0, "high": 1.6}


def resident_market(world, scenario, demand):
    """Allocate integer demand twice: first to the sampled population, then within each segment."""
    from .real_agent import workspace_pack

    state = world.real_agent
    segments = {
        r.resident_id: r.segment_weight
        for r in workspace_pack().residents
        if r.resident_id in state.resident_ids
    }
    population = apportion(demand, segments)
    uses = {
        p.id: 0
        for p in world.products.values()
        if p.status in {"released", "pilot"} and world.companies[p.company_id].active
    }
    revenue = dict.fromkeys(uses, 0.0)
    # A pilot can reach at most its sampled population and its town-wide quota.
    pilot_slots = {}
    cap = int(demand * scenario.workflow.pilot_fraction)
    for pid, audience in state.pilot_audiences.items():
        sampled = {rid: population[rid] for rid in audience}
        total = sum(sampled.values())
        pilot_slots[pid] = apportion(cap, sampled) if total > cap else sampled

    for row in state.last_eval:
        if row.chosen_product_id is None:
            continue
        rid = row.resident_id
        segment = population[rid]
        offers = {
            pid: utility
            for pid, utility in row.utility_by_product.items()
            if pid in uses and utility > 0
        }
        # Only sampled customers can try a pilot. The rest can still buy a released offer.
        reach = {
            pid: pilot_slots.get(pid, {}).get(rid, 0)
            if world.products[pid].status == "pilot"
            else segment
            for pid in offers
        }
        start = 0
        for end in sorted(set(reach.values()) - {0}):
            # One company's best eligible offer competes for this slice of the segment.
            best = {}
            for pid, utility in offers.items():
                cid = world.products[pid].company_id
                if reach[pid] >= end and (cid not in best or utility > offers[best[cid]]):
                    best[cid] = pid
            weights = {
                pid: offers[pid] * world.companies[cid].reputation for cid, pid in best.items()
            }
            weights[OUTSIDE_OPTION] = scenario.market.outside_option_weight
            if sum(weights.values()):
                allocation = apportion(end - start, weights)
                for pid in best.values():
                    # V3 replay snapshots recorded only the winning tier for the segment.
                    tier = row.value_tiers[pid] if row.value_tiers else row.value_tier
                    n = allocation[pid]
                    uses[pid] += n
                    revenue[pid] += n * scenario.market.revenue_per_use * TIER_MULTIPLIERS[tier]
            start = end
    return uses, revenue


def company_experience(world, company_id):
    """Only encounters and transactions at the company's own products enter its projection."""
    state = world.real_agent
    products = {
        pid: []
        for pid in state.performance
        if world.products[pid].company_id == company_id
        and world.products[pid].status in {"pilot", "released"}
        and world.companies[company_id].active
    }
    trials = []
    for row in state.last_eval:
        for pid, rework in row.needed_revision.items():
            if pid in products:
                encounter = (rework, row.value_tier if pid == row.chosen_product_id else None)
                products[pid].append(encounter)
                trials.append(encounter)

    def summarize(encounters, arpu):
        n = len(encounters)
        return {
            "trials": n,
            "adoption_rate": sum(tier is not None for _, tier in encounters) / n if n else None,
            "first_turn_rework_rate": sum(rework for rework, _ in encounters) / n if n else None,
            "value_tier_counts": {
                tier: sum(t == tier for _, t in encounters) for tier in TIER_MULTIPLIERS
            },
            "revenue_per_use": arpu,
        }

    units = sum(
        state.performance[pid].last_week_uses
        for pid in state.last_unit_revenue
        if world.products[pid].company_id == company_id
    )
    revenues = world.companies[company_id].recent_revenue
    return {
        "experience": {
            pid: summarize(rows, state.last_unit_revenue.get(pid)) for pid, rows in products.items()
        },
        "company_experience": summarize(trials, revenues[-1] / units if units else None),
    }
