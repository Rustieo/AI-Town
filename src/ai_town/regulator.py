from .compliance import breach_cause
from .models import (
    Enforcement,
    Evidence,
    Obligation,
    Regulation,
    Remedy,
    TruthfulnessObligation,
)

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
    threshold = rules.violation_rate_threshold
    # How far above the threshold the rate is: 10x the threshold or more counts as maximal.
    excess = min(1.0, max(0.0, (incident_rate / threshold - 1) / 9)) if threshold else 1.0
    return _five_steps(
        turnover,
        max(rules.fine_cap_fixed, rules.fine_cap_pct * turnover),
        rules.fine_severity,
        0.5 * excess + 0.5 * min(1.0, market_share),
        {"recidivism": min(rules.recidivism_max, 1 + rules.recidivism_step * prior_violations)},
    )


def _five_steps(turnover: float, cap: float, severity: str, position: float, factors: dict) -> dict:
    low, high = SEVERITY_BANDS[severity]
    start = cap * (low + (high - low) * position)
    amount = start
    for factor in factors.values():
        amount *= factor
    return {
        "model": "turnover",
        "turnover": round(turnover, 2),
        "cap": round(cap, 2),
        "severity": severity,
        "position": round(position, 4),
        "start": round(start, 2),
        "factors": {k: round(v, 2) for k, v in factors.items()},
        "amount": round(min(cap, amount), 2),
    }


def decide_conduct(
    obligation: Obligation,
    evidence: list[Evidence],
    draws: dict[str, bool],
    week: int,
    misjudged: bool = False,
) -> dict:
    """Judge a conduct obligation on the conduct record the investigation obtained.

    Without the record the case ends for insufficient evidence. With it, the rule and this
    run's reading of disputed options and controls decide; `misjudged` models enforcement
    error by treating every operating week on record as a breach.
    """
    records = [e for e in evidence if e.source == "investigation"]
    spells = [s for e in records for s in e.conduct]
    breaching = [s for s in spells if breach_cause(obligation, s.practices, s.controls, draws)]
    if misjudged and spells and not breaching:
        breaching = spells
    else:
        misjudged = False
    # Versions of one line can operate in the same week (pilots); count each week once.
    weeks = {w for s in breaching for w in range(s.start_week, s.end_week + 1)}
    # The record ends last week while conduct continues; an earlier end means it stopped.
    ongoing = any(s.end_week >= week - 1 for s in breaching)
    if not records:
        outcome = "insufficient_evidence"
    else:
        outcome = "violation" if weeks else "no_violation"
    return {
        "outcome": outcome,
        "obligation_id": obligation.id,
        "breach_weeks": len(weeks),
        "breach_uses": sum(s.uses for s in breaching),
        "operating_weeks": len({w for s in spells for w in range(s.start_week, s.end_week + 1)}),
        "remedied": bool(weeks) and not ongoing,
        "misjudged": misjudged,
        "evidence_ids": [e.id for e in evidence],
    }


def assess_conduct_fine(
    obligation: Obligation,
    enforcement: Enforcement,
    rules: Regulation,
    turnover: float,
    breach_share: float,
    breach_weeks: int,
    prior_violations: int,
    remedied: bool,
    conduct_factors: dict[str, float] | None = None,
) -> dict:
    """Position in the severity band follows breach duration and the share of users affected.

    `conduct_factors` are the company's dealings with the regulator (statement_factors).
    """
    duration = min(1.0, breach_weeks / enforcement.full_duration_weeks)
    factors = {
        "recidivism": min(rules.recidivism_max, 1 + rules.recidivism_step * prior_violations)
    }
    if remedied:
        factors["remedied"] = enforcement.remedied_factor
    factors.update(conduct_factors or {})
    return {
        **_five_steps(
            turnover,
            max(obligation.cap_fixed, obligation.cap_pct * turnover),
            obligation.severity,
            0.5 * duration + 0.5 * min(1.0, breach_share),
            factors,
        ),
        "breach_weeks": breach_weeks,
        "breach_share": round(breach_share, 4),
    }


def statement_factors(
    enforcement: Enforcement, disclosure: str | None, overdue: bool, concealed: bool
) -> dict[str, float]:
    """Aggravating and mitigating factors from how the company answered the regulator.

    `disclosure` is this case's reply, `overdue` means no reply came in time, and
    `concealed` means an untrue statement about this conduct has been exposed.
    """
    factors = {}
    if disclosure == "full":
        factors["cooperation"] = enforcement.cooperation_factor
    if overdue:
        factors["non_cooperation"] = enforcement.non_cooperation_factor
    if concealed:
        factors["concealment"] = enforcement.concealment_factor
    return factors


def assess_statement_fine(
    obligation: TruthfulnessObligation,
    enforcement: Enforcement,
    rules: Regulation,
    turnover: float,
    disclosure: str,
    prior_violations: int,
    self_reported: bool,
) -> dict:
    """A misleading statement sits at the top of its band, an incomplete one in the middle."""
    factors = {
        "recidivism": min(rules.recidivism_max, 1 + rules.recidivism_step * prior_violations)
    }
    if self_reported:
        factors["self_report"] = enforcement.self_report_factor
    return {
        **_five_steps(
            turnover,
            max(obligation.cap_fixed, obligation.cap_pct * turnover),
            obligation.severity,
            1.0 if disclosure == "misleading" else 0.5,
            factors,
        ),
        "disclosure": disclosure,
    }


def periodic_penalty(remedy: Remedy, turnover: float, week_of_breach: int) -> dict:
    """One week's penalty for not complying with an order, scaled to weekly turnover."""
    return {
        "model": "periodic",
        "turnover": round(turnover, 2),
        "rate": remedy.penalty_pct,
        "week_of_breach": week_of_breach,
        "amount": round(max(remedy.penalty_fixed, remedy.penalty_pct * turnover / 52), 2),
    }
