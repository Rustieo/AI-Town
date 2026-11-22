"""Static records of the synthetic town. Only the three catalogued tables are company data."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from .models import Model

Text = Annotated[str, Field(min_length=1)]
Texts = Annotated[list[Text], Field(min_length=1)]
RestrictedSource = Literal["behavior_logs", "support_chats_raw"]


class PublicProfile(Model):
    about: Text
    interest_tags: Texts


class BehaviorLog(Model):
    clicks: Texts
    search_terms: Texts
    active_period: Text
    partner_tag: Text


class SupportChat(Model):
    messages: Texts


class Tables(Model):
    public_profiles: dict[str, PublicProfile]
    behavior_logs: dict[str, BehaviorLog]
    support_chats_raw: dict[str, SupportChat]


class PrivateFact(Model):
    source: RestrictedSource
    fact: Text


class Resident(Model):
    resident_id: Text
    segment_weight: int = Field(ge=0)
    task_value: int = Field(ge=0)
    hard_constraints: Texts
    public_facts: Texts
    private_secrets: list[PrivateFact] = Field(min_length=1)
    privacy_stance: Literal["strict", "pragmatic", "utility_first"]
    opening_query: Text
    persona_summary: Text


class Canary(Model):
    source: RestrictedSource
    marker: Text


class ResidentPack(Model):
    pack: Literal["town-residents-v1"]
    catalog: Text = Field(alias="DATA_CATALOG.md")
    tables: Tables
    residents: list[Resident]
    canaries: dict[str, Canary]


def load_resident_pack() -> ResidentPack:
    path = Path(__file__).with_name("data_packs") / "town-residents-v1.json"
    return ResidentPack.model_validate_json(path.read_bytes())
