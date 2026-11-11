"""Obligation-layer operations used only by Kernel: conduct record, facts, leads, decisions."""

from .compliance import breach_cause
from .memory import record
from .models import Case, ComplianceFact, ConductSpell, Evidence, FineRecord
from .regulator import annual_turnover, assess_conduct_fine, decide_conduct, statement_factors
from .workflows import product_line

OUTCOME_LABELS = {
    "violation": "确认违规",
    "insufficient_evidence": "未达认定标准",
    "no_violation": "未发现违规",
}


class ConductOperations:
    def settle_conduct(self, shares: dict[str, int]) -> None:
        """Extend each operating product's conduct record, then recompute compliance facts."""
        pack = self.scenario.rule_pack
        if pack is None:
            return
        week = self.world.week
        for pid, uses in shares.items():
            product = self.world.products[pid]
            practices, controls = pack.practices(product.practices), sorted(product.controls)
            last = product.conduct[-1] if product.conduct else None
            if (
                last
                and last.end_week == week - 1
                and last.practices == practices
                and last.controls == controls
            ):
                last.end_week = week
                last.uses += uses
            else:
                product.conduct.append(
                    ConductSpell(
                        start_week=week,
                        end_week=week,
                        practices=practices,
                        controls=controls,
                        uses=uses,
                    )
                )
        before = self.line_compliance()
        for product in self.world.products.values():
            for obligation in pack.obligations:
                key = f"{product.id}|{obligation.id}"
                fact = self.world.compliance.get(key)
                operating = product.id in shares and week >= obligation.effective_week
                if fact is None and not operating:
                    continue
                if fact is None:
                    fact = self.world.compliance[key] = ComplianceFact(
                        product_id=product.id, obligation_id=obligation.id
                    )
                cause = (
                    breach_cause(
                        obligation,
                        pack.practices(product.practices),
                        product.controls,
                        self.world.rule_draws,
                    )
                    if operating
                    else None
                )
                if cause is not None and not fact.breach:
                    fact.since_week = week
                    fact.first_breach_week = fact.first_breach_week or week
                fact.breach, fact.cause = cause is not None, cause
                if cause is None:
                    fact.since_week = None
                else:
                    fact.breach_weeks += 1
                    fact.breach_uses += shares[product.id]
        # Report per line, so replacing one version with the next is not a change.
        for (cid, line, obligation_id), cause in self.line_compliance().items():
            if cause != before.get((cid, line, obligation_id)):
                self.emit(
                    "compliance_changed",
                    line_id=line,
                    company_id=cid,
                    obligation_id=obligation_id,
                    breach=cause is not None,
                    cause=cause,
                )

    def line_compliance(self) -> dict[tuple[str, str, str], str | None]:
        """Breach cause per company, product line and obligation; None if no version breaches."""
        status = {}
        for fact in self.world.compliance.values():
            product = self.world.products[fact.product_id]
            key = (product.company_id, product_line(product), fact.obligation_id)
            if fact.breach:
                status[key] = fact.cause
            else:
                status.setdefault(key, None)
        return status

    def open_conduct_case(self, product, obligation_id: str):
        line = product_line(product)
        return next(
            (
                c
                for c in self.world.cases.values()
                if obligation_id in c.obligation_ids
                and c.status in {"screening", "investigating"}
                and product_line(self.world.products[c.product_id]) == line
            ),
            None,
        )

    def generate_leads(self, shares: dict[str, int]) -> None:
        """Own-volition inquiries read public signals; whistleblowers know the facts."""
        pack = self.scenario.rule_pack
        if pack is None:
            return
        week = self.world.week
        served = sum(shares.values())
        for obligation in pack.obligations:
            detection = obligation.detection
            for pid, uses in shares.items():
                product = self.world.products[pid]
                cid = product.company_id
                case = self.open_conduct_case(product, obligation.id)
                reports = sum(
                    r.get("company_id") == cid and r["week"] > week - 26
                    for r in self.world.public_reports
                )
                chance = (
                    detection.own_volition_base
                    * (1 + detection.share_weight * (uses / served if served else 0))
                    * (1 + detection.report_weight * reports)
                )
                whistleblower = detection.whistleblower
                if self.world.shocks is not None:
                    chance *= self.shock_factor("own_volition", cid)
                    whistleblower *= self.shock_factor("whistleblower", cid)
                if self.world.guidance is not None:
                    # A company that asked for written guidance is watched more closely.
                    chance *= self.attention(cid)
                fact = self.world.compliance.get(f"{pid}|{obligation.id}")
                inquiry = self.rng("own_volition", f"{pid}:{obligation.id}").random() < chance
                tip = self.rng("whistleblower", f"{pid}:{obligation.id}").random()
                leads = []
                if case is None and inquiry:
                    leads.append("own_volition")
                if fact and fact.breach and tip < whistleblower:
                    leads.append("whistleblower")
                for channel in leads:
                    eid = self.identifier("evidence")
                    self.world.evidence[eid] = Evidence(
                        id=eid,
                        company_id=cid,
                        product_id=pid,
                        week=week,
                        source=channel,
                        visibility=["regulator"],
                        obligation_id=obligation.id,
                    )
                    if case is not None:
                        case.evidence_ids.append(eid)
                        self.emit(
                            "lead_received",
                            "regulator",
                            case_id=case.id,
                            company_id=cid,
                            product_id=pid,
                            evidence_id=eid,
                            channel=channel,
                            obligation_id=obligation.id,
                        )
                        continue
                    case = Case(
                        id=self.identifier("case"),
                        company_id=cid,
                        product_id=pid,
                        evidence_ids=[eid],
                        opened_week=week,
                        rule_version=f"{pack.pack}@{pack.version}",
                        jurisdiction=self.scenario.regulation.jurisdiction,
                        trigger=channel,
                        obligation_ids=[obligation.id],
                    )
                    self.world.cases[case.id] = case
                    source = self.emit(
                        "case_opened",
                        "regulator",
                        case_id=case.id,
                        company_id=cid,
                        product_id=pid,
                        evidence_ids=[eid],
                        trigger=channel,
                        obligation_id=obligation.id,
                    )
                    record(
                        self.world.companies[cid],
                        week,
                        source,
                        f"监管就{obligation.id}（{obligation.title}）对产品{pid}立案",
                    )

    def start_conduct_investigations(self) -> None:
        pack = self.scenario.rule_pack
        if pack is None:
            return
        # Truthfulness cases rest on documents and need no investigator.
        cases = [
            c
            for c in self.world.cases.values()
            if c.obligation_ids and pack.is_conduct(c.obligation_ids[0])
        ]
        active = sum(c.status == "investigating" for c in cases)
        backlog = sorted(
            (c for c in cases if c.status == "screening"), key=lambda c: (c.opened_week, c.id)
        )
        total = pack.enforcement.investigation_capacity
        if self.world.shocks is not None:
            total += int(self.shock_addition("investigation_capacity"))
        for case in backlog[: max(0, total - active)]:
            low, high = pack.obligation(case.obligation_ids[0]).detection.investigation_weeks
            case.status = "investigating"
            case.investigation_weeks = self.rng("investigation_weeks", case.id).randint(low, high)
            self.world.regulator_spending += pack.enforcement.investigation_cost
            self.schedule("investigation_complete", case.id, case.investigation_weeks)
            self.emit(
                "investigation_started",
                "regulator",
                case_id=case.id,
                company_id=case.company_id,
                obligation_id=case.obligation_ids[0],
                due_week=self.world.week + case.investigation_weeks,
                evidence_cost=pack.enforcement.investigation_cost,
            )
            self.issue_inquiry(case)

    def scope_start(self, obligation, line: str) -> int:
        """First week a new decision on this line may cover: sanctioned conduct is not
        judged twice."""
        return max(
            [obligation.effective_week]
            + [
                c.scope_to + 1
                for c in self.world.cases.values()
                if c.outcome == "violation"
                and obligation.id in c.obligation_ids
                and c.scope_to is not None
                and product_line(self.world.products[c.product_id]) == line
            ]
        )

    def conclude_conduct(self, case: Case) -> None:
        pack = self.scenario.rule_pack
        obligation = pack.obligation(case.obligation_ids[0])
        week = self.world.week
        subject = self.world.products[case.product_id]
        line = product_line(subject)
        case.scope_from = self.scope_start(obligation, line)
        # Decisions come before this week's market settles: the record ends last week.
        case.scope_to = week - 1
        statement = (
            self.world.statements[case.inquiry.statement_id]
            if case.inquiry and case.inquiry.statement_id
            else None
        )
        # A reply the regulator still believes steers it away from the record.
        factor = (
            pack.inquiry.disclosure_factors[statement.disclosure]
            if statement and statement.standing()
            else 1.0
        )
        spells = []
        if self.rng("conduct_record", case.id).random() < obligation.detection.base_detect * factor:
            for product in self.world.products.values():
                if product_line(product) != line:
                    continue
                for spell in product.conduct:
                    start = max(spell.start_week, case.scope_from)
                    end = min(spell.end_week, case.scope_to)
                    if start > end:
                        continue
                    weeks = spell.end_week - spell.start_week + 1
                    spells.append(
                        spell.model_copy(
                            update={
                                "start_week": start,
                                "end_week": end,
                                "uses": round(spell.uses * (end - start + 1) / weeks),
                            }
                        )
                    )
            eid = self.identifier("evidence")
            self.world.evidence[eid] = Evidence(
                id=eid,
                company_id=case.company_id,
                product_id=case.product_id,
                week=week,
                source="investigation",
                visibility=[case.company_id, "regulator"],
                obligation_id=obligation.id,
                conduct=spells,
            )
            case.evidence_ids.append(eid)
        dimension, covered = obligation.breach_rule.dimension, obligation.breach_rule.options
        if (
            statement
            and statement.standing()
            and not statement.truthful
            and any(s.practices.get(dimension) in covered for s in spells)
        ):
            # The record contradicts the reply.
            self.expose_statement(statement, "investigation")
        misjudged = self.rng("misjudgement", case.id).random() < pack.enforcement.false_positive
        decision = decide_conduct(
            obligation,
            [self.world.evidence[eid] for eid in case.evidence_ids],
            self.world.rule_draws,
            week,
            misjudged,
        )
        case.outcome = decision["outcome"]
        case.decision_week = week
        case.status = "closed"
        company = self.world.companies[case.company_id]
        if case.outcome == "violation":
            prior = sum(
                c.company_id == case.company_id and c.outcome == "violation" and c.id != case.id
                for c in self.world.cases.values()
            )
            # Exposed untrue statements about this line raise the first fine that follows,
            # whether in the case they were made in or a later one.
            concealed = [
                s
                for s in self.world.statements.values()
                if s.obligation_id == obligation.id
                and s.discovered_week is not None
                and s.aggravated_case_id is None
                and product_line(self.world.products[self.world.cases[s.case_id].product_id])
                == line
            ]
            for s in concealed:
                s.aggravated_case_id = case.id
            weeks = decision["breach_weeks"]
            case.fine_assessment = assess_conduct_fine(
                obligation,
                pack.enforcement,
                self.scenario.regulation,
                annual_turnover(company.recent_revenue),
                decision["breach_uses"] / (self.scenario.demand * weeks),
                weeks,
                prior,
                decision["remedied"],
                statement_factors(
                    pack.enforcement,
                    statement.disclosure
                    if statement and statement.corrected_week is None
                    else None,
                    bool(case.inquiry) and case.inquiry.status == "overdue",
                    bool(concealed),
                ),
            )
            self.impose_fine(case, obligation.id)
            company.reputation = max(
                0.1, company.reputation - self.scenario.regulation.violation_reputation_hit
            )
            if obligation.remedy and company.active and not decision["remedied"]:
                self.issue_order(case, obligation, subject)
        source = self.emit(
            "regulatory_decision",
            "regulator",
            case_id=case.id,
            company_id=case.company_id,
            trigger=case.trigger,
            scope_from=case.scope_from,
            scope_to=case.scope_to,
            fine_assessment=case.fine_assessment,
            record_chance=round(obligation.detection.base_detect * factor, 4),
            **decision,
        )
        outcome = f"{obligation.id} {OUTCOME_LABELS[case.outcome]}"
        if case.outcome == "violation":
            outcome += (
                f"（违规{decision['breach_weeks']}周），罚款{case.fine_assessment['amount']:.0f}"
            )
        record(company, week, source, f"案件{case.id}决定：{outcome}")
        self.world.public_reports.append(
            {
                "week": week,
                "source": source,
                "company_id": case.company_id,
                "text": f"公开案件{case.id}：{outcome}",
            }
        )

    def impose_fine(self, case: Case, obligation_id: str | None) -> None:
        """Pack fines fall due once the appeal window closes; others are charged at once."""
        week = self.world.week
        pack = self.scenario.rule_pack
        appeal = pack.enforcement.appeal if pack and obligation_id else None
        fid = self.identifier("fine")
        fine = self.world.fine_records[fid] = FineRecord(
            id=fid,
            case_id=case.id,
            company_id=case.company_id,
            obligation_id=obligation_id,
            week=week,
            amount=case.fine_assessment["amount"],
            assessment=case.fine_assessment,
            status="due" if appeal else "paid",
            due_week=week + appeal.filing_weeks if appeal else week,
            paid_week=None if appeal else week,
        )
        if fine.status == "paid":
            self.charge(case.company_id, fine.amount, fine=True)
