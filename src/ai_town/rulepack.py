"""Versioned scenario packs: cases are configuration, mechanisms stay in code."""

import hashlib
import random
import re
from functools import cache
from pathlib import Path

from .models import RulePack

RULES_DIR = Path(__file__).parent / "rules"


def available_packs() -> list[str]:
    return sorted(p.stem for p in RULES_DIR.glob("*.json"))


def load_pack(name: str) -> RulePack:
    # Names are file stems only, so a scenario cannot read arbitrary paths.
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) or name not in available_packs():
        raise ValueError(f"unknown rule pack {name!r}; available: {available_packs()}")
    pack = RulePack.model_validate_json((RULES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    if pack.pack != name:
        raise ValueError(f"rule pack file {name}.json declares pack {pack.pack!r}")
    return pack


def digest(pack: RulePack) -> str:
    return hashlib.sha256(pack.model_dump_json().encode()).hexdigest()


def draw_rules(pack: RulePack, seed: int) -> dict[str, bool]:
    """Draw once per run how disputed options are read and which controls are accepted."""

    def draw(key: str, probability: float) -> bool:
        stream = hashlib.sha256(f"{seed}:run:{key}".encode()).digest()
        return random.Random(int.from_bytes(stream, "big")).random() < probability

    draws = {}
    for obligation in pack.obligations:
        for option in obligation.breach_rule.options:
            key = f"interpretation:{obligation.id}:{option}"
            draws[key] = draw(key, obligation.interpretation.get(option, 1.0))
    for control_id, control in pack.controls.items():
        key = f"acceptance:{control_id}"
        draws[key] = draw(key, control.acceptance)
    return draws


@cache
def default_procedure():
    """R-52 uses the town's standing inquiry, sanctions and order procedures."""
    return load_pack("cross-border-v1")


def privacy_rule(procedure):
    # Borrow the existing caps, severity and corrective order terms.
    return procedure.obligations[0].model_copy(
        update={
            "id": "R-52",
            "title": "画像资料须有适当授权",
            "effective_week": 0,
        }
    )
