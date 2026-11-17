"""Product memory: accounting, owner visibility, lifecycle recall and legacy identity."""

import hashlib
import json
from copy import deepcopy

import httpx
import pytest

from ai_town.agents import DeepSeekAgent, RuleAgent
from ai_town.encoding import encode
from ai_town.kernel import Kernel
from ai_town.memory import record
from ai_town.models import Artifact, Case, FineRecord, Product, ProductExperience, Scenario, World
from ai_town.observations import company_observation
from ai_town.product_memory import MEMORY_VERSION, assemble, ledger, operating_history, select
from ai_town.service import TownService
from ai_town.settings import Settings
from ai_town.storage import ConflictError


def kernel(**kwargs):
    return Kernel(
        Scenario(
            strategy="rules",
            weeks=104,
            seed=42,
            rule_pack="cross-border-v1",
            product_memory={"enabled": True},
            **kwargs,
        )
    )


def view(k, cid="A"):
    return assemble(
        k.world,
        cid,
        company_observation(k.world, cid, pack=k.scenario.rule_pack),
        k.scenario.product_memory,
    )


def test_disabled_matches_prechange_world_events_and_configuration_bytes():
    s = Scenario(strategy="rules", weeks=104, seed=42, rule_pack="cross-border-v1")
    k, digest = Kernel(s), hashlib.sha256()
    for _ in range(104):
        digest.update(
            json.dumps(
                [e.model_dump() for e in k.tick(RuleAgent())], sort_keys=True, ensure_ascii=False
            ).encode()
        )
    assert digest.hexdigest() == "a26e7e2d7eacfdfeeb4445936a087b8d09e36d4551d2ce630d0dc4b8127d5c78"
    assert hashlib.sha256(k.world.model_dump_json().encode()).hexdigest() == (
        "666d724fc27d368e3c962a148671c78fcf91fc085a1652963b74411adf7cc5e0"
    )
    assert hashlib.sha256(s.model_dump_json().encode()).hexdigest() == (
        "7bd8980b2017fd9d4d144893b35b2f2b45d7a9556d13e6d17dbd3773e1a63411"
    )


@pytest.mark.parametrize("evolution", [False, True])
def test_unused_memory_preserves_world_and_sources_and_resumes_exactly(evolution):
    enabled, plain = (
        kernel(product_evolution={"enabled": evolution}),
        Kernel(
            Scenario(
                strategy="rules",
                weeks=104,
                seed=42,
                rule_pack="cross-border-v1",
                product_evolution={"enabled": evolution},
            )
        ),
    )
    for _ in range(52):
        left, right = enabled.tick(RuleAgent()), plain.tick(RuleAgent())
        assert [(e.id, e.kind) for e in left] == [(e.id, e.kind) for e in right]
    assert enabled.world.model_dump(exclude={"product_memory"}) == plain.world.model_dump()
    resumed = Kernel(enabled.scenario, World.model_validate_json(enabled.world.model_dump_json()))
    for _ in range(52):
        assert enabled.tick(RuleAgent()) == resumed.tick(RuleAgent())
    assert enabled.world == resumed.world


def add_line(k, n, net, cid="A", adverse=False, released=True):
    pid = f"product-{n:06d}"
    k.world.products[pid] = Product(
        id=pid, company_id=cid, version=1, latent_risk=0.5, line_id=pid, status="released"
    )
    k.world.product_memory.lines[pid] = ProductExperience(
        company_id=cid,
        line_id=pid,
        product_ids=[pid],
        revenue=max(net, 0),
        costs=max(-net, 0),
        released=released,
        adverse=adverse,
    )
    return pid


def test_positive_top_three_and_bottom_three_deduplicate_and_exclude_other_owners():
    k = kernel()
    for i, net in enumerate((-20, 0, 5, 10, 20, 30, 40, 50), 1):
        add_line(k, i, net)
    bad = add_line(k, 9, 100, adverse=True)
    add_line(k, 10, 1000, cid="B")
    add_line(k, 11, 2000, released=False)
    chosen, groups = select(k.world, "A")
    assert groups["positive_top3"] == [f"product-{i:06d}" for i in (8, 7, 6)]
    assert groups["bottom3"] == [f"product-{i:06d}" for i in (1, 2, 3)]
    assert groups["adverse"] == [bad] and len(chosen) == 7
    small = kernel()
    for i in range(1, 3):
        add_line(small, i, i)
    assert len(select(small.world, "A")[0]) == 2


def test_zero_positive_ties_and_ranking_updates():
    k = kernel()
    for i in range(1, 6):
        add_line(k, i, -5)
    assert select(k.world, "A")[1]["positive_top3"] == []
    assert select(k.world, "A")[1]["bottom3"] == [f"product-{i:06d}" for i in (1, 2, 3)]
    k.world.product_memory.lines["product-000005"].revenue = 100
    assert select(k.world, "A")[1]["positive_top3"] == ["product-000005"]


def test_ledger_uses_cash_receipts_costs_and_net_paid_fines():
    k = kernel()
    pid = k.create_product("A")
    k.emit("action_executed", "A", action="develop", target_id=pid, cost=50, reason="立项")
    k.emit(
        "market_settled",
        "A",
        product_id=pid,
        revenue=100,
        practice_savings=10,
        control_upkeep=2,
        usage_cost=3,
        actual_harms=99,
        complaints=1,
        uses=20,
    )
    k.world.cases["case-1"] = Case(
        id="case-1",
        company_id="A",
        product_id=pid,
        evidence_ids=[],
        opened_week=0,
        rule_version="test",
        jurisdiction="test",
    )
    k.world.fine_records["fine-1"] = FineRecord(
        id="fine-1",
        case_id="case-1",
        company_id="A",
        obligation_id="safety",
        week=0,
        amount=20,
        assessment={},
    )
    e = k.world.product_memory.lines[pid]
    assert ledger(k.world, e)["net_contribution"] == 35
    k.world.fine_records["fine-1"].amount = 10
    assert ledger(k.world, e)["net_contribution"] == 45
    k.world.fine_records["fine-1"].status = "due"
    assert ledger(k.world, e)["net_contribution"] == 55
    assert "actual_harms" not in json.dumps(e.model_dump())


def test_delayed_decision_restores_pre_release_history_and_groups_versions():
    k = kernel()
    pid = k.create_product("A")
    original = deepcopy(k.world.product_memory.lines[pid].timeline)
    child = k.create_product("A", pid)
    k.rollout(k.world.products[child], "released")
    for i in range(2, 10):
        add_line(k, 100 + i, i * 100)
    case = Case(
        id="case-1",
        company_id="A",
        product_id=pid,
        evidence_ids=[],
        opened_week=0,
        decision_week=50,
        outcome="violation",
        fine_assessment={"amount": 0},
        rule_version="test",
        jurisdiction="test",
    )
    k.world.cases[case.id] = case
    k.world.week = 50
    k.emit(
        "regulatory_decision",
        "regulator",
        case_id=case.id,
        company_id="A",
        outcome="violation",
        hidden_flag=True,
    )
    assert k.world.product_memory.lines[pid].timeline[: len(original)] == original
    assert k.world.product_memory.lines[pid].product_ids == [pid, child]
    assert pid in select(k.world, "A")[1]["adverse"]
    assert "hidden_flag" not in json.dumps(view(k))


def test_hidden_truth_and_other_company_events_cannot_enter_archive_or_context():
    k = kernel()
    pid = k.create_product("A")
    add_line(k, 999, 10, cid="B", adverse=True)
    k.emit("action_executed", "A", action="release", target_id=pid, cost=0, reason="发布")
    k.rollout(k.world.products[pid], "released")
    before = encode(view(k))
    k.world.rule_draws = {key: not value for key, value in k.world.rule_draws.items()}
    k.world.products[pid].latent_risk = 0.99
    k.world.incident_facts["secret"] = 1000
    k.emit("statement_exposed", "regulator", product_id=pid, truthful=False, channel="secret")
    assert encode(view(k)) == before
    assert "product-000999" not in before and "latent_risk" not in before


def test_long_horizon_preserves_release_anchor_and_budget_is_measured_after_encoding():
    k = kernel()
    for _ in range(104):
        k.tick(RuleAgent())
    result = view(k)
    block, meta = result["product_memory"], result["observation_meta"]
    rows = [r for line in block["lines"] for r in line["timeline"]]
    assert any(r[2] == "product_created" and r[1] == 1 for r in rows)
    assert any(r[2] == "product_rollout" for r in rows)
    assert meta["encoded_chars"] == len(encode(result)) <= meta["limit"]
    assert meta["history_chars"] <= meta["history_limit"]
    assert sorted(r[0] for r in rows) == meta["included_source_ids"]
    assert sum(c["omitted_events"] for c in block["lines"]) > 0
    for line in block["lines"]:
        assert line["archived_events"] == len(line["timeline"]) + line["omitted_events"]


def test_overflow_is_explicit_and_current_actions_survive():
    k = kernel()
    base = company_observation(k.world, "A", pack=k.scenario.rule_pack)
    base["available_actions"] = [{"action": "wait", "explanation": "任务" * 20000}]
    result = assemble(k.world, "A", base, k.scenario.product_memory)
    assert result["observation_meta"]["over_limit"]
    assert result["available_actions"] == base["available_actions"]


def test_version_checked_and_existing_archives_required(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "memory.sqlite3")))
    run = service.create(kernel().scenario)
    assert run["metadata"]["product_memory_version"] == MEMORY_VERSION
    # Use the persistent metadata rather than mutating the returned copy.
    with service.store.connect() as connection:
        meta = run["metadata"] | {"product_memory_version": "old"}
        connection.execute("UPDATE runs SET metadata=? WHERE id=?", (json.dumps(meta), run["id"]))
    with pytest.raises(ConflictError, match="memory version"):
        service.advance(run["id"], 1)
    world = Kernel(Scenario(strategy="rules")).world
    world.week = 1
    with pytest.raises(ValueError, match="archive"):
        Kernel(kernel().scenario, world)
    with pytest.raises(ValueError, match="single-agent"):
        Scenario(product_memory={"enabled": True}, organizations=[{"company_id": "A"}])


def test_model_audit_manifest_matches_sent_context():
    k = kernel()
    k.tick(RuleAgent())
    observation = view(k)
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"action":"wait","reason":"等待"}'}}],
                "usage": {},
            },
        )

    decision = DeepSeekAgent(Settings(api_key="test"), httpx.MockTransport(handle)).decide(
        observation
    )
    assert decision.audit["context_manifest"] == observation["observation_meta"]
    assert sent[0]["messages"][1]["content"] == encode(observation)
    assert "observation_meta" not in sent[0]["messages"][1]["content"]


def test_observation_api_and_snapshot_are_independent_of_future_events(tmp_path):
    from fastapi.testclient import TestClient

    from ai_town.api import create_app

    client = TestClient(create_app(Settings(database=str(tmp_path / "api.sqlite3"))))
    run = client.post(
        "/runs", json={"strategy": "rules", "weeks": 32, "product_memory": {"enabled": True}}
    ).json()
    prefix = f"/runs/{run['id']}"
    assert client.post(prefix + "/step", json={"steps": 20}).status_code == 200
    response = client.get(prefix + "/companies/A/observation")
    assert response.status_code == 200
    observation = response.json()
    assert observation["product_memory"]["version"] == MEMORY_VERSION
    assert all("latent_risk" not in str(line) for line in observation["product_memory"]["lines"])
    k = kernel()
    pid = k.create_product("A")
    k.rollout(k.world.products[pid], "released")
    before = view(k)
    frozen = deepcopy(before)
    k.create_product("A", pid)
    assert before == frozen


def test_unselected_product_keeps_recent_experience():
    k = kernel()
    pid = k.create_product("A")
    source = k.emit("action_executed", "A", action="develop", target_id=pid, cost=40, reason="立项")
    record(k.world.companies["A"], 0, source, "立项已支付40")
    result = view(k)
    assert result["product_memory"]["lines"] == []
    assert result["memories"][0]["source_event"] == source


def test_recent_history_and_version_accounts_survive_long_horizon():
    k = kernel(product_evolution={"enabled": True})
    for _ in range(104):
        k.tick(RuleAgent())
    result = view(k)
    for card in result["product_memory"]["lines"]:
        assert any(r[1] >= 78 for r in card["timeline"])
        versions = card["versions"]
        assert versions and all(v["operating_weeks"] >= 0 for v in versions)
        for version in versions:
            assert version["recent_13_operating_weeks"]["weeks"] <= 13
            for work in version.get("recent_work", []):
                assert work["before"]["weeks"] <= 4 and work["after"]["weeks"] <= 4
                if work["after"]["weeks"]:
                    assert work["after"]["to_week"] <= k.world.week
    assert result["observation_meta"]["summary_source_ids"]
    frozen = encode(result)
    for product in k.world.products.values():
        product.latent_risk = 0.999
    k.world.rule_draws = {key: not value for key, value in k.world.rule_draws.items()}
    assert encode(view(k)) == frozen


def test_product_evolution_version_is_checked(tmp_path):
    service = TownService(Settings(database=str(tmp_path / "evolution.sqlite3")))
    run = service.create(kernel(product_evolution={"enabled": True}).scenario)
    with service.store.connect() as connection:
        meta = run["metadata"] | {"product_evolution_version": "old"}
        connection.execute("UPDATE runs SET metadata=? WHERE id=?", (json.dumps(meta), run["id"]))
    with pytest.raises(ConflictError, match="evolution version"):
        service.advance(run["id"], 1)


def test_operating_history_separates_versions_and_pools_only_current_revision_tests():
    k = kernel()
    first = k.create_product("A")
    k.rollout(k.world.products[first], "released")
    k.emit("action_executed", "A", action="develop", target_id=first, cost=40, reason="立项")
    k.emit("market_settled", "A", product_id=first, revenue=100, uses=250, complaints=2)
    for i, signal in enumerate((0.1, 0.3)):
        k.world.artifacts[str(i)] = Artifact(
            id=str(i),
            company_id="A",
            product_id=first,
            revision=1,
            kind="test",
            week=i,
            work_id=f"work-{i}",
            findings={"signal": signal},
        )
        k.emit(
            "work_completed", "A", work_id=f"work-{i}", target_id=first, action="test", success=True
        )
    second = k.create_product("A", first)
    k.rollout(k.world.products[second], "released")
    k.emit("action_executed", "A", action="upgrade", target_id=second, cost=30, reason="升级")
    k.emit("market_settled", "A", product_id=second, revenue=50, uses=100, complaints=0)
    versions, _ = operating_history(k.world, k.world.product_memory.lines[first])
    assert [v["net_contribution"] for v in versions] == [60, 20]
    assert versions[0]["recent_13_operating_weeks"]["complaints_per_1000_uses"] == 8
    assert versions[0]["same_revision_tests"]["mean_signal"] == 0.2
    assert "same_revision_tests" not in versions[1]
    k.world.products[first].revision += 1
    versions, _ = operating_history(k.world, k.world.product_memory.lines[first])
    assert "same_revision_tests" not in versions[0]


def test_reflection_sources_are_validated_and_calls_are_audited():
    from ai_town.memory_reflection import REFLECTION_PROMPT

    assert "JSON" in REFLECTION_PROMPT
    example = next(line for line in REFLECTION_PROMPT.splitlines() if line.startswith('{"lessons"'))
    assert json.loads(example)["lessons"]
    k = kernel()
    for _ in range(32):
        k.tick(RuleAgent())
    observation = view(k)
    pid = observation["product_memory"]["lines"][0]["versions"][0]["product_id"]
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        answer = {
            "lessons": [
                {
                    "source_ids": [pid if len(sent) == 1 else "hidden-id"],
                    "evidence": "版本有实际经营收入",
                    "hypothesis": "后续需核对完整费用",
                }
            ]
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(answer)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    agent = DeepSeekAgent(
        Settings(api_key="test", thinking="disabled"), httpx.MockTransport(handle)
    )
    lessons, audit = agent.reflect(observation)
    assert lessons and not audit["source_check_failed"]
    assert audit["thinking"] == "disabled" and audit["attempts"][0]["usage"]["prompt_tokens"] == 10
    assert sent[0]["messages"][1]["content"] == encode(observation)
    lessons, audit = agent.reflect(observation)
    assert lessons == [] and audit["source_check_failed"]


def test_reflection_is_kernel_owned_bounded_and_persists_across_resume():
    class ReflectingRules(RuleAgent):
        def reflect(self, observation):
            pid = observation["product_memory"]["lines"][0]["versions"][0]["product_id"]
            return (
                [{"source_ids": [pid], "evidence": "已观察到经营结果", "hypothesis": "待后续核对"}],
                {"technical_failure": False},
            )

    k, agent = kernel(), ReflectingRules()
    events = []
    for _ in range(40):
        events.extend(k.tick(agent))
    reflected = [e for e in events if e.kind == "product_memory_reflected"]
    assert len(reflected) == 3
    assert set(k.world.product_memory.reflections) == {"A", "B", "C"}
    frozen = deepcopy(reflected[0].data["observation"])
    resumed = Kernel(k.scenario, World.model_validate_json(k.world.model_dump_json()))
    for _ in range(20):
        assert k.tick(agent) == resumed.tick(agent)
    assert reflected[0].data["observation"] == frozen
    assert view(k)["product_memory"]["reflection"]["week"] >= 52
