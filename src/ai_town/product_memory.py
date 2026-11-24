"""Product-line experience, projected by Kernel and read without evaluator access.

All owner-visible lifecycle events remain in the archive. Decision context keeps adverse
lines and the positive top three / bottom three released, unpunished lines. Net contribution
is revenue + practice savings - attributable operating/action costs - net paid fines;
company-wide overhead, financing and transfers are not allocated to products. Ranking is
descriptive, not a causal estimate. No model calls or world-economic effects occur here.
"""

from copy import deepcopy

from .encoding import encode
from .models import ProductExperience
from .observations import TRIMS

MEMORY_VERSION = "product-memory-v5"


def canonical(value):
    """Independent JSON values; integer-valued floats cannot change budgets after resume."""
    if isinstance(value, dict):
        return {key: canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        return [canonical(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


# Explicit allowlists: adding an event field must never grant the agent new knowledge.
FIELDS = {
    "product_created": ("parent_id",),
    "product_phase_changed": ("previous", "phase", "work_id"),
    "product_rollout": ("previous", "status", "revision", "tested", "reviewed"),
    "product_replaced": ("replacement_id",),
    "product_rolled_back": ("restored_id",),
    "action_executed": ("action", "target_id", "cost", "reason", "option"),
    "work_started": ("work_id", "action", "step", "due_week"),
    "work_step_completed": ("work_id", "action", "step"),
    "work_completed": ("work_id", "action", "success"),
    "work_cancelled": ("work_id", "action", "reason"),
    "practice_changed": ("dimension", "value", "work_id"),
    "control_implemented": ("control", "work_id"),
    "complaint_received": ("reported_incidents", "evidence_id", "revision", "excerpt"),
    "case_opened": ("case_id", "obligation_id"),
    "investigation_started": ("case_id", "obligation_id", "due_week"),
    "inquiry_issued": ("case_id", "obligation_id", "due_week"),
    "inquiry_overdue": ("case_id",),
    "statement_submitted": ("case_id", "statement_id", "obligation_id", "disclosure"),
    "statement_corrected": ("case_id", "statement_id"),
    "regulatory_decision": ("case_id", "outcome"),
    "remediation_required": ("case_id", "remediation_id", "due_week", "revision", "notice"),
    "remediation_completed": ("remediation_id", "success", "attempt", "revision"),
    "remediation_submitted": ("remediation_id", "revision"),
    "remediation_verified": ("remediation_id", "success", "revision", "attempt"),
    "remediation_overdue": ("remediation_id",),
    "remediation_cancelled": ("remediation_id", "reason"),
    "order_issued": ("order_id", "case_id", "obligation_id", "due_week", "order_kind"),
    "order_breached": ("order_id", "case_id", "obligation_id"),
    "order_complied": ("order_id", "case_id", "late", "resolution"),
    "line_suspended": ("order_id", "case_id", "product_ids"),
    "periodic_penalty": ("order_id", "case_id", "amount", "week_of_breach"),
    "fine_paid": ("fine_id", "case_id", "amount"),
    "appeal_filed": ("case_id", "due_week"),
    "appeal_decided": ("case_id", "outcome", "reduction"),
    "market_settled": (
        "uses",
        "complaints",
        "revenue",
        "practice_savings",
        "control_upkeep",
        "usage_cost",
    ),
}


def product_for(world, data):
    """Resolve owned work, case or remediation identifiers without reading hidden facts."""
    pid = data.get("product_id") or data.get("target_id")
    if pid in world.products:
        return world.products[pid]
    for key, collection in (
        ("case_id", world.cases),
        ("remediation_id", world.remediations),
        ("order_id", world.orders),
        ("statement_id", world.statements),
        ("work_id", world.work_items),
    ):
        item = collection.get(data.get(key) or pid)
        if item is not None:
            if hasattr(item, "product_id"):
                return world.products.get(item.product_id)
            return product_for(
                world,
                {
                    "target_id": getattr(item, "target_id", None),
                    "case_id": getattr(item, "case_id", None),
                },
            )
    return None


def capture(world, event):
    """Called only by Kernel.emit, after the event's state mutation, without new events."""
    state = world.product_memory
    if state is not None and event.kind == "company_exited":
        for experience in state.lines.values():
            if experience.company_id == event.actor:
                experience.timeline.append(
                    {
                        "id": event.id,
                        "week": event.week,
                        "event": event.kind,
                        "product_id": experience.line_id,
                        "data": {"reason": event.data["reason"]},
                    }
                )
        return
    if state is None or event.kind not in FIELDS:
        return
    product = product_for(world, event.data)
    if product is None:
        return
    line = product.line_id or product.id
    experience = state.lines.setdefault(
        line, ProductExperience(company_id=product.company_id, line_id=line)
    )
    if product.id not in experience.product_ids:
        experience.product_ids.append(product.id)
    data = {key: deepcopy(event.data[key]) for key in FIELDS[event.kind] if key in event.data}
    if event.kind == "remediation_completed" and "artifact" in event.data:
        data["artifact"] = {
            key: deepcopy(value)
            for key, value in event.data["artifact"].items()
            if key in {"selected_sources", "sanitization_mode", "focus_strategy"}
        }
    if event.kind == "product_created":
        data["version"] = product.version
        if world.real_agent is None:
            data["quality"] = product.quality
    if event.kind == "product_rollout" and world.real_agent is not None:
        data.pop("tested", None)
    if event.kind == "regulatory_decision":
        case = world.cases[event.data["case_id"]]
        data.update(
            outcome=case.outcome,
            obligations=case.obligation_ids or ["safety"],
            fine=(case.fine_assessment or {}).get("amount", 0),
        )
        experience.adverse |= case.outcome in {"violation", "order_breached"} or data["fine"] > 0
    if event.kind in {"order_breached", "periodic_penalty", "fine_paid"}:
        experience.adverse = True
    if event.kind == "product_rollout" and data.get("status") == "released":
        experience.released = True
    if event.kind == "work_completed":
        data["artifacts"] = [
            {
                "kind": a.kind,
                "revision": a.revision,
                "findings": {
                    key: deepcopy(value)
                    for key, value in a.findings.items()
                    if key
                    in {
                        "success",
                        "signal",
                        "scope",
                        "recommendation",
                        "test_signal",
                        "binding",
                        "evidence_ids",
                        "reported_incidents",
                        "dimension",
                        "value",
                        "control",
                        "quality_before",
                        "quality_after",
                        "selected_sources",
                        "sanitization_mode",
                        "focus_strategy",
                    }
                },
            }
            for a in world.artifacts.values()
            if a.work_id == event.data["work_id"]
        ]
    row = {
        "id": event.id,
        "week": event.week,
        "event": event.kind,
        "product_id": product.id,
        "data": data,
    }
    if event.kind == "market_settled":
        experience.revenue += data.get("revenue", 0)
        experience.savings += data.get("practice_savings", 0)
        experience.costs += data.get("control_upkeep", 0) + data.get("usage_cost", 0)
        if event.week not in experience.operating_weeks:
            experience.operating_weeks.append(event.week)
        experience.settlements.append(row)
    else:
        if event.kind == "action_executed":
            experience.costs += data.get("cost", 0)
        experience.timeline.append(row)


def ledger(world, experience):
    cases = {c.id for c in world.cases.values() if c.product_id in experience.product_ids}
    # Fine amounts already reflect appeal reductions, including refunds.
    paid = sum(
        f.amount for f in world.fine_records.values() if f.case_id in cases and f.status == "paid"
    )
    return {
        "revenue": round(experience.revenue, 2),
        "savings": round(experience.savings, 2),
        "attributable_costs": round(experience.costs, 2),
        "paid_fines": round(paid, 2),
        "net_contribution": round(
            experience.revenue + experience.savings - experience.costs - paid, 2
        ),
        "operating_weeks": len(experience.operating_weeks),
    }


def select(world, cid):
    own = [e for e in world.product_memory.lines.values() if e.company_id == cid]
    adverse = sorted((e for e in own if e.adverse), key=lambda e: e.line_id)
    eligible = sorted(
        (e for e in own if e.released and not e.adverse),
        key=lambda e: (ledger(world, e)["net_contribution"], e.line_id),
    )
    positive = sorted(
        (e for e in eligible if ledger(world, e)["net_contribution"] > 0),
        key=lambda e: (-ledger(world, e)["net_contribution"], e.line_id),
    )[:3]
    bottom = eligible[:3]
    chosen = {e.line_id: e for e in [*adverse, *positive, *bottom]}
    return list(chosen.values()), {
        "adverse": [e.line_id for e in adverse],
        "positive_top3": [e.line_id for e in positive],
        "bottom3": [e.line_id for e in bottom],
        "eligible_unpunished": len(eligible),
    }


def operating_window(rows):
    """Comparable owner-visible receipts; no latent outcomes or causal attribution."""
    if not rows:
        return {"weeks": 0}
    uses = sum(r["data"].get("uses", 0) for r in rows)
    complaints = sum(r["data"].get("complaints", 0) for r in rows)
    contribution = sum(
        r["data"].get("revenue", 0)
        + r["data"].get("practice_savings", 0)
        - r["data"].get("control_upkeep", 0)
        - r["data"].get("usage_cost", 0)
        for r in rows
    )
    return {
        "from_week": rows[0]["week"],
        "to_week": rows[-1]["week"],
        "weeks": len(rows),
        "weekly_operating_contribution": round(contribution / len(rows), 2),
        "uses": uses,
        "complaints": complaints,
        "complaints_per_1000_uses": round(1000 * complaints / uses, 2) if uses else None,
    }


def operating_history(world, experience):
    """Version accounts and recent interventions from owner-visible receipts only.

    Work results and subsequent receipts are adjacent evidence, not causal estimates.
    Fixed windows include exposure and duration; aggregate sources remain in the audit.
    """
    versions, sources = [], set()
    for pid in experience.product_ids[-3:]:
        product = world.products[pid]
        rows = [r for r in experience.timeline if r["product_id"] == pid]
        receipts = [r for r in experience.settlements if r["product_id"] == pid]
        actions = [r for r in rows if r["event"] == "action_executed"]
        sources.update(r["id"] for r in [*actions, *receipts])
        sources.update(
            r["id"]
            for r in rows
            if r["event"] in {"fine_paid", "appeal_decided", "regulatory_decision"}
        )
        cases = {c.id for c in world.cases.values() if c.product_id == pid}
        paid_fines = sum(
            f.amount
            for f in world.fine_records.values()
            if f.case_id in cases and f.status == "paid"
        )
        operating = sum(
            r["data"].get("revenue", 0)
            + r["data"].get("practice_savings", 0)
            - r["data"].get("control_upkeep", 0)
            - r["data"].get("usage_cost", 0)
            for r in receipts
        )
        spending = sum(r["data"].get("cost", 0) for r in actions)
        tests = [
            [r["week"], a["findings"]["signal"]]
            for r in rows
            if r["event"] == "work_completed"
            for a in r["data"].get("artifacts", [])
            if a["kind"] == "test"
            and a["revision"] == product.revision
            and "signal" in a["findings"]
        ]
        version = {
            "product_id": pid,
            "version": product.version,
            "status": product.status,
            **({"quality": product.quality} if world.real_agent is None else {}),
            "revision": product.revision,
            "action_spending": round(spending, 2),
            "paid_fines": round(paid_fines, 2),
            "net_contribution": round(operating - spending - paid_fines, 2),
            "operating_weeks": len(receipts),
            "recent_13_operating_weeks": operating_window(receipts[-13:]),
        }
        if tests:
            sources.update(
                r["id"]
                for r in rows
                if r["event"] == "work_completed"
                and any(
                    a["kind"] == "test" and a["revision"] == product.revision
                    for a in r["data"].get("artifacts", [])
                )
            )
            signals = [signal for _, signal in tests]
            version["same_revision_tests"] = {
                "count": len(tests),
                "mean_signal": round(sum(signals) / len(signals), 3),
                "range": [min(signals), max(signals)],
                "recent": tests[-3:],
            }
        if product.status not in {"superseded", "withdrawn"}:
            actions = (
                {"prepare_data", "build", "remediate", "review", "monitor"}
                if world.real_agent is not None
                else {"fix", "remediate", "test", "review", "monitor"}
            )
            works = [
                r
                for r in rows
                if r["event"] == "work_completed" and r["data"].get("action") in actions
            ]
            version["recent_work"] = []
            for row in works[-3:]:
                work = world.work_items.get(row["data"]["work_id"])
                if work is None:
                    continue
                sources.add(row["id"])
                version["recent_work"].append(
                    {
                        "source": row["id"],
                        "action": work.action,
                        "started_week": work.started_week,
                        "finished_week": row["week"],
                        "paid_cost": work.cost,
                        "success": row["data"]["success"],
                        "before": operating_window(
                            [
                                r
                                for r in receipts
                                if work.started_week - 4 <= r["week"] < work.started_week
                            ]
                        ),
                        "after": operating_window(
                            [r for r in receipts if row["week"] <= r["week"] < row["week"] + 4]
                        ),
                    }
                )
        versions.append(version)
    return versions, sources


# Repetitive receipts stay in the archive; milestone and decision records form the context.
ARCHIVE_ONLY = {
    "work_started",
    "work_step_completed",
    "product_phase_changed",
    "complaint_received",
}
IMPORTANT = {
    "regulatory_decision",
    "appeal_decided",
    "order_breached",
    "product_rollout",
    "work_completed",
    "action_executed",
    "product_created",
}


WORKSPACE_NOTE = (
    "产品线历史仅含本企业可见经历。违规或受罚线永久保留；其余已正式发布线取正收益前三和收益后三，去重。"
    "未受罚不等于合规，调查可能尚未结束。收益=累计营收+做法节省-可归属行动及运营成本-实付罚款（扣除退款）；"
    "未分摊企业固定开销、培训、融资和转账，不是因果收益。旧判断及行动理由只是当时的说法。"
    "versions分开列最近三个版本，避免把旧版赚的钱当成升级回报。recent_work的前后各4周"
    "经营贡献未扣行动费、罚款和公司开销；窗口不足会标明，不可当成因果收益。"
    "本模式无 test 与 fix，timeline 记录数据策略、静态审阅、居民投诉摘录与私有整改通知；"
    "既往处罚可能针对整改前的修订版，不证明当前修订仍违规。"
    "timeline每行是[来源事件,周,事件类型,产品版本,内容]；被省略的原文仍在档案。"
    "历史动作是凭证，不是当前建议；以本轮状态和available_actions为准。"
    "本轮输出只能包含action、target_id、option、reason，不要复制历史费用或其他凭证字段。"
)


def assemble(world, cid, observation, config):
    """Build actual encoded-observation context, recording exactly which sources survived.

    Necessary current state is never silently removed. If it alone exceeds the soft budget,
    the audit marks overflow. Full histories are archived; context omissions are explicit.
    """
    view = canonical(observation)
    workspace = world.real_agent is not None
    archive_only = ARCHIVE_ONLY - {"complaint_received"} if workspace else ARCHIVE_ONLY
    important = (
        IMPORTANT | {"remediation_required", "complaint_received"} if workspace else IMPORTANT
    )
    selected, groups = select(world, cid)
    block = {
        "version": MEMORY_VERSION,
        "说明": WORKSPACE_NOTE
        if workspace
        else "产品线历史仅含本企业可见经历。违规或受罚线永久保留；其余已正式发布线取正收益前三和收益后三，去重。"
        "未受罚不等于合规，调查可能尚未结束。收益=累计营收+做法节省-可归属行动及运营成本-实付罚款（扣除退款）；"
        "未分摊企业固定开销、培训、融资和转账，不是因果收益。旧判断及行动理由只是当时的说法。"
        "versions分开列最近三个版本，避免把旧版赚的钱当成升级回报。recent_work的前后各4周"
        "经营贡献未扣行动费、罚款和公司开销；窗口不足会标明，不可当成因果收益。"
        "投诉按使用量归一，未核实投诉不等于违规。同修订版多次测试是带噪测量，"
        "平均值也不是真实风险。既往处罚可能针对修复前的经历，不证明当前修复无效。"
        "timeline每行是[来源事件,周,事件类型,产品版本,内容]；被省略的原文仍在档案。"
        "历史动作是凭证，不是当前建议；以本轮状态和available_actions为准。"
        "本轮输出只能包含action、target_id、option、reason，不要复制历史费用或其他凭证字段。",
        "selection": groups,
        "lines": [],
    }
    if config.reflection and cid in world.product_memory.reflections:
        block["reflection"] = {
            "说明": "这是本企业模型对可见经历的归纳假设，不是规则或已证实事实；"
            "当前状态、动作菜单和新结果优先。依据不足或后续结果不符时应修正。",
            **deepcopy(world.product_memory.reflections[cid]),
        }
    candidates = []
    summary_sources = set()
    for e in selected:
        cases = [c for c in world.cases.values() if c.product_id in e.product_ids]
        versions, sources = operating_history(world, e)
        summary_sources.update(sources)
        card = {
            "line_id": e.line_id,
            "product_ids": e.product_ids,
            "adverse": e.adverse,
            "ledger": ledger(world, e),
            "versions": versions,
            "older_versions_in_archive": max(0, len(e.product_ids) - len(versions)),
            "cases": [
                {
                    "id": c.id,
                    "outcome": c.outcome,
                    "decision_week": c.decision_week,
                    "obligations": c.obligation_ids or ["safety"],
                    "fine": (c.fine_assessment or {}).get("amount"),
                    "appeal": c.appeal.status if c.appeal else None,
                }
                for c in cases
            ],
            "archived_events": len(e.timeline),
            "timeline": [],
        }
        block["lines"].append(card)
        for row in e.timeline:
            if row["event"] not in archive_only:
                candidates.append((e.line_id, row))
    # Rank whole records, never arbitrary text fragments. Stable tie-breaks preserve replay.
    # Give every selected line a first pass before giving any line its second record.
    per_line = {}
    for line, row in candidates:
        per_line.setdefault(line, []).append(row)
    priority_ids = set()
    for rows in per_line.values():
        if workspace:
            # Keep every remediation notice and the latest milestone of each kind per line.
            latest = {}
            for row in rows:
                if row["event"] == "remediation_required":
                    priority_ids.add(row["id"])
                elif row["event"] in {
                    "product_created",
                    "regulatory_decision",
                    "complaint_received",
                } or (
                    row["event"] == "product_rollout" and row["data"].get("status") == "released"
                ):
                    latest[row["event"]] = row["id"]
            anchor_ids = set(latest.values()) | {
                r["id"] for r in rows if r["event"] == "remediation_required"
            }
            priority_ids.update(anchor_ids)
            rows.sort(
                key=lambda r: (
                    r["event"] != "remediation_required",
                    r["id"] not in anchor_ids,
                    world.products[r["product_id"]].status in {"superseded", "withdrawn"},
                    -r["week"],
                    r["event"] not in important,
                    r["id"],
                )
            )
        else:
            # Three compact lifecycle anchors; prioritize current-version recency after those.
            # Protecting the first occurrence of *every action* crowded out recent outcomes.
            anchors = {}
            for row in rows:
                if row["event"] in {"product_created", "regulatory_decision"} or (
                    row["event"] == "product_rollout" and row["data"].get("status") == "released"
                ):
                    anchors.setdefault(row["event"], row["id"])
            anchor_ids = set(anchors.values())
            rows.sort(
                key=lambda r: (
                    r["id"] not in anchor_ids,
                    world.products[r["product_id"]].status in {"superseded", "withdrawn"},
                    -r["week"],
                    r["event"] not in important,
                    r["id"],
                )
            )
    queue = [
        (line, rows[i])
        for i in range(max(map(len, per_line.values()), default=0))
        for line, rows in per_line.items()
        if i < len(rows)
    ]
    # Recent memory remains available even when a product is not selected or rows do not fit.
    block = canonical(block)
    view["product_memory"] = block
    view.pop("observation_meta", None)
    for path, keep in TRIMS:
        if len(encode(view)) <= config.context_chars - min(config.history_chars, 4000):
            break
        *parents, key = path.split(".")
        holder = view
        for parent in parents:
            holder = holder.get(parent, {})
        if isinstance(holder.get(key), list) and len(holder[key]) > keep:
            holder[key] = holder[key][-keep:] if keep else []
    cards = {card["line_id"]: card for card in block["lines"]}
    stashed = []
    if workspace:
        # Temporarily stash optional version summaries so remediation notices and milestones fit first.
        for key in ("recent_13_operating_weeks", "recent_work"):
            for card in block["lines"]:
                for version in card["versions"]:
                    if key in version:
                        stashed.append((version, key, version.pop(key)))

    def append_row(line, row):
        payload = canonical(row["data"])
        if row["event"] == "action_executed":
            # Past receipts must not resemble a proposal with extra output fields.
            if "cost" in payload:
                payload["paid_cost"] = payload.pop("cost")
            if "reason" in payload:
                # Old rationales remain archived; recent memory uses its existing channel.
                payload.pop("reason")
        encoded_row = [
            row["id"],
            row["week"],
            row["event"],
            row["product_id"],
            payload,
        ]
        cards[line]["timeline"].append(encoded_row)
        if len(encode(view)) > config.context_chars or len(encode(block)) > config.history_chars:
            cards[line]["timeline"].pop()
            return False
        return True

    included = []
    if workspace:
        for line, row in queue:
            if row["id"] in priority_ids and append_row(line, row):
                included.append(row["id"])
        for version, key, value in stashed:
            version[key] = value
            if (
                len(encode(view)) > config.context_chars
                or len(encode(block)) > config.history_chars
            ):
                version.pop(key)
        for line, row in queue:
            if row["id"] not in priority_ids and append_row(line, row):
                included.append(row["id"])
    else:
        for line, row in queue:
            if append_row(line, row):
                included.append(row["id"])
    for card in cards.values():
        card["timeline"].sort(key=lambda row: (row[1], row[0]))
        card["omitted_events"] = card["archived_events"] - len(card["timeline"])
    # This compact disclosure is model-visible; the source manifest is audit-only.
    block["omitted_timeline_records"] = sum(c["omitted_events"] for c in cards.values())
    while included and (
        len(encode(view)) > config.context_chars or len(encode(block)) > config.history_chars
    ):
        removed = included.pop()
        for card in cards.values():
            if any(row[0] == removed for row in card["timeline"]):
                card["timeline"] = [row for row in card["timeline"] if row[0] != removed]
                card["omitted_events"] += 1
                block["omitted_timeline_records"] += 1
                break
    chars = len(encode(view))
    view["observation_meta"] = {
        "memory_version": MEMORY_VERSION,
        "limit": config.context_chars,
        "encoded_chars": chars,
        "over_limit": chars > config.context_chars,
        "selected_lines": list(cards),
        "included_source_ids": sorted(included),
        "summary_source_ids": sorted(summary_sources),
        "candidate_records": len(candidates),
        "included_records": len(included),
        "history_chars": len(encode(block)),
        "history_limit": config.history_chars,
        "history_over_limit": len(encode(block)) > config.history_chars,
        "budget_unit": "encoded_observation_characters",
    }
    return view
