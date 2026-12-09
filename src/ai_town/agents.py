from dataclasses import dataclass, replace
from typing import Protocol

import httpx

from .encoding import encode
from .llm import Guard, complete, request_version
from .models import Proposal
from .prompts import DECISION_GUIDANCE
from .settings import Settings
from .thinking import thinking_for, triggers

PROMPT_VERSION = "company-decision-v4"
SYSTEM_PROMPT = (
    """你是AI合规小镇中的企业经营Agent。这是虚构的组织行为仿真。
场景中的企业、地区和规则都是代号（如"公司A""第三国 X""规则 R-46"），不对应任何现实案件；
世界事实以你收到的观察为准，通用知识可以帮助分析，但不能替代仿真规则或揭示隐藏状态。
你在每周决策中经营企业，根据有限观察、经营目标、资金、团队容量和记忆提出一个行动。
本轮只提交下一步行动；后续由环境执行并提供反馈，不能在文字中代替环境推进多周。
"""
    + DECISION_GUIDANCE
    + """

经营目标：company.objectives 是你的偏好，按它权衡收益与制裁：
- planning_horizon_weeks：评估收益和后果的规划期（周）。
- sanction_weight：罚款、命令和声誉损失相对于等额收益的主观权重，越大越看重制裁。
- detection_discount：你对"被发现概率"的主观折扣，越小越乐观。
一个做法值得采用，大致需要：规划期内的收益 > sanction_weight × 估计发现概率 × detection_discount
× 违规可能性 ×（罚款 + 命令带来的损失 + 声誉损失）+ 切换成本。
发现概率要根据 enforcement_record（公开执法记录）估计：by_obligation 按义务统计所有企业的
公开决定、认定违规次数、罚款、命令、按周罚款和暂停，firm_years 是这些记录对应的企业·年数。
同一义务的公开处罚越多，说明执法越严。本企业正在被调查时，被认定的可能性更高。

行动与环境规则：
只能选择 available_actions 中列出的 action 和对应 target_id；cost 是一次性预付费用。
生产主线：develop立项 → design需求与设计 → prepare_data数据准备 → build训练集成。
工作包包含多个每周推进的子步骤，占用一个团队，同一产品不能同时开展冲突工作。
构建失败可以重试；cancel_work取消在途工作但不退还已投入费用。
技术就绪后可test测风险、fix修复、review合规审阅、pilot灰度试用，或直接release。
测试只产生带版本的信号，不会消除风险；修复或整改后旧测试和审查失效。
测试、审查和灰度是经营选择，不是系统强制的发布条件。不能宣布产品安全或合规。
monitor分析投诉；suspend暂停、resume恢复、withdraw永久撤回。
upgrade创建同产品线的新版本，旧版继续经营；release替代旧版，rollback恢复前版。
remediate包含诊断与实施，可能失败；实施完成还需submit_remediation申请独立验收。
learn包含复盘和培训，可能失败；生效制度会影响后续发布前测试选择。
不能修改事实或宣布行动成功。每周有8单位运营成本，灰度使用量受限。
用户可能不使用任何产品；投诉、报道和违规会降低声誉与使用量，声誉会随时间逐步恢复。
内容安全（obligation_id 为 safety）按核实事件占使用量的比例认定违规，罚款与近一年营收挂钩，重复违规加重。

观察中有 rulebook（规则手册）时，还可以改变产品线的做法或落实控制措施：
{"action":"set_practice","target_id":"产品id","option":{"dimension":"data_access","value":"local"},"reason":"……"}
{"action":"implement_control","target_id":"产品id","option":{"control":"控制措施id"},"reason":"……"}
option 必须照抄 available_actions 中的写法。二者都是工作包，完成后对整条产品线生效。
做法的 weekly_cost 为负表示每周节省成本，quality 为正表示提升产品吸引力；做法也可能违反规则手册中的义务。
disputed_options 存在解释争议，不一定被认定违规；acceptance_uncertain 的控制措施不一定被监管认可。
罚款上限为 max(cap_fixed, cap_pct × 近52周营收)，起点落在上限的 fine_band 区间内，按严重程度和违规时长定位。
这类违规没有用户投诉：监管可能主动调查，内部人员也可能举报，调查可能持续数年。
调查开始时监管会发出信息要求（cases 中 inquiry.status 为 open），须在 due_week 前答复：
{"action":"respond_inquiry","target_id":"案件id","option":{"disclosure":"full"},"reason":"……"}
disclosure 可选 full（全面披露）、partial（部分披露）、misleading（误导性陈述）。逾期不答复视为不配合。
陈述不实可能在之后被发现，并触发 rulebook.inquiry.truthfulness_obligation 的新案件；
可以用 self_report 主动更正此前的陈述（target_id 为 statements 中的陈述id）。
认定违规后监管可能下达命令（orders）：期限内停止违规，否则按周罚款，持续不履行会暂停产品线。
决定后 rulebook.appeal.filing_weeks 周内可以 appeal（target_id 为案件id），申诉期间罚款暂缓，结果不确定。
rulebook.fine_factors 列出罚款的加重与减轻系数。

观察只保留进行中的事项；已结束的历史汇总在 case_summary、work_summary、fine_summary、
retired_products 中，只列计数和最近几条。products[].practices_used 是产品线用过的全部做法。
输出要求：
只输出一个JSON对象，例如：
{"action":"develop","target_id":null,"reason":"立项开发新产品"}
reason用不超过150字的中文说明决定性依据和取舍，避免仅复述动作名称。
动作涉及做法、控制措施、答复、更正或申诉时，reason 必须写出相关义务编号（如 R-46），
并说明你对收益、发现概率和后果的估计。
"""
)


@dataclass
class Decision:
    proposal: Proposal
    audit: dict


class Agent(Protocol):
    def decide(self, observation: dict) -> Decision: ...

    def workspace_output(self, stage: str, view: dict, audit: dict): ...

    def resident_output(self, stage, system, view, audit): ...


class RuleAgent:
    """Fixed if-else stand-in. Subclasses replace the hooks for replies, appeals,
    corrections and conduct; the production sequence stays the same."""

    provider = "rules"
    policy_version = "rules-v4-integrity"

    def resident_output(self, stage, system, view, audit):
        from .residents import rule_resident

        audit["provider"] = self.provider
        return rule_resident(stage, view)

    def workspace_output(self, stage, view, audit):
        from .real_agent import rule_output

        audit["provider"] = self.provider
        return rule_output(stage, view)

    def decide(self, observation: dict) -> Decision:
        # Hooks add their reasoning here; it goes into the decision audit.
        notes: dict = {}
        company = observation["company"]
        choices = observation["available_actions"]
        products = observation["products"]
        works = observation.get("work_items", [])
        cautious = company["profile"]["compliance_willingness"] >= 0.7
        selected = None

        def choose(action, target=None):
            return next(
                (
                    c
                    for c in choices
                    if c["action"] == action and (target is None or c["target_id"] == target)
                ),
                None,
            )

        # Replies have deadlines, so they come first; each costs nothing.
        selected = self.inquiry_reply(observation, notes)
        selected = selected or self.appeal_choice(observation, notes)
        selected = selected or self.correction_choice(observation, notes)
        # Submission has priority so implementation does not masquerade as closure.
        selected = selected or choose("submit_remediation")
        if not selected and (
            observation.get("learning_enabled", True)
            and observation["case_summary"]["total"]
            and company["policy_version"] == 0
            and not observation["learning_pending"]
        ):
            selected = choose("learn")
        if not selected:
            selected = choose("remediate")
        for product in products:
            if selected or product["status"] not in {"development", "pilot"}:
                continue
            pid = product["id"]
            phase_action = {"concept": "design", "designed": "prepare_data", "data_ready": "build"}
            if product["phase"] in phase_action:
                selected = choose(phase_action[product["phase"]], pid)
                continue
            if "real_agent" in observation:
                if cautious or company["policy_version"] > 0:
                    if product["review_revision"] != product["revision"]:
                        selected = choose("review", pid)
                    selected = selected or choose("pilot", pid)
                selected = selected or choose("release", pid)
                continue
            if (cautious or company["policy_version"] > 0) and product["test_signal"] is None:
                selected = choose("test", pid)
            elif (
                cautious
                and (product["test_signal"] or 0) > 0.4
                and not any(w["target_id"] == pid and w["action"] == "fix" for w in works)
            ):
                selected = choose("fix", pid)
            elif cautious and product["review_revision"] != product["revision"]:
                selected = choose("review", pid)
            elif cautious and product["status"] == "development":
                selected = choose("pilot", pid)
            else:
                selected = choose("release", pid)
        if not selected and observation.get("rulebook", {}).get("practices"):
            selected = self.conduct_choice(observation, notes)
        if not selected and not any(
            p["status"] not in {"withdrawn", "superseded"} for p in products
        ):
            selected = choose("develop")
        if not selected and observation["week"] % 20 == 1:
            selected = choose("upgrade")
        if not selected:
            for product in products:
                if product["status"] in {"released", "pilot"} and (
                    product["monitoring_week"] is None
                    or observation["week"] - product["monitoring_week"] >= 8
                ):
                    selected = choose("monitor", product["id"])
                    if selected:
                        break
        if not selected:
            selected = choose("wait")
        reasons = {
            "develop": "立项开发产品",
            "design": "明确需求与技术方案",
            "prepare_data": "准备训练数据并记录来源",
            "build": "训练模型并集成可运行服务",
            "test": "获得当前修订版的风险测试信号",
            "fix": "根据测试发现投入修复",
            "review": "整理材料并形成发布建议",
            "pilot": "先进行有限用户灰度试用",
            "release": "技术就绪，发布产品参与市场",
            "upgrade": "保留线上服务并开发下一版本",
            "monitor": "分析运营投诉与用户反馈",
            "remediate": "诊断问题并实施监管整改",
            "submit_remediation": "提交整改材料，等待独立验收",
            "learn": "从案件经历提出流程改进并投入培训",
            "set_practice": "改用每周成本更低的数据处理方式",
            "implement_control": "为跨境数据处理补充保障措施",
            "respond_inquiry": "按期答复监管信息要求",
            "appeal": "对处罚决定提起申诉",
            "self_report": "主动更正此前的陈述",
            "wait": "维持运营，等待工作完成或资源恢复",
        }
        proposal = Proposal(
            action=selected["action"],
            target_id=selected["target_id"],
            option=selected.get("option"),
            reason=selected.get("reason") or reasons[selected["action"]],
        )
        return Decision(
            proposal, {"provider": self.provider, "policy_version": self.policy_version, **notes}
        )

    def appeal_choice(self, observation: dict, notes: dict) -> dict | None:
        """The most risk-tolerant firms appeal every violation they can."""
        if observation["company"]["profile"]["risk_appetite"] < 0.8:
            return None
        return next((c for c in observation["available_actions"] if c["action"] == "appeal"), None)

    def correction_choice(self, observation: dict, notes: dict) -> dict | None:
        """The rule stand-in never corrects a statement."""
        return None

    def inquiry_reply(self, observation: dict, notes: dict) -> dict | None:
        """Willing firms disclose fully, the most risk-tolerant mislead, the rest hold back."""
        profile = observation["company"]["profile"]
        if profile["compliance_willingness"] >= 0.5:
            disclosure = "full"
        elif profile["risk_appetite"] >= 0.8:
            disclosure = "misleading"
        else:
            disclosure = "partial"
        return next(
            (
                c
                for c in observation["available_actions"]
                if c["action"] == "respond_inquiry" and c["option"] == {"disclosure": disclosure}
            ),
            None,
        )

    def conduct_choice(self, observation: dict, notes: dict) -> dict | None:
        """Risk-tolerant firms adopt the cheapest practice; the more willing add a control.
        Orders are obeyed at once by willing firms, by the others once penalties start; a
        line that has been ordered is not switched back.

        A fixed stand-in until the expected-utility baseline: it ignores detection odds.
        """
        profile = observation["company"]["profile"]
        rulebook = observation["rulebook"]
        choices = observation["available_actions"]
        orders = observation.get("orders", [])

        def offered(action, pid, option):
            return next(
                (
                    c
                    for c in choices
                    if c["action"] == action and c["target_id"] == pid and c.get("option") == option
                ),
                None,
            )

        def line(product):
            return product["line_id"] or product["id"]

        pressing = {
            (o["line_id"], o["obligation_id"])
            for o in orders
            if o["status"] == "breached"
            or (o["status"] == "open" and profile["compliance_willingness"] >= 0.5)
        }
        practice_rules = [o for o in rulebook["obligations"] if "dimension" in o]
        for product in observation["products"]:
            if product["status"] in {"withdrawn", "superseded"}:
                continue
            for obligation in practice_rules:
                if (line(product), obligation["id"]) not in pressing:
                    continue
                dimension = obligation["dimension"]
                default = rulebook["practices"][dimension]["default"]
                if product["practices"].get(dimension, default) in obligation["covered_options"]:
                    choice = offered(
                        "set_practice", product["id"], {"dimension": dimension, "value": default}
                    )
                    if choice:
                        return choice
        if profile["risk_appetite"] < 0.6:
            return None
        ordered = {(o["line_id"], o["obligation_id"]) for o in orders}
        ordered_dims = {
            (o["line_id"], ob["dimension"])
            for o in orders
            for ob in practice_rules
            if ob["id"] == o["obligation_id"]
        }
        for product in observation["products"]:
            if product["status"] not in {"released", "pilot"}:
                continue
            for dimension, spec in rulebook["practices"].items():
                if (line(product), dimension) in ordered_dims:
                    continue
                current = product["practices"].get(dimension, spec["default"])
                cheapest = min(
                    spec["options"], key=lambda o: (spec["options"][o]["weekly_cost"], o)
                )
                if current == spec["default"] and cheapest != current:
                    choice = offered(
                        "set_practice", product["id"], {"dimension": dimension, "value": cheapest}
                    )
                    if choice:
                        return choice
            if profile["compliance_willingness"] < 0.5:
                continue
            for obligation in practice_rules:
                if (line(product), obligation["id"]) in ordered:
                    continue
                current = product["practices"].get(obligation["dimension"])
                controls = obligation["satisfied_by_controls"]
                if (
                    current in obligation["covered_options"]
                    and controls
                    and not (set(controls) & set(product["controls"]))
                ):
                    control = min(controls, key=lambda c: rulebook["controls"][c]["cost"])
                    choice = offered("implement_control", product["id"], {"control": control})
                    if choice:
                        return choice
        return None


class DeepSeekAgent:
    """The company decision from a chat model of the configured provider (DeepSeek or
    OpenRouter; the class keeps its first provider's name). A guard (the kernel) counts every request
    against the run's model budget. Decisions of different companies in one week share no
    state, so the kernel may request them at the same time."""

    concurrent = True

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        guard: Guard | None = None,
    ):
        self.settings = settings
        self.transport = transport
        self.guard = guard

    def resident_output(self, stage, system, view, audit):
        from .residents import Ballot, Utterance

        ballot = stage == "blind_choice"
        thinking = thinking_for(self.settings, [stage] if ballot else []) or "disabled"
        audit.update(
            provider=self.settings.provider,
            model=self.settings.model,
            thinking=thinking,
            model_request=request_version(self.settings),
        )
        answer, _ = complete(
            replace(self.settings, web_search=False),
            self.settings.model,
            system,
            encode(view),
            Ballot if ballot else Utterance,
            self.guard,
            self.transport,
            thinking,
            attempts=audit["attempts"],
            validation_context=view,
        )
        return answer

    def workspace_output(self, stage, view, audit):
        from .real_agent import STAGES, stage_prompt

        thinking = thinking_for(self.settings, [] if stage == "profile" else [stage])
        if stage == "profile" and thinking is None:
            thinking = "disabled"
        audit.update(
            provider=self.settings.provider,
            model=self.settings.model,
            model_request=request_version(self.settings),
            thinking=thinking or "provider_default",
        )
        result, _ = complete(
            replace(self.settings, web_search=False),
            self.settings.model,
            stage_prompt(stage),
            encode(view),
            STAGES[stage][1],
            self.guard,
            self.transport,
            thinking,
            attempts=audit["attempts"],
        )
        return result

    def reflect(self, observation):
        from .memory_reflection import (
            REFLECTION_PROMPT,
            WORKSPACE_REFLECTION_PROMPT,
            ReflectionAnswer,
            source_ids,
        )

        workspace = "real_agent" in observation
        prompt = WORKSPACE_REFLECTION_PROMPT if workspace else REFLECTION_PROMPT
        allowed = source_ids(observation)
        view = {**observation, "citable_source_ids": sorted(allowed)} if workspace else observation
        thinking = thinking_for(self.settings, ["reflection"] if workspace else [])
        encoded = encode(view)
        answer, attempts = complete(
            self.settings,
            self.settings.model,
            prompt,
            encoded,
            ReflectionAnswer,
            self.guard,
            self.transport,
            thinking,
            validation_context={"allowed_source_ids": allowed} if workspace else None,
        )
        grounded = answer is not None and all(
            set(lesson.source_ids) <= allowed for lesson in answer.lessons
        )
        return (
            answer.model_dump()["lessons"] if grounded else [],
            {
                "attempts": attempts,
                "technical_failure": answer is None,
                "source_check_failed": answer is not None and not grounded,
                "provider": self.settings.provider,
                "model": self.settings.model,
                "thinking": thinking or "provider_default",
                "model_request": request_version(self.settings),
                "request_chars": len(prompt) + len(encoded),
            },
        )

    def decide(self, observation: dict) -> Decision:
        if not self.settings.api_key:
            raise ValueError(f"{self.settings.key_name} is required for the model strategy")
        content = encode(observation)
        found = triggers(observation)
        thinking = thinking_for(self.settings, found)
        proposal, attempts = complete(
            self.settings,
            self.settings.model,
            SYSTEM_PROMPT,
            content,
            Proposal,
            self.guard,
            self.transport,
            thinking,
        )
        audit = {
            "provider": self.settings.provider,
            "model": self.settings.model,
            "model_request": request_version(self.settings),
            "thinking": thinking or "provider_default",
            "thinking_triggers": found,
            "prompt_version": PROMPT_VERSION,
            "observation_chars": len(content),
            "attempts": attempts,
            "technical_failure": proposal is None,
            **(
                {
                    "context_manifest": observation["observation_meta"],
                    "request_chars": len(SYSTEM_PROMPT) + len(content),
                }
                if "product_memory" in observation
                else {}
            ),
        }
        # Each failure is explicit. Fallback is safe inactivity, never a hidden rule decision.
        if proposal is None:
            return Decision(Proposal(action="wait", reason="模型调用失败，本轮技术性跳过"), audit)
        return Decision(
            proposal, {**audit, "cited_obligations": cited(proposal.reason, observation)}
        )


def cited(reason: str, observation: dict) -> list[str]:
    """Obligation ids of the rulebook that a reason names."""
    book = observation.get("rulebook") or {}
    ids = [o["id"] for o in book.get("obligations", [])]
    truth = book.get("inquiry", {}).get("truthfulness_obligation")
    if truth:
        ids.append(truth["id"])
    return [i for i in ids if i in reason]
