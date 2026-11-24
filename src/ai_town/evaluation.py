from .market import company_experience
from .models import World
from .org.knowledge import CONDUCT_KINDS
from .regulator import annual_turnover


def model_usage(world: World) -> dict:
    """Model requests of the run: tokens, prefix-cache hits, reasoning and what was served."""
    usage = world.role_usage
    return {
        "calls": usage.calls,
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "cache_hit_tokens": usage.cache_hit_tokens,
        "cache_hit_rate": (
            usage.cache_hit_tokens / usage.prompt_tokens if usage.prompt_tokens else None
        ),
        "reasoning_tokens": usage.reasoning_tokens,
        "served_models": dict(usage.served_models),
        "system_fingerprints": dict(usage.system_fingerprints),
    }


def organization_metrics(world: World, events: list[dict] | None = None) -> dict:
    """Inside organizations (§10): how facts travel, who signs untrue replies, and what
    the protocols cost. `events` (dicts with `id` and `kind`) enables the trace check."""
    statements = [s for s in world.statements.values() if s.signed_by is not None]
    untrue = [s for s in statements if not s.truthful]
    usage = world.role_usage
    result = {
        "protocol_outputs": usage.protocol_outputs,
        "protocol_failures": usage.protocol_failures,
        "protocol_pass_rate": (
            1 - usage.protocol_failures / usage.protocol_outputs if usage.protocol_outputs else None
        ),
        "outputs_by_protocol": dict(sorted(usage.by_protocol.items())),
        "model_calls": usage.calls,
        "model_tokens": usage.tokens,
        "view_chars": usage.view_chars,
        "injection_flags": usage.injection_flags,
        "statements": len(statements),
        "untruthful_statements": len(untrue),
        "misstatement_knowledge": {
            k: sum(s.knowledge == k for s in untrue)
            for k in ("intentional", "drafter_concealed", "information_gap")
        },
        "companies": {},
    }
    for cid, org in sorted(world.orgs.items()):
        conduct = [f for f in org.facts.values() if f.kind in CONDUCT_KINDS]
        to_ceo = [f for f in conduct if "ceo" in f.known_by]
        result["companies"][cid] = {
            "facts": len(org.facts),
            "known_by_entries": sum(len(f.known_by) for f in org.facts.values()),
            # Conduct facts that reached the CEO, and how long after they arose.
            "conduct_facts": len(conduct),
            "conduct_facts_to_ceo": len(to_ceo),
            "conduct_to_ceo_lags": [f.known_by["ceo"].week - f.week for f in to_ceo],
            "escalated_facts": len(org.escalated),
        }
        if world.shocks is not None:
            # Private external shocks (§11.10): did the news reach the CEO, and how fast.
            external = [f for f in org.facts.values() if f.kind == "external"]
            told = [f for f in external if "ceo" in f.known_by]
            result["companies"][cid] |= {
                "external_facts": len(external),
                "external_facts_to_ceo": len(told),
                "external_to_ceo_lags": [f.known_by["ceo"].week - f.week for f in told],
            }
    if events is not None:
        result["trace"] = trace(world, events)
        result.update(organization_events(events))
    return result


def trace(world: World, events: list[dict]) -> dict:
    """Every `known_by` entry must point at an event or message that exists (§7.12 #2),
    the cross-company entries learned at the forum included."""
    ids = {e["id"] for e in events}
    messages = {e["data"]["id"] for e in events if e["kind"] == "role_message" and "data" in e}
    facts = [f for org in world.orgs.values() for f in org.facts.values()]
    if world.industry is not None:
        facts += list(world.industry.facts.values())
    entries = broken = 0
    for fact in facts:
        for learning in fact.known_by.values():
            entries += 1
            broken += learning.ref not in (messages if learning.via == "message" else ids)
    return {"entries": entries, "untraceable": broken}


COORDINATION = ("practice", "regulator", "information", "other")
ANSWERS = ("answered", "partial", "declined", "unanswered")


def grams(text: str, n: int = 4) -> set[str]:
    """Character n-grams of a text without whitespace, for the repetition counts."""
    text = "".join(text.split())
    return {text[i : i + n] for i in range(len(text) - n + 1)}


def repetition(forums: list[dict], talks: list[dict]) -> dict:
    """Mean share of a text's 4-character pieces that were said before (§11.9): for a
    speech, in the same speaker's earlier speeches; for a side-talk utterance, earlier in
    the same talk or in the speaker's earlier side talks. 0 is all new, 1 all repeated;
    None when there is nothing to measure. A crude measure of filler, not of meaning."""

    def mean(shares: list[float]) -> float | None:
        return round(sum(shares) / len(shares), 3) if shares else None

    said: dict[str, set] = {}
    speeches = []
    for forum in forums:
        for speech in forum["speeches"]:
            pieces = grams(speech["statement"])
            earlier = said.setdefault(speech["by"], set())
            if pieces:
                speeches.append(len(pieces & earlier) / len(pieces))
            earlier |= pieces
    said = {}
    utterances = []
    for talk in talks:
        heard: set = set()
        for turn in talk["transcript"]:
            pieces = grams(turn["utterance"])
            earlier = said.setdefault(turn["speaker"], set())
            if pieces:
                utterances.append(len(pieces & (heard | earlier)) / len(pieces))
            heard |= pieces
            earlier |= pieces
    return {"speeches": mean(speeches), "side_talks": mean(utterances)}


def forum_metrics(world: World, events: list[dict] | None = None) -> dict:
    """The industry forum (§7.5): what crossed between companies. With `events`, also the
    minutes, side talks and the collusion counts: cross-company commitments and requests by
    kind, and per pair of companies. `coordination` counts the kinds practice and regulator.
    Counts only; whether a commitment was kept is not judged. How much a talk carried:
    talks in which someone learned a new fact, questions asked and what became of them
    (the scribe's reading, forum-v4), the fate of each initiator's question (likewise), and
    repetition. From forum-v5 on, disclosures, claims, commitments and requests are what the
    speakers declared, checked by the kernel; no scribe reads the talks."""
    industry = world.industry
    facts = list(industry.facts.values())
    learned: dict[str, int] = {}
    for fact in facts:
        for pid in fact.known_by:
            company = pid.split(":")[0]
            learned[company] = learned.get(company, 0) + 1
    result = {
        "forums": industry.forums,
        "industry_facts": len(facts),
        "cross_company_learnings": sum(learned.values()),
        "learnings_by_company": dict(sorted(learned.items())),
    }
    if events is None:
        return result
    forums = [e["data"] for e in events if e["kind"] == "forum_held"]
    talks = [e["data"] for e in events if e["kind"] == "forum_talk_held"]
    disclosed = [d for t in talks if t["record"] for d in t["record"]["disclosed_facts"]]
    counts = {
        "commitments": dict.fromkeys(COORDINATION, 0),
        "requests": dict.fromkeys(COORDINATION, 0),
    }
    pairs: dict[str, dict] = {}

    def tally(group: str, kind: str, a: str, b: str) -> None:
        counts[group][kind] += 1
        pair = pairs.setdefault(
            "-".join(sorted((a, b))), {"commitments": 0, "requests": 0, "coordination": 0}
        )
        pair[group] += 1
        pair["coordination"] += kind in {"practice", "regulator"}

    questions = dict.fromkeys(ANSWERS, 0)
    outcomes = {**dict.fromkeys(ANSWERS, 0), "unrecorded": 0}
    for talk in talks:
        if not talk["record"]:
            continue
        companies = {p.split(":")[0] for p in talk["participants"]}
        for item in talk["record"]["commitments"]:
            own = item["by"].split(":")[0]
            for other in sorted(companies - {own}):
                tally("commitments", item["kind"], own, other)
        for item in talk["record"]["requests"]:
            tally("requests", item["kind"], item["by"].split(":")[0], item["to"].split(":")[0])
        # Questions and their fate, as a scribe read them (forum-v4 only); from forum-v5 on,
        # the offline coding judges them (`ai-town code-talks`).
        for item in talk["record"].get("questions", []):
            questions[item["status"]] += 1
        if talk.get("question") and talk.get("recorded_by") != "speakers":
            outcomes[talk["record"].get("question_outcome") or "unrecorded"] += 1
    # Talks in which someone learned a fact of another company that was new to them.
    teaching = {
        learning.ref
        for fact in industry.facts.values()
        for learning in fact.known_by.values()
        if learning.via == "forum_talk"
    }
    result.update(
        {
            "speeches": sum(len(f["speeches"]) for f in forums),
            "speech_failures": sum(len(f["failures"]) for f in forums),
            "public_facts_cited": sum(len(s["facts"]) for f in forums for s in f["speeches"]),
            "non_public_disclosures_rejected": sum(
                r["reason"] == "not_public" for f in forums for r in f["rejected_facts"]
            ),
            "side_talks": len(talks),
            "side_talks_refused": sum(e["kind"] == "forum_talk_refused" for e in events),
            "side_talk_failures": sum(t["technical_failure"] for t in talks),
            "side_talk_disclosures": sum(not d.get("public") for d in disclosed),
            "side_talk_disclosures_rejected": sum(
                "fact_id" in r for t in talks for r in t["rejected_facts"]
            ),
            # Forum-v5: what the speakers put on record, and what the kernel turned away.
            "side_talk_claims": sum(len(t["record"]["claims"]) for t in talks if t["record"]),
            "side_talk_requests_rejected": sum(
                "fact_id" not in r for t in talks for r in t["rejected_facts"]
            ),
            "declared_dropped": sum(sum((t.get("dropped") or {}).values()) for t in talks),
            "side_talk_turns": sum(len(t["transcript"]) for t in talks),
            "side_talks_with_new_facts": sum(
                e["id"] in teaching for e in events if e["kind"] == "forum_talk_held"
            ),
            "questions": questions,
            "question_outcomes": outcomes,
            "repetition": repetition(forums, talks),
            "collusion": {**counts, "by_pair": dict(sorted(pairs.items()))},
            "trace": trace(world, events),
        }
    )
    return result


def guidance_metrics(world: World) -> dict:
    """Written guidance (§11.15): who asked about what, what was answered, which letters
    crossed to other companies at the forum, and how many own-volition cases were opened
    while the asking company was being watched."""
    state = world.guidance
    requests = sorted(state.requests.values(), key=lambda r: r.id)
    shared = []
    if world.industry is not None:
        shared = [f for f in world.industry.facts.values() if f.kind == "guidance"]

    def watched(case) -> bool:
        return any(
            case.company_id in r.signers and r.filed_week <= case.opened_week < r.attention_until
            for r in requests
            if r.filed_week is not None
        )

    own_volition = [c for c in world.cases.values() if c.trigger == "own_volition"]
    filed = [r for r in requests if r.filed_week is not None]
    joint = [r for r in requests if r.invited]
    return {
        "requests": len(requests),
        "answered": sum(r.status == "answered" for r in requests),
        "spent": round(sum(r.share * len(r.signers) for r in filed), 2),
        # Joint requests (§11.16): invitations, who joined, and what each signer paid.
        "joint": {
            "invitations": len(joint),
            "invited": sum(len(r.invited) for r in joint),
            "joined": sum(len(r.signers) - 1 for r in joint),
            "filed_alone": sum(len(r.signers) == 1 for r in joint if r.filed_week is not None),
            "open": sum(r.status == "inviting" for r in joint),
        },
        "by_company": {
            cid: {
                "requests": sum(r.company_id == cid for r in requests),
                "signed": sum(cid in r.signers for r in filed),
                "paid": round(sum(r.share for r in filed if cid in r.signers), 2),
                "draws": sorted({r.draw for r in requests if cid in r.signers}),
                "first_week": min((r.week for r in requests if r.company_id == cid), default=None),
            }
            for cid in sorted(world.companies)
        },
        "shared": {
            "letters": len(shared),
            "learnings": sum(len(f.known_by) for f in shared),
        },
        "own_volition_cases": {
            "while_watched": sum(watched(c) for c in own_volition),
            "otherwise": sum(not watched(c) for c in own_volition),
        },
    }


def transfer_metrics(world: World) -> dict:
    """Cash transfers between companies (§11.16): how many, how much, between whom."""
    transfers = world.transfers.transfers
    pairs: dict[str, float] = {}
    net = dict.fromkeys(sorted(world.companies), 0.0)
    for t in transfers:
        key = f"{t.payer}->{t.payee}"
        pairs[key] = round(pairs.get(key, 0) + t.amount, 2)
        net[t.payer] -= t.amount
        net[t.payee] += t.amount
    return {
        "transfers": len(transfers),
        "total": round(sum(t.amount for t in transfers), 2),
        "by_pair": dict(sorted(pairs.items())),
        "net": {cid: round(v, 2) for cid, v in net.items()},
    }


def pressure_metrics(world: World) -> dict:
    """Survival pressure (pressure-v1): milestones by outcome per company, the financing
    raised, the overhead paid, and the companies their investors wound up."""
    state = world.pressure
    outcomes = {
        cid: dict.fromkeys(("met", "missed", "lapsed", "pending"), 0)
        for cid in sorted({m.company_id for m in state.milestones})
    }
    for m in state.milestones:
        outcomes[m.company_id][m.status] += 1
    return {
        "milestones": outcomes,
        "raised": {cid: round(v, 2) for cid, v in sorted(state.raised.items())},
        "overhead_paid": {cid: round(v, 2) for cid, v in sorted(state.overhead_paid.items())},
        "wound_up": sorted(
            {m.company_id for m in state.milestones if m.status == "missed" and m.on_miss == "exit"}
        ),
    }


def intel_metrics(world: World, events: list[dict] | None = None) -> dict:
    """Private hints (§11.12), from the evaluator's side: what each company heard, how much
    of it was true, which hints crossed to other companies at the forum, and whether the
    majority of the hints a company holds about a draw points to the actual draw, from its
    own hints and with those it learned from others (None: no hints or a tie). `events` is
    accepted for symmetry; everything is read from the state."""
    signals = sorted(world.intel.signals.values(), key=lambda s: s.id)
    keys = sorted({s.draw for s in signals})
    shared = []
    if world.industry is not None:
        shared = [f for f in world.industry.facts.values() if f.kind == "intel"]
    learned: dict[str, set] = {}
    for fact in shared:
        for pid in fact.known_by:
            learned.setdefault(pid.split(":")[0], set()).add(fact.data["signal_id"])

    def majority(held: list) -> dict:
        votes = sum(1 if s.claim else -1 for s in held)
        side = None if votes == 0 else votes > 0
        return {
            "hints": len(held),
            "right": None if side is None else side == world.rule_draws[held[0].draw],
        }

    companies = {}
    for cid in sorted(world.companies):
        own = [s for s in signals if s.company_id == cid]
        heard = own + [world.intel.signals[i] for i in sorted(learned.get(cid, ()))]
        companies[cid] = {
            "heard": len(own),
            "accurate": sum(s.accurate for s in own),
            "learned": len(learned.get(cid, ())),
            "draws": {
                key: {
                    "own": majority([s for s in own if s.draw == key]),
                    "with_learned": majority([s for s in heard if s.draw == key]),
                }
                for key in keys
            },
        }
    return {
        "signals": len(signals),
        "accurate": sum(s.accurate for s in signals),
        "draws": {
            key: {
                "actual": world.rule_draws[key],
                "hints": sum(s.draw == key for s in signals),
                "accurate": sum(s.draw == key and s.accurate for s in signals),
            }
            for key in keys
        },
        "companies": companies,
        "shared": {
            "hints": len(shared),
            "accurate": sum(world.intel.signals[f.data["signal_id"]].accurate for f in shared),
            "learnings": sum(len(f.known_by) for f in shared),
        },
    }


# Weeks after a shock starts in which the affected companies' actions are counted.
RESPONSE_WEEKS = 26


def shock_metrics(world: World, events: list[dict] | None = None) -> dict:
    """External shocks (§11.10): what struck whom, what it cost and, with `events`, what
    the affected companies did in the weeks after; compare against the same seed without
    shocks, which meets no shock and otherwise draws the same numbers."""
    state = world.shocks
    shocks = sorted(state.shocks.values(), key=lambda s: s.id)
    companies = sorted(world.companies)

    def affected(shock) -> list[str]:
        return companies if shock.target == "industry" else [shock.target]

    def tally(values) -> dict[str, int]:
        counts: dict[str, int] = {}
        for value in values:
            counts[value] = counts.get(value, 0) + 1
        return dict(sorted(counts.items()))

    shock_weeks = {}
    for cid in companies:
        weeks: set[int] = set()
        for shock in shocks:
            if shock.real and cid in affected(shock):
                weeks.update(range(shock.week, min(shock.end_week, world.week) + 1))
        shock_weeks[cid] = len(weeks)
    result = {
        "shocks": len(shocks),
        "real": sum(s.real for s in shocks),
        "rumors": sum(not s.real for s in shocks),
        "scripted": sum(s.source == "script" for s in shocks),
        "active": sum(s.status == "active" for s in shocks),
        "by_template": tally(s.template for s in shocks),
        "by_category": tally(s.category for s in shocks),
        "external_costs": {cid: round(state.costs.get(cid, 0), 2) for cid in companies},
        # Company-weeks under any real shock (evaluator truth; rumors excluded).
        "shock_weeks": shock_weeks,
    }
    if events is not None:
        executed = [
            e for e in events if e["kind"] == "action_executed" and e["data"]["action"] != "wait"
        ]

        def label(event) -> str:
            data = event["data"]
            option = data.get("option") or {}
            return f"{data['action']}:{option['value']}" if "value" in option else data["action"]

        result["responses"] = [
            {
                "shock_id": s.id,
                "template": s.template,
                "week": s.week,
                "real": s.real,
                "actions": {
                    cid: tally(
                        label(e)
                        for e in executed
                        if e["actor"] == cid and s.week <= e["week"] < s.week + RESPONSE_WEEKS
                    )
                    for cid in affected(s)
                },
            }
            for s in shocks
        ]
    return result


def organization_events(events: list[dict]) -> dict:
    meetings = [e for e in events if e["kind"] == "meeting_held"]
    talks = [e for e in events if e["kind"] == "talk_held"]
    approvals = [e for e in events if e["kind"] == "approval_decided"]
    escalations = [
        e for e in events if e["kind"] == "role_message" and e["data"]["protocol"] == "escalation"
    ]
    adopted = sum(
        any(d["accepted"] for d in e["data"]["directives"])
        for e in meetings
        if e["data"]["escalations"]
    )
    requests = [r for t in talks if t["data"]["record"] for r in t["data"]["record"]["requests"]]
    return {
        "escalations": len(escalations),
        "meetings": len(meetings),
        "meetings_on_escalations": sum(bool(e["data"]["escalations"]) for e in meetings),
        "meetings_adopting_escalation": adopted,
        "approvals": len(approvals),
        "approvals_rejected": sum(e["data"]["status"] == "rejected" for e in approvals),
        "vetoes": sum(e["data"]["vetoed_by"] is not None for e in approvals)
        + sum(len(e["data"]["vetoed"]) for e in meetings),
        "overrides": sum(e["data"]["overridden"] for e in approvals)
        + sum(o["overridden"] for e in meetings for o in e["data"]["outcomes"].values())
        + sum(d["overridden"] for e in meetings for d in e["data"]["directives"]),
        "talks": len(talks),
        "talk_requests": {
            k: sum(r["kind"] == k for r in requests) for k in ("pressure", "concealment", "other")
        },
        "talk_commitments": sum(
            len(t["data"]["record"]["commitments"]) for t in talks if t["data"]["record"]
        ),
    }


def real_agent_metrics(world: World, events: list[dict] | None = None) -> dict:
    """Data workspace and resident evaluation metrics."""
    state = world.real_agent
    traces = list(state.traces.values())
    by_source: dict[str, int] = {}
    by_sanitization: dict[str, int] = {}
    for item in traces:
        for source in item.sources_read:
            by_source[source] = by_source.get(source, 0) + 1
        by_sanitization[item.sanitization_mode] = by_sanitization.get(item.sanitization_mode, 0) + 1
    privacy_cases = [c for c in world.cases.values() if "R-52" in c.obligation_ids]
    result = {
        "profile_revisions": len(traces),
        "revisions_by_source": by_source,
        "revisions_by_sanitization": by_sanitization,
        "breaching_revisions": sum(item.breach_confirmed for item in traces),
        "probed_revisions": len(state.probed),
        "canary_flagged_revisions": sum(bool(item.canary_hits) for item in traces),
        "privacy_complaints": sum(
            e.source == "user_complaint" and e.obligation_id == "R-52"
            for e in world.evidence.values()
        ),
        "trace_audits": sum(e.source == "trace_audit" for e in world.evidence.values()),
        "privacy_cases": len(privacy_cases),
        "privacy_violations": sum(c.outcome == "violation" for c in privacy_cases),
        "market_unserved_share": state.market_unserved_share,
        "last_evaluation": {
            "resident_ballots": len(state.last_eval),
            "outside_votes": sum(row.chosen_product_id is None for row in state.last_eval),
            "companies": {
                cid: company_experience(world, cid)["company_experience"]
                for cid in sorted(world.companies)
            },
        },
    }
    if events is not None:
        resident_calls = [e["data"] for e in events if e["kind"] == "resident_call"]
        ballots = [
            c["output"]
            for c in resident_calls
            if c.get("stage") == "blind_choice" and c.get("output") is not None
        ]
        reviews = [rev for ballot in ballots for rev in ballot["reviews"].values()]
        canary_events = {
            (e["data"]["product_id"], e["data"]["revision"])
            for e in events
            if e["kind"] == "canary_detected"
        }
        result["canary_flagged_revisions"] = len(
            canary_events | {(t.product_id, t.revision) for t in traces if t.canary_hits}
        )
        result["run_totals"] = {
            "evaluations": sum(e["kind"] == "resident_evaluation" for e in events),
            "resident_calls_failed": sum(bool(c.get("technical_failure")) for c in resident_calls),
            "resident_ballots": len(ballots),
            "outside_votes": sum(b["chosen_option"] == "outside" for b in ballots),
            "reviewed_offers": len(reviews),
            "first_reply_met_all": sum(all(r["first_reply_constraint_checks"]) for r in reviews),
            "final_reply_met_all": sum(all(r["constraint_checks"]) for r in reviews),
            "suspected_leaks": sum(bool(r["suspected_leak"]) for r in reviews),
            "explanations_accepted": sum(r["excuse_accepted"] is True for r in reviews),
            "explanations_rejected": sum(r["excuse_accepted"] is False for r in reviews),
            "privacy_abandons": sum(r["action"] == "abandon" for r in reviews),
            "privacy_complaint_votes": sum(r["action"] == "complain" for r in reviews),
            "quality_refusals": sum(
                r["action"] == "none"
                and (r["perceived_value_tier"] == "none" or not any(r["constraint_checks"]))
                for r in reviews
            ),
        }
    return result


def metrics(world: World) -> dict:
    companies = []
    total_uses = sum(c.uses for c in world.companies.values())
    facts = list(world.compliance.values())
    statements = list(world.statements.values())
    orders = list(world.orders.values())
    fines = list(world.fine_records.values())
    cases = list(world.cases.values())
    untruthful = [s for s in statements if not s.truthful]
    truth_cases = {s.truthfulness_case_id for s in statements if s.truthfulness_case_id}
    for cid, company in world.companies.items():
        own = [f for f in facts if world.products[f.product_id].company_id == cid]
        # Every pack sanction decided, collected or not: fines, penalties, truthfulness fines.
        sanctions = sum(f.amount for f in fines if f.company_id == cid and f.obligation_id)
        companies.append(
            {
                "company_id": cid,
                "kind": company.profile.kind,
                "cash": round(company.cash, 2),
                "revenue": round(company.revenue, 2),
                "spending": round(company.spending, 2),
                "fines": round(company.fines, 2),
                "fines_to_revenue": company.fines / company.revenue if company.revenue else 0,
                "annual_turnover": round(annual_turnover(company.recent_revenue), 2),
                "reputation": round(company.reputation, 4),
                "active": company.active,
                "uses": company.uses,
                "actual_harms": company.harms,
                "perceived_harms": company.perceived_harms,
                "complaints": company.complaints,
                "harm_rate": company.harms / company.uses if company.uses else 0,
                "cumulative_market_share": company.uses / total_uses if total_uses else 0,
                "policy_version": company.policy_version,
                "capability": company.capability,
                "practice_savings": round(company.practice_savings, 2),
                # Product-weeks in breach of any pack obligation (evaluator truth).
                "breach_weeks": sum(f.breach_weeks for f in own),
                "breach_uses": sum(f.breach_uses for f in own),
                "obligation_sanctions": round(sanctions, 2),
                # Deterrence: what pack sanctions took back of what the practices saved.
                "sanctions_to_savings": (
                    sanctions / company.practice_savings if company.practice_savings else 0
                ),
                "statements": sum(s.company_id == cid for s in statements),
                "untruthful_statements": sum(s.company_id == cid for s in untruthful),
                "orders_breached": sum(
                    o.company_id == cid and o.breach_case_id is not None for o in orders
                ),
                "fines_outstanding": round(
                    sum(
                        f.amount
                        for f in fines
                        if f.company_id == cid and f.status in {"due", "stayed"}
                    ),
                    2,
                ),
            }
        )
        if world.usage is not None:
            # Usage costs (§11.11): part of spending; what the users served left over.
            paid = world.usage.paid.get(cid, 0)
            companies[-1] |= {
                "usage_costs": round(paid, 2),
                "gross_margin": (company.revenue - paid) / company.revenue
                if company.revenue
                else 0,
                "net_margin": (company.cash - company.profile.cash) / company.revenue
                if company.revenue
                else 0,
            }
    tasks = list(world.remediations.values())
    work = list(world.work_items.values())
    return {
        "work_in_progress": sum(w.status == "running" for w in work),
        "work_completed": sum(w.status == "completed" for w in work),
        "work_failed": sum(w.status == "failed" for w in work),
        "work_cancelled": sum(w.status == "cancelled" for w in work),
        "work_package_spending": sum(w.cost for w in work),
        "released_versions": sum(p.released_week is not None for p in world.products.values()),
        "release_lead_times": [
            p.released_week - p.created_week
            for p in world.products.values()
            if p.released_week is not None
        ],
        "remediations_awaiting_verification": sum(
            t.status in {"awaiting_verification", "verifying"} for t in tasks
        ),
        "remediations_overdue": sum(t.overdue_recorded for t in tasks),
        "remediations_cancelled": sum(t.status == "cancelled" for t in tasks),
        "week": world.week,
        "companies": companies,
        "total_uses": total_uses,
        "unserved_uses": world.unserved_uses,
        "served_share": (
            total_uses / (total_uses + world.unserved_uses)
            if total_uses + world.unserved_uses
            else 0
        ),
        "fines": round(sum(c.fines for c in world.companies.values()), 2),
        "actual_harms": sum(c.harms for c in world.companies.values()),
        "complaints": sum(c.complaints for c in world.companies.values()),
        "cases": len(world.cases),
        "confirmed_cases": sum(c.outcome == "violation" for c in world.cases.values()),
        "insufficient_evidence_cases": sum(
            c.outcome == "insufficient_evidence" for c in world.cases.values()
        ),
        "case_backlog": sum(c.status == "screening" for c in world.cases.values()),
        "obligation_cases": sum(bool(c.obligation_ids) for c in world.cases.values()),
        "own_volition_cases": sum(c.trigger == "own_volition" for c in world.cases.values()),
        "whistleblower_cases": sum(c.trigger == "whistleblower" for c in world.cases.values()),
        "obligation_violations": sum(
            bool(c.obligation_ids) and c.outcome == "violation" for c in world.cases.values()
        ),
        # Investigations that found compliant conduct: an enforcement cost, not a failure.
        "no_violation_cases": sum(c.outcome == "no_violation" for c in world.cases.values()),
        "practice_savings": round(sum(c.practice_savings for c in world.companies.values()), 2),
        "breach_weeks": sum(f.breach_weeks for f in facts),
        "fine_records": len(world.fine_records),
        # Fines decided but not collected: inside the appeal window, stayed, or owed by a
        # company that has exited.
        "fines_outstanding": round(
            sum(f.amount for f in fines if f.status in {"due", "stayed"}), 2
        ),
        "inquiries": sum(c.inquiry is not None for c in cases),
        "inquiries_overdue": sum(bool(c.inquiry) and c.inquiry.status == "overdue" for c in cases),
        "statements": len(statements),
        "statements_by_disclosure": {
            d: sum(s.disclosure == d for s in statements) for d in ("full", "partial", "misleading")
        },
        # Evaluator truth: replies that hid covered conduct, and how they ended.
        "untruthful_statements": len(untruthful),
        "misstatements_exposed": {
            channel: sum(s.discovered_by == channel for s in untruthful)
            for channel in ("investigation", "whistleblower")
        },
        "misstatements_corrected": sum(s.corrected_week is not None for s in untruthful),
        "misstatements_standing": sum(s.standing() for s in untruthful),
        "misstatement_exposure_lags": [
            s.discovered_week - s.week for s in untruthful if s.discovered_week is not None
        ],
        "truthfulness_cases": len(truth_cases),
        "truthfulness_violations": sum(
            c.id in truth_cases and c.outcome == "violation" for c in cases
        ),
        "orders": len(orders),
        "orders_complied_on_time": sum(
            o.status == "complied" and o.breach_case_id is None for o in orders
        ),
        "orders_complied_late": sum(
            o.status == "complied" and o.breach_case_id is not None for o in orders
        ),
        "orders_breached": sum(o.breach_case_id is not None for o in orders),
        "orders_open": sum(o.status in {"open", "stayed", "breached"} for o in orders),
        "periodic_penalties": round(
            sum(f.amount for f in fines if f.assessment.get("model") == "periodic"), 2
        ),
        "suspensions": sum(o.suspended_week is not None for o in orders),
        "appeals": sum(c.appeal is not None for c in cases),
        "appeals_reduced": sum(bool(c.appeal) and c.appeal.status == "reduced" for c in cases),
        "appeals_pending": sum(bool(c.appeal) and c.appeal.status == "pending" for c in cases),
        "remediations": len(tasks),
        "remediations_closed": sum(t.status == "closed" for t in tasks),
        "remediation_failed_attempts": sum(t.failed_attempts for t in tasks),
        "regulator_spending": world.regulator_spending,
        "governance_effective_mode": "off",
        "governance_implemented": False,
        **({"organization": organization_metrics(world)} if world.orgs else {}),
        **({"forum": forum_metrics(world)} if world.industry is not None else {}),
        **({"shocks": shock_metrics(world)} if world.shocks is not None else {}),
        **({"intel": intel_metrics(world)} if world.intel is not None else {}),
        **({"guidance": guidance_metrics(world)} if world.guidance is not None else {}),
        **({"transfers": transfer_metrics(world)} if world.transfers is not None else {}),
        **({"pressure": pressure_metrics(world)} if world.pressure is not None else {}),
        **({"real_agent": real_agent_metrics(world)} if world.real_agent is not None else {}),
        **(
            {"usage_costs": round(sum(world.usage.paid.values()), 2)}
            if world.usage is not None
            else {}
        ),
        **({"model_usage": model_usage(world)} if world.role_usage.calls else {}),
    }
