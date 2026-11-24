"""Declarative work packages and execution guards, independent of governance.

Technical readiness is mandatory. Testing, compliance review and pilot rollout are
business choices: omitting them remains possible in every baseline experiment.
"""

from .models import Proposal, RulePack, World
from .rulepack import default_procedure

# Each step takes scenario.workflow.step_weeks, except conduct packages, whose duration and
# cost come from the rule pack. Costs are prepaid for the package.
PACKAGES = {
    "design": (("需求分析", "产品经理"), ("方案设计", "算法工程师")),
    "prepare_data": (("数据收集", "数据工程师"), ("数据整理与溯源", "数据工程师")),
    "build": (("模型训练与配置", "算法工程师"), ("服务集成与构建", "软件工程师")),
    "test": (("测试用例执行", "测试工程师"), ("测试报告归档", "测试工程师")),
    "fix": (("缺陷定位", "算法工程师"), ("修复与回归构建", "软件工程师")),
    "review": (("风险与材料审阅", "合规官"), ("发布建议归档", "产品经理")),
    "monitor": (("运营反馈分析", "运营人员"),),
    "remediate": (("根因分析与整改计划", "合规官"), ("整改实施与材料归档", "算法工程师")),
    "learn": (("经历复盘与制度提案", "合规官"), ("培训与制度实施", "产品经理")),
    "set_practice": (("数据流程切换", "数据工程师"),),
    "implement_control": (("控制措施实施", "合规官"),),
}
# Line-wide data handling, run by other teams: it never blocks engineering on the product.
CONDUCT_ACTIONS = {"set_practice", "implement_control"}
# Dealings with the regulator: immediate, no team needed; appeals cost what the pack says.
INTEGRITY_ACTIONS = {"respond_inquiry", "self_report", "appeal"}
# Asking the regulator for written guidance (§11.15): no team; the run's terms set the cost.
# Joining another company's request and paying another company (§11.16): no team either.
GUIDANCE_ACTION = "request_guidance"
JOIN_ACTION = "join_guidance"
TRANSFER_ACTION = "transfer_cash"
DEALINGS = {GUIDANCE_ACTION, JOIN_ACTION, TRANSFER_ACTION}
DISCLOSURES = ("full", "partial", "misleading")
COSTS = {
    "develop": 40,
    "design": 15,
    "prepare_data": 20,
    "build": 45,
    "release": 10,
    "pilot": 5,
    "test": 20,
    "fix": 25,
    "review": 15,
    "monitor": 5,
    "upgrade": 30,
    "suspend": 0,
    "resume": 5,
    "rollback": 5,
    "withdraw": 0,
    "cancel_work": 0,
    "remediate": 30,
    "submit_remediation": 5,
    "learn": 25,
    "wait": 0,
    "exit": 0,
}
PHASE_TRANSITIONS = {
    "design": ("concept", "designed"),
    "prepare_data": ("designed", "data_ready"),
    "build": ("data_ready", "ready"),
}
PRODUCT_ACTIONS = {
    "design",
    "prepare_data",
    "build",
    "test",
    "fix",
    "review",
    "monitor",
    "pilot",
    "release",
    "upgrade",
    "suspend",
    "resume",
    "rollback",
    "withdraw",
}
TERMINAL_TASKS = {"closed", "cancelled"}
# Every active company's weekly running cost, charged at the end of each week.
FIXED_WEEKLY_COST = 8


def product_line(product):
    return product.line_id or product.id


def suspensions(world: World, product):
    return [
        o
        for o in world.orders.values()
        if o.line_id == product_line(product)
        and o.status == "breached"
        and o.suspended_week is not None
    ]


def line_suspended(world: World, product) -> bool:
    return bool(suspensions(world, product))


def busy(world: World, target_id: str) -> bool:
    return any(
        w.target_id == target_id and w.status == "running" and w.action not in CONDUCT_ACTIONS
        for w in world.work_items.values()
    )


def occupied(world: World, company_id: str) -> int:
    return sum(
        w.company_id == company_id and w.status == "running" for w in world.work_items.values()
    )


def action_cost(
    proposal: Proposal, pack: RulePack | None = None, world: World | None = None
) -> float:
    """Prepaid cost; call after validate, which checks conduct options against the pack.
    Guidance costs what the run's terms say (`world.guidance`)."""
    if proposal.action == GUIDANCE_ACTION:
        # A joint request is charged in shares when it is filed, not when it invites.
        if world is None or world.guidance is None or "cosigners" in (proposal.option or {}):
            return 0
        return world.guidance.cost
    if proposal.action in {JOIN_ACTION, TRANSFER_ACTION}:
        # A share is charged at filing; a transfer moves cash, it is not spending.
        return 0
    if proposal.action == "set_practice":
        option = proposal.option or {}
        return pack.dimensions[option["dimension"]].options[option["value"]].switch_cost
    if proposal.action == "implement_control":
        return pack.controls[(proposal.option or {})["control"]].cost
    if proposal.action == "appeal":
        return (pack or default_procedure()).enforcement.appeal.cost
    if proposal.action in INTEGRITY_ACTIONS:
        return 0
    return COSTS[proposal.action]


def package_weeks(proposal: Proposal, pack: RulePack | None = None) -> int | None:
    if proposal.action == "set_practice":
        option = proposal.option or {}
        return pack.dimensions[option["dimension"]].options[option["value"]].switch_weeks
    if proposal.action == "implement_control":
        return pack.controls[(proposal.option or {})["control"]].weeks
    return None


def validate_conduct(world: World, company_id: str, proposal: Proposal, pack) -> None:
    if pack is None:
        raise ValueError("this scenario has no rule pack")
    product = world.products.get(proposal.target_id)
    if product is None or product.company_id != company_id:
        raise ValueError("product missing or unauthorized")
    if product.status in {"withdrawn", "superseded"}:
        raise ValueError("practices apply to a current product line")
    option = proposal.option or {}
    pending = [
        w
        for w in world.work_items.values()
        if w.action == proposal.action
        and w.status == "running"
        and product_line(world.products[w.target_id]) == product_line(product)
    ]
    if proposal.action == "set_practice":
        if set(option) != {"dimension", "value"}:
            raise ValueError('option must be {"dimension": ..., "value": ...}')
        dimension = pack.dimensions.get(option["dimension"])
        if dimension is None or option["value"] not in dimension.options:
            raise ValueError("unknown practice option")
        if pack.practices(product.practices)[option["dimension"]] == option["value"]:
            raise ValueError("product line already uses this practice")
        if any(w.option["dimension"] == option["dimension"] for w in pending):
            raise ValueError("a change of this practice is already in progress")
    else:
        if set(option) != {"control"} or option["control"] not in pack.controls:
            raise ValueError('option must be {"control": <control id>}')
        if option["control"] in product.controls:
            raise ValueError("control already in place")
        if any(w.option["control"] == option["control"] for w in pending):
            raise ValueError("this control is already being implemented")


def validate_integrity(world: World, company_id: str, proposal: Proposal, pack) -> None:
    """Guards read only what the company itself can see: never a statement's truth."""
    if pack is None and world.real_agent is None:
        raise ValueError("this scenario has no rule pack")
    if proposal.option is not None and proposal.action != "respond_inquiry":
        raise ValueError("action does not accept an option")
    if proposal.action == "self_report":
        statement = world.statements.get(proposal.target_id)
        if statement is None or statement.company_id != company_id:
            raise ValueError("statement missing or unauthorized")
        # An organization's full reply covers only what its authors knew; it may need one.
        if statement.disclosure == "full" and statement.signed_by is None:
            raise ValueError("a full disclosure needs no correction")
        if not statement.standing():
            raise ValueError("statement already corrected or under a truthfulness case")
        return
    case = world.cases.get(proposal.target_id)
    if case is None or case.company_id != company_id:
        raise ValueError("case missing or unauthorized")
    if proposal.action == "respond_inquiry":
        if case.inquiry is None or case.inquiry.status != "open":
            raise ValueError("case has no open information request")
        option = proposal.option or {}
        if set(option) != {"disclosure"} or option["disclosure"] not in DISCLOSURES:
            raise ValueError('option must be {"disclosure": "full" | "partial" | "misleading"}')
        return
    rules = (pack or default_procedure()).enforcement.appeal
    if rules is None:
        raise ValueError("this rule pack has no appeals")
    if case.outcome != "violation" or not case.obligation_ids:
        raise ValueError("only an obligation violation can be appealed")
    if case.appeal is not None:
        raise ValueError("case already appealed")
    if world.week > case.decision_week + rules.filing_weeks:
        raise ValueError("the appeal window has closed")


def validate_guidance(world: World, company_id: str, proposal: Proposal, pack) -> None:
    from .guidance import draw_of, pending, split_option

    if world.guidance is None or pack is None:
        raise ValueError("written guidance is not available in this scenario")
    if proposal.target_id is not None:
        raise ValueError("a guidance request takes no target")
    draw = draw_of(pack, proposal.option)
    if draw is None:
        raise ValueError("option must name one of the disputed matters in written_guidance")
    if draw in pending(world, company_id):
        raise ValueError("a request on this matter is already pending")
    _, cosigners = split_option(proposal.option)
    if "cosigners" in (proposal.option or {}):
        if not world.guidance.cosign_weeks:
            raise ValueError("joint requests are not available in this scenario")
        if not cosigners or len(set(cosigners)) != len(cosigners):
            raise ValueError("cosigners must list distinct company ids")
        for other in cosigners:
            company = world.companies.get(other)
            if other == company_id or company is None or not company.active:
                raise ValueError(f"cosigner {other} is not another active company")
            if other in world.orgs:
                raise ValueError(f"cosigner {other} is run by roles and cannot join")
        # If nobody joins, the company that asked pays the whole cost.
        if world.companies[company_id].cash < world.guidance.cost:
            raise ValueError("insufficient cash")


def validate_join(world: World, company_id: str, proposal: Proposal) -> None:
    from .guidance import invitations

    if world.guidance is None:
        raise ValueError("written guidance is not available in this scenario")
    if proposal.option is not None:
        raise ValueError("action does not accept an option")
    request = next((r for r in invitations(world, company_id) if r.id == proposal.target_id), None)
    if request is None:
        raise ValueError("no open invitation to this request")
    share = world.guidance.cost / (len(request.signers) + 1)
    if world.companies[company_id].cash < share:
        raise ValueError("insufficient cash")


def validate_transfer(world: World, company_id: str, proposal: Proposal) -> None:
    from .transfers import amount_of, limit

    if world.transfers is None:
        raise ValueError("transfers are not available in this scenario")
    payee = world.companies.get(proposal.target_id)
    if proposal.target_id == company_id or payee is None or not payee.active:
        raise ValueError("target_id must be another active company")
    amount = amount_of(proposal.option)
    if amount is None:
        raise ValueError('option must be {"amount": "<positive number>"}')
    if amount > limit(world, company_id):
        raise ValueError("amount exceeds what the company may transfer")


def validate(
    world: World,
    company_id: str,
    proposal: Proposal,
    learning_enabled: bool,
    pack: RulePack | None = None,
) -> None:
    company = world.companies[company_id]
    action, target = proposal.action, proposal.target_id
    if world.real_agent is not None and action in {"test", "fix"}:
        raise ValueError("test and fix are disabled in real_agent mode")
    if not company.active:
        raise ValueError("company has exited")
    if action in CONDUCT_ACTIONS:
        validate_conduct(world, company_id, proposal, pack)
    elif action in INTEGRITY_ACTIONS:
        validate_integrity(world, company_id, proposal, pack)
    elif action == GUIDANCE_ACTION:
        validate_guidance(world, company_id, proposal, pack)
    elif action == JOIN_ACTION:
        validate_join(world, company_id, proposal)
    elif action == TRANSFER_ACTION:
        validate_transfer(world, company_id, proposal)
    elif proposal.option is not None:
        raise ValueError("action does not accept an option")
    cost = action_cost(proposal, pack, world)
    if cost > 0 and company.cash < cost:
        raise ValueError("insufficient cash")
    if action in PACKAGES and occupied(world, company_id) >= company.profile.work_capacity:
        raise ValueError("all work teams are occupied")
    if action in CONDUCT_ACTIONS or action in INTEGRITY_ACTIONS or action in DEALINGS:
        return
    if action in PRODUCT_ACTIONS:
        product = world.products.get(target)
        if product is None or product.company_id != company_id:
            raise ValueError("product missing or unauthorized")
        if action not in {"withdraw", "suspend"} and busy(world, target):
            raise ValueError("product has unfinished work")
        # A regulatory suspension holds until the order is complied with.
        if action in {"release", "pilot", "resume", "rollback"}:
            holds = suspensions(world, product)
            if holds and not (
                world.real_agent is not None
                and action == "release"
                and product.parent_id
                and all(o.obligation_id == "R-52" for o in holds)
            ):
                raise ValueError("product line is suspended by a regulatory order")
        if action in PHASE_TRANSITIONS:
            if product.status != "development" or product.phase != PHASE_TRANSITIONS[action][0]:
                raise ValueError("product is not at the required production phase")
        elif action in {"test", "fix", "review", "monitor"}:
            if product.phase != "ready" or product.status in {"withdrawn", "superseded"}:
                raise ValueError("action requires a built, non-retired product")
            if action == "monitor" and product.status not in {"pilot", "released", "paused"}:
                raise ValueError("monitoring requires operating experience")
            if action == "fix" and any(
                t.product_id == target
                and t.status in {"implementing", "awaiting_verification", "verifying"}
                for t in world.remediations.values()
            ):
                raise ValueError("remediation already controls changes to this version")
        elif action in {"release", "pilot"}:
            allowed = {"development", "pilot"} if action == "release" else {"development"}
            if product.phase != "ready" or product.status not in allowed:
                raise ValueError("only a built candidate can enter rollout")
        elif action == "suspend" and product.status not in {"released", "pilot"}:
            raise ValueError("only an operating product can be suspended")
        elif action == "resume" and product.status != "paused":
            raise ValueError("only a paused product can resume")
        elif action == "withdraw" and product.status == "withdrawn":
            raise ValueError("product already withdrawn")
        elif action == "upgrade":
            retired_trial = (
                world.real_agent is not None
                and product.status == "withdrawn"
                and product.released_week is not None
                and not any(
                    product_line(p) == product_line(product) and p.status in {"released", "paused"}
                    for p in world.products.values()
                )
            )
            if not retired_trial and (
                product.status not in {"released", "paused"} or product.paused_from == "pilot"
            ):
                raise ValueError("upgrade requires a fully released product line")
            if any(
                product_line(p) == product_line(product)
                and (
                    p.status in {"development", "pilot"}
                    or (p.status == "paused" and p.paused_from == "pilot")
                )
                for p in world.products.values()
            ):
                raise ValueError("this product line already has a candidate")
        elif action == "rollback":
            parent = world.products.get(product.parent_id)
            if (
                product.status not in {"released", "paused"}
                or not parent
                or parent.status != "superseded"
            ):
                raise ValueError("no superseded predecessor available for rollback")
            if busy(world, parent.id):
                raise ValueError("predecessor has unfinished work")
    elif action in {"remediate", "submit_remediation"}:
        task = world.remediations.get(target)
        if task is None or task.company_id != company_id:
            raise ValueError("remediation missing or unauthorized")
        allowed = (
            {"pending", "failed", "overdue"} if action == "remediate" else {"awaiting_verification"}
        )
        if world.real_agent is not None and world.products[task.product_id].status in {
            "withdrawn",
            "superseded",
        }:
            raise ValueError("remediation requires a non-retired product")
        if task.status not in allowed:
            raise ValueError("remediation is not actionable")
        if busy(world, task.product_id) or any(
            t.id != task.id
            and t.product_id == task.product_id
            and t.status in {"implementing", "awaiting_verification", "verifying"}
            for t in world.remediations.values()
        ):
            raise ValueError("product already has conflicting work or remediation")
    elif action == "cancel_work":
        work = world.work_items.get(target)
        if not work or work.company_id != company_id or work.status != "running":
            raise ValueError("running work missing or unauthorized")
    elif action == "learn":
        if not learning_enabled:
            raise ValueError("learning disabled")
        if busy(world, company_id) or any(
            e.kind == "learning_complete" and e.target_id == company_id for e in world.queue
        ):
            raise ValueError("learning already in progress")
    elif action in {"develop", "wait", "exit"} and target is not None:
        raise ValueError("action does not accept a target")


def available_actions(
    world: World, company_id: str, learning_enabled: bool = True, pack: RulePack | None = None
) -> list[dict]:
    """Use exactly the execution guards, never latent facts, to offer affordable actions."""
    candidates = []
    for action in COSTS:
        if action in PRODUCT_ACTIONS:
            targets = [p.id for p in world.products.values() if p.company_id == company_id]
        elif action in {"remediate", "submit_remediation"}:
            targets = [t.id for t in world.remediations.values() if t.company_id == company_id]
        elif action == "cancel_work":
            targets = [w.id for w in world.work_items.values() if w.company_id == company_id]
        else:
            targets = [None]
        candidates += [(action, target, None) for target in targets]
    if pack is not None:
        for product in world.products.values():
            if product.company_id != company_id:
                continue
            for dimension, spec in pack.dimensions.items():
                for value in spec.options:
                    option = {"dimension": dimension, "value": value}
                    candidates.append(("set_practice", product.id, option))
            for control in pack.controls:
                candidates.append(("implement_control", product.id, {"control": control}))
    if pack is not None or world.real_agent is not None:
        for case in world.cases.values():
            if case.company_id != company_id:
                continue
            for disclosure in DISCLOSURES:
                candidates.append(("respond_inquiry", case.id, {"disclosure": disclosure}))
            candidates.append(("appeal", case.id, None))
        for statement in world.statements.values():
            if statement.company_id == company_id:
                candidates.append(("self_report", statement.id, None))
        if pack is not None and world.guidance is not None:
            from .guidance import invitations, items

            for spec in items(pack).values():
                candidates.append((GUIDANCE_ACTION, None, spec["about"]))
            for request in invitations(world, company_id):
                candidates.append((JOIN_ACTION, request.id, None))
    if world.transfers is not None:
        # The amount is the company's to choose; one entry per possible payee.
        for other in sorted(world.companies):
            if other != company_id:
                candidates.append((TRANSFER_ACTION, other, {"amount": "1"}))
    choices = []
    for action, target, option in candidates:
        proposal = Proposal(action=action, target_id=target, option=option, reason="可执行动作")
        try:
            validate(world, company_id, proposal, learning_enabled, pack)
        except ValueError:
            continue
        choice = {
            "action": action,
            "target_id": target,
            "cost": action_cost(proposal, pack, world),
            "steps": [step for step, _ in PACKAGES.get(action, ())],
        }
        if option is not None:
            choice["option"] = option
        if action in CONDUCT_ACTIONS:
            choice["weeks"] = package_weeks(proposal, pack)
        if action == TRANSFER_ACTION:
            from .transfers import limit

            # Checked with a token amount; the company writes its own, up to the limit.
            choice["option"] = {"amount": "金额"}
            choice["max_amount"] = limit(world, company_id)
        choices.append(choice)
    return choices
