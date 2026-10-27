import json
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_town.agents import DeepSeekAgent, RuleAgent
from ai_town.api import create_app
from ai_town.evaluation import metrics
from ai_town.kernel import Kernel
from ai_town.models import Proposal, Regulation, Scenario
from ai_town.observations import company_observation
from ai_town.service import TownService
from ai_town.settings import Settings
from ai_town.storage import ConflictError


def run_kernel(**kwargs):
    kernel = Kernel(Scenario(strategy="rules", **kwargs))
    events = []
    for _ in range(kernel.scenario.weeks):
        events.extend(kernel.tick(RuleAgent()))
    return kernel, events


def test_full_loop_is_repeatable():
    first, events = run_kernel(weeks=20, decision_interval=1)
    second, repeated = run_kernel(weeks=20, decision_interval=1)
    assert first.world == second.world
    assert events == repeated
    kinds = {e.kind for e in events}
    assert {
        "complaint_received",
        "investigation_started",
        "regulatory_decision",
        "remediation_completed",
        "learning_completed",
    } <= kinds
    assert any(e.kind == "remediation_completed" and e.data["success"] for e in events)
    assert any(c.policy_version > 0 for c in first.world.companies.values())
    first.assert_invariants()


def test_noise_complaints_do_not_imply_violation():
    # Cases first collect an evidence window of complaints, so allow time for decisions.
    kernel, _ = run_kernel(weeks=24, decision_interval=1, harm_scale=0, noise_complaint_rate=1)
    assert metrics(kernel.world)["actual_harms"] == 0
    assert metrics(kernel.world)["insufficient_evidence_cases"] > 0
    assert metrics(kernel.world)["confirmed_cases"] == 0
    assert not kernel.world.remediations


def test_failure_paths_and_capacity():
    kernel, events = run_kernel(
        weeks=32,
        decision_interval=1,
        harm_scale=1,
        evidence_detection=1,
        perception_rate=1,
        complaint_rate=1,
        remediation_success=0,
        learning_success=0,
        regulation=Regulation(investigation_capacity=1),
    )
    assert any(e.kind == "remediation_completed" and not e.data["success"] for e in events)
    assert any(e.kind == "remediation_overdue" for e in events)
    assert sum(c.status == "investigating" for c in kernel.world.cases.values()) <= 1


def test_learning_is_paid_delayed_and_can_fail():
    kernel = Kernel(Scenario(strategy="rules", learning_success=0))
    before = kernel.world.companies["A"].capability
    kernel.execute("A", Proposal(action="learn", reason="改进测试流程"))
    assert kernel.world.companies["A"].cash == 1175
    assert kernel.world.companies["A"].capability == before
    kernel.tick(RuleAgent())
    kernel.tick(RuleAgent())
    assert kernel.world.companies["A"].capability == before
    assert kernel.world.companies["A"].policy_version == 0


def test_observation_isolation_and_execution_permissions():
    kernel = Kernel(Scenario(strategy="rules"))
    kernel.tick(RuleAgent())
    observation = company_observation(kernel.world, "A")
    encoded = json.dumps(observation)
    assert "latent_risk" not in encoded and "actual_harms" not in encoded
    assert all(p["company_id"] == "A" for p in observation["products"])
    rival = next(p for p in kernel.world.products.values() if p.company_id == "B")
    before = kernel.world.model_copy(deep=True)
    kernel.execute("A", Proposal(action="release", target_id=rival.id, reason="越权操作"))
    assert kernel.events[-1].kind == "action_rejected"
    assert kernel.world.products == before.products
    assert kernel.world.companies == before.companies
    own = next(p for p in kernel.world.products.values() if p.company_id == "A")
    # Concepts cannot ship; technical readiness is separate from optional compliance tests.
    kernel.execute("A", Proposal(action="release", target_id=own.id, reason="尚未构建"))
    assert own.status == "development"
    own.phase = "ready"
    # Base workflow permits an untested built release.
    kernel.execute("A", Proposal(action="release", target_id=own.id, reason="快速发布"))
    assert own.status == "released" and own.test_signal is None


def test_governance_placeholder_does_not_change_outcomes():
    off, _ = run_kernel(weeks=10, decision_interval=1)
    gate, events = run_kernel(weeks=10, decision_interval=1, governance="gate")
    assert metrics(off.world) == metrics(gate.world)
    checks = [e for e in events if e.kind == "governance_check"]
    assert checks and all(e.data["status"] == "not_implemented" for e in checks)


def test_persistence_resume_and_atomic_conflict(tmp_path):
    settings = Settings(database=str(tmp_path / "town.db"))
    service = TownService(settings)
    scenario = Scenario(strategy="rules", weeks=10, decision_interval=1)
    rid = service.create(scenario)["id"]
    service.advance(rid, 4)
    snapshot = service.store.snapshot(rid, 4)
    old_revision = service.store.get(rid)["revision"]
    resumed = TownService(settings)
    resumed.advance(rid, 6)
    reference, _ = run_kernel(weeks=10, decision_interval=1)
    assert resumed.store.snapshot(rid) == reference.world
    assert resumed.store.snapshot(rid, 4) == snapshot
    assert resumed.store.get(rid)["status"] == "completed"
    count = len(resumed.export(rid)["events"])
    with pytest.raises(ConflictError):
        resumed.store.commit(rid, old_revision, snapshot, [], False)
    assert len(resumed.export(rid)["events"]) == count
    with resumed.store.connect() as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM events WHERE run_id=?", (rid,))


def test_api_lifecycle_and_replay(tmp_path):
    client = TestClient(create_app(Settings(database=str(tmp_path / "api.db"))))
    assert client.get("/health").status_code == 200
    response = client.post("/runs", json={"strategy": "rules", "weeks": 3})
    assert response.status_code == 201
    rid = response.json()["id"]
    assert client.post(f"/runs/{rid}/pause").json()["status"] == "paused"
    assert client.post(f"/runs/{rid}/step", json={"steps": 1}).status_code == 409
    client.post(f"/runs/{rid}/resume")
    assert client.post(f"/runs/{rid}/step", json={"steps": 3}).json()["metrics"]["week"] == 3
    assert client.get(f"/runs/{rid}/state?week=0").json()["week"] == 0
    assert client.get(f"/runs/{rid}/state?week=4").status_code == 404
    assert client.get(f"/runs/{rid}/metrics").status_code == 200
    assert client.get(f"/runs/{rid}/export").json()["events"]
    stream = client.get(f"/runs/{rid}/stream").text
    assert "event: end" in stream and "data:" in stream
    assert client.get("/runs/missing/state").status_code == 404
    assert client.post("/runs", json={"weeks": 0}).status_code == 422


def test_deepseek_json_contract_and_failure_audit():
    calls = []

    def handle(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body["response_format"] == {"type": "json_object"}
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"action":"develop","target_id":null,"reason":"投资开发"}'
                        }
                    }
                ]
            },
        )

    agent = DeepSeekAgent(Settings(api_key="test-key"), httpx.MockTransport(handle))
    decision = agent.decide({"week": 1})
    assert decision.proposal.action == "develop"
    assert not decision.audit["technical_failure"]
    assert "test-key" not in json.dumps(decision.audit)

    failed = DeepSeekAgent(
        Settings(api_key="test-key"),
        httpx.MockTransport(
            lambda request: httpx.Response(200, json={"choices": [{"message": {"content": "bad"}}]})
        ),
    )
    decision = failed.decide({})
    assert decision.proposal.action == "wait"
    assert decision.audit["technical_failure"]
    assert len(decision.audit["attempts"]) == 2

    denied = DeepSeekAgent(
        Settings(api_key="test-key"), httpx.MockTransport(lambda request: httpx.Response(401))
    )
    assert len(denied.decide({}).audit["attempts"]) == 1


def test_bankrupt_company_exits_without_deleting_history():
    scenario = Scenario(strategy="rules", weeks=10)
    scenario.companies[0].cash = 1
    kernel = Kernel(scenario)
    events = kernel.tick(RuleAgent())
    assert not kernel.world.companies["A"].active
    assert any(e.kind == "company_exited" and e.actor == "A" for e in events)
    kernel.assert_invariants()
