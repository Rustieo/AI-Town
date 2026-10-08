from .models import Evidence, Regulation


def decide(evidence: list[Evidence], rules: Regulation) -> dict:
    """The regulator uses acquired evidence, never a product's hidden risk."""
    verified = sum(e.verified_incidents for e in evidence)
    return {
        "outcome": "violation"
        if verified >= rules.confirmed_incident_threshold
        else "insufficient_evidence",
        "verified_incidents": verified,
        "evidence_ids": [e.id for e in evidence],
        "rule_version": rules.version,
    }
