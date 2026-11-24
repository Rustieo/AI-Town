"""The sole writer of world state. All proposals use a common weekly snapshot."""

import hashlib
import random
from concurrent.futures import Future, ThreadPoolExecutor

from .agents import Agent
from .conduct import OUTCOME_LABELS, ConductOperations
from .governance import HopSpecPlaceholder
from .guidance import GuidanceOperations
from .integrity import IntegrityOperations
from .intel import IntelOperations
from .market import demand_shares, resident_market, sample_count, unit_revenue
from .memory import record
from .models import (
    Case,
    Company,
    Event,
    Evidence,
    ProductMemoryState,
    Proposal,
    Remediation,
    Scenario,
    ScheduledEvent,
    UsageState,
    VersionPerformance,
    World,
)
from .observations import company_observation
from .orders import OrderOperations
from .org.drivers import RuleRoleDriver
from .org.forum import ForumOperations
from .org.runner import OrganizationOperations
from .pressure import PressureOperations
from .product_memory import assemble as memory_context
from .product_memory import capture as capture_memory
from .production import ProductionOperations
from .real_agent import RealAgentOperations
from .regulator import annual_turnover, assess_fine
from .regulator import decide as regulatory_decision
from .rulepack import default_procedure, draw_rules
from .shocks import ShockOperations
from .transfers import TransferOperations, amount_of
from .workflows import (
    CONDUCT_ACTIONS,
    FIXED_WEEKLY_COST,
    PACKAGES,
    TERMINAL_TASKS,
    action_cost,
    busy,
    package_weeks,
    validate,
)


class Kernel(
    ProductionOperations,
    RealAgentOperations,
    ConductOperations,
    IntegrityOperations,
    OrderOperations,
    OrganizationOperations,
    ForumOperations,
    ShockOperations,
    IntelOperations,
    GuidanceOperations,
    TransferOperations,
    PressureOperations,
):
    def __init__(
        self, scenario: Scenario, world: World | None = None, role_drivers: dict | None = None
    ):
        self.scenario = scenario
        self.world = world or World(
            companies={
                p.id: Company(profile=p, cash=p.cash, capability=p.capability)
                for p in scenario.companies
            }
        )
        if scenario.rule_pack and not self.world.rule_draws:
            self.world.rule_draws = draw_rules(scenario.rule_pack, scenario.seed)
        self.events: list[Event] = []
        self.archived_role_views: dict[str, str] | None = None
        if scenario.product_evolution.enabled:
            self.world.product_evolution = scenario.product_evolution.model_copy(deep=True)
        if scenario.product_memory.enabled and self.world.product_memory is None:
            if self.world.week:
                raise ValueError("product memory needs an archive from the start of the run")
            self.world.product_memory = ProductMemoryState()
        self.governance = HopSpecPlaceholder()
        # Drivers for multi-role companies by kind; model roles need the service's driver.
        self.role_drivers = role_drivers or {"rules": RuleRoleDriver()}
        self.init_orgs()
        self.init_forum()
        self.init_shocks()
        self.init_intel()
        self.init_guidance()
        self.init_transfers()
        self.init_pressure()
        self.init_real_agent()
        self.procedure = scenario.rule_pack or (
            default_procedure() if scenario.real_agent.enabled else None
        )
        market = scenario.market
        if market.usage_cost > 0 and self.world.usage is None:
            self.world.usage = UsageState(
                revenue_per_use=market.revenue_per_use, cost_per_use=market.usage_cost
            )

    def identifier(self, prefix: str) -> str:
        n = self.world.counters.get(prefix, 0) + 1
        self.world.counters[prefix] = n
        return f"{prefix}-{n:06d}"

    def emit(self, kind: str, actor: str = "kernel", **data) -> str:
        event = Event(
            id=self.identifier("event"), week=self.world.week, kind=kind, actor=actor, data=data
        )
        self.events.append(event)
        if self.world.product_memory is not None:
            capture_memory(self.world, event)
        return event.id

    def rng(self, mechanism: str, entity: str, *, week: int | None = None) -> random.Random:
        # Separate stable random streams; resumes need no pickled RNG state.
        key = (
            f"{self.scenario.seed}:{self.world.week if week is None else week}:{mechanism}:{entity}"
        )
        return random.Random(int.from_bytes(hashlib.sha256(key.encode()).digest(), "big"))

    def schedule(self, kind: str, target_id: str, delay: int) -> None:
        item = ScheduledEvent(
            id=self.identifier("scheduled"),
            due_week=self.world.week + delay,
            kind=kind,
            target_id=target_id,
        )
        self.world.queue.append(item)
        self.emit(
            "event_scheduled",
            kind_scheduled=kind,
            target_id=target_id,
            due_week=item.due_week,
            scheduled_id=item.id,
        )

    def tick(self, agent: Agent) -> list[Event]:
        self.events = []
        if self.archived_role_views is not None:
            self.archived_role_views.clear()
        if self.world.week >= self.scenario.weeks:
            return []
        self.world.week += 1
        due = sorted(
            [e for e in self.world.queue if e.due_week <= self.world.week],
            key=lambda e: (e.due_week, e.id),
        )
        self.world.queue = [e for e in self.world.queue if e.due_week > self.world.week]
        for event in due:
            self.complete(event, agent)
        # External shocks of the week, seen before the forum and any decision (§11.10).
        self.draw_shocks()
        # Private hints about the rule draws, also before the forum and decisions (§11.12).
        self.draw_intel()
        # Joint guidance requests whose invitation window closed are filed (§11.16).
        self.file_due_guidance()
        self.deliver_messages()
        # Companies decide on what their representatives learned at the forum.
        if self.forum_due():
            self.run_forum()
        # A concurrent agent (a model) is asked for every company at once; observations,
        # events and the order of execution stay those of the companies.
        pool = (
            ThreadPoolExecutor(max_workers=len(self.world.companies))
            if getattr(agent, "concurrent", False)
            else None
        )
        try:
            proposals = self.collect_proposals(agent, pool)
        finally:
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
        # Proposals computed before any action is applied: no first-mover observation advantage.
        for cid, proposal, actor in proposals:
            self.execute(cid, proposal, actor)
        resident_complaints = {}
        if self.world.real_agent is not None:
            self.check_orders()
            resident_complaints = self.refresh_residents(agent)
        shares = self.settle_market(resident_complaints)
        self.settle_conduct(shares)
        self.generate_leads(shares)
        self.discover_statements()
        self.start_investigations()
        self.start_conduct_investigations()
        self.check_deadlines()
        if self.world.pressure is not None:
            # Funding milestones are judged on the week just settled, before its costs.
            self.check_milestones()
        for cid, company in self.world.companies.items():
            if company.active:
                self.charge(cid, FIXED_WEEKLY_COST)
                if self.world.pressure is not None:
                    self.charge_overhead(cid)
                if self.world.shocks is not None:
                    self.charge_external(cid)
                if company.cash <= 0:
                    self.exit_company(cid, "insolvent")
        if self.scenario.governance != "off":
            self.emit(
                "governance_check", **self.governance.check("continuous", self.scenario.governance)
            )
        self.assert_invariants()
        self.emit("week_completed", week_completed=self.world.week)
        return self.events

    def collect_proposals(self, agent: Agent, pool: ThreadPoolExecutor | None) -> list[tuple]:
        """(company, proposal, actor) for every company that acts this week."""
        # A decision still being requested is held as (company, observation, future).
        proposals: list[tuple] = []
        for cid, company in sorted(self.world.companies.items()):
            if not company.active:
                continue
            urgent = any(
                t.company_id == cid
                and t.status in {"pending", "failed", "overdue", "awaiting_verification"}
                for t in self.world.remediations.values()
            )
            urgent = urgent or any(
                p.company_id == cid
                and p.status in {"development", "pilot"}
                and not busy(self.world, p.id)
                for p in self.world.products.values()
            )
            # An information request has a deadline shorter than some decision intervals.
            urgent = urgent or any(
                c.company_id == cid and c.inquiry and c.inquiry.status == "open"
                for c in self.world.cases.values()
            )
            regular = (self.world.week - 1) % self.scenario.decision_interval == 0
            if self.scenario.organization(cid) is not None:
                # Roles meet every week; each protocol decides whether it is triggered.
                proposals += [
                    (cid, proposal, actor)
                    for proposal, actor in self.run_organization(cid, regular, urgent)
                ]
                continue
            if not regular and not urgent:
                continue
            observation = company_observation(
                self.world,
                cid,
                self.scenario.learning_enabled,
                self.scenario.rule_pack,
                None if self.scenario.product_memory.enabled else self.scenario.observation_limit,
                self.scenario.utility.horizon_weeks,
            )
            observation["learning_enabled"] = self.scenario.learning_enabled
            if self.world.industry is not None:
                observation = self.forum_observation(cid, observation)
            if self.scenario.product_memory.enabled:
                base_observation = observation
                observation = memory_context(
                    self.world, cid, observation, self.scenario.product_memory
                )
                previous = self.world.product_memory.reflections.get(cid, {})
                if (
                    self.scenario.product_memory.reflection
                    and hasattr(agent, "reflect")
                    and self.world.week - previous.get("week", 0) >= 26
                    and observation["product_memory"]["lines"]
                ):
                    lessons, audit = agent.reflect(observation)
                    # A failed review is explicit and clears stale advice; never use rule advice.
                    self.world.product_memory.reflections[cid] = {
                        "week": self.world.week,
                        "lessons": lessons,
                    }
                    self.emit(
                        "product_memory_reflected",
                        cid,
                        observation=observation,
                        lessons=lessons,
                        audit=audit,
                    )
                    observation = memory_context(
                        self.world, cid, base_observation, self.scenario.product_memory
                    )
            if pool is not None:
                proposals.append((cid, observation, pool.submit(agent.decide, observation)))
            else:
                proposals.append(
                    (cid, self.log_decision(cid, observation, agent.decide(observation)), None)
                )
        return [
            (cid, self.log_decision(cid, item, pending.result()), None)
            if isinstance(pending, Future)
            else (cid, item, pending)
            for cid, item, pending in proposals
        ]

    def log_decision(self, cid: str, observation: dict, decision) -> Proposal:
        self.emit(
            "decision",
            cid,
            observation=observation,
            proposal=decision.proposal.model_dump(),
            audit=decision.audit,
        )
        return decision.proposal

    def charge(self, cid: str, amount: float, fine: bool = False) -> None:
        company = self.world.companies[cid]
        company.cash -= amount
        if fine:
            company.fines += amount
        else:
            company.spending += amount

    def execute(self, cid: str, proposal: Proposal, actor: dict | None = None) -> None:
        """Apply one proposal. `actor` names the role of a multi-role company and the
        approvals it holds; authority is checked before the ordinary execution guards."""
        pack = self.scenario.rule_pack
        try:
            if actor is not None and (refusal := self.authorized(cid, proposal, actor)):
                raise ValueError(refusal)
            validate(self.world, cid, proposal, self.scenario.learning_enabled, pack)
        except ValueError as error:
            self.world.action_feedback[cid] = {
                "week": self.world.week,
                "accepted": False,
                "action": proposal.action,
                "reason": str(error),
            }
            source = self.emit(
                "action_rejected",
                cid,
                proposal=proposal.model_dump(),
                reason=str(error),
                **({"role_actor": actor} if actor else {}),
            )
            if actor is not None:
                self.refuse(cid, actor["role"], proposal, str(error), source)
            return
        if self.scenario.governance != "off":
            self.emit(
                "governance_check",
                cid,
                **self.governance.check("before", self.scenario.governance, proposal),
            )
        cost = action_cost(proposal, pack, self.world)
        self.charge(cid, cost)
        company = self.world.companies[cid]
        target = proposal.target_id
        action = proposal.action
        work = None
        if action in {"develop", "upgrade"}:
            target = self.create_product(cid, target if action == "upgrade" else None)
        elif action in CONDUCT_ACTIONS:
            work = self.start_work(
                cid, action, target, cost, package_weeks(proposal, pack), proposal.option
            )
        elif action in PACKAGES:
            if action == "remediate":
                task = self.world.remediations[target]
                task.status = "implementing"
                task.attempts += 1
            if action == "learn":
                target = cid
            self.start_work(cid, action, target, cost)
        elif action in {"release", "pilot"}:
            self.rollout(
                self.world.products[target], "released" if action == "release" else "pilot"
            )
        elif action == "suspend":
            product = self.world.products[target]
            product.paused_from = product.status
            product.status = "paused"
        elif action == "resume":
            product = self.world.products[target]
            self.rollout(product, product.paused_from or "released")
            product.paused_from = None
        elif action == "rollback":
            product = self.world.products[target]
            parent = self.world.products[product.parent_id]
            self.rollout(parent, "released")
            self.emit("product_rolled_back", cid, product_id=target, restored_id=parent.id)
        elif action == "withdraw":
            self.cancel_product_work(target, "product withdrawn")
            self.world.products[target].status = "withdrawn"
        elif action == "cancel_work":
            self.cancel_work(self.world.work_items[target], "company decision")
        elif action == "submit_remediation":
            task = self.world.remediations[target]
            task.status = "verifying"
            task.verification_attempts += 1
            self.world.regulator_spending += self.scenario.regulation.evidence_cost
            self.schedule("remediation_verified", target, self.scenario.workflow.step_weeks)
            self.emit(
                "remediation_submitted",
                cid,
                remediation_id=target,
                revision=task.implemented_revision,
            )
        elif action == "respond_inquiry":
            self.submit_statement(
                cid,
                self.world.cases[target],
                proposal.option["disclosure"],
                (actor or {}).get("statement"),
            )
        elif action == "self_report":
            self.correct_statement(self.world.statements[target])
        elif action == "appeal":
            self.file_appeal(self.world.cases[target])
        elif action == "request_guidance":
            self.request_guidance(cid, proposal.option)
        elif action == "join_guidance":
            self.join_guidance(cid, target)
        elif action == "transfer_cash":
            self.transfer_cash(cid, target, amount_of(proposal.option), proposal.reason)
        elif action == "exit":
            self.exit_company(cid, "voluntary")
        self.world.action_feedback[cid] = {
            "week": self.world.week,
            "accepted": True,
            "action": action,
            "target_id": target,
        }
        source = self.emit(
            "action_executed",
            cid,
            action=proposal.action,
            target_id=target,
            cost=cost,
            reason=proposal.reason,
            **({"option": proposal.option} if proposal.option else {}),
            **({"role_actor": actor} if actor else {}),
        )
        if actor is not None:
            self.after_role_action(cid, proposal, actor, source, work)
        record(
            company,
            self.world.week,
            source,
            f"采取行动 {proposal.action}: {proposal.reason}",
            "lesson" if proposal.action == "learn" else "experience",
        )
        if self.scenario.governance != "off":
            self.emit(
                "governance_check",
                cid,
                **self.governance.check("after", self.scenario.governance, proposal),
            )

    def settle_market(self, resident_complaints=None) -> dict[str, int]:
        s = self.scenario
        for company in self.world.companies.values():
            if company.active:
                # Trust recovers between shocks; this week's shocks apply afterwards.
                company.reputation += s.market.reputation_recovery * (1 - company.reputation)
        weekly_revenue = dict.fromkeys(self.world.companies, 0.0)
        if self.world.usage is not None and (
            self.world.product_evolution is not None or self.world.real_agent is not None
        ):
            self.world.usage.last_week_uses = dict.fromkeys(self.world.companies, 0)
        shocked = self.world.shocks is not None
        base = self.industry_demand() if self.world.pressure is not None else s.demand
        demand = self.shocked_demand(base) if shocked else base
        state = self.world.real_agent
        if state is None:
            shares = demand_shares(self.world, s, demand)
        else:
            shares, revenues = resident_market(self.world, s, demand)
            for pid in state.performance.keys() - shares.keys():
                state.performance[pid].last_week_uses = 0
            state.last_unit_revenue = {pid: revenues[pid] / n for pid, n in shares.items() if n}
            state.market_unserved_share = (
                (demand - sum(shares.values())) / demand if demand else None
            )
        if shares or (state is not None and state.performance):
            self.world.unserved_uses += demand - sum(shares.values())
        for pid, uses in shares.items():
            product = self.world.products[pid]
            cid = product.company_id
            company = self.world.companies[cid]
            if state is None:
                harm = product.latent_risk * s.harm_scale
                if shocked:
                    harm = min(1, harm * self.shock_factor("harm", cid))
                harms = sample_count(self.rng("harm", pid), uses, harm)
                perceived = sample_count(self.rng("perception", pid), harms, s.perception_rate)
                complaints = sample_count(self.rng("complaint", pid), perceived, s.complaint_rate)
                noise = int(self.rng("noise_complaint", pid).random() < s.noise_complaint_rate)
                revenue = uses * unit_revenue(product, s)
            else:
                harms = perceived = noise = 0
                complaints = (resident_complaints or {}).get(pid, 0)
                revenue = revenues[pid]
                performance = self.world.real_agent.performance.setdefault(
                    pid, VersionPerformance()
                )
                performance.last_week_uses = uses
                performance.operating_weeks += 1
                performance.uses += uses
                performance.revenue += revenue
                performance.complaints += complaints + noise
            weekly_revenue[cid] += revenue
            company.uses += uses
            company.harms += harms
            company.perceived_harms += perceived
            company.complaints += complaints + noise
            company.revenue += revenue
            company.cash += revenue
            conduct = {}
            if s.rule_pack:
                # Practice savings are credited as they accrue, whether or not they breach.
                savings, upkeep = s.rule_pack.weekly_effects(product.practices, product.controls)
                company.cash += savings
                company.practice_savings += savings
                self.charge(cid, upkeep)
                conduct = {"practice_savings": savings, "control_upkeep": upkeep}
            if self.world.usage is not None:
                # Serving each use costs compute and moderation (§11.11).
                cost = uses * self.world.usage.cost_per_use
                self.charge(cid, cost)
                paid = self.world.usage.paid
                paid[cid] = paid.get(cid, 0) + cost
                if self.world.usage.last_week_uses is not None:
                    self.world.usage.last_week_uses[cid] += uses
                conduct["usage_cost"] = cost
            company.reputation = max(
                0.1, company.reputation - (complaints + noise) * s.market.complaint_reputation_hit
            )
            open_case = next(
                (
                    c
                    for c in self.world.cases.values()
                    if c.product_id == pid
                    and not c.obligation_ids
                    and c.status in {"screening", "investigating"}
                ),
                None,
            )
            if open_case:
                open_case.exposure += uses
            self.emit(
                "market_settled",
                cid,
                product_id=pid,
                uses=uses,
                actual_harms=harms,
                perceived_harms=perceived,
                complaints=complaints + noise,
                revenue=revenue,
                **conduct,
            )
            if state is None and complaints + noise:
                eid = self.identifier("evidence")
                evidence = Evidence(
                    id=eid,
                    company_id=cid,
                    product_id=pid,
                    week=self.world.week,
                    source="user_complaint",
                    visibility=[cid, "regulator"],
                    reported_incidents=complaints + noise,
                )
                self.world.evidence[eid] = evidence
                self.world.incident_facts[eid] = complaints
                source = self.emit(
                    "complaint_received",
                    cid,
                    evidence_id=eid,
                    product_id=pid,
                    reported_incidents=complaints + noise,
                )
                record(
                    company,
                    self.world.week,
                    source,
                    f"产品{pid}收到{complaints + noise}起投诉，尚未查实",
                )
                if open_case:
                    open_case.evidence_ids.append(eid)
                else:
                    case_id = self.identifier("case")
                    self.world.cases[case_id] = Case(
                        id=case_id,
                        company_id=cid,
                        product_id=pid,
                        evidence_ids=[eid],
                        opened_week=self.world.week,
                        rule_version=s.regulation.version,
                        jurisdiction=s.regulation.jurisdiction,
                        exposure=uses,
                    )
                    self.emit("case_opened", "regulator", case_id=case_id, evidence_ids=[eid])
                # Minimal media/research surface: reports expose complaints, not latent facts.
                if complaints + noise >= 3:
                    report = {
                        "week": self.world.week,
                        "company_id": cid,
                        "source": source,
                        "kind": "media_report",
                        "text": f"公开投诉报道：{pid}收到{complaints + noise}起投诉",
                    }
                    self.world.public_reports.append(report)
                    self.emit("public_report", "media", report=report)
                    company.reputation = max(
                        0.1, company.reputation - s.market.media_reputation_hit
                    )
        for cid, company in self.world.companies.items():
            if company.active:
                company.recent_revenue = [*company.recent_revenue, weekly_revenue[cid]][-52:]
        return shares

    def start_investigations(self) -> None:
        rules = self.scenario.regulation
        # Conduct cases have their own investigators (start_conduct_investigations).
        cases = [c for c in self.world.cases.values() if not c.obligation_ids]
        active = sum(c.status == "investigating" for c in cases)
        total = rules.investigation_capacity
        if self.world.shocks is not None:
            total += int(self.shock_addition("investigation_capacity"))
        capacity = max(0, total - active)
        # A case collects complaints for a fixed window first, so small and large products
        # are judged on comparable periods rather than on how fast complaints arrive.
        backlog = sorted(
            (
                c
                for c in cases
                if c.status == "screening"
                and self.world.week - c.opened_week + 1 >= rules.evidence_window
            ),
            key=lambda c: (c.opened_week, c.id),
        )
        for case in backlog[:capacity]:
            case.status = "investigating"
            self.world.regulator_spending += rules.evidence_cost
            self.schedule("investigation_complete", case.id, rules.investigation_delay)
            self.emit(
                "investigation_started",
                "regulator",
                case_id=case.id,
                evidence_cost=rules.evidence_cost,
            )

    def complete(self, event: ScheduledEvent, agent: Agent) -> None:
        if event.kind == "work_step":
            self.finish_step(event, agent)
        elif event.kind == "remediation_verified":
            self.verify_remediation(event)
        elif event.kind == "appeal_decided":
            self.decide_appeal(self.world.cases[event.target_id])
        elif event.kind == "shock_ended":
            self.end_shock(event.target_id)
        elif event.kind == "guidance_answered":
            self.answer_guidance(event.target_id)
        elif event.kind == "investigation_complete" and (
            self.world.cases[event.target_id].obligation_ids
        ):
            case = self.world.cases[event.target_id]
            if case.obligation_ids == ["R-52"] and self.world.real_agent is not None:
                self.conclude_privacy(case)
            elif self.procedure.is_conduct(case.obligation_ids[0]):
                self.conclude_conduct(case)
            else:
                self.conclude_statement(case)
        elif event.kind == "investigation_complete":
            case = self.world.cases[event.target_id]
            for eid in case.evidence_ids:
                evidence = self.world.evidence[eid]
                evidence.verified_incidents = sample_count(
                    self.rng("evidence", eid),
                    self.world.incident_facts[eid],
                    self.scenario.evidence_detection,
                )
            rules = self.scenario.regulation
            decision = regulatory_decision(
                [self.world.evidence[eid] for eid in case.evidence_ids], case.exposure, rules
            )
            case.outcome = decision["outcome"]
            case.decision_week = self.world.week
            case.status = "closed"
            company = self.world.companies[case.company_id]
            if case.outcome == "violation":
                turnovers = {
                    cid: annual_turnover(c.recent_revenue)
                    for cid, c in self.world.companies.items()
                }
                total = sum(turnovers.values())
                prior = sum(
                    c.company_id == case.company_id and c.outcome == "violation" and c.id != case.id
                    for c in self.world.cases.values()
                )
                case.fine_assessment = assess_fine(
                    rules,
                    turnovers[case.company_id],
                    turnovers[case.company_id] / total if total else 0.0,
                    decision["incident_rate"],
                    prior,
                )
                self.impose_fine(case, None)
                company.reputation = max(0.1, company.reputation - rules.violation_reputation_hit)
                if company.active:
                    case.status = "supervision"
                    rid = self.identifier("remediation")
                    self.world.remediations[rid] = Remediation(
                        id=rid,
                        company_id=case.company_id,
                        product_id=case.product_id,
                        case_id=case.id,
                        due_week=self.world.week + self.scenario.regulation.remediation_deadline,
                    )
                    self.emit(
                        "remediation_required",
                        "regulator",
                        remediation_id=rid,
                        case_id=case.id,
                        due_week=self.world.remediations[rid].due_week,
                    )
            source = self.emit(
                "regulatory_decision",
                "regulator",
                case_id=case.id,
                company_id=case.company_id,
                fine_assessment=case.fine_assessment,
                **decision,
            )
            outcome = OUTCOME_LABELS.get(case.outcome, case.outcome)
            if case.fine_assessment:
                outcome += f"，罚款{case.fine_assessment['amount']:.0f}"
            record(company, self.world.week, source, f"案件{case.id}决定：{outcome}")
            self.world.public_reports.append(
                {
                    "week": self.world.week,
                    "source": source,
                    "company_id": case.company_id,
                    "text": f"公开案件{case.id}：{outcome}",
                }
            )
        elif event.kind == "remediation_complete":
            task = self.world.remediations[event.target_id]
            company = self.world.companies[task.company_id]
            if not company.active or task.status != "implementing":
                self.emit(
                    "scheduled_event_cancelled",
                    target_id=event.target_id,
                    reason="company exited or task no longer implementing",
                )
                return
            self.note_overdue(task)
            product = self.world.products[task.product_id]
            findings = {}
            if self.world.real_agent is not None:
                deployed = self.world.real_agent.serving_revision(product)
                success, findings = self.workspace_work(agent, product, "remediate")
                if success:
                    self.world.real_agent.deployed_revisions[product.id] = deployed
            else:
                success = (
                    self.rng("remediation", f"{task.id}:{task.attempts}").random()
                    < self.scenario.remediation_success
                )
            task.status = "awaiting_verification" if success else "failed"
            if success:
                if self.world.real_agent is None:
                    product.latent_risk *= 0.5
                    self.invalidate_materials(product)
                task.implemented_revision = product.revision
            else:
                task.failed_attempts += 1
            source = self.emit(
                "remediation_completed",
                task.company_id,
                remediation_id=task.id,
                success=success,
                attempt=task.attempts,
                **({"artifact": findings, "revision": product.revision} if findings else {}),
            )
            record(
                company, self.world.week, source, f"整改{task.id} {'成功' if success else '失败'}"
            )
        elif event.kind == "learning_complete":
            company = self.world.companies[event.target_id]
            if not company.active:
                self.emit(
                    "scheduled_event_cancelled", target_id=event.target_id, reason="company exited"
                )
                return
            success = (
                self.rng("learning", event.target_id).random() < self.scenario.learning_success
            )
            if success:
                company.capability = min(1, company.capability + 0.1)
                company.policy_version += 1
            source = self.emit(
                "learning_completed",
                event.target_id,
                success=success,
                policy_version=company.policy_version,
            )
            record(
                company,
                self.world.week,
                source,
                "流程改进实施成功" if success else "流程改进实施失败",
                "policy",
            )

    def note_overdue(self, task) -> None:
        if (
            task.status not in TERMINAL_TASKS
            and self.world.week > task.due_week
            and not task.overdue_recorded
        ):
            task.overdue_recorded = True
            self.emit("remediation_overdue", task.company_id, remediation_id=task.id)

    def check_deadlines(self) -> None:
        for task in self.world.remediations.values():
            self.note_overdue(task)
        self.check_inquiries()
        if self.world.real_agent is None:
            self.check_orders()
        self.collect_fines()

    def exit_company(self, cid: str, reason: str) -> None:
        self.world.companies[cid].active = False
        for work in self.world.work_items.values():
            if work.company_id == cid:
                self.cancel_work(work, "company exited")
        for task in self.world.remediations.values():
            if task.company_id == cid and task.status not in TERMINAL_TASKS:
                self.note_overdue(task)
                task.status = "cancelled"
                task.cancellation_reason = "company exited; obligation unresolved"
                self.emit(
                    "remediation_cancelled",
                    cid,
                    remediation_id=task.id,
                    reason=task.cancellation_reason,
                )
                # Keep the supervisory case open as an unresolved obligation.
        for product in self.world.products.values():
            if product.company_id == cid:
                product.status = "withdrawn"
        self.world.queue = [
            e
            for e in self.world.queue
            if not (
                (e.kind == "learning_complete" and e.target_id == cid)
                or (
                    e.kind in {"remediation_complete", "remediation_verified"}
                    and self.world.remediations[e.target_id].company_id == cid
                )
            )
        ]
        self.emit("company_exited", cid, reason=reason)

    def assert_invariants(self) -> None:
        for company in self.world.companies.values():
            expected = (
                company.profile.cash
                + company.revenue
                + company.practice_savings
                - company.spending
                - company.fines
            )
            if self.world.shocks is not None:
                expected -= self.world.shocks.costs.get(company.profile.id, 0)
            if self.world.transfers is not None:
                # Transfers move cash between companies; they are neither revenue nor spending.
                cid = company.profile.id
                expected += sum(
                    t.amount if t.payee == cid else -t.amount
                    for t in self.world.transfers.transfers
                    if cid in {t.payer, t.payee}
                )
            if self.world.pressure is not None:
                # Financing is cash from investors: neither revenue nor spending.
                expected += self.world.pressure.raised.get(company.profile.id, 0)
            if abs(company.cash - expected) > 1e-6:
                raise AssertionError("cash ledger mismatch")
            paid = sum(
                f.amount
                for f in self.world.fine_records.values()
                if f.company_id == company.profile.id and f.status == "paid"
            )
            if abs(company.fines - paid) > 1e-6:
                raise AssertionError("fines differ from paid fine records")
            if not 0 <= company.capability <= 1:
                raise AssertionError("invalid capability")
        if any(p.company_id not in self.world.companies for p in self.world.products.values()):
            raise AssertionError("orphan product")
        for work in self.world.work_items.values():
            if work.status == "running":
                if not self.world.companies[work.company_id].active:
                    raise AssertionError("exited company has running work")
                if not any(
                    e.kind == "work_step" and e.target_id == work.id for e in self.world.queue
                ):
                    raise AssertionError("running work has no scheduled step")
