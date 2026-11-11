"""Joint actions (§11.16): joint guidance requests with shared cost and attention, and cash
transfers between companies; both off by default and never used by the rule stand-ins."""

import pytest

from ai_town.agents import RuleAgent
from ai_town.evaluation import guidance_metrics, metrics, transfer_metrics
from ai_town.kernel import Kernel
from ai_town.models import (
    GuidanceConfig,
    OrganizationConfig,
    Proposal,
    Scenario,
    TransferConfig,
)
from ai_town.observations import company_observation
from ai_town.org.knowledge import wanted
from ai_town.replay import legal
from ai_town.service import TownService, check_anonymity
from ai_town.settings import Settings
from ai_town.transfers import TRANSFER_VERSION

REMOTE = {"obligation": "R-46", "option": "remote_access"}


def scenario(**kwargs):
    defaults = {
        "strategy": "rules",
        "weeks": 104,
        "seed": 42,
        "rule_pack": "cross-border-v1",
        "guidance": GuidanceConfig(enabled=True),
        "transfers": TransferConfig(enabled=True),
    }
    return Scenario(**(defaults | kwargs))


def advance(kernel, weeks):
    events = []
    for _ in range(weeks):
        events.extend(e.model_dump() for e in kernel.tick(RuleAgent()))
    return events


def act(kernel, cid, action, target=None, option=None):
    kernel.execute(cid, Proposal(action=action, target_id=target, option=option, reason="理由"))
    return kernel.world.action_feedback[cid]


def offered(kernel, cid, action):
    observation = company_observation(kernel.world, cid, pack=kernel.scenario.rule_pack)
    return [a for a in observation["available_actions"] if a["action"] == action]


def invite(kernel, cosigners="B,C"):
    feedback = act(kernel, "A", "request_guidance", option={**REMOTE, "cosigners": cosigners})
    assert feedback["accepted"], feedback
    return next(iter(kernel.world.guidance.requests.values()))


# Joint guidance requests ---------------------------------------------------------------------


def test_a_joint_request_invites_first_and_is_filed_when_all_join():
    k = Kernel(scenario())
    advance(k, 1)
    cash = {cid: c.cash for cid, c in k.world.companies.items()}
    request = invite(k)
    # Nothing is charged while it invites; the invited see it and may join.
    assert request.status == "inviting" and request.invite_until == 1 + 4
    assert k.world.companies["A"].cash == cash["A"]
    assert [a["target_id"] for a in offered(k, "B", "join_guidance")] == [request.id]
    invitation = company_observation(k.world, "B", pack=k.scenario.rule_pack)["written_guidance"]
    assert invitation["invitations"][0]["share_if_all_join"] == round(20 / 3, 2)
    assert any("邀请本企业联合申请" in m.text for m in k.world.companies["B"].memories)
    assert offered(k, "A", "join_guidance") == []
    act(k, "B", "join_guidance", request.id)
    assert request.status == "inviting"
    act(k, "C", "join_guidance", request.id)
    # All joined: filed at once, the cost shared by three.
    assert request.status == "pending" and request.signers == ["A", "B", "C"]
    share = round(20 / 3, 2)
    for cid in "ABC":
        assert k.world.companies[cid].cash == pytest.approx(cash[cid] - share)
        assert k.attention(cid) == 3.0
    advance(k, 6)
    assert request.status == "answered"
    for cid in "ABC":
        letters = company_observation(k.world, cid, pack=k.scenario.rule_pack)["written_guidance"]
        assert letters["letters"][0]["text"] == request.text
        assert [key for key in wanted(k.world, cid, k.scenario.rule_pack) if "guidance" in key]
    result = guidance_metrics(k.world)
    assert result["joint"] == {
        "invitations": 1,
        "invited": 2,
        "joined": 2,
        "filed_alone": 0,
        "open": 0,
    }
    assert result["spent"] == pytest.approx(3 * share)


def test_an_unanswered_invitation_is_filed_with_whoever_joined_when_it_closes():
    k = Kernel(scenario())
    advance(k, 1)
    request = invite(k)
    act(k, "B", "join_guidance", request.id)
    advance(k, 4)
    assert request.status == "inviting"
    # C did not join; after the window C may no longer, and the request is filed by A and B.
    advance(k, 1)
    assert request.status == "pending" and request.signers == ["A", "B"]
    # Both signers remember that it went in, with their share and the week of the answer.
    for cid in "AB":
        assert any(
            m.text.startswith(f"书面意见申请{request.id}已提交（签署方：公司A、公司B）")
            and "分摊10" in m.text
            and f"第{request.due_week}周答复" in m.text
            for m in k.world.companies[cid].memories
        )
    assert not any("已提交" in m.text for m in k.world.companies["C"].memories)
    assert request.share == 10 and k.attention("C") == 1.0
    assert "no open invitation" in act(k, "C", "join_guidance", request.id)["reason"]
    alone = Kernel(scenario())
    advance(alone, 1)
    lonely = invite(alone, "B")
    advance(alone, 5)
    assert lonely.signers == ["A"] and lonely.share == 20
    assert guidance_metrics(alone.world)["joint"]["filed_alone"] == 1


def test_joint_requests_are_checked():
    k = Kernel(scenario(organizations=[OrganizationConfig(company_id="C")]))
    advance(k, 1)
    for cosigners, reason in (
        ("A", "another active"),
        ("Z", "another active"),
        ("B,B", "distinct"),
        ("", "distinct"),
        ("C", "run by roles"),
    ):
        feedback = act(k, "A", "request_guidance", option={**REMOTE, "cosigners": cosigners})
        assert not feedback["accepted"] and reason in feedback["reason"]
    no_joint = Kernel(scenario(guidance=GuidanceConfig(enabled=True, cosign_weeks=0)))
    advance(no_joint, 1)
    feedback = act(no_joint, "A", "request_guidance", option={**REMOTE, "cosigners": "B"})
    assert "not available" in feedback["reason"]
    # A signer may not start another request on the same matter while one is open.
    request = invite(k, "B")
    assert "pending" in act(k, "A", "request_guidance", option=REMOTE)["reason"]
    act(k, "B", "join_guidance", request.id)
    assert "pending" in act(k, "B", "request_guidance", option=REMOTE)["reason"]


# Cash transfers ------------------------------------------------------------------------------


def test_a_transfer_moves_cash_and_only_the_two_companies_know():
    k = Kernel(scenario())
    advance(k, 1)
    cash = {cid: c.cash for cid, c in k.world.companies.items()}
    spending = {cid: c.spending for cid, c in k.world.companies.items()}
    offers = offered(k, "C", "transfer_cash")
    assert [o["target_id"] for o in offers] == ["A", "B"]
    assert offers[0]["option"] == {"amount": "金额"} and offers[0]["max_amount"] == round(
        cash["C"], 2
    )
    assert act(k, "C", "transfer_cash", "A", {"amount": "10"})["accepted"]
    assert k.world.companies["C"].cash == pytest.approx(cash["C"] - 10)
    assert k.world.companies["A"].cash == pytest.approx(cash["A"] + 10)
    # Not spending or revenue: only cash moves; the ledger still balances on the next ticks.
    assert {cid: c.spending for cid, c in k.world.companies.items()} == spending
    advance(k, 2)
    seen = company_observation(k.world, "A", pack=k.scenario.rule_pack)["cash_transfers"]
    assert seen["received"] == [{"week": 1, "from": "C", "amount": 10.0, "reason": "理由"}]
    unrelated = company_observation(k.world, "B", pack=k.scenario.rule_pack)["cash_transfers"]
    assert unrelated["sent"] == [] and unrelated["received"] == []
    assert any("收到公司C转账10" in m.text for m in k.world.companies["A"].memories)
    assert transfer_metrics(k.world) == {
        "transfers": 1,
        "total": 10.0,
        "by_pair": {"C->A": 10.0},
        "net": {"A": 10.0, "B": 0.0, "C": -10.0},
    }
    # Replays judge the amount against the offered limit.
    observation = company_observation(k.world, "C", pack=k.scenario.rule_pack)
    ok = {"action": "transfer_cash", "target_id": "A", "option": {"amount": "5"}}
    assert legal(ok, observation)
    assert not legal({**ok, "option": {"amount": "1e9"}}, observation)


def test_transfers_are_checked():
    k = Kernel(scenario(transfers=TransferConfig(enabled=True, max_amount=50)))
    advance(k, 1)
    for target, option, reason in (
        ("C", {"amount": "10"}, "another active"),
        ("Z", {"amount": "10"}, "another active"),
        ("A", {"amount": "-3"}, "positive"),
        ("A", {"amount": "ten"}, "positive"),
        ("A", {"amount": "10", "x": "1"}, "positive"),
        ("A", {"amount": "51"}, "exceeds"),
    ):
        feedback = act(k, "C", "transfer_cash", target, option)
        assert not feedback["accepted"] and reason in feedback["reason"]
    off = Kernel(scenario(transfers=TransferConfig()))
    advance(off, 1)
    assert offered(off, "C", "transfer_cash") == []
    assert "not available" in act(off, "C", "transfer_cash", "A", {"amount": "1"})["reason"]


# Off by default, unchanged for those who never use them --------------------------------------


def test_off_by_default_and_unused_by_the_rule_stand_ins():
    plain = Kernel(Scenario(strategy="rules", weeks=40, seed=3, rule_pack="cross-border-v1"))
    explicit = Kernel(
        Scenario(
            strategy="rules",
            weeks=40,
            seed=3,
            rule_pack="cross-border-v1",
            transfers=TransferConfig(enabled=False),
        )
    )
    assert advance(plain, 40) == advance(explicit, 40)
    assert plain.world.transfers is None and "transfers" not in metrics(plain.world)

    def run(enabled):
        k = Kernel(
            scenario(
                guidance=GuidanceConfig(enabled=enabled),
                transfers=TransferConfig(enabled=enabled),
            )
        )
        advance(k, 104)
        result = metrics(k.world)
        for key in ("guidance", "transfers"):
            result.pop(key, None)
        return result

    assert run(True) == run(False)


def test_the_service_records_transfers_and_passes_the_anonymity_check(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "town.sqlite3")))
    run = service.create(scenario(weeks=5))
    assert run["metadata"]["transfers"] == {"version": TRANSFER_VERSION, "max_amount": None}
    service.advance(run["id"], 5)
    assert service.export(run["id"])["metrics"]["transfers"]["transfers"] == 0
    check_anonymity(scenario(strategy="deepseek"))
