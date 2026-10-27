"""Pure compliance rules. The kernel applies them to facts, the regulator to evidence."""

from .models import Obligation


def breach_cause(
    obligation: Obligation, practices: dict[str, str], controls: list[str], draws: dict[str, bool]
) -> str | None:
    """Why this conduct breaches the obligation under this run's draws, or None."""
    rule = obligation.breach_rule
    option = practices.get(rule.dimension)
    if option not in rule.options or not draws.get(
        f"interpretation:{obligation.id}:{option}", True
    ):
        return None
    listed = [c for c in controls if c in rule.unless_controls]
    if any(draws.get(f"acceptance:{c}", False) for c in listed):
        return None
    # A control is in place but the regulator would not accept it as sufficient.
    return "control_not_accepted" if listed else "practice"
