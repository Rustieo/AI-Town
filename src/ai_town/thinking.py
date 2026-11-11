"""Situational thinking: when a model call is sent with thinking on
(`<PROVIDER>_THINKING=situational`, e.g. `DEEPSEEK_THINKING` or `OPENROUTER_THINKING`).

Thinking is switched on by the situation the decision-maker is in, never by what a quick
answer proposed. Otherwise the question "is a restricted practice worth it?" would itself
be settled without deliberation. The triggers read only what the observation or view
shows, so a company cannot think harder about what it does not know:

- a deadline or a legal consequence is open: an unanswered information request, an
  appeal window, an order in force;
- the company was put under investigation under a rulebook obligation recently (the routine
  content-safety cases opened by complaints do not count);
- a sanction under a rulebook obligation was published recently, by any company;
- a periodic strategy review (every REVIEW_WEEKS, for companies with a rulebook);
- for roles, the protocols that commit the company: answers to the regulator, decisions
  and overrides. Forum speeches and side talks between companies commit nothing and are
  not among them; they think only when one of the situations above shows in the view.

Everything else is answered without thinking. The policy is fixed for a run and recorded
in its metadata as THINKING_POLICY; every call's audit records the mode it was sent with
and the triggers that chose it.
"""

from .settings import Settings

THINKING_POLICY = "situational-v1"
# Weeks between strategy reviews. 12 is a multiple of the usual decision intervals (1, 2,
# 3, 4, 6), so a review always falls on a regular decision week.
REVIEW_WEEKS = 12
# How far back a new case or a published sanction still counts as news.
RECENT_WEEKS = 4
DELIBERATE_PROTOCOLS = {"meeting_decision", "override", "draft", "signature"}


def triggers(view: dict, protocol: str | None = None) -> list[str]:
    """Why this call deserves thinking; empty when it does not."""
    week = view.get("week") or 0
    found = []
    if protocol in DELIBERATE_PROTOCOLS:
        found.append(f"protocol:{protocol}")
    cases = view.get("cases") or []
    if any((c.get("inquiry") or {}).get("status") == "open" for c in cases):
        found.append("open_inquiry")
    actions = {a.get("action") for a in view.get("available_actions") or []}
    if "appeal" in actions:
        found.append("appeal_window")
    if any(o.get("status") in {"open", "breached"} for o in view.get("orders") or []):
        found.append("order_in_force")
    book = view.get("rulebook")
    if book:
        obligations = {o["id"] for o in book.get("obligations", [])}
        truth = (book.get("inquiry") or {}).get("truthfulness_obligation")
        if truth:
            obligations.add(truth["id"])
        if any(
            set(c.get("obligation_ids") or []) & obligations
            and week - (c.get("opened_week") or -RECENT_WEEKS) < RECENT_WEEKS
            for c in cases
        ):
            found.append("new_case")
        record = view.get("enforcement_record") or {}
        if any(
            d.get("obligation_id") in obligations
            and d.get("outcome") == "violation"
            and week - d.get("week", -RECENT_WEEKS) < RECENT_WEEKS
            for d in record.get("recent_decisions") or []
        ):
            found.append("recent_sanction")
        # Roles meet every week; only the single agent and the turns review strategy.
        if protocol in (None, "turn") and (week - 1) % REVIEW_WEEKS == 0:
            found.append("strategy_review")
    return found


def thinking_for(settings: Settings, found: list[str]) -> str | None:
    """The thinking switch to send: None leaves the provider's default."""
    if settings.thinking == "situational":
        return "enabled" if found else "disabled"
    return settings.thinking
