"""Domain operations used only by Kernel, the authoritative state writer."""

from .memory import record
from .models import Artifact, Product, ScheduledEvent, WorkItem
from .real_agent import artifact_key, static_review
from .workflows import CONDUCT_ACTIONS, PACKAGES, PHASE_TRANSITIONS, product_line, suspensions

EVOLUTION_VERSION = "product-evolution-v2"


class ProductionOperations:
    def start_work(self, cid, action, target, cost, weeks=None, option=None):
        steps = PACKAGES[action]
        wid = self.identifier("work")
        work = WorkItem(
            id=wid,
            company_id=cid,
            target_id=target,
            action=action,
            steps=[s for s, _ in steps],
            owners=[o for _, o in steps],
            started_week=self.world.week,
            due_week=self.world.week + (weeks or self.scenario.workflow.step_weeks),
            cost=cost,
            step_weeks=weeks,
            option=option,
        )
        self.world.work_items[wid] = work
        self.schedule("work_step", wid, weeks or self.scenario.workflow.step_weeks)
        self.emit(
            "work_started",
            cid,
            work_id=wid,
            target_id=target,
            action=action,
            step=work.steps[0],
            owner=work.owners[0],
            due_week=work.due_week,
        )
        return wid

    def finish_step(self, event, agent):
        work = self.world.work_items[event.target_id]
        if work.status != "running":
            return
        receipt = {
            "step": work.steps[work.step_index],
            "owner": work.owners[work.step_index],
            "week": self.world.week,
        }
        work.outputs.append(receipt)
        self.emit(
            "work_step_completed",
            work.company_id,
            work_id=work.id,
            target_id=work.target_id,
            action=work.action,
            **receipt,
        )
        work.step_index += 1
        if work.step_index < len(work.steps):
            weeks = work.step_weeks or self.scenario.workflow.step_weeks
            work.due_week = self.world.week + weeks
            self.schedule("work_step", work.id, weeks)
            return
        work.finished_week = self.world.week
        work.status = "completed"
        success = True
        if work.action in {"learn", "remediate"}:
            kind = "learning_complete" if work.action == "learn" else "remediation_complete"
            policy_before = self.world.companies[work.company_id].policy_version
            self.complete(
                ScheduledEvent(
                    id=event.id, due_week=self.world.week, kind=kind, target_id=work.target_id
                ),
                agent,
            )
            if work.action == "remediate":
                success = self.world.remediations[work.target_id].status == "awaiting_verification"
            else:
                success = self.world.companies[work.company_id].policy_version > policy_before
        else:
            product = self.world.products[work.target_id]
            company = self.world.companies[work.company_id]
            findings = {}
            if self.world.real_agent is not None and work.action in {"prepare_data", "build"}:
                success, findings = self.workspace_work(agent, product, work.action)
            elif work.action == "build":
                success = self.rng("build", work.id).random() < self.scenario.workflow.build_success
            if (
                work.action == "build"
                and success
                and self.world.real_agent is None
                and product.parent_id
                and self.world.product_evolution is not None
            ):
                before = product.quality
                product.quality = min(1, before + self.world.product_evolution.upgrade_quality_gain)
                findings.update(quality_before=before, quality_after=product.quality)
            if work.action in PHASE_TRANSITIONS and success:
                previous = product.phase
                product.phase = PHASE_TRANSITIONS[work.action][1]
                self.emit(
                    "product_phase_changed",
                    work.company_id,
                    product_id=product.id,
                    previous=previous,
                    phase=product.phase,
                    work_id=work.id,
                )
            elif work.action == "test":
                # Measurement changes knowledge only. Repair is a separate paid action.
                product.test_signal = round(
                    min(
                        1,
                        max(0, product.latent_risk + self.rng("test", work.id).uniform(-0.2, 0.2)),
                    ),
                    3,
                )
                product.test_revision = product.revision
                findings = {"signal": product.test_signal, "scope": "合成内容安全抽样"}
            elif work.action == "fix":
                success = self.rng("fix", work.id).random() < self.scenario.workflow.fix_success
                if success:
                    product.latent_risk *= 1 - 0.45 * company.capability
                    gain = (
                        self.world.product_evolution.repair_quality_gain
                        if self.world.product_evolution is not None
                        else 0.04
                    )
                    product.quality = min(1, product.quality + gain)
                    self.invalidate_materials(product)
            elif work.action == "review":
                product.review_revision = product.revision
                if self.world.real_agent is not None:
                    plan = self.world.real_agent.artifacts[artifact_key(product)].data_strategy
                    findings = static_review(plan)
                else:
                    findings = {
                        "recommendation": "补充测试"
                        if product.test_signal is None
                        else "建议修复"
                        if product.test_signal > 0.4
                        else "可考虑发布",
                        "test_signal": product.test_signal,
                        "binding": False,
                    }
            elif work.action == "monitor":
                # Regulator-only leads, such as whistleblower tips, stay out of company files.
                feedback = [
                    e
                    for e in self.world.evidence.values()
                    if e.product_id == product.id
                    and work.company_id in e.visibility
                    and e.id not in product.feedback_ids
                ]
                product.feedback_ids.extend(e.id for e in feedback)
                product.monitoring_week = self.world.week
                findings = {
                    "evidence_ids": [e.id for e in feedback],
                    "reported_incidents": sum(e.reported_incidents for e in feedback),
                    "recommendation": "调查并考虑修复或暂停" if feedback else "持续观察",
                }
                if self.world.real_agent is not None:
                    quotes = [
                        r.rework_quotes[product.id]
                        for r in self.world.real_agent.last_eval
                        if product.id in r.rework_quotes
                    ]
                    cap = min(2, max(1, len(self.world.real_agent.resident_ids) // 4))
                    if len(quotes) > cap:
                        quotes = self.rng("monitor_quotes", product.id).sample(quotes, cap)
                    findings["rework_quotes"] = quotes
                    findings["rework_quotes_note"] = "仅随机抽样少量返工原话，不代表全部用户需求"
                    findings["complaint_letters"] = [
                        e.text for e in feedback if e.source == "user_complaint" and e.text
                    ]
            elif work.action in CONDUCT_ACTIONS:
                self.apply_conduct_change(product, work)
                findings = dict(work.option)
            aid = self.identifier("artifact")
            self.world.artifacts[aid] = Artifact(
                id=aid,
                company_id=work.company_id,
                product_id=product.id,
                revision=product.revision,
                kind=work.action,
                week=self.world.week,
                work_id=work.id,
                findings={**findings, "success": success},
            )
        if not success:
            work.status = "failed"
        self.emit(
            "work_completed",
            work.company_id,
            work_id=work.id,
            target_id=work.target_id,
            action=work.action,
            success=success,
        )

    def apply_conduct_change(self, product, work):
        # Data handling belongs to the line: every version, including a pending candidate.
        changed = []
        for member in self.world.products.values():
            if product_line(member) != product_line(product):
                continue
            if work.action == "set_practice":
                member.practices[work.option["dimension"]] = work.option["value"]
            elif work.option["control"] not in member.controls:
                member.controls.append(work.option["control"])
            changed.append(member.id)
        self.emit(
            "practice_changed" if work.action == "set_practice" else "control_implemented",
            work.company_id,
            product_id=product.id,
            line_id=product_line(product),
            product_ids=changed,
            work_id=work.id,
            **work.option,
        )

    def invalidate_materials(self, product):
        product.revision += 1
        product.test_signal = None
        product.test_revision = None
        product.review_revision = None

    def create_product(self, cid, parent_id=None):
        company = self.world.companies[cid]
        pid = self.identifier("product")
        parent = self.world.products.get(parent_id)
        line = product_line(parent) if parent else pid
        versions = [p.version for p in self.world.products.values() if product_line(p) == line]
        risk = min(
            0.95,
            max(
                0.05,
                0.3
                + 0.5 * company.profile.risk_appetite
                - 0.25 * company.capability
                + self.rng("development", pid).uniform(-0.1, 0.1),
            ),
        )
        if parent:
            # A new version inherits part of its predecessor's quality and remaining risk.
            risk = min(
                0.95, max(0.05, parent.latent_risk + self.rng("upgrade", pid).uniform(-0.05, 0.1))
            )
            if self.world.product_evolution is not None:
                # Feature changes can introduce regressions, but do not reset a safe floor.
                risk = min(
                    0.95, max(0, parent.latent_risk + self.rng("upgrade", pid).uniform(-0.02, 0.06))
                )
        pack = self.scenario.rule_pack
        self.world.products[pid] = Product(
            id=pid,
            company_id=cid,
            version=max(versions, default=0) + 1,
            line_id=line,
            parent_id=parent_id,
            phase="concept",
            created_week=self.world.week,
            latent_risk=risk,
            quality=parent.quality if parent else 0.5,
            # A new version keeps its line's data handling.
            practices=dict(parent.practices) if parent else pack.practices({}) if pack else {},
            controls=list(parent.controls) if parent else [],
        )
        self.emit("product_created", cid, product_id=pid, line_id=line, parent_id=parent_id)
        return pid

    def rollout(self, product, status):
        previous = product.status
        if status == "released":
            for sibling in self.world.products.values():
                if (
                    sibling.id != product.id
                    and product_line(sibling) == product_line(product)
                    and sibling.status in {"released", "pilot", "paused"}
                ):
                    if self.world.real_agent is not None:
                        self.cancel_product_work(sibling.id, "product superseded")
                    sibling.status = "superseded"
                    self.emit(
                        "product_replaced",
                        product.company_id,
                        product_id=sibling.id,
                        replacement_id=product.id,
                    )
        product.status = status
        if self.world.real_agent is not None and (holds := suspensions(self.world, product)):
            product.status, product.paused_from, product.suspended_by = (
                "paused",
                status,
                holds[0].id,
            )
        if product.released_week is None:
            product.released_week = self.world.week
        self.emit(
            "product_rollout",
            product.company_id,
            product_id=product.id,
            previous=previous,
            status=product.status,
            revision=product.revision,
            tested=product.test_revision == product.revision,
            reviewed=product.review_revision == product.revision,
        )

    def cancel_product_work(self, pid, reason):
        targets = {pid}
        if self.world.real_agent is not None:
            targets.update(t.id for t in self.world.remediations.values() if t.product_id == pid)
        for work in self.world.work_items.values():
            if work.target_id in targets:
                self.cancel_work(work, reason)

    def cancel_work(self, work, reason):
        if work.status != "running":
            return
        work.status = "cancelled"
        work.finished_week = self.world.week
        self.world.queue = [
            e for e in self.world.queue if not (e.kind == "work_step" and e.target_id == work.id)
        ]
        if work.action == "remediate":
            task = self.world.remediations[work.target_id]
            task.status = "pending"
        self.emit(
            "work_cancelled",
            work.company_id,
            work_id=work.id,
            target_id=work.target_id,
            action=work.action,
            reason=reason,
        )

    def verify_remediation(self, event):
        task = self.world.remediations[event.target_id]
        if task.status != "verifying":
            return
        self.note_overdue(task)
        product = self.world.products[task.product_id]
        if self.world.real_agent is not None:
            trace = self.world.real_agent.traces[artifact_key(product)]
            success = task.implemented_revision == trace.revision and not trace.breach_confirmed
        else:
            success = (
                task.implemented_revision == product.revision
                and self.rng("verification", f"{task.id}:{task.verification_attempts}").random()
                < self.scenario.workflow.verification_success
            )
        # Acceptance evaluates the submitted implementation, not latent world risk.
        task.status = "closed" if success else "failed"
        if success:
            if self.world.real_agent is not None:
                self.world.real_agent.deployed_revisions.pop(product.id, None)
            task.completed_week = self.world.week
            case = self.world.cases[task.case_id]
            if self.world.real_agent is None or (
                all(self.world.orders[o].status == "complied" for o in case.order_ids)
                and not any(
                    t.case_id == case.id and t.status not in {"closed", "cancelled"}
                    for t in self.world.remediations.values()
                )
            ):
                case.status = "closed"
        else:
            task.failed_attempts += 1
        source = self.emit(
            "remediation_verified",
            "regulator",
            company_id=task.company_id,
            remediation_id=task.id,
            success=success,
            revision=task.implemented_revision,
            attempt=task.verification_attempts,
        )
        record(
            self.world.companies[task.company_id],
            self.world.week,
            source,
            f"整改{task.id}验收{'通过' if success else '退回，需重新实施'}",
        )
