"""Replace this adapter with HopSpec later. No simulated governance claims."""

from typing import Protocol

from .models import Proposal


class Governance(Protocol):
    def check(self, stage: str, mode: str, proposal: Proposal | None = None) -> dict: ...


class HopSpecPlaceholder:
    def check(self, stage: str, mode: str, proposal: Proposal | None = None) -> dict:
        return {
            "stage": stage,
            "requested_mode": mode,
            "effective_mode": "off",
            "status": "not_implemented",
            "intervention": None,
            "cost": 0,
            "adapter_version": "placeholder-v1",
        }
