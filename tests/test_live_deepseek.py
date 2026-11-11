"""Live contract check against the real model API (L0). Costs money; off by default.

    AI_TOWN_LIVE=1 uv run pytest -m live -s
    AI_TOWN_PROVIDER=openrouter AI_TOWN_LIVE=1 uv run pytest -m live -s

Uses the configured provider's settings from .env (DEEPSEEK_* or OPENROUTER_*) and prints
what one request cost and returned.
"""

import json
import os

import pytest

from ai_town.agents import DeepSeekAgent, RuleAgent
from ai_town.kernel import Kernel
from ai_town.llm import Tally
from ai_town.models import Scenario
from ai_town.observations import company_observation
from ai_town.replay import legal
from ai_town.settings import Settings

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.getenv("AI_TOWN_LIVE") != "1", reason="set AI_TOWN_LIVE=1"),
]


def test_one_real_decision_is_complete_legal_and_metered():
    settings = Settings.from_env()
    assert settings.api_key, f"{settings.key_name} is not set"
    kernel = Kernel(Scenario(strategy="rules", weeks=60, seed=1, rule_pack="cross-border-v1"))
    for _ in range(30):
        kernel.tick(RuleAgent())
    observation = company_observation(
        kernel.world, "A", pack=kernel.scenario.rule_pack, limit=16000, horizon_weeks=104
    )
    tally = Tally(max_calls=4)
    decision = DeepSeekAgent(settings, guard=tally).decide(observation)
    final = decision.audit["attempts"][-1]
    print(
        json.dumps(
            {
                "proposal": decision.proposal.model_dump(),
                "attempts": [
                    {k: v for k, v in a.items() if k != "response"}
                    for a in decision.audit["attempts"]
                ],
                "tokens": tally.usage,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    assert not decision.audit["technical_failure"]
    assert final["finish_reason"] == "stop"
    assert final["usage"]["served_model"]
    assert legal(decision.proposal.model_dump(), observation)
