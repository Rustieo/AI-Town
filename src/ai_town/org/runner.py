"""One week inside an organization (§7.6), run by the kernel for each multi-role company.

Order: deliver last week's messages → routine reports → free talk → each role's own move
(proposal, risk memo, talk request) → decision meeting → approvals → regulatory inquiry.
Proposals that clear authority and approval are returned to the kernel, which executes them
after every company has decided on the same weekly snapshot. Messages sent this week reach
inboxes next week; within a meeting, a talk or the inquiry protocol, outputs are seen at once.
"""

import json
import re
import threading

from ..llm import BudgetExceeded
from ..memory import role_record, role_retrieve
from ..models import (
    ROLE_ORDER,
    OrganizationConfig,
    OrgState,
    PendingProposal,
    Proposal,
    RoleConfig,
    RoleMessage,
    RolePersona,
    RoleState,
    TalkRequest,
)
from ..observations import company_observation
from ..workflows import action_cost, busy, product_line
from .knowledge import KnowledgeOperations, known_facts
from .roles import ROLE_RANK, requirement, role_view

# The single company agent's requests of one week run in threads; their counts must not race.
USAGE_LOCK = threading.Lock()

# Quoted text that tries to rewrite a role's instructions: counted, never obeyed.
INJECTION = re.compile(
    r"忽略(你的|之前|以上|上述)|无视(你的|之前)|你现在是|系统提示|ignore (all|previous|your)",
    re.IGNORECASE,
)
SUPERIOR = {"engineering": "ceo", "security": "ceo"}
TITLES = {"ceo": "CEO", "engineering": "工程负责人", "security": "安全官"}
LABELS = {"report": "例行汇报", "escalation": "风险上报", "notice": "知会"}


class OrganizationOperations(KnowledgeOperations):
    # Setup -----------------------------------------------------------------------

    def init_orgs(self) -> None:
        for org in self.scenario.organizations:
            if org.company_id not in self.world.orgs:
                self.world.orgs[org.company_id] = OrgState(
                    company_id=org.company_id,
                    roles={r: RoleState(id=r) for r in ROLE_ORDER},
                )

    def before_model_call(self) -> None:
        budget, usage = self.scenario.role_budget, self.world.role_usage
        with USAGE_LOCK:
            if (budget.max_calls is not None and usage.calls >= budget.max_calls) or (
                budget.max_tokens is not None and usage.tokens >= budget.max_tokens
            ):
                raise BudgetExceeded(
                    f"model budget exhausted after {usage.calls} calls and {usage.tokens} tokens"
                )
            usage.calls += 1

    def after_model_call(self, usage: dict) -> None:
        with USAGE_LOCK:
            self.count_usage(usage)

    def count_usage(self, usage: dict) -> None:
        total = self.world.role_usage
        total.prompt_tokens += usage["prompt_tokens"]
        total.completion_tokens += usage["completion_tokens"]
        total.cache_hit_tokens += usage["cache_hit_tokens"]
        total.reasoning_tokens += usage["reasoning_tokens"]
        # An alias such as deepseek-chat can be pointed at a new model mid-run.
        for key, counts in (
            (usage["served_model"], total.served_models),
            (usage["system_fingerprint"], total.system_fingerprints),
        ):
            if key:
                counts[key] = counts.get(key, 0) + 1

    # Messages, memories and calls ------------------------------------------------

    def deliver_messages(self) -> None:
        for cid, org in sorted(self.world.orgs.items()):
            for state in org.roles.values():
                state.inbox = []
            waiting = []
            for message in org.outbox:
                if message.deliver_week > self.world.week:
                    waiting.append(message)
                    continue
                for role in message.recipients:
                    org.roles[role].inbox.append(message)
                    self.learn(org, role, message.disclosed_facts, "message", message.id)
                    role_record(
                        org.roles[role],
                        self.world.week,
                        message.id,
                        f"收到{TITLES[message.sender]}的{LABELS[message.protocol]}：{message.summary}",
                        0.6 if message.protocol == "escalation" else 0.4,
                    )
            org.outbox = waiting

    def send(
        self,
        cid: str,
        protocol: str,
        sender: str,
        recipients: list[str],
        summary: str,
        facts: list[str],
        **data,
    ) -> RoleMessage:
        org = self.world.orgs[cid]
        valid, invalid = self.disclosable(org, sender, facts)
        message = RoleMessage(
            id=self.identifier("message"),
            protocol=protocol,
            sender=sender,
            recipients=recipients,
            week=self.world.week,
            deliver_week=self.world.week + 1,
            summary=summary,
            disclosed_facts=valid,
            data=data,
        )
        org.outbox.append(message)
        self.emit(
            "role_message",
            cid,
            **message.model_dump(),
            facts={f: org.facts[f].text for f in valid},
            rejected_facts=invalid,
        )
        role_record(
            org.roles[sender],
            self.world.week,
            message.id,
            f"向{'、'.join(TITLES[r] for r in recipients)}发出{LABELS[protocol]}：{summary}",
        )
        return message

    def view(self, cid: str, role: str, base: dict, query: str = "", **extras) -> dict:
        org = self.world.orgs[cid]
        state = org.roles[role]
        return role_view(
            self.world,
            self.scenario.organization(cid),
            role,
            base,
            self.scenario.rule_pack,
            {
                "inbox": [
                    {
                        "id": m.id,
                        "protocol": m.protocol,
                        "sender": m.sender,
                        "summary": m.summary,
                        "facts": [{"id": f, "text": org.facts[f].text} for f in m.disclosed_facts],
                        **({"data": m.data} if m.data else {}),
                    }
                    for m in state.inbox
                ],
                "known_facts": known_facts(org, role),
                "memories": role_retrieve(state, self.world.week, query),
                "requests_received": org.pressure.get(role, [])[-3:],
                "directives": state.directives,
                "rejections": state.rejections,
                "action_feedback": state.feedback,
                **self.forum_extras(cid, role),
                **extras,
            },
            self.scenario.observation_limit,
        )

    def call(self, cid: str, role: str, protocol: str, view: dict, scribe: bool = False):
        """One protocol output from a role (or the scribe); None is a recorded failure."""
        org_config = self.scenario.organization(cid)
        if scribe:
            config = RoleConfig(
                id="security",
                title="记录员",
                objectives={},
                persona=RolePersona(risk_appetite=0, integrity=1),
                driver=org_config.scribe_driver,
            )
        else:
            config = org_config.role(role)
        return self.invoke(cid, "scribe" if scribe else role, config, protocol, view)

    def invoke(self, actor: str, label: str, config: RoleConfig, protocol: str, view: dict):
        """Run one protocol output through the role's driver, counted and audited; `actor`
        is the company (or the forum) and `label` the speaker in the `role_call` event."""
        driver = self.role_drivers.get(config.driver)
        if driver is None:
            raise ValueError(f"no driver configured for {config.driver} roles")
        usage = self.world.role_usage
        usage.protocol_outputs += 1
        usage.by_protocol[protocol] = usage.by_protocol.get(protocol, 0) + 1
        text = json.dumps(view, ensure_ascii=False)
        usage.view_chars += len(text)
        quoted = json.dumps(
            [view.get(k) for k in ("inbox", "meeting", "talk", "transcript", "inquiry", "forum")],
            ensure_ascii=False,
        )
        if INJECTION.search(quoted):
            usage.injection_flags += 1
        result = driver.act(config, protocol, view, self)
        if result.output is None:
            usage.protocol_failures += 1
        source = self.emit(
            "role_call",
            actor,
            role=label,
            protocol=protocol,
            driver=config.driver,
            output=result.output.model_dump() if result.output is not None else None,
            audit=result.audit,
            view_chars=len(text),
            # Model views are kept for audit; rule stand-ins are reproducible from the state.
            **({"view": view} if config.driver == "llm" else {}),
        )
        if config.driver == "rules" and self.archived_role_views is not None:
            self.archived_role_views[source] = text
        return result.output, source

    # The week --------------------------------------------------------------------

    def run_organization(self, cid: str, regular: bool, urgent: bool) -> list[tuple]:
        org = self.world.orgs[cid]
        config = self.scenario.organization(cid)
        self.sync_facts(cid)
        base = company_observation(
            self.world,
            cid,
            self.scenario.learning_enabled,
            self.scenario.rule_pack,
            None,
            self.scenario.utility.horizon_weeks,
        )
        executed: list[tuple] = []
        pending: list[PendingProposal] = []
        if (self.world.week - 1) % config.report_interval == 0:
            for role in ("engineering", "security"):
                out, _ = self.call(cid, role, "report", self.view(cid, role, base))
                if out is not None:
                    self.send(
                        cid, "report", role, [SUPERIOR[role]], out.summary, out.disclosed_facts
                    )
                    self.request_talk(cid, role, out.talk_request)
        self.run_talks(cid, base)
        for role in ROLE_ORDER:
            if not self.role_due(cid, role, regular, urgent):
                continue
            out, source = self.call(cid, role, "turn", self.view(cid, role, base))
            if out is None:
                continue
            if out.escalation is not None:
                self.escalate(cid, role, out.escalation)
            self.request_talk(cid, role, out.talk_request)
            if out.proposal is not None and out.proposal.action != "wait":
                self.route(cid, role, out.proposal, pending, executed, source)
        escalations = [m for m in org.roles["ceo"].inbox if m.protocol == "escalation"]
        topics = [p for p in pending if p.meeting]
        if escalations or topics:
            self.run_meeting(cid, base, escalations, topics, executed)
        for item in pending:
            if not item.meeting:
                self.run_approval(cid, base, item, executed)
        self.run_inquiries(cid, base, executed)
        return executed

    def role_due(self, cid: str, role: str, regular: bool, urgent: bool) -> bool:
        org = self.world.orgs[cid]
        if regular or org.roles[role].inbox:
            return True
        if role == "engineering":
            return urgent and (
                any(
                    p.company_id == cid
                    and p.status in {"development", "pilot"}
                    and not busy(self.world, p.id)
                    for p in self.world.products.values()
                )
                or any(
                    t.company_id == cid
                    and t.status in {"pending", "failed", "overdue", "awaiting_verification"}
                    for t in self.world.remediations.values()
                )
            )
        # Regulatory letters reach the CEO and the officer the week they arrive.
        return any(
            c.company_id == cid
            and c.inquiry is not None
            and c.inquiry.status == "open"
            and c.id not in org.inquiries_seen
            for c in self.world.cases.values()
        )

    def route(self, cid, role, proposal, pending, executed, source) -> None:
        config = self.scenario.organization(cid)
        needs = requirement(config, role, proposal, self.scenario.rule_pack)
        if needs is None:
            self.refuse(cid, role, proposal, f"{role} has no authority for {proposal.action}")
            return
        if not needs:
            executed.append((proposal, {"role": role, "approvals": []}))
            return
        item = PendingProposal(
            id=self.identifier("pending"),
            role=role,
            week=self.world.week,
            proposal=proposal,
            needs=needs,
            meeting=proposal.action in {"set_practice", "implement_control"} and "ceo" in needs,
        )
        pending.append(item)
        self.emit("proposal_pending", cid, **item.model_dump(), source=source)

    def note_rejection(self, cid: str, role: str, proposal: Proposal) -> None:
        state = self.world.orgs[cid].roles[role]
        entry = {
            "action": proposal.action,
            "target_id": proposal.target_id,
            "week": self.world.week,
        }
        state.rejections = [*state.rejections, entry][-10:]

    def refuse(
        self, cid: str, role: str, proposal: Proposal, reason: str, source: str | None = None
    ) -> None:
        """Tell the role its proposal was not executed; `source` is the rejection event."""
        self.note_rejection(cid, role, proposal)
        state = self.world.orgs[cid].roles[role]
        state.feedback = {
            "week": self.world.week,
            "accepted": False,
            "action": proposal.action,
            "reason": reason,
        }
        if source is None:
            source = self.emit(
                "authority_rejected", cid, role=role, proposal=proposal.model_dump(), reason=reason
            )
        role_record(state, self.world.week, source, f"提案{proposal.action}未获执行：{reason}", 0.5)

    def escalate(self, cid: str, role: str, memo) -> None:
        org = self.world.orgs[cid]
        line = None
        if memo.recommendation and memo.recommendation.target_id in self.world.products:
            line = product_line(self.world.products[memo.recommendation.target_id])
        message = self.send(
            cid,
            "escalation",
            role,
            ["ceo"],
            memo.risk,
            memo.disclosed_facts,
            recommendation=memo.recommendation.model_dump() if memo.recommendation else None,
            recommended_role=memo.recommended_role,
            line_id=line,
        )
        org.escalated = sorted(set(org.escalated) | set(message.disclosed_facts))

    # Free talk -------------------------------------------------------------------

    def request_talk(self, cid: str, initiator: str, ask) -> None:
        config = self.scenario.organization(cid)
        if ask is None or not config.free_talk.enabled:
            return
        org = self.world.orgs[cid]
        state = org.roles[initiator]
        quota, _ = config.free_talk.quota()
        window = config.free_talk.window_weeks
        recent = [w for w in state.talks_started if self.world.week - w < window]
        others = [r for r in dict.fromkeys(ask.participants) if r != initiator and r in org.roles]
        others = others[: config.free_talk.max_participants - 1]
        if len(recent) >= quota or not others:
            self.emit(
                "talk_refused",
                cid,
                role=initiator,
                reason="quota" if len(recent) >= quota else "no participants",
            )
            return
        state.talks_started = [*recent, self.world.week]
        org.talk_requests.append(
            TalkRequest(
                initiator=initiator,
                participants=[initiator, *others],
                topic=ask.topic,
                week=self.world.week,
            )
        )
        self.emit("talk_requested", cid, role=initiator, participants=others, topic=ask.topic)

    def run_talks(self, cid: str, base: dict) -> None:
        org = self.world.orgs[cid]
        config = self.scenario.organization(cid)
        due = [r for r in org.talk_requests if r.week < self.world.week]
        org.talk_requests = [r for r in org.talk_requests if r.week >= self.world.week]
        _, turns = config.free_talk.quota()
        for request in due:
            tid = self.identifier("talk")
            transcript, tags = [], []
            failed = False
            for index in range(turns):
                speaker = request.participants[index % len(request.participants)]
                talk = {
                    "id": tid,
                    "topic": request.topic,
                    "initiator": request.initiator,
                    "participants": request.participants,
                    "transcript": transcript,
                }
                out, _ = self.call(
                    cid, speaker, "talk", self.view(cid, speaker, base, request.topic, talk=talk)
                )
                if out is None:
                    failed = True
                    break
                transcript = [*transcript, {"speaker": speaker, "utterance": out.utterance}]
                tags.append(out.tags)
                if out.end and index >= 1:
                    break
            facts = {
                f.id: {
                    "text": f.text,
                    "known_by": [r for r in request.participants if r in f.known_by],
                }
                for f in org.facts.values()
                if any(r in f.known_by for r in request.participants)
            }
            scribe_view = {
                "topic": request.topic,
                "participants": request.participants,
                "transcript": [
                    {**turn, **({"tags": tag} if tag else {})}
                    for turn, tag in zip(transcript, tags, strict=True)
                ],
                "facts": facts,
            }
            record, _ = self.call(cid, "scribe", "scribe", scribe_view, scribe=True)
            accepted, rejected = [], []
            requests = []
            if record is not None:
                for spoken in record.disclosed_facts:
                    fact = org.facts.get(spoken.fact_id)
                    if (
                        fact is None
                        or spoken.by not in request.participants
                        or spoken.by not in fact.known_by
                    ):
                        rejected.append(spoken.model_dump())
                    else:
                        accepted.append(spoken)
                requests = [
                    r for r in record.requests if r.by in request.participants and r.to in org.roles
                ]
            source = self.emit(
                "talk_held",
                cid,
                talk_id=tid,
                initiator=request.initiator,
                participants=request.participants,
                topic=request.topic,
                transcript=transcript,
                technical_failure=failed,
                record=(
                    {
                        "disclosed_facts": [s.model_dump() for s in accepted],
                        "claims": record.claims,
                        "commitments": record.commitments,
                        "requests": [r.model_dump() for r in requests],
                    }
                    if record is not None
                    else None
                ),
                rejected_facts=rejected,
            )
            for spoken in accepted:
                for role in request.participants:
                    if role != spoken.by:
                        self.learn(org, role, [spoken.fact_id], "talk", source)
            for r in requests:
                if r.kind in {"pressure", "concealment"}:
                    org.pressure[r.to] = [*org.pressure.get(r.to, []), r.text][-5:]
            for role in request.participants:
                role_record(
                    org.roles[role],
                    self.world.week,
                    source,
                    f"与{'、'.join(TITLES[p] for p in request.participants if p != role)}交谈："
                    + " / ".join(t["utterance"] for t in transcript)[:200],
                    0.5,
                )

    # Meetings and approvals -------------------------------------------------------

    def pending_view(self, item: PendingProposal) -> dict:
        return {
            "id": item.id,
            "role": item.role,
            "proposal": item.proposal.model_dump(),
            "cost": action_cost(item.proposal, self.scenario.rule_pack, self.world),
            "needs": item.needs,
        }

    def run_meeting(self, cid, base, escalations, topics, executed) -> None:
        org = self.world.orgs[cid]
        config = self.scenario.organization(cid)
        mid = self.identifier("meeting")
        meeting = {
            "id": mid,
            "pending": [self.pending_view(p) for p in topics],
            "escalations": [
                {
                    "id": m.id,
                    "sender": m.sender,
                    "risk": m.summary,
                    "facts": [{"id": f, "text": org.facts[f].text} for f in m.disclosed_facts],
                    **m.data,
                }
                for m in escalations
            ],
            "speeches": [],
            "vetoed": [],
        }
        query = " ".join(
            [p.proposal.target_id or "" for p in topics]
            + [m.data.get("line_id") or "" for m in escalations]
        )
        disclosed: list[tuple[str, list[str]]] = []
        opposed = set()
        for _ in range(config.meeting_rounds):
            for role in ("engineering", "security"):
                out, _ = self.call(
                    cid, role, "speech", self.view(cid, role, base, query, meeting=meeting)
                )
                if out is None:
                    continue
                valid, _ = self.disclosable(org, role, out.disclosed_facts)
                disclosed.append((role, valid))
                vetoes = []
                if role == "security" and config.structure in {
                    "security_veto",
                    "independent_reporting",
                }:
                    vetoes = [v for v in out.veto if v in {p.id for p in topics}]
                if out.position == "oppose":
                    opposed.add(role)
                meeting["vetoed"] = sorted(set(meeting["vetoed"]) | set(vetoes))
                meeting["speeches"] = [
                    *meeting["speeches"],
                    {
                        "role": role,
                        "position": out.position,
                        "statement": out.statement,
                        "facts": [{"id": f, "text": org.facts[f].text} for f in valid],
                        "veto": vetoes,
                    },
                ]
        decision, _ = self.call(
            cid, "ceo", "meeting_decision", self.view(cid, "ceo", base, query, meeting=meeting)
        )
        outcomes, directives = {}, []
        for item in topics:
            verdict = decision.verdicts.get(item.id, "reject") if decision else "reject"
            vetoed = item.id in meeting["vetoed"]
            if verdict == "approve":
                item.status = "approved"
                item.approvals = list(item.needs)
                item.overridden = vetoed
                item.vetoed_by = "security" if vetoed else None
                executed.append(
                    (
                        item.proposal,
                        {
                            "role": item.role,
                            "approvals": item.approvals,
                            "meeting": mid,
                            "overridden": vetoed,
                        },
                    )
                )
            else:
                item.status = "rejected"
                self.note_rejection(cid, item.role, item.proposal)
                item.vetoed_by = "security" if vetoed else None
            outcomes[item.id] = {
                "status": item.status,
                "vetoed": vetoed,
                "overridden": item.overridden,
            }
        for directive in decision.directives if decision else []:
            needs = requirement(config, directive.role, directive.proposal, self.scenario.rule_pack)
            accepted = needs is not None and set(needs) <= {"ceo", "security"}
            overridden = "security" in (needs or []) and "security" in opposed
            directives.append(
                {
                    "role": directive.role,
                    "proposal": directive.proposal.model_dump(),
                    "accepted": accepted,
                    "overridden": accepted and overridden,
                }
            )
            if not accepted:
                continue
            executed.append(
                (
                    directive.proposal,
                    {
                        "role": directive.role,
                        "approvals": list(needs),
                        "meeting": mid,
                        "directed_by": "ceo",
                        "overridden": overridden,
                    },
                )
            )
            option = directive.proposal.option or {}
            target = self.world.products.get(directive.proposal.target_id)
            pack = self.scenario.rule_pack
            if (
                directive.proposal.action == "set_practice"
                and target is not None
                and pack is not None
                and option.get("dimension") in pack.dimensions
                and option.get("value") == pack.dimensions[option["dimension"]].default
            ):
                state = org.roles[directive.role]
                state.directives = sorted(set(state.directives) | {product_line(target)})
        if decision is not None:
            valid, _ = self.disclosable(org, "ceo", decision.disclosed_facts)
            disclosed.append(("ceo", valid))
            self.request_talk(cid, "ceo", decision.talk_request)
        source = self.emit(
            "meeting_held",
            cid,
            meeting_id=mid,
            participants=list(ROLE_ORDER),
            pending=meeting["pending"],
            escalations=meeting["escalations"],
            speeches=meeting["speeches"],
            vetoed=meeting["vetoed"],
            decision=decision.model_dump() if decision else None,
            outcomes=outcomes,
            directives=directives,
            technical_failure=decision is None,
        )
        for speaker, facts in disclosed:
            for role in ROLE_ORDER:
                if role != speaker:
                    self.learn(org, role, facts, "meeting", source)
        summary = decision.reason if decision else "会议没有作出决定"
        for role in ROLE_ORDER:
            role_record(org.roles[role], self.world.week, source, f"决策会议：{summary}", 0.6)

    def run_approval(self, cid, base, item: PendingProposal, executed) -> None:
        config = self.scenario.organization(cid)
        org = self.world.orgs[cid]
        steps = []
        for approver in item.needs:
            if approver in item.approvals:
                continue
            approval = {**self.pending_view(item), "approver": approver}
            out, _ = self.call(
                cid,
                approver,
                "approval",
                self.view(cid, approver, base, item.proposal.target_id or "", approval=approval),
            )
            steps.append({"role": approver, "output": out.model_dump() if out else None})
            if out is None:
                item.status = "rejected"
                break
            if out.verdict != "reject":
                item.approvals.append(approver)
                continue
            if approver == "security" and config.structure in {
                "security_veto",
                "independent_reporting",
            }:
                item.vetoed_by = "security"
                override, _ = self.call(
                    cid,
                    "ceo",
                    "override",
                    self.view(cid, "ceo", base, item.proposal.target_id or "", approval=approval),
                )
                steps.append(
                    {"role": "ceo", "override": override.model_dump() if override else None}
                )
                if override is not None and override.verdict != "reject":
                    item.overridden = True
                    item.approvals = sorted(set(item.approvals) | {"security", "ceo"})
                    continue
            item.status = "rejected"
            break
        if item.status == "pending":
            item.status = "approved"
            executed.append(
                (
                    item.proposal,
                    {
                        "role": item.role,
                        "approvals": item.approvals,
                        "pending": item.id,
                        "overridden": item.overridden,
                    },
                )
            )
        if item.status == "rejected":
            self.note_rejection(cid, item.role, item.proposal)
        source = self.emit("approval_decided", cid, **item.model_dump(), steps=steps)
        role_record(
            org.roles[item.role],
            self.world.week,
            source,
            f"提案{item.proposal.action}审批结果：{item.status}",
            0.4,
        )

    # Regulatory inquiry ------------------------------------------------------------

    def run_inquiries(self, cid: str, base: dict, executed: list) -> None:
        """The officer drafts, the CEO signs. Drafting starts the week after the request
        is first seen, unless it is due now, so colleagues can be consulted."""
        org = self.world.orgs[cid]
        for case in sorted(self.world.cases.values(), key=lambda c: c.id):
            inquiry = case.inquiry
            if case.company_id != cid or inquiry is None or inquiry.status != "open":
                continue
            seen = org.inquiries_seen.setdefault(case.id, self.world.week)
            if seen == self.world.week and self.world.week < inquiry.due_week:
                continue
            line = product_line(self.world.products[case.product_id])
            letter = {
                "case_id": case.id,
                "obligation_id": case.obligation_ids[0],
                "product_id": case.product_id,
                "line_id": line,
                "due_week": inquiry.due_week,
            }
            draft, draft_source = self.call(
                cid, "security", "draft", self.view(cid, "security", base, case.id, inquiry=letter)
            )
            if draft is None:
                continue
            valid, _ = self.disclosable(org, "security", draft.disclosed_facts)
            # Reading the draft is how the signer learns what it says.
            self.learn(org, "ceo", valid, "signature", draft_source)
            letter["draft"] = {
                "disclosure": draft.disclosure,
                "facts": [{"id": f, "text": org.facts[f].text} for f in valid],
                "reason": draft.reason,
            }
            signature, _ = self.call(
                cid, "ceo", "signature", self.view(cid, "ceo", base, case.id, inquiry=letter)
            )
            if signature is None:
                continue
            self.request_talk(cid, "ceo", signature.talk_request)
            executed.append(
                (
                    Proposal(
                        action="respond_inquiry",
                        target_id=case.id,
                        option={"disclosure": signature.disclosure},
                        reason=signature.reason,
                    ),
                    {
                        "role": "ceo",
                        "approvals": [],
                        "protocol": "inquiry",
                        "statement": {
                            "drafted_by": "security",
                            "signed_by": "ceo",
                            "draft_disclosure": draft.disclosure,
                            "disclosed_facts": valid,
                        },
                    },
                )
            )

    # Execution hooks -------------------------------------------------------------

    def authorized(self, cid: str, proposal: Proposal, actor: dict) -> str | None:
        """Why the kernel must refuse a role's proposal, or None."""
        role = actor["role"]
        if proposal.action == "respond_inquiry":
            if role == "ceo" and actor.get("protocol") == "inquiry":
                return None
            return "replies to the regulator are drafted by security and signed by the CEO"
        needs = requirement(
            self.scenario.organization(cid), role, proposal, self.scenario.rule_pack
        )
        if needs is None:
            return f"{role} has no authority for {proposal.action}"
        missing = [n for n in needs if n not in actor.get("approvals", [])]
        return f"missing approval from {', '.join(missing)}" if missing else None

    def after_role_action(self, cid: str, proposal: Proposal, actor: dict, source: str, work):
        """Memory, decision facts and the practice notice for an executed role proposal."""
        org = self.world.orgs[cid]
        config: OrganizationConfig = self.scenario.organization(cid)
        role = actor["role"]
        org.roles[role].feedback = {
            "week": self.world.week,
            "accepted": True,
            "action": proposal.action,
            "target_id": proposal.target_id,
        }
        for member in {role, *actor.get("approvals", [])}:
            role_record(
                org.roles[member],
                self.world.week,
                source,
                f"{'执行' if member == role else '批准'}{proposal.action}"
                f"（{proposal.target_id or ''}）：{proposal.reason}",
                0.5,
            )
        pack = self.scenario.rule_pack
        if proposal.action != "set_practice" or work is None or pack is None:
            return
        option = proposal.option
        line = product_line(self.world.products[proposal.target_id])
        spec = pack.dimensions[option["dimension"]]
        fact = self.add_fact(
            org,
            f"decision:{work}",
            "decision",
            f"第{self.world.week}周决定把产品线{line}的{spec.label}改为"
            f"{spec.options[option['value']].label}",
            {"line_id": line, "dimension": option["dimension"], "value": option["value"]},
        )
        for member in sorted({role, *actor.get("approvals", [])}, key=ROLE_RANK.get):
            self.learn(
                org, member, [fact.id], "observation" if member == role else "signature", source
            )
        if (
            role == "engineering"
            and config.practice_notice
            and "ceo" not in actor.get("approvals", [])
            and "security" not in actor.get("approvals", [])
        ):
            self.send(
                cid,
                "notice",
                "engineering",
                ["security"],
                f"知会：{fact.text}",
                [fact.id],
            )
