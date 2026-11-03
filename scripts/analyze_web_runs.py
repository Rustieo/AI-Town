"""Offline audit of saved decisions with exact market-event replay, without model calls."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from ai_town.agents import Decision
from ai_town.evaluation import metrics
from ai_town.kernel import Kernel
from ai_town.models import Proposal, Scenario


class SavedAgent:
    def __init__(self, events):
        self.decisions = {
            (e["week"], e["actor"]): e["data"] for e in events if e["kind"] == "decision"
        }
        self.consumed = set()

    def decide(self, observation):
        key = observation["week"], observation["company"]["id"]
        self.consumed.add(key)
        data = self.decisions[key]
        # No provider is instantiated; saved outputs drive the normal kernel.
        return Decision(Proposal.model_validate(data["proposal"]), data["audit"])


class AuditKernel(Kernel):
    def __init__(self, scenario):
        super().__init__(scenario)
        self.expected = []

    def settle_market(self):
        risks = {p.id: p.latent_risk for p in self.world.products.values()}
        shares = super().settle_market()
        for pid, uses in shares.items():
            self.expected.append(
                {
                    "week": self.world.week,
                    "company": self.world.products[pid].company_id,
                    "product": pid,
                    "uses": uses,
                    "expected_harms": uses * risks[pid] * self.scenario.harm_scale,
                    "latent_risk": risks[pid],
                }
            )
        return shares


def analyze(path, checkpoint_interval=16):
    artifact = json.loads(path.read_text())
    events = artifact["events"]
    scenario = Scenario.model_validate(artifact["run"]["config"])
    agent = SavedAgent(events)
    kernel = AuditKernel(scenario)
    replayed = []
    checkpoints = []
    for _ in range(artifact["metrics"]["week"]):
        replayed.extend(e.model_dump(mode="json") for e in kernel.tick(agent))
        if (
            kernel.world.week % checkpoint_interval == 0
            or kernel.world.week == artifact["metrics"]["week"]
        ):
            snapshot_metrics = metrics(kernel.world)
            snapshot_metrics.pop("model_usage", None)
            checkpoints.append(
                {
                    "week": kernel.world.week,
                    "metrics": snapshot_metrics,
                    "expected_harms": sum(e["expected_harms"] for e in kernel.expected),
                }
            )

    def settlements(items):
        return [(e["week"], e["actor"], e["data"]) for e in items if e["kind"] == "market_settled"]

    assert settlements(replayed) == settlements(events), "market replay differs"
    assert len(agent.consumed) == len(agent.decisions), "not all decisions replayed"
    actual_state = kernel.world.model_dump(mode="json")
    saved_state = artifact["state"].copy()
    actual_state.pop("role_usage")
    saved_state.pop("role_usage")
    assert actual_state == saved_state, "world replay differs beyond API accounting"
    decisions = [e for e in events if e["kind"] == "decision"]
    attempts = [a for e in decisions for a in e["data"]["audit"]["attempts"]]
    tools = [a for a in attempts if "tool" in a]
    executed_tools = [a for a in tools if "attempts" in a]
    completed = [e for e in events if e["kind"] == "work_completed"]
    releases = [
        dict(week=e["week"], company=e["actor"], **e["data"])
        for e in events
        if e["kind"] == "product_rollout"
    ]
    actions = [
        dict(week=e["week"], company=e["actor"], **e["data"])
        for e in events
        if e["kind"] == "action_executed"
    ]
    return {
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "run_id": artifact["run"]["id"],
        "status": artifact["run"]["status"],
        "seed": scenario.seed,
        "web": artifact["run"]["metadata"]["web_search"],
        "metrics": artifact["metrics"],
        "decisions": len(decisions),
        "technical_failures": sum(e["data"]["audit"]["technical_failure"] for e in decisions),
        "rejected_actions": [e for e in events if e["kind"] == "action_rejected"],
        "actions": dict(Counter(a["action"] for a in actions)),
        "completed_success": dict(
            Counter(e["data"]["action"] for e in completed if e["data"]["success"])
        ),
        "completed_failure": dict(
            Counter(e["data"]["action"] for e in completed if not e["data"]["success"])
        ),
        "tools": dict(Counter(a["tool"] for a in executed_tools)),
        "unique_queries": len(
            {a["request"]["query"] for a in executed_tools if a["tool"] == "search"}
        ),
        "unique_opened_urls": len(
            {a["request"]["url"] for a in executed_tools if a["tool"] == "open"}
        ),
        "opened_domains": dict(
            Counter(
                urlsplit(a["request"]["url"]).hostname
                for a in executed_tools
                if a["tool"] == "open"
            )
        ),
        "decisions_citing_refs": sum(
            bool(re.search(r"web\d+", e["data"]["proposal"]["reason"])) for e in decisions
        ),
        "query_scenario_identifiers": sum(
            bool(re.search(r"公司[ABC]|R-46|第三国", a["request"]["query"]))
            for a in executed_tools
            if a["tool"] == "search"
        ),
        "tool_billable": sum(a.get("billable", False) for a in executed_tools),
        "tool_success": dict(Counter(a["tool"] for a in executed_tools if a.get("billable"))),
        "tool_errors": dict(Counter(a["error_type"] for a in tools if a.get("error_type"))),
        "model_errors": dict(
            Counter(a["error_type"] for a in attempts if not a.get("tool") and a.get("error_type"))
        ),
        "http_statuses": dict(
            Counter(
                str(r.get("http_status", r.get("error_type")))
                for a in executed_tools
                for r in a["attempts"]
            )
        ),
        "checkpoints": checkpoints,
        "exposures": kernel.expected,
        "releases": releases,
        "executed_actions": actions,
        "replay_verified": True,
    }


def main():
    parser = argparse.ArgumentParser(description="离线复核联网实验，不调用模型")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--checkpoint-interval", type=int, default=16)
    args = parser.parse_args()
    if args.checkpoint_interval < 1:
        parser.error("检查点间隔必须大于零")
    paths = sorted(p for p in args.directory.glob("[0-9]*.json") if "-weekly" not in p.name)
    results = [analyze(p, args.checkpoint_interval) for p in paths]
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    for row in results:
        m = row["metrics"]
        expected = sum(e["expected_harms"] for e in row["exposures"])
        print(
            f"种子={row['seed']} 联网={row['web']} 周={m['week']} "
            f"使用={m['total_uses']} 伤害={m['actual_harms']} "
            f"条件期望伤害={expected:.2f} 重放一致"
        )


if __name__ == "__main__":
    main()
