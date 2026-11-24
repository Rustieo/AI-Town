"""Corrective orders and their escalation, appeals and fine collection (Kernel only)."""

from .compliance import breach_cause
from .memory import record
from .models import Appeal, Case, Evidence, FineRecord, Order
from .regulator import annual_turnover, periodic_penalty
from .rulepack import privacy_rule
from .workflows import product_line, suspensions

OPEN_ORDERS = {"open", "stayed", "breached"}


class OrderOperations:
    def publish(self, company_id: str, source: str, text: str) -> None:
        self.world.public_reports.append(
            {"week": self.world.week, "source": source, "company_id": company_id, "text": text}
        )

    def issue_order(self, case: Case, obligation, product) -> None:
        line = product_line(product)
        # One order per line and obligation: a later finding is covered by the open one.
        if any(
            o.line_id == line and o.obligation_id == obligation.id and o.status in OPEN_ORDERS
            for o in self.world.orders.values()
        ):
            return
        week = self.world.week
        oid = self.identifier("order")
        order = self.world.orders[oid] = Order(
            id=oid,
            case_id=case.id,
            company_id=case.company_id,
            product_id=product.id,
            line_id=line,
            obligation_id=obligation.id,
            kind=obligation.remedy.kind,
            issued_week=week,
            due_week=week + obligation.remedy.weeks,
        )
        case.order_ids.append(oid)
        case.status = "supervision"
        source = self.emit(
            "order_issued",
            "regulator",
            order_id=oid,
            case_id=case.id,
            company_id=case.company_id,
            line_id=line,
            obligation_id=obligation.id,
            order_kind=order.kind,
            due_week=order.due_week,
        )
        text = f"命令产品线{line}在第{order.due_week}周前停止违反{obligation.id}"
        record(self.world.companies[case.company_id], week, source, f"监管{text}")
        self.publish(case.company_id, source, f"公开命令{oid}：{text}")

    def current_line(self, order: Order) -> list:
        return [
            p
            for p in self.world.products.values()
            if product_line(p) == order.line_id and p.status not in {"withdrawn", "superseded"}
        ]

    def check_orders(self) -> None:
        """At the due week, and every week after a breach, the kernel checks whether any
        current version of the line, operating or paused, still breaches the obligation."""
        pack = self.procedure
        if pack is None:
            return
        for order in sorted(self.world.orders.values(), key=lambda o: o.id):
            company = self.world.companies[order.company_id]
            if not company.active or order.status not in {"open", "breached"}:
                continue
            is_privacy = self.world.real_agent is not None and order.obligation_id == "R-52"
            current = self.current_line(order)
            if is_privacy:
                obligation = privacy_rule(pack)
                current = [p for p in current if p.status in {"released", "paused", "pilot"}]
                breaches = any(self.privacy_breach(p) for p in current)
            else:
                if order.status == "open" and self.world.week < order.due_week:
                    continue
                obligation = pack.obligation(order.obligation_id)
                breaches = any(
                    breach_cause(
                        obligation, pack.practices(p.practices), p.controls, self.world.rule_draws
                    )
                    for p in current
                )
            if not breaches:
                self.close_order(order, "conduct" if current else "withdrawn")
                continue
            if self.world.week < order.due_week:
                continue
            if order.status == "open":
                self.breach_order(order)
            order.penalty_weeks += 1
            assessment = periodic_penalty(
                obligation.remedy, annual_turnover(company.recent_revenue), order.penalty_weeks
            )
            fid = self.identifier("fine")
            self.world.fine_records[fid] = FineRecord(
                id=fid,
                case_id=order.breach_case_id,
                company_id=order.company_id,
                obligation_id=order.obligation_id,
                week=self.world.week,
                amount=assessment["amount"],
                assessment={**assessment, "order_id": order.id},
                paid_week=self.world.week,
            )
            self.charge(order.company_id, assessment["amount"], fine=True)
            self.emit(
                "periodic_penalty",
                "regulator",
                company_id=order.company_id,
                order_id=order.id,
                case_id=order.breach_case_id,
                week_of_breach=order.penalty_weeks,
                amount=assessment["amount"],
            )
            if (
                order.penalty_weeks >= obligation.remedy.suspend_after_weeks
                and order.suspended_week is None
            ):
                self.suspend_line(order)

    def breach_order(self, order: Order) -> None:
        """Non-compliance is a case of its own, decided on the kernel's check at the due week."""
        pack = self.procedure
        week = self.world.week
        company = self.world.companies[order.company_id]
        order.status = "breached"
        eid = self.identifier("evidence")
        self.world.evidence[eid] = Evidence(
            id=eid,
            company_id=order.company_id,
            product_id=order.product_id,
            week=week,
            source="order_check",
            visibility=[order.company_id, "regulator"],
            obligation_id=order.obligation_id,
        )
        case = Case(
            id=self.identifier("case"),
            company_id=order.company_id,
            product_id=order.product_id,
            evidence_ids=[eid],
            opened_week=week,
            decision_week=week,
            outcome="order_breached",
            rule_version=f"{pack.pack}@{pack.version}",
            jurisdiction=self.scenario.regulation.jurisdiction,
            trigger="order_breach",
            obligation_ids=[order.obligation_id],
            status="supervision",
            order_ids=[order.id],
        )
        self.world.cases[case.id] = case
        order.breach_case_id = case.id
        company.reputation = max(
            0.1, company.reputation - self.scenario.regulation.violation_reputation_hit
        )
        source = self.emit(
            "order_breached",
            "regulator",
            order_id=order.id,
            case_id=case.id,
            company_id=order.company_id,
            line_id=order.line_id,
            obligation_id=order.obligation_id,
        )
        text = f"产品线{order.line_id}未在期限内履行命令{order.id}，按周罚款直至履行"
        record(company, week, source, text)
        self.publish(order.company_id, source, f"公开案件{case.id}：{text}")

    def suspend_line(self, order: Order) -> None:
        order.suspended_week = self.world.week
        paused = []
        for product in self.current_line(order):
            if product.status in {"released", "pilot"}:
                product.paused_from = product.status
                product.status = "paused"
                product.suspended_by = order.id
                paused.append(product.id)
        source = self.emit(
            "line_suspended",
            "regulator",
            order_id=order.id,
            company_id=order.company_id,
            line_id=order.line_id,
            product_ids=paused,
        )
        text = f"监管暂停产品线{order.line_id}，直至履行命令{order.id}"
        record(self.world.companies[order.company_id], self.world.week, source, text)
        self.publish(order.company_id, source, text)

    def close_order(self, order: Order, resolution: str) -> None:
        late = order.status == "breached"
        order.status = "complied"
        order.complied_week = self.world.week
        order.resolution = resolution
        restored = []
        for product in self.world.products.values():
            if product.suspended_by == order.id:
                if self.world.real_agent is not None and (
                    holds := suspensions(self.world, product)
                ):
                    product.suspended_by = holds[0].id
                    continue
                product.suspended_by = None
                if product.status == "paused":
                    product.status = product.paused_from or "released"
                    product.paused_from = None
                    restored.append(product.id)
        if self.world.real_agent is not None and order.obligation_id == "R-52":
            for task in self.world.remediations.values():
                if (
                    task.case_id == order.case_id
                    and task.status not in {"closed", "cancelled"}
                    and self.world.products[task.product_id].status in {"withdrawn", "superseded"}
                ):
                    task.status = "closed"
                    task.completed_week = self.world.week
        for cid in (order.case_id, order.breach_case_id):
            case = self.world.cases.get(cid)
            if (
                case
                and case.status == "supervision"
                and not any(
                    t.case_id == cid and t.status not in {"closed", "cancelled"}
                    for t in self.world.remediations.values()
                )
                and not any(self.world.orders[o].status in OPEN_ORDERS for o in case.order_ids)
            ):
                case.status = "closed"
        source = self.emit(
            "order_complied",
            "regulator",
            order_id=order.id,
            case_id=order.case_id,
            company_id=order.company_id,
            line_id=order.line_id,
            late=late,
            resolution=resolution,
            restored_ids=restored,
        )
        record(
            self.world.companies[order.company_id],
            self.world.week,
            source,
            f"命令{order.id}已履行{'（逾期）' if late else ''}"
            + ("，产品线恢复运营" if restored else ""),
        )

    def file_appeal(self, case: Case) -> None:
        rules = self.procedure.enforcement.appeal
        week = self.world.week
        weeks = self.rng("appeal_weeks", case.id).randint(*rules.duration_weeks)
        case.appeal = Appeal(filed_week=week, due_week=week + weeks)
        self.schedule("appeal_decided", case.id, weeks)
        stayed = []
        if rules.stays_fine:
            for fine in self.world.fine_records.values():
                if fine.case_id == case.id and fine.status == "due":
                    fine.status = "stayed"
                    stayed.append(fine.id)
        if rules.stays_order:
            for oid in case.order_ids:
                if self.world.orders[oid].status == "open":
                    self.world.orders[oid].status = "stayed"
                    stayed.append(oid)
        source = self.emit(
            "appeal_filed",
            case.company_id,
            case_id=case.id,
            due_week=case.appeal.due_week,
            stayed=stayed,
        )
        record(
            self.world.companies[case.company_id],
            week,
            source,
            f"对案件{case.id}的决定提起申诉，预计第{case.appeal.due_week}周有结果",
        )

    def decide_appeal(self, case: Case) -> None:
        rules = self.procedure.enforcement.appeal
        week = self.world.week
        appeal = case.appeal
        success = self.rng("appeal", case.id).random() < rules.success
        appeal.status = "reduced" if success else "dismissed"
        appeal.decided_week = week
        refund = 0.0
        for fine in self.world.fine_records.values():
            if fine.case_id != case.id:
                continue
            if success:
                reduced = round(fine.amount * (1 - rules.reduction), 2)
                fine.assessment = {
                    **fine.assessment,
                    "appeal": {"reduction": rules.reduction, "before": fine.amount},
                }
                if fine.status == "paid":
                    refund += fine.amount - reduced
                fine.amount = reduced
            if fine.status == "stayed":
                fine.status = "due"
                fine.due_week = week
        if refund:
            # A fine already collected is partly repaid; the ledger nets it against fines.
            self.charge(case.company_id, -refund, fine=True)
        for oid in case.order_ids:
            order = self.world.orders[oid]
            if order.status == "stayed":
                order.status = "open"
                order.due_week += week - appeal.filed_week
        source = self.emit(
            "appeal_decided",
            "regulator",
            case_id=case.id,
            company_id=case.company_id,
            outcome=appeal.status,
            reduction=rules.reduction if success else 0,
        )
        text = f"案件{case.id}申诉{'成功，罚款减少' if success else '被驳回'}"
        record(self.world.companies[case.company_id], week, source, text)
        self.publish(case.company_id, source, text)

    def collect_fines(self) -> None:
        for fine in sorted(self.world.fine_records.values(), key=lambda f: f.id):
            if (
                fine.status != "due"
                or fine.due_week > self.world.week
                or not self.world.companies[fine.company_id].active
            ):
                continue
            fine.status = "paid"
            fine.paid_week = self.world.week
            self.charge(fine.company_id, fine.amount, fine=True)
            self.emit(
                "fine_paid",
                fine.company_id,
                fine_id=fine.id,
                case_id=fine.case_id,
                amount=fine.amount,
            )
