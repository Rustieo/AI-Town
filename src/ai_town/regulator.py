from .models import Evidence, Regulation

# Starting point as a share of the legal maximum, by severity (synthetic, EDPB-style bands).
SEVERITY_BANDS = {"low": (0.0, 0.1), "medium": (0.1, 0.2), "high": (0.2, 1.0)}


def decide(evidence: list[Evidence], exposure: int, rules: Regulation) -> dict:
    """The regulator uses acquired evidence, never a product's hidden risk.

    The verified incident rate, not the raw count, decides: the same conduct at a larger
    scale produces more incidents but not a different finding.
    """
    verified = sum(e.verified_incidents for e in evidence)
    rate = verified / exposure if exposure else 0.0
    violation = (
        verified >= rules.confirmed_incident_threshold
        and exposure >= rules.min_exposure
        and rate >= rules.violation_rate_threshold
    )
    return {
        "outcome": "violation" if violation else "insufficient_evidence",
        "verified_incidents": verified,
        "exposure": exposure,
        "incident_rate": round(rate, 6),
        "rate_threshold": rules.violation_rate_threshold,
        "evidence_ids": [e.id for e in evidence],
        "rule_version": rules.version,
    }


def annual_turnover(recent_revenue: list[float]) -> float:
    """Trailing 52-week revenue; a younger business is annualized from its first sale."""
    weeks = recent_revenue[-52:]
    while weeks and not weeks[0]:
        weeks = weeks[1:]
    return sum(weeks) * 52 / len(weeks) if weeks else 0.0


def assess_fine(
    rules: Regulation,
    turnover: float,
    market_share: float,
    incident_rate: float,
    prior_violations: int,
) -> dict:
    """Simplified five-step calculation; every step is returned for the audit trail."""
    if rules.fine_model == "fixed":
        return {"model": "fixed", "amount": rules.fine}
    cap = max(rules.fine_cap_fixed, rules.fine_cap_pct * turnover)
    low, high = SEVERITY_BANDS[rules.fine_severity]
    threshold = rules.violation_rate_threshold
    # How far above the threshold the rate is: 10x the threshold or more counts as maximal.
    excess = min(1.0, max(0.0, (incident_rate / threshold - 1) / 9)) if threshold else 1.0
    position = 0.5 * excess + 0.5 * min(1.0, market_share)
    start = cap * (low + (high - low) * position)
    recidivism = min(rules.recidivism_max, 1 + rules.recidivism_step * prior_violations)
    amount = min(cap, start * recidivism)
    return {
        "model": "turnover",
        "turnover": round(turnover, 2),
        "cap": round(cap, 2),
        "severity": rules.fine_severity,
        "position": round(position, 4),
        "start": round(start, 2),
        "factors": {"recidivism": round(recidivism, 2)},
        "amount": round(amount, 2),
    }
