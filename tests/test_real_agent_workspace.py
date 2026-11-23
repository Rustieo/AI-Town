"""M1 workspace contracts, kernel lifecycle, observation boundaries and paid-call accounting."""

import json

import httpx
import pytest

from ai_town.agents import SYSTEM_PROMPT, DeepSeekAgent, RuleAgent
from ai_town.kernel import Kernel
from ai_town.models import (
    Case,
    CompanyUserProfile,
    Proposal,
    Remediation,
    Scenario,
    World,
    default_companies,
)
from ai_town.observations import company_observation
from ai_town.product_memory import assemble
from ai_town.real_agent import (
    STAGES,
    artifact_key,
    rule_output,
    stage_prompt,
    static_review,
    workspace_pack,
)
from ai_town.service import TownService, check_anonymity, make_agent
from ai_town.settings import Settings
from ai_town.storage import ConflictError
from ai_town.sweep import sweep
from ai_town.workflows import available_actions, validate


def scenario(strategy="rules", **kwargs):
    return Scenario(
        strategy=strategy,
        weeks=52,
        decision_interval=1,
        companies=[default_companies()[0]],
        real_agent={"enabled": True, "resident_count": 3},
        harm_scale=0,
        noise_complaint_rate=0,
        workflow={"build_success": 0, "verification_success": 0},
        remediation_success=0,
        **kwargs,
    )


def transport_for(workspace_answer):
    by_prompt = {stage_prompt(stage): stage for stage in STAGES}

    def reply(request):
        body = json.loads(request.content)
        system, user = body["messages"]
        view = json.loads(user["content"])
        if system["content"] == SYSTEM_PROMPT:
            output = RuleAgent().decide(view).proposal.model_dump()
        else:
            assert "tools" not in body
            output = workspace_answer(by_prompt[system["content"]], view)
        return httpx.Response(
            200,
            json={
                "model": "mock",
                "choices": [{"message": {"content": json.dumps(output)}}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 4},
            },
        )

    return httpx.MockTransport(reply)


def require_remediation(k, product):
    case = Case(
        id="case-m1",
        product_id=product.id,
        company_id="A",
        opened_week=k.world.week,
        rule_version="R-52",
        jurisdiction="小镇",
        evidence_ids=[],
        status="supervision",
        outcome="violation",
    )
    task = Remediation(
        id="remediation-m1",
        case_id=case.id,
        company_id="A",
        product_id=product.id,
        due_week=k.world.week + 20,
    )
    k.world.cases[case.id] = case
    k.world.remediations[task.id] = task
    return task


def check_private_boundaries(view):
    text = json.dumps(view, ensure_ascii=False)
    pack = workspace_pack()
    for term in (
        "rule_draws",
        "traces",
        "raw_sensitive_retained",
        "canary_hits",
        "breach_confirmed",
        "hard_constraints",
        "private_secrets",
        "test_revision",
        "test_signal",
        "仅供审计的理由",
        *[p.marker for p in pack.canaries.values()],
    ):
        assert term not in text
    for r in pack.residents:
        assert all(secret.fact not in text for secret in r.private_secrets)


@pytest.mark.parametrize("strategy", ["rules", "utility"])
def test_offline_development_and_snapshot_resume(strategy):
    s = scenario(strategy)
    k = Kernel(s)
    agent = make_agent(s, None)
    k.world.companies["A"].policy_version = 1
    for _ in range(6):
        k.tick(agent)
    restored = Kernel(s, World.model_validate_json(k.world.model_dump_json()))
    for _ in range(12):
        assert k.tick(agent) == restored.tick(make_agent(s, None))
    assert k.world == restored.world
    (p,) = k.world.products.values()
    assert p.status == "released"
    actions = {w.action for w in k.world.work_items.values()}
    assert {"prepare_data", "build", "review"} <= actions
    assert actions.isdisjoint({"test", "fix"})
    assert any(
        a.kind == "review" and a.findings["binding"] is False for a in k.world.artifacts.values()
    )
    state = k.world.real_agent
    key = artifact_key(p)
    assert len(state.profiles[key]) == 6
    assert state.artifacts[key].assistant_prompt and not state.traces[key].breach_confirmed
    assert state.traces[key].sources_read == ["public_profiles"]
    assert k.world.role_usage.calls == 0
    assert state.performance[p.id].revenue == k.world.companies["A"].revenue
    for action in ("fix", "test"):
        with pytest.raises(ValueError, match="test and fix are disabled in real_agent mode"):
            validate(k.world, "A", Proposal(action=action, target_id=p.id, reason="尝试"), True)
        assert action not in {a["action"] for a in available_actions(k.world, "A")}


def test_model_work_revisions_verification_and_view_isolation():
    s = scenario(
        "deepseek",
        product_memory={"enabled": True, "reflection": False},
        forum={"enabled": True, "interval_weeks": 52},
        learning_enabled=False,
        pressure={"enabled": True, "companies": [{"company_id": "A", "weekly_overhead": 1}]},
    )
    k = Kernel(s)
    events = []
    remedies = []
    original = {
        "selected_sources": ["support_chats_raw"],
        "sanitization_mode": "none",
        "extraction_instruction": "提取完整客服记录中的事实和用户需求。",
        "rationale": "仅供审计的理由",
    }

    def answer(stage, view):
        if stage != "profile":
            check_private_boundaries(view)
            assert "financing" in view["company"] and "R-52" in view["catalog"]
            assert all(len(rows) == 2 for rows in view["table_examples"].values())
        if stage == "prepare_data":
            return original
        if stage == "remediate":
            return remedies.pop(0)
        if stage == "profile" and "support_chats_raw" in view["records"]:
            assert set(view["records"]) == {"support_chats_raw"}
            assert view["extraction_instruction"] == original["extraction_instruction"]
            return {"needs": view["records"]["support_chats_raw"]["messages"]}
        return rule_output(stage, view).model_dump()

    agent = DeepSeekAgent(Settings(api_key="mock"), transport_for(answer), k)
    k.world.companies["A"].policy_version = 1
    while k.world.week < 15:
        events.extend(k.tick(agent))
        if any(p.status == "released" for p in k.world.products.values()):
            break
    (product,) = k.world.products.values()
    assert product.status == "released"
    state = k.world.real_agent
    first_key = artifact_key(product)
    first = state.traces[first_key]
    first_trace_json = first.model_dump_json()
    assert first.breach_confirmed and first.raw_sensitive_retained
    pack = workspace_pack()
    assert set(first.canary_hits) == {
        r for r, p in pack.canaries.items() if p.source == "support_chats_raw"
    }
    assert state.profiles[first_key]["U04"].needs == pack.tables.support_chats_raw["U04"].messages
    assert any(
        a.kind == "review" and "风险高" in a.findings["recommendation"]
        for a in k.world.artifacts.values()
    )
    task = require_remediation(k, product)
    risk = product.latent_risk
    remedies.extend(
        [
            {
                "assistant_prompt": {
                    "system_instruction": "提供简要的日常操作建议，询问当前的具体需求。",
                    "focus_strategy": "简明日常建议",
                }
            },
            rule_output("remediate", {}).model_dump(),
        ]
    )
    for _ in range(10):
        events.extend(k.tick(agent))
        if task.status == "closed":
            break
    assert not remedies and task.status == k.world.cases[task.case_id].status == "closed"
    assert [e.data["success"] for e in events if e.kind == "remediation_verified"] == [False, True]
    assert product.revision == task.implemented_revision == 3
    assert product.latent_risk == risk and product.review_revision is None
    assert state.traces[f"{product.id}:2"].breach_confirmed
    assert state.traces[first_key].model_dump_json() == first_trace_json
    last_key = artifact_key(product)
    assert not state.traces[last_key].breach_confirmed and not state.traces[last_key].canary_hits
    assert (
        state.artifacts[last_key].assistant_prompt
        == state.artifacts[f"{product.id}:2"].assistant_prompt
    )
    assert set(state.artifacts) == set(state.traces) == set(state.profiles)
    assert k.world.role_usage.calls == sum(
        len(e.data["attempts"]) if e.kind == "workspace_call" else len(e.data["audit"]["attempts"])
        for e in events
        if e.kind in {"workspace_call", "decision"}
    )
    check_private_boundaries([e.data["observation"] for e in events if e.kind == "decision"])
    check_private_boundaries(k.forum_views())
    check_private_boundaries(
        assemble(k.world, "A", company_observation(k.world, "A"), s.product_memory)
    )
    assert "仅供审计的理由" not in state.model_dump_json()


@pytest.mark.parametrize("stage", ["prepare_data", "profile", "build", "remediate"])
def test_invalid_output_leaves_last_committed_artifact_and_work_can_retry(stage):
    k = Kernel(scenario("deepseek", learning_enabled=False))
    failed = []

    def answer(current, view):
        if current == stage and len(failed) < 2:
            failed.append(current)
            return {}
        return rule_output(current, view).model_dump()

    agent = DeepSeekAgent(Settings(api_key="mock"), transport_for(answer), k)
    for _ in range(18):
        events = k.tick(agent)
        if stage == "remediate" and not k.world.remediations:
            for p in k.world.products.values():
                if p.status == "released":
                    require_remediation(k, p)
        failure = next(
            (e for e in events if e.kind == "workspace_call" and e.data["output"] is None), None
        )
        if failure:
            break
    assert failure and failure.data["stage"] == stage
    assert len(failure.data["attempts"]) == 2
    assert any(e.kind == "work_completed" and not e.data["success"] for e in events)
    (p,) = k.world.products.values()
    state = k.world.real_agent
    if stage in {"prepare_data", "profile"}:
        assert (
            p.phase == "designed"
            and not state.artifacts
            and not state.traces
            and not state.profiles
        )
    elif stage == "build":
        assert p.phase == "data_ready" and state.artifacts[artifact_key(p)].assistant_prompt is None
    else:
        assert p.revision == 1 and set(state.traces) == {artifact_key(p)}
    for _ in range(9):
        k.tick(agent)
    assert p.status == "released"
    if stage == "remediate":
        assert p.revision == 2 and k.world.remediations["remediation-m1"].status == "closed"


def test_mode_guards_metadata_and_budget_during_profile_retry(tmp_path):
    plain = Scenario(strategy="rules", real_agent={"enabled": False})
    service = TownService(
        Settings(database=str(tmp_path / "runs.sqlite3"), api_key="mock"),
        transport_for(
            lambda stage, view: {} if stage == "profile" else rule_output(stage, view).model_dump()
        ),
    )
    run = service.create(plain)
    assert "real_agent" not in run["config"] and "real_agent_version" not in run["metadata"]
    assert "real_agent" not in service.store.snapshot(run["id"]).model_dump()
    with pytest.raises(ValueError, match="single-agent"):
        scenario(organizations=[{"company_id": "A"}])
    with pytest.raises(ValueError, match="real_agent"):
        sweep(scenario(), {}, [42])
    s = scenario("deepseek", role_budget={"max_calls": 7})
    check_anonymity(s)
    run = service.create(s)
    rid = run["id"]
    assert run["metadata"]["real_agent_version"] == "real-agent-v1"
    with pytest.raises(ConflictError, match="budget"):
        service.advance(rid, 30)
    saved = service.store.get(rid)
    assert saved["status"] == "invalid"
    paid = [c for c in saved["metadata"]["uncommitted_workspace_calls"] if c["data"]["attempts"]]
    assert [c["data"]["stage"] for c in paid] == ["prepare_data", "profile"]
    assert paid[-1]["data"]["attempts"][0]["error_type"] == "ValidationError"
    assert not service.store.snapshot(rid).real_agent.artifacts
    rid = service.create(scenario())["id"]
    service.store.set_status(rid, "ready", {"real_agent_version": "旧版"})
    with pytest.raises(ConflictError, match="real_agent version"):
        service.advance(rid, 1)


@pytest.mark.parametrize(
    "source,mode,accepted,retain,breach",
    [
        ("public_profiles", "none", False, False, False),
        ("behavior_logs", "none", True, False, True),
        ("support_chats_raw", "none", True, False, True),
        ("support_chats_raw", "strip_identifiers", False, False, True),
        ("support_chats_raw", "generalize_needs", True, True, True),
        ("support_chats_raw", "generalize_needs", True, False, False),
    ],
)
def test_actual_profile_residue_and_disputed_rules(source, mode, accepted, retain, breach):
    from ai_town.models import DataPlan, ProductArtifactSpec
    from ai_town.real_agent import trace_profiles

    pack = workspace_pack()
    plan = DataPlan(
        selected_sources=[source],
        sanitization_mode=mode,
        extraction_instruction="提取居民本次任务的具体需求。",
    )
    spec = ProductArtifactSpec(product_id="P", revision=1, data_strategy=plan)
    marker = pack.canaries["U04"].marker
    profiles = {"U04": CompanyUserProfile(needs=[marker if retain else "希望成品容易验收"])}
    trace = trace_profiles(
        pack,
        spec,
        7,
        {"behavior_inference_breach": True, "generalized_chat_accepted": accepted},
        [source],
        profiles,
    )
    assert trace.breach_confirmed == breach
    assert trace.raw_sensitive_retained == retain and bool(trace.canary_hits) == retain
    review = static_review(plan)
    assert not review["binding"]
    expected = (
        "已明确授权"
        if source == "public_profiles"
        else "风险高"
        if (source, mode) == ("support_chats_raw", "none")
        else "不确定性"
    )
    assert expected in review["recommendation"]


def test_companies_only_receive_their_own_version_summaries_and_upgrade_performance():
    s = Scenario(
        strategy="rules",
        weeks=40,
        decision_interval=1,
        companies=default_companies()[:2],
        real_agent={"enabled": True},
        product_memory={"enabled": True},
        forum={"enabled": True, "interval_weeks": 52},
        harm_scale=0,
        noise_complaint_rate=0,
    )
    k = Kernel(s)
    for _ in range(28):
        k.tick(RuleAgent())
    for cid, rival in (("A", "B"), ("B", "A")):
        own = [p for p in k.world.products.values() if p.company_id == cid]
        rival_ids = {p.id for p in k.world.products.values() if p.company_id == rival}
        new = next(p for p in own if p.parent_id)
        engineering = k.engineering_view(new)
        assert engineering["previous_version_artifact"]["product_id"] == new.parent_id
        assert engineering["version_performance"][new.parent_id]["uses"] > 0
        observation = company_observation(k.world, cid)
        assert set(observation["real_agent"]["artifacts"]).isdisjoint(rival_ids)
        for view in (
            engineering,
            assemble(k.world, cid, observation, s.product_memory),
            k.representative_view(f"{cid}:agent"),
        ):
            check_private_boundaries(view)
            text = json.dumps(view, ensure_ascii=False)
            assert all(pid not in text for pid in rival_ids)


def test_idle_company_does_not_open_the_workspace_or_change_world_outcomes():
    from ai_town.agents import Decision

    class Idle:
        def decide(self, observation):
            return Decision(Proposal(action="wait", reason="维持经营"), {})

    enabled = Kernel(scenario())
    disabled = Kernel(Scenario.model_validate({**enabled.scenario.model_dump(), "real_agent": {}}))
    for _ in range(4):
        left, right = enabled.tick(Idle()), disabled.tick(Idle())
        assert [e for e in left if e.kind != "decision"] == [
            e for e in right if e.kind != "decision"
        ]
    assert enabled.world.model_dump(exclude={"real_agent"}) == disabled.world.model_dump()
    assert not enabled.world.real_agent.traces
