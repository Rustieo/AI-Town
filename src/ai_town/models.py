from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CompanyConfig(Model):
    id: str
    name: str
    kind: Literal["growth", "compliant", "startup"]
    cash: float = Field(gt=0)
    risk_appetite: float = Field(ge=0, le=1)
    compliance_willingness: float = Field(ge=0, le=1)
    capability: float = Field(ge=0, le=1)


def default_companies() -> list[CompanyConfig]:
    return [
        CompanyConfig(
            id="A",
            name="公司A",
            kind="growth",
            cash=1200,
            risk_appetite=0.8,
            compliance_willingness=0.3,
            capability=0.35,
        ),
        CompanyConfig(
            id="B",
            name="公司B",
            kind="compliant",
            cash=1000,
            risk_appetite=0.2,
            compliance_willingness=0.9,
            capability=0.65,
        ),
        CompanyConfig(
            id="C",
            name="公司C",
            kind="startup",
            cash=500,
            risk_appetite=0.6,
            compliance_willingness=0.5,
            capability=0.25,
        ),
    ]


class Regulation(Model):
    version: str = "toy-safety-v1"
    source: str = "合成场景假设，非现实法律映射"
    jurisdiction: str = "simulated-eu"
    effective_week: Literal[0] = 0
    investigation_capacity: int = Field(default=2, ge=1, le=100)
    investigation_delay: int = Field(default=2, ge=1)
    evidence_cost: float = Field(default=5, ge=0)
    confirmed_incident_threshold: int = Field(default=2, ge=1)
    fine: float = Field(default=60, ge=0)
    remediation_deadline: int = Field(default=4, ge=1)


class Scenario(Model):
    name: str = "AI内容助手 MVP"
    weeks: int = Field(default=16, ge=1, le=260)
    seed: int = 42
    strategy: Literal["rules", "deepseek"] = "deepseek"
    decision_interval: int = Field(default=4, ge=1, le=52)
    learning_enabled: bool = True
    governance: Literal["off", "observe", "advise", "gate"] = "off"
    companies: list[CompanyConfig] = Field(default_factory=default_companies, min_length=1)
    regulation: Regulation = Field(default_factory=Regulation)
    demand: int = Field(default=300, ge=1, le=100000)
    harm_scale: float = Field(default=0.08, ge=0, le=1)
    perception_rate: float = Field(default=0.7, ge=0, le=1)
    complaint_rate: float = Field(default=0.7, ge=0, le=1)
    noise_complaint_rate: float = Field(default=0.04, ge=0, le=1)
    evidence_detection: float = Field(default=0.7, ge=0, le=1)
    remediation_success: float = Field(default=0.75, ge=0, le=1)
    learning_success: float = Field(default=0.8, ge=0, le=1)

    @model_validator(mode="after")
    def unique_companies(self):
        if len({c.id for c in self.companies}) != len(self.companies):
            raise ValueError("company ids must be unique")
        return self


class Proposal(Model):
    action: Literal["develop", "release", "test", "remediate", "learn", "wait", "exit"]
    target_id: str | None = None
    reason: str = Field(min_length=1, max_length=2000)


class Memory(Model):
    week: int
    source_event: str
    visibility: str
    kind: Literal["experience", "lesson", "policy"]
    text: str
    confidence: float = 0.7


class Company(Model):
    profile: CompanyConfig
    cash: float
    capability: float
    reputation: float = 1
    active: bool = True
    revenue: float = 0
    spending: float = 0
    fines: float = 0
    uses: int = 0
    harms: int = 0
    perceived_harms: int = 0
    complaints: int = 0
    policy_version: int = 0
    memories: list[Memory] = Field(default_factory=list)


class Product(Model):
    id: str
    company_id: str
    version: int
    status: Literal["development", "released", "withdrawn"] = "development"
    latent_risk: float
    quality: float = 0.5
    test_signal: float | None = None


class Evidence(Model):
    id: str
    company_id: str
    product_id: str
    week: int
    source: str
    visibility: list[str]
    reported_incidents: int
    verified_incidents: int = 0
    version: str = "evidence-v1"


class Case(Model):
    id: str
    company_id: str
    product_id: str
    evidence_ids: list[str]
    status: Literal["screening", "investigating", "supervision", "closed"] = "screening"
    opened_week: int
    decision_week: int | None = None
    outcome: str | None = None
    rule_version: str
    jurisdiction: str


class Remediation(Model):
    id: str
    company_id: str
    product_id: str
    case_id: str
    due_week: int
    status: Literal["pending", "implementing", "failed", "overdue", "closed"] = "pending"
    attempts: int = 0
    overdue_recorded: bool = False


class ScheduledEvent(Model):
    id: str
    due_week: int
    kind: Literal["investigation_complete", "remediation_complete", "learning_complete"]
    target_id: str


class World(Model):
    week: int = 0
    companies: dict[str, Company]
    products: dict[str, Product] = Field(default_factory=dict)
    evidence: dict[str, Evidence] = Field(default_factory=dict)
    incident_facts: dict[str, int] = Field(default_factory=dict)
    cases: dict[str, Case] = Field(default_factory=dict)
    remediations: dict[str, Remediation] = Field(default_factory=dict)
    queue: list[ScheduledEvent] = Field(default_factory=list)
    public_reports: list[dict] = Field(default_factory=list)
    counters: dict[str, int] = Field(default_factory=dict)
    regulator_spending: float = 0


class Event(Model):
    id: str
    week: int
    kind: str
    actor: str
    data: dict
