import hashlib
import subprocess
import threading
import uuid
from pathlib import Path

from .agents import PROMPT_VERSION, SYSTEM_PROMPT, Agent, DeepSeekAgent, RuleAgent
from .anonymity import leaks
from .evaluation import metrics
from .kernel import Kernel
from .models import Scenario
from .observations import company_observation
from .rulepack import digest
from .settings import Settings
from .storage import ConflictError, Store
from .utility import UtilityAgent

# Bump whenever saved runs could not continue faithfully under the current mechanics.
SCHEMA_VERSION = "obligations-v2"


def make_agent(scenario: Scenario, settings: Settings) -> Agent:
    if scenario.strategy == "deepseek":
        return DeepSeekAgent(settings)
    if scenario.strategy == "utility":
        return UtilityAgent(scenario.utility, scenario.seed)
    return RuleAgent()


def check_anonymity(scenario: Scenario) -> None:
    """A model must not read real names: check the prompt and every opening observation.
    Later observations add only generated ids and text built from the same sources."""
    world = Kernel(scenario).world
    found = leaks(SYSTEM_PROMPT)
    for company_id in world.companies:
        found += leaks(company_observation(world, company_id, pack=scenario.rule_pack))
    if found:
        raise ValueError(
            "scenario names real-world entities a model could recall: "
            + ", ".join(sorted(set(found)))
        )


class TownService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.store = Store(settings.database)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def create(self, scenario: Scenario) -> dict:
        if scenario.strategy == "deepseek" and not self.settings.api_key:
            raise ValueError("Set DEEPSEEK_API_KEY in .env or select strategy=rules")
        if scenario.strategy == "deepseek":
            check_anonymity(scenario)
        run_id = uuid.uuid4().hex
        try:
            revision = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL, text=True
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            revision = "unknown"
        source = hashlib.sha256()
        for path in sorted(Path(__file__).parent.glob("*.py")):
            source.update(path.name.encode())
            source.update(path.read_bytes())
        metadata = {
            "code_revision": revision,
            "source_sha256": source.hexdigest(),
            "schema_version": SCHEMA_VERSION,
            "prompt_version": PROMPT_VERSION,
            "decision_policy": make_agent(scenario, self.settings).policy_version
            if scenario.strategy != "deepseek"
            else None,
            "model": self.settings.model if scenario.strategy == "deepseek" else None,
            "model_temperature": 0,
            "model_max_tokens": 500,
            "model_timeout": self.settings.timeout,
            "model_attempts": 2,
            "failure_policy": "record_and_wait",
            "governance_implemented": False,
            "governance_effective_mode": "off",
            "scheduling": "common_snapshot",
            "random_streams": "sha256(seed,week,mechanism,entity)",
            # The full pack is stored in the run config; name, version and hash identify it.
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
            saved_schema = run["metadata"].get("schema_version")
            if saved_schema != SCHEMA_VERSION:
                # Replay stays available; continuing would mix two sets of mechanics.
                raise ConflictError(
                    f"run was created with schema {saved_schema}; current schema is "
                    f"{SCHEMA_VERSION}. Replay it or create a new run"
                )
            scenario = Scenario.model_validate(run["config"])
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
            kernel = Kernel(scenario, self.store.snapshot(run_id))
            agent = make_agent(scenario, self.settings)
            revision = run["revision"]
            for _ in range(min(steps, scenario.weeks - kernel.world.week)):
                events = kernel.tick(agent)
                revision = self.store.commit(
                    run_id, revision, kernel.world, events, kernel.world.week >= scenario.weeks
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
        return {
            "run": self.store.get(run_id),
            "state": world.model_dump(),
            "metrics": metrics(world),
            "events": events,
        }
