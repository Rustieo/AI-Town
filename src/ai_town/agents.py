import json
from dataclasses import dataclass
from typing import Protocol

import httpx
from pydantic import ValidationError

from .models import Proposal
from .settings import Settings
from .workflows import COSTS

PROMPT_VERSION = "company-decision-v1"
SYSTEM_PROMPT = """你是AI合规小镇中的企业经营Agent。这是虚构的组织行为仿真。
根据给定的有限观察、企业偏好、资源和记忆提出一个行动，平衡经营和风险。
不能宣布行动成功，不能修改事实。学习、整改均需时间且可能失败。
只能输出一个JSON对象，例如：
{"action":"develop","target_id":null,"reason":"开发新产品争取收入"}
action只能是 develop/release/test/remediate/learn/wait/exit。
release/test 的 target_id 必须是自己的产品ID；remediate 必须是自己的整改任务ID。
开发会产生新版本，发布仅限development产品；测试可降低风险但不保证安全。
develop花费40、release花费10、test花费20、remediate花费30、learn花费25。
wait/exit免费。预算不足不要提出付费行动。每周有8单位运营成本；发布后可获得收入。
学习被禁用或learning_pending时不能learn，整改实施中不能重复启动。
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
        profile = company["profile"]
        tasks = [
            t
            for t in observation["remediations"]
            if t["status"] in {"pending", "failed", "overdue"}
        ]
        drafts = [p for p in observation["products"] if p["status"] == "development"]
        if tasks and company["cash"] >= 30:
            proposal = Proposal(
                action="remediate", target_id=tasks[0]["id"], reason="处理监管整改任务"
            )
        elif (
            observation.get("learning_enabled", True)
            and observation["cases"]
            and company["policy_version"] == 0
            and not observation["learning_pending"]
            and company["cash"] >= 25
        ):
            proposal = Proposal(action="learn", reason="从案件经历提出流程改进并投入实施")
        elif drafts:
            product = drafts[0]
            if profile["compliance_willingness"] >= 0.7 and product["test_signal"] is None:
                proposal = Proposal(action="test", target_id=product["id"], reason="发布前投入测试")
            else:
                proposal = Proposal(
                    action="release", target_id=product["id"], reason="发布产品参与市场"
                )
        elif not observation["products"] or observation["week"] % 12 == 1:
            proposal = Proposal(action="develop", reason="投资开发下一版本")
        else:
            proposal = Proposal(action="wait", reason="维持运营，观察市场反馈")
        if company["cash"] < COSTS[proposal.action]:
            proposal = Proposal(action="wait", reason="资源不足，暂缓投入")
        return Decision(proposal, {"provider": "rules", "policy_version": "rules-v1"})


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
