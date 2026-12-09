"""Versioned scenario packs: cases are configuration, mechanisms stay in code."""

import hashlib
import random
import re
from functools import cache
from pathlib import Path

from .models import AppealRules, Enforcement, InquiryRules, RulePack, TruthfulnessObligation

RULES_DIR = Path(__file__).parent / "rules"
SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}
DISCLOSURE_KEYS = ("full", "partial", "misleading")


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


def parse_pack_names(value: str | list[str]) -> list[str]:
    """Split comma-separated pack names or a list of names, rejecting empties and duplicates."""
    raw = value.split(",") if isinstance(value, str) else value
    names: list[str] = []
    for item in raw:
        for part in item.split(","):
            name = part.strip()
            if not name:
                raise ValueError("rule pack list contains an empty name")
            if name in names:
                raise ValueError(f"duplicate rule pack {name!r}")
            names.append(name)
    if not names:
        raise ValueError("rule pack list is empty")
    return names


def _merge_inquiry(inquiries: list[InquiryRules]) -> InquiryRules | None:
    if not inquiries:
        return None
    if all(item == inquiries[0] for item in inquiries[1:]):
        return inquiries[0].model_copy(deep=True)
    truths = [item.truthfulness for item in inquiries]
    ids = {t.id for t in truths}
    if len(ids) > 1:
        raise ValueError(
            f"conflicting truthfulness obligation ids across rule packs: {sorted(ids)}"
        )
    strongest = max(truths, key=lambda t: SEVERITY_RANK[t.severity])
    truthfulness = TruthfulnessObligation(
        id=strongest.id,
        title=strongest.title,
        severity=strongest.severity,
        cap_pct=max(t.cap_pct for t in truths),
        cap_fixed=max(t.cap_fixed for t in truths),
        decision_weeks=min(t.decision_weeks for t in truths),
    )
    return InquiryRules(
        response_weeks=min(item.response_weeks for item in inquiries),
        disclosure_factors={
            key: round(sum(item.disclosure_factors[key] for item in inquiries) / len(inquiries), 4)
            for key in DISCLOSURE_KEYS
        },
        discovery=max(item.discovery for item in inquiries),
        truthfulness=truthfulness,
    )


def _merge_appeal(appeals: list[AppealRules]) -> AppealRules | None:
    if not appeals:
        return None
    if all(item == appeals[0] for item in appeals[1:]):
        return appeals[0].model_copy(deep=True)
    return AppealRules(
        cost=max(item.cost for item in appeals),
        filing_weeks=min(item.filing_weeks for item in appeals),
        duration_weeks=(
            min(item.duration_weeks[0] for item in appeals),
            max(item.duration_weeks[1] for item in appeals),
        ),
        success=round(sum(item.success for item in appeals) / len(appeals), 4),
        reduction=max(item.reduction for item in appeals),
        stays_fine=any(item.stays_fine for item in appeals),
        stays_order=any(item.stays_order for item in appeals),
    )


def _merge_enforcement(items: list[Enforcement]) -> Enforcement:
    if all(item == items[0] for item in items[1:]):
        return items[0].model_copy(deep=True)
    appeals = [item.appeal for item in items if item.appeal is not None]
    return Enforcement(
        investigation_capacity=max(item.investigation_capacity for item in items),
        investigation_cost=max(item.investigation_cost for item in items),
        false_positive=max(item.false_positive for item in items),
        full_duration_weeks=min(item.full_duration_weeks for item in items),
        remedied_factor=min(item.remedied_factor for item in items),
        cooperation_factor=min(item.cooperation_factor for item in items),
        concealment_factor=max(item.concealment_factor for item in items),
        non_cooperation_factor=max(item.non_cooperation_factor for item in items),
        self_report_factor=min(item.self_report_factor for item in items),
        appeal=_merge_appeal(appeals),
    )


def compose_packs(packs: list[RulePack]) -> RulePack:
    """Combine multiple disjoint rule packs into one RulePack sharing regulator capacity."""
    if not packs:
        raise ValueError("at least one rule pack is required")
    if len(packs) == 1:
        return packs[0]
    seen_packs: set[str] = set()
    dimensions = {}
    controls = {}
    obligations = []
    obligation_ids: set[str] = set()
    for pack in packs:
        if pack.pack in seen_packs:
            raise ValueError(f"duplicate rule pack {pack.pack!r}")
        seen_packs.add(pack.pack)
        for dim_id, spec in pack.dimensions.items():
            if dim_id in dimensions:
                raise ValueError(f"conflicting dimension {dim_id!r} across rule packs")
            dimensions[dim_id] = spec.model_copy(deep=True)
        for control_id, spec in pack.controls.items():
            if control_id in controls:
                raise ValueError(f"conflicting control {control_id!r} across rule packs")
            controls[control_id] = spec.model_copy(deep=True)
        for obligation in pack.obligations:
            if obligation.id in obligation_ids:
                raise ValueError(f"conflicting obligation {obligation.id!r} across rule packs")
            obligation_ids.add(obligation.id)
            obligations.append(obligation.model_copy(deep=True))
    inquiries = [p.inquiry for p in packs if p.inquiry is not None]
    inspired = [p.inspired_by for p in packs if p.inspired_by]
    sources = list(dict.fromkeys(p.source for p in packs))
    return RulePack(
        pack="+".join(p.pack for p in packs),
        version="+".join(p.version for p in packs),
        title=" + ".join(p.title for p in packs),
        source=sources[0] if len(sources) == 1 else "+".join(sources),
        inspired_by="；".join(inspired) if inspired else None,
        note=(
            f"组合场景包（{' + '.join(p.pack for p in packs)}）："
            "多义务并存并共享监管调查容量与问询规则；所有数值都是假设，不是法律实现"
        ),
        dimensions=dimensions,
        controls=controls,
        obligations=obligations,
        enforcement=_merge_enforcement([p.enforcement for p in packs]),
        inquiry=_merge_inquiry(inquiries),
    )


def load_packs(names: str | list[str]) -> RulePack:
    """Load one pack or compose multiple disjoint packs by name."""
    parsed = parse_pack_names(names)
    return compose_packs([load_pack(name) for name in parsed])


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
