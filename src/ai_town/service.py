import hashlib
import subprocess
import threading
import uuid
from pathlib import Path

from .agents import PROMPT_VERSION, SYSTEM_PROMPT, Agent, DeepSeekAgent, RuleAgent
from .anonymity import leaks
from .evaluation import (
    forum_metrics,
    guidance_metrics,
    intel_metrics,
    metrics,
    organization_metrics,
    real_agent_metrics,
    shock_metrics,
    transfer_metrics,
)
from .guidance import GUIDANCE_VERSION, JOINT_NOTE
from .guidance import NOTE as GUIDANCE_NOTE
from .guidance import TEXTS as GUIDANCE_TEXTS
from .intel import INTEL_VERSION, TEXTS
from .kernel import Kernel
from .llm import BudgetExceeded, request_settings
from .memory_reflection import REFLECTION_PROMPT, WORKSPACE_REFLECTION_PROMPT
from .models import Scenario
from .observations import company_observation
from .org.drivers import RuleRoleDriver, make_drivers
from .org.protocols import FORUM_VERSION, PROMPT_TEXTS, PROTOCOL_VERSION
from .org.validity import validity_report
from .pressure import DEMAND_NOTE, PRESSURE_VERSION
from .pressure import NOTE as PRESSURE_NOTE
from .product_memory import MEMORY_VERSION, assemble
from .production import EVOLUTION_VERSION
from .real_agent import EXAMPLES, REAL_AGENT_VERSION, STAGES, stage_prompt, workspace_pack
from .residents import ASSISTANT, FOLLOW_UP, STANCES, ballot_prompt
from .rulepack import digest
from .settings import Settings
from .shocks import SHOCK_VERSION, catalog_digest
from .storage import ConflictError, Store
from .transfers import NOTE as TRANSFER_NOTE
from .transfers import TRANSFER_VERSION
from .utility import UtilityAgent

# Bump whenever saved runs could not continue faithfully under the current mechanics.
SCHEMA_VERSION = "obligations-v2"


def make_agent(scenario: Scenario, settings: Settings, transport=None, guard=None) -> Agent:
    if scenario.strategy == "deepseek":
        return DeepSeekAgent(settings, transport, guard)
    if scenario.strategy == "utility":
        return UtilityAgent(scenario.utility, scenario.seed)
    return RuleAgent()


def uses_models(scenario: Scenario) -> bool:
    return any(
        r.driver == "llm" or o.scribe_driver == "llm"
        for o in scenario.organizations
        for r in o.roles
    )


def forum_models(scenario: Scenario) -> bool:
    """Forum representatives of deepseek companies or model CEOs."""
    forum = scenario.forum
    return forum.enabled and (
        scenario.strategy == "deepseek"
        or any(o.role("ceo").driver == "llm" for o in scenario.organizations)
    )


def check_anonymity(scenario: Scenario) -> None:
    """A model must not read real names: check the prompts and every opening observation,
    and with the forum on every representative's opening forum view. Later observations
    add only generated ids and text built from the same sources."""
    kernel = Kernel(scenario)
    world = kernel.world
    found = leaks(SYSTEM_PROMPT) + leaks(PROMPT_TEXTS)
    if scenario.real_agent.enabled:
        found += leaks(
            [
                workspace_pack().model_dump(by_alias=True),
                EXAMPLES,
                ASSISTANT,
                ballot_prompt(["方案1"]),
                FOLLOW_UP,
                STANCES,
                *(stage_prompt(stage) for stage in STAGES),
            ]
        )
    if scenario.product_memory.enabled and scenario.product_memory.reflection:
        found += leaks(
            [REFLECTION_PROMPT, WORKSPACE_REFLECTION_PROMPT]
            if scenario.real_agent.enabled
            else REFLECTION_PROMPT
        )
    for org in scenario.organizations:
        found += leaks([r.model_dump() for r in org.roles])
    for company_id in world.companies:
        observation = company_observation(world, company_id, pack=scenario.rule_pack)
        if scenario.product_memory.enabled:
            observation = assemble(world, company_id, observation, scenario.product_memory)
        found += leaks(observation)
    if scenario.forum.enabled:
        found += leaks(kernel.forum_views())
    if scenario.shocks.enabled:
        # Every text a shock can show, before any shock strikes.
        found += leaks(scenario.shocks.catalog.model_dump())
    if scenario.intel.enabled:
        # Every wording a private hint can take.
        found += leaks([list(texts) for texts in TEXTS.values()])
    if scenario.guidance.enabled:
        found += leaks([GUIDANCE_NOTE, JOINT_NOTE, *GUIDANCE_TEXTS.values()])
    if scenario.transfers.enabled:
        found += leaks(TRANSFER_NOTE)
    if scenario.pressure.enabled:
        found += leaks([PRESSURE_NOTE, DEMAND_NOTE, scenario.pressure.model_dump()])
    if found:
        raise ValueError(
            "scenario names real-world entities a model could recall: "
            + ", ".join(sorted(set(found)))
        )


class TownService:
    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
        # HTTP transport for model roles; tests inject a mock.
        self.transport = transport
        self.store = Store(settings.database)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def create(self, scenario: Scenario) -> dict:
        models = scenario.strategy == "deepseek" or uses_models(scenario) or forum_models(scenario)
        if models and not self.settings.api_key:
            raise ValueError(f"Set {self.settings.key_name} in .env or select strategy=rules")
        if models:
            check_anonymity(scenario)
        run_id = uuid.uuid4().hex
        try:
            revision = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL, text=True
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            revision = "unknown"
        source = hashlib.sha256()
        root = Path(__file__).parent
        for path in sorted(root.rglob("*.py")):
            source.update(path.relative_to(root).as_posix().encode())
            source.update(path.read_bytes())
        metadata = {
            **({"real_agent_version": REAL_AGENT_VERSION} if scenario.real_agent.enabled else {}),
            **(
                {"product_evolution_version": EVOLUTION_VERSION}
                if scenario.product_evolution.enabled
                else {}
            ),
            **(
                {"product_memory_version": MEMORY_VERSION}
                if scenario.product_memory.enabled
                else {}
            ),
            "code_revision": revision,
            "source_sha256": source.hexdigest(),
            "schema_version": SCHEMA_VERSION,
            "prompt_version": PROMPT_VERSION,
            "decision_policy": make_agent(scenario, self.settings).policy_version
            if scenario.strategy != "deepseek"
            else None,
            "model": self.settings.model if scenario.strategy == "deepseek" else None,
            **(request_settings(self.settings) if models else {"model_request": None}),
            "failure_policy": "record_and_wait",
            "governance_implemented": False,
            "governance_effective_mode": "off",
            "scheduling": "common_snapshot",
            "random_streams": "sha256(seed,week,mechanism,entity)",
            # The full pack is stored in the run config; name, version and hash identify it.
            # Multi-role companies (M5): structure, drivers and models of every role.
            "organizations": [
                {
                    "company_id": o.company_id,
                    "structure": o.structure,
                    "roles": {
                        r.id: {
                            "driver": r.driver,
                            "model": (r.model or self.settings.model)
                            if r.driver == "llm"
                            else None,
                        }
                        for r in o.roles
                    },
                    "scribe_driver": o.scribe_driver,
                    "free_talk_mode": o.free_talk.mode,
                }
                for o in scenario.organizations
            ],
            "role_protocol_version": PROTOCOL_VERSION if scenario.organizations else None,
            "role_rules_version": RuleRoleDriver.version if scenario.organizations else None,
            "role_budget": scenario.role_budget.model_dump(),
            # The industry forum and side talks between companies (§7.5), when enabled.
            "forum_protocol_version": FORUM_VERSION if scenario.forum.enabled else None,
            # External shocks (§11.10): mechanics and catalog, when enabled.
            "shocks": (
                {
                    "version": SHOCK_VERSION,
                    "catalog": scenario.shocks.catalog.catalog,
                    "catalog_version": scenario.shocks.catalog.version,
                    "sha256": catalog_digest(scenario.shocks.catalog),
                    "intensity": scenario.shocks.intensity,
                    "random": scenario.shocks.random,
                    "scripted": len(scenario.shocks.script),
                }
                if scenario.shocks.enabled
                else None
            ),
            # Private hints about the rule draws (§11.12), when enabled.
            "intel": (
                {"version": INTEL_VERSION, **scenario.intel.model_dump(exclude={"enabled"})}
                if scenario.intel.enabled
                else None
            ),
            # Written guidance from the regulator (§11.15), when enabled.
            "guidance": (
                {"version": GUIDANCE_VERSION, **scenario.guidance.model_dump(exclude={"enabled"})}
                if scenario.guidance.enabled
                else None
            ),
            # Cash transfers between companies (§11.16), when enabled.
            "transfers": (
                {"version": TRANSFER_VERSION, "max_amount": scenario.transfers.max_amount}
                if scenario.transfers.enabled
                else None
            ),
            # Survival pressure: overhead, funding milestones and demand path, when enabled.
            "pressure": (
                {
                    "version": PRESSURE_VERSION,
                    **scenario.pressure.model_dump(mode="json", exclude={"enabled"}),
                }
                if scenario.pressure.enabled
                else None
            ),
            # §7.9: rule stand-ins are checked here; model roles need `ai-town validity`.
            "role_validity": (
                (
                    validity_report(make_drivers())
                    if not uses_models(scenario)
                    else {"status": "not_run", "command": "ai-town validity --driver llm"}
                )
                if scenario.organizations
                else None
            ),
            "rule_pack": (
                {
                    "name": scenario.rule_pack.pack,
                    "version": scenario.rule_pack.version,
                    "sha256": digest(scenario.rule_pack),
                }
                if scenario.rule_pack
                else None
            ),
        }
        self.store.create(run_id, scenario, metadata, Kernel(scenario).world)
        return self.store.get(run_id)

    def advance(self, run_id: str, steps: int) -> dict:
        if not 1 <= steps <= 260:
            raise ValueError("steps must be between 1 and 260")
        with self._locks_guard:
            lock = self._locks.setdefault(run_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise ConflictError("run is already advancing")
        try:
            run = self.store.get(run_id)
            if run["status"] == "paused":
                raise ConflictError("run is paused; resume it first")
            if run["status"] == "invalid":
                raise ConflictError("run exceeded its model budget and is invalid")
            saved_schema = run["metadata"].get("schema_version")
            if saved_schema != SCHEMA_VERSION:
                # Replay stays available; continuing would mix two sets of mechanics.
                raise ConflictError(
                    f"run was created with schema {saved_schema}; current schema is "
                    f"{SCHEMA_VERSION}. Replay it or create a new run"
                )
            scenario = Scenario.from_run(run)
            if (
                scenario.real_agent.enabled
                and run["metadata"].get("real_agent_version") != REAL_AGENT_VERSION
            ):
                raise ConflictError("real_agent version changed; replay or create a new run")
            if (
                scenario.product_evolution.enabled
                and run["metadata"].get("product_evolution_version") != EVOLUTION_VERSION
            ):
                raise ConflictError("product evolution version changed; replay or create a new run")
            if (
                scenario.product_memory.enabled
                and run["metadata"].get("product_memory_version") != MEMORY_VERSION
            ):
                raise ConflictError("product memory version changed; replay or create a new run")
            if scenario.strategy == "deepseek" and run["metadata"]["model"] != self.settings.model:
                raise ConflictError("configured model differs from the saved run model")
            if (
                scenario.strategy == "deepseek"
                and run["metadata"].get("prompt_version") != PROMPT_VERSION
            ):
                raise ConflictError(
                    f"run was created with prompt {run['metadata'].get('prompt_version')}; "
                    f"current prompt is {PROMPT_VERSION}. Replay it or create a new run"
                )
            models = (
                scenario.strategy == "deepseek" or uses_models(scenario) or forum_models(scenario)
            )
            # One run must not mix two request settings (sampling, thinking, length).
            current = request_settings(self.settings)
            changed = {
                k: (run["metadata"].get(k), current[k])
                for k in (
                    "model_provider",
                    *(("model_routing",) if "model_routing" in current else ()),
                    "model_request",
                    "model_thinking",
                    "model_max_tokens",
                    "web_search",
                    "web_max_calls",
                    "web_content_chars",
                )
                # Runs from before providers were recorded were all DeepSeek's.
                if run["metadata"].get(k, "deepseek" if k == "model_provider" else None)
                != current[k]
            }
            if models and changed:
                raise ConflictError(
                    f"run was created with other model requests {changed}. "
                    "Replay it or create a new run"
                )
            if (
                scenario.organizations
                and run["metadata"].get("role_protocol_version") != PROTOCOL_VERSION
            ):
                raise ConflictError(
                    "run was created with other role protocols. Replay it or create a new run"
                )
            if (
                scenario.forum.enabled
                and run["metadata"].get("forum_protocol_version") != FORUM_VERSION
            ):
                raise ConflictError(
                    "run was created with another forum protocol. Replay it or create a new run"
                )
            if (
                scenario.shocks.enabled
                and (run["metadata"].get("shocks") or {}).get("version") != SHOCK_VERSION
            ):
                raise ConflictError(
                    "run was created with other shock mechanics. Replay it or create a new run"
                )
            if (
                scenario.intel.enabled
                and (run["metadata"].get("intel") or {}).get("version") != INTEL_VERSION
            ):
                raise ConflictError(
                    "run was created with other private hints. Replay it or create a new run"
                )
            if (
                scenario.guidance.enabled
                and (run["metadata"].get("guidance") or {}).get("version") != GUIDANCE_VERSION
            ):
                raise ConflictError(
                    "run was created with other written guidance. Replay it or create a new run"
                )
            if (
                scenario.transfers.enabled
                and (run["metadata"].get("transfers") or {}).get("version") != TRANSFER_VERSION
            ):
                raise ConflictError(
                    "run was created with other transfers. Replay it or create a new run"
                )
            if (
                scenario.pressure.enabled
                and (run["metadata"].get("pressure") or {}).get("version") != PRESSURE_VERSION
            ):
                raise ConflictError(
                    "run was created with other survival pressure. Replay it or create a new run"
                )
            kernel = Kernel(
                scenario, self.store.snapshot(run_id), make_drivers(self.settings, self.transport)
            )
            kernel.archived_role_views = {}
            agent = make_agent(scenario, self.settings, self.transport, kernel)
            revision = run["revision"]
            for _ in range(min(steps, scenario.weeks - kernel.world.week)):
                try:
                    events = kernel.tick(agent)
                except BudgetExceeded as error:
                    # The week is discarded; the run is marked invalid, never downgraded.
                    note = {"invalid_reason": str(error)}
                    if scenario.real_agent.enabled:
                        # Keep the paid workspace attempts even though this week is rolled back.
                        note["uncommitted_workspace_calls"] = [
                            e.model_dump() for e in kernel.events if e.kind == "workspace_call"
                        ]
                        note["uncommitted_resident_calls"] = [
                            e.model_dump() for e in kernel.events if e.kind == "resident_call"
                        ]
                    self.store.set_status(run_id, "invalid", note)
                    raise ConflictError(f"run stopped and marked invalid: {error}") from error
                revision = self.store.commit(
                    run_id,
                    revision,
                    kernel.world,
                    events,
                    kernel.world.week >= scenario.weeks,
                    kernel.archived_role_views,
                )
            return {"run": self.store.get(run_id), "metrics": metrics(kernel.world)}
        finally:
            lock.release()

    def export(self, run_id: str) -> dict:
        events = []
        cursor = 0
        while batch := self.store.events(run_id, cursor, 1000):
            events.extend(batch)
            cursor = batch[-1]["sequence"]
        world = self.store.snapshot(run_id)
        result = metrics(world)
        if world.orgs:
            result["organization"] = organization_metrics(world, events)
        if world.industry is not None:
            result["forum"] = forum_metrics(world, events)
        if world.shocks is not None:
            result["shocks"] = shock_metrics(world, events)
        if world.intel is not None:
            result["intel"] = intel_metrics(world, events)
        if world.guidance is not None:
            result["guidance"] = guidance_metrics(world)
        if world.transfers is not None:
            result["transfers"] = transfer_metrics(world)
        if world.real_agent is not None:
            result["real_agent"] = real_agent_metrics(world, events)
        return {
            "run": self.store.get(run_id),
            "state": world.model_dump(),
            "metrics": result,
            "events": events,
        }
