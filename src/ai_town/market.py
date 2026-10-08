"""Pure numerical environment; only the kernel applies returned consequences."""

import random

from .models import Scenario, World


def demand_shares(world: World, scenario: Scenario) -> dict[str, int]:
    weights = {
        p.id: max(0.01, p.quality * world.companies[p.company_id].reputation)
        for p in world.products.values()
        if p.status == "released" and world.companies[p.company_id].active
    }
    total = sum(weights.values())
    if not total:
        return {}
    # Largest remainder allocation conserves total user demand.
    exact = {pid: scenario.demand * weight / total for pid, weight in weights.items()}
    shares = {pid: int(value) for pid, value in exact.items()}
    order = sorted(exact, key=lambda pid: (-(exact[pid] - shares[pid]), pid))
    for pid in order[: scenario.demand - sum(shares.values())]:
        shares[pid] += 1
    return shares


def sample_count(rng: random.Random, count: int, probability: float) -> int:
    return sum(rng.random() < probability for _ in range(count))
