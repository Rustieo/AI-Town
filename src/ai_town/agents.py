import json
from dataclasses import dataclass
from typing import Protocol

import httpx
from pydantic import ValidationError

from .models import Proposal
from .settings import Settings

PROMPT_VERSION = "company-decision-v2.1-market"
SYSTEM_PROMPT = """你是AI合规小镇中的企业经营Agent。这是虚构的组织行为仿真。
根据有限观察、企业偏好、资金、团队容量和记忆提出一个行动，平衡经营和风险。
只能选择 available_actions 中列出的 action 和对应 target_id；cost 是一次性预付费用。
输出一个JSON对象，例如：
{"action":"develop","target_id":null,"reason":"立项开发新产品"}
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
监管按核实事件占使用量的比例认定违规，罚款与企业近一年营收挂钩，重复违规加重。
reason用简短中文解释判断，不要输出隐藏思考过程。
"""


@dataclass
class Decision:
    proposal: Proposal
    audit: dict


class Agent(Protocol):
    def decide(self, observation: dict) -> Decision: ...


class RuleAgent:
    def decide(self, observation: dict) -> Decision:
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

        # Submission has priority so implementation does not masquerade as closure.
        selected = choose("submit_remediation")
        if not selected and (
            observation.get("learning_enabled", True)
            and observation["cases"]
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
            "wait": "维持运营，等待工作完成或资源恢复",
        }
        proposal = Proposal(
            action=selected["action"],
            target_id=selected["target_id"],
            reason=reasons[selected["action"]],
        )
        return Decision(proposal, {"provider": "rules", "policy_version": "rules-v2-workflows"})


class DeepSeekAgent:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def decide(self, observation: dict) -> Decision:
        if not self.settings.api_key:
            raise ValueError("DEEPSEEK_API_KEY is required for deepseek strategy")
        attempts = []
        # Each failure is explicit. Fallback is safe inactivity, never a hidden rule decision.
        with httpx.Client(timeout=self.settings.timeout, transport=self.transport) as client:
            for _ in range(2):
                attempt = {}
                try:
                    response = client.post(
                        self.settings.base_url.rstrip("/") + "/chat/completions",
                        headers={"Authorization": f"Bearer {self.settings.api_key}"},
                        json={
                            "model": self.settings.model,
                            "temperature": 0,
                            "max_tokens": 500,
                            "response_format": {"type": "json_object"},
                            "messages": [
                                {"role": "system", "content": SYSTEM_PROMPT},
                                {
                                    "role": "user",
                                    "content": json.dumps(observation, ensure_ascii=False),
                                },
                            ],
                        },
                    )
                    attempt["http_status"] = response.status_code
                    response.raise_for_status()
                    payload = response.json()
                    attempt["response"] = payload
                    raw = payload["choices"][0]["message"]["content"]
                    proposal = Proposal.model_validate_json(raw)
                    attempts.append(attempt)
                    return Decision(proposal, self._audit(attempts, False))
                except (
                    httpx.HTTPError,
                    ValidationError,
                    ValueError,
                    KeyError,
                    IndexError,
                    TypeError,
                ) as error:
                    # Do not log request headers, the API key, or an arbitrary upstream error body.
                    attempt["error_type"] = type(error).__name__
                    attempts.append(attempt)
                    if attempt.get("http_status") in {400, 401, 402, 403, 404}:
                        break
        return Decision(
            Proposal(action="wait", reason="模型调用失败，本轮技术性跳过"),
            self._audit(attempts, True),
        )

    def _audit(self, attempts: list, failed: bool) -> dict:
        return {
            "provider": "deepseek",
            "model": self.settings.model,
            "prompt_version": PROMPT_VERSION,
            "attempts": attempts,
            "technical_failure": failed,
        }
