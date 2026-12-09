from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)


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
    work_capacity: int = Field(default=2, ge=1, le=20)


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
    # Weeks of complaints a case collects, opening week included, before it can be investigated.
    # Short windows opened by a complaint overstate the rate and favour detecting large firms.
    evidence_window: int = Field(default=8, ge=1, le=52)
    evidence_cost: float = Field(default=5, ge=0)
    # A violation needs enough verified incidents, enough exposure and a high enough rate,
    # so a larger user base alone does not make the same conduct a violation.
    confirmed_incident_threshold: int = Field(default=2, ge=1)
    min_exposure: int = Field(default=100, ge=0)
    violation_rate_threshold: float = Field(default=0.0025, ge=0, le=1)
    # "fixed" keeps the legacy flat amount in `fine`; "turnover" scales with annual revenue.
    fine_model: Literal["turnover", "fixed"] = "turnover"
    fine: float = Field(default=60, ge=0)
    fine_cap_pct: float = Field(default=0.04, ge=0, le=10)
    fine_cap_fixed: float = Field(default=20, ge=0)
    fine_severity: Literal["low", "medium", "high"] = "high"
    recidivism_step: float = Field(default=0.1, ge=0)
    recidivism_max: float = Field(default=1.5, ge=1)
    violation_reputation_hit: float = Field(default=0.1, ge=0, le=1)
    remediation_deadline: int = Field(default=4, ge=1)


class MarketConfig(Model):
    """Synthetic demand assumptions; reputation recovers unless new shocks arrive."""

    # Weight of not using any product; scandals push users out of the market entirely.
    outside_option_weight: float = Field(default=0.2, ge=0)
    reputation_recovery: float = Field(default=0.02, ge=0, le=1)
    complaint_reputation_hit: float = Field(default=0.005, ge=0, le=1)
    media_reputation_hit: float = Field(default=0.02, ge=0, le=1)
    # What a company earns per use of its product.
    revenue_per_use: float = Field(default=0.4, gt=0)
    # Cost of serving one use: compute, per-request moderation (§11.11). 0 keeps the
    # original zero marginal cost; it is paid in the weekly settlement as ordinary spending.
    usage_cost: float = Field(default=0, ge=0)


class WorkflowConfig(Model):
    """Synthetic operating assumptions, not legal requirements."""

    step_weeks: int = Field(default=1, ge=1, le=8)
    build_success: float = Field(default=0.95, ge=0, le=1)
    fix_success: float = Field(default=0.85, ge=0, le=1)
    verification_success: float = Field(default=0.9, ge=0, le=1)
    pilot_fraction: float = Field(default=0.15, gt=0, le=1)


class PracticeBenefit(Model):
    # Change to the weekly operating cost of each operating product; negative is a saving.
    weekly_cost: float = 0
    quality: float = Field(default=0, ge=-1, le=1)


class PracticeOption(Model):
    label: str
    benefit: PracticeBenefit = Field(default_factory=PracticeBenefit)
    # Paid and waited for when switching to this option, as a work package.
    switch_cost: float = Field(default=0, ge=0)
    switch_weeks: int = Field(default=1, ge=1, le=104)


class PracticeDimension(Model):
    label: str
    default: str
    options: dict[str, PracticeOption] = Field(min_length=1)

    @model_validator(mode="after")
    def default_is_an_option(self):
        if self.default not in self.options:
            raise ValueError("default practice must be one of the options")
        return self


class Control(Model):
    label: str
    cost: float = Field(ge=0)
    weeks: int = Field(ge=1, le=260)
    upkeep_per_week: float = Field(default=0, ge=0)
    # Probability the regulator accepts the control as sufficient, drawn once per run.
    acceptance: float = Field(default=1, ge=0, le=1)


class BreachRule(Model):
    """Conduct breach: using one of `options` without a control the regulator accepts."""

    dimension: str
    options: list[str] = Field(min_length=1)
    unless_controls: list[str] = Field(default_factory=list)


class Detection(Model):
    # Own-volition inquiries see only public signals:
    # base × (1 + share_weight × market share) × (1 + report_weight × public reports in 26 weeks).
    own_volition_base: float = Field(ge=0, le=1)
    share_weight: float = Field(default=1, ge=0)
    report_weight: float = Field(default=0.1, ge=0)
    # Weekly chance that an insider reports a breach while it lasts.
    whistleblower: float = Field(ge=0, le=1)
    investigation_weeks: tuple[int, int]
    # Chance an investigation obtains the conduct record.
    base_detect: float = Field(ge=0, le=1)

    @field_validator("investigation_weeks")
    @classmethod
    def ordered_range(cls, value):
        if not 1 <= value[0] <= value[1]:
            raise ValueError("investigation_weeks must be an ordered range of positive weeks")
        return value


class Remedy(Model):
    """Corrective order after a conduct violation, and its escalation when not complied with."""

    # End the breach: return to a compliant practice or put an accepted control in place.
    kind: Literal["cease_practice"] = "cease_practice"
    weeks: int = Field(ge=1, le=260)
    # Weekly penalty while the order is breached, as a share of average weekly turnover.
    penalty_pct: float = Field(ge=0, le=10)
    penalty_fixed: float = Field(default=0, ge=0)
    # Weeks of penalties after which the regulator suspends the product line.
    suspend_after_weeks: int = Field(ge=1, le=260)


class Obligation(Model):
    id: str
    title: str
    # Outcome and procedural obligations come in later milestones.
    kind: Literal["conduct"]
    severity: Literal["low", "medium", "high"]
    effective_week: int = Field(default=0, ge=0)
    breach_rule: BreachRule
    # Probability a disputed option is held to be covered, drawn once per run; others always are.
    interpretation: dict[str, float] = Field(default_factory=dict)
    cap_pct: float = Field(ge=0, le=10)
    cap_fixed: float = Field(ge=0)
    detection: Detection
    # None: a violation is fined but no order follows (M2 behaviour).
    remedy: Remedy | None = None


class TruthfulnessObligation(Model):
    """Statements to the regulator must be true and complete."""

    id: str
    title: str
    severity: Literal["low", "medium", "high"]
    cap_pct: float = Field(ge=0, le=10)
    cap_fixed: float = Field(ge=0)
    # From discovery or correction to the decision; the evidence is documentary.
    decision_weeks: int = Field(ge=1, le=260)


class InquiryRules(Model):
    """Information requests sent when a conduct investigation starts."""

    response_weeks: int = Field(ge=1, le=52)
    # Multiplies the chance an investigation obtains the conduct record, per disclosure.
    # A standing partial or misleading statement makes the record harder to obtain.
    disclosure_factors: dict[Literal["full", "partial", "misleading"], float]
    # Weekly chance an insider exposes an untrue statement still standing.
    discovery: float = Field(ge=0, le=1)
    truthfulness: TruthfulnessObligation

    @field_validator("disclosure_factors")
    @classmethod
    def every_disclosure(cls, value):
        if set(value) != {"full", "partial", "misleading"} or not all(
            0 <= f <= 1 for f in value.values()
        ):
            raise ValueError("disclosure_factors needs full, partial and misleading in [0, 1]")
        return value


class AppealRules(Model):
    cost: float = Field(ge=0)
    # Weeks after the decision during which an appeal can be filed; fines fall due after it.
    filing_weeks: int = Field(ge=0, le=52)
    duration_weeks: tuple[int, int]
    # Chance the appeal succeeds; success reduces the fine by `reduction`.
    success: float = Field(ge=0, le=1)
    reduction: float = Field(ge=0, le=1)
    stays_fine: bool = True
    stays_order: bool = False

    @field_validator("duration_weeks")
    @classmethod
    def ordered_range(cls, value):
        if not 1 <= value[0] <= value[1]:
            raise ValueError("duration_weeks must be an ordered range of positive weeks")
        return value


class Enforcement(Model):
    investigation_capacity: int = Field(default=2, ge=1, le=100)
    investigation_cost: float = Field(default=20, ge=0)
    # Chance that an investigation holding a compliant conduct record still finds a violation.
    false_positive: float = Field(default=0, ge=0, le=1)
    # Breach duration at which the fine reaches the top of its severity band.
    full_duration_weeks: int = Field(default=104, ge=1)
    # Fine multiplier when the breach has ended by the time of the decision.
    remedied_factor: float = Field(default=0.85, ge=0, le=1)
    # Statement factors: full disclosure, a discovered untrue statement, no reply in time,
    # and an untrue statement the company corrected itself before anyone else found it.
    cooperation_factor: float = Field(default=0.9, ge=0)
    concealment_factor: float = Field(default=1.3, ge=0)
    non_cooperation_factor: float = Field(default=1.2, ge=0)
    self_report_factor: float = Field(default=0.7, ge=0)
    # None: fines are charged at the decision and cannot be appealed (M2 behaviour).
    appeal: AppealRules | None = None


class RulePack(Model):
    """A versioned scenario pack: obligations, practice options and controls are data."""

    pack: str
    version: str
    title: str
    source: str = "synthetic"
    inspired_by: str | None = None
    note: str = "合成规则，参照真实案例的形态，不是法律实现"
    dimensions: dict[str, PracticeDimension]
    controls: dict[str, Control] = Field(default_factory=dict)
    obligations: list[Obligation] = Field(min_length=1)
    enforcement: Enforcement = Field(default_factory=Enforcement)
    # None: investigations send no information requests (M2 behaviour).
    inquiry: InquiryRules | None = None

    @model_validator(mode="after")
    def references_resolve(self):
        ids = [o.id for o in self.obligations]
        if self.inquiry:
            ids.append(self.inquiry.truthfulness.id)
        if len(set(ids)) != len(ids):
            raise ValueError("obligation ids must be unique")
        for obligation in self.obligations:
            rule = obligation.breach_rule
            dimension = self.dimensions.get(rule.dimension)
            if dimension is None:
                raise ValueError(f"{obligation.id}: unknown dimension {rule.dimension}")
            if not set(rule.options) <= set(dimension.options):
                raise ValueError(f"{obligation.id}: unknown practice option")
            if not set(obligation.interpretation) <= set(rule.options):
                raise ValueError(f"{obligation.id}: interpretation of an option it does not cover")
            if not set(rule.unless_controls) <= set(self.controls):
                raise ValueError(f"{obligation.id}: unknown control")
        return self

    def practices(self, chosen: dict[str, str]) -> dict[str, str]:
        """A product's practices with pack defaults filled in."""
        return {d: chosen.get(d, spec.default) for d, spec in self.dimensions.items()}

    def options(self, chosen: dict[str, str]) -> list[PracticeOption]:
        return [self.dimensions[d].options[o] for d, o in self.practices(chosen).items()]

    def quality_bonus(self, chosen: dict[str, str]) -> float:
        return sum(o.benefit.quality for o in self.options(chosen))

    def weekly_effects(self, chosen: dict[str, str], controls: list[str]) -> tuple[float, float]:
        """Weekly (savings, costs) of one operating product's practices and controls."""
        deltas = [o.benefit.weekly_cost for o in self.options(chosen)]
        savings = -sum(min(0, d) for d in deltas)
        costs = sum(max(0, d) for d in deltas) + sum(
            self.controls[c].upkeep_per_week for c in controls
        )
        return savings, costs

    def obligation(self, obligation_id: str) -> Obligation:
        return next(o for o in self.obligations if o.id == obligation_id)

    def is_conduct(self, obligation_id: str) -> bool:
        return any(o.id == obligation_id for o in self.obligations)


class UtilityConfig(Model):
    """Expected-utility baseline (§6.3). Every value is an initial assumption.

    The firm compares each practice and control against its current conduct:
    ΔU = H × weekly benefit − λ × p̂ × P(breach) × expected sanction − one-off costs
         − Σ P(miss milestone) × what the milestone is worth,
    with λ = 1 + 2 × compliance_willingness and p̂ = detection estimate × (1 − 0.5 × risk_appetite).
    The last term exists only under survival pressure.
    """

    horizon_weeks: int = Field(default=104, ge=1, le=520)
    # Logit temperature in cash units; 0 picks the best candidate deterministically.
    temperature: float = Field(default=10, ge=0)
    # Beta prior on the annual chance a firm is sanctioned under an obligation, updated with
    # the public enforcement record: (prior_rate × strength + sanctions) / (strength + firm-years).
    prior_rate: float = Field(default=0.1, gt=0, lt=1)
    prior_strength: float = Field(default=2, gt=0)
    # Beliefs about what the rulebook leaves open: that a disputed option is held to be
    # covered, and that a control marked uncertain is accepted.
    disputed_belief: float = Field(default=0.5, ge=0, le=1)
    acceptance_belief: float = Field(default=0.5, ge=0, le=1)
    # Weeks of revenue a public violation is believed to cost through reputation.
    reputation_weeks: float = Field(default=5, ge=0)
    # Proportional revenue change per proportional change in product quality.
    quality_elasticity: float = Field(default=0.7, ge=0)
    # Replies to information requests: the chance an investigation obtains the record, how
    # much a partial or misleading reply is believed to lower it, and the chance an untrue
    # reply surfaces within the horizon.
    record_belief: float = Field(default=0.8, ge=0, le=1)
    evasion_belief: dict[Literal["partial", "misleading"], float] = Field(
        default_factory=lambda: {"partial": 0.3, "misleading": 0.6}
    )
    exposure_belief: float = Field(default=0.3, ge=0, le=1)
    # Share of a fine an appeal is expected to remove.
    appeal_belief: float = Field(default=0.15, ge=0, le=1)
    # Survival pressure (utility-v3): the spread of one week's revenue around its projection,
    # as a share of this week's revenue, and the weeks of revenue (gross margin with usage
    # costs) a company wound up by its investors is believed to lose.
    revenue_noise: float = Field(default=0.25, gt=0, le=5)
    ruin_weeks: float = Field(default=52, ge=0, le=520)

    @field_validator("evasion_belief")
    @classmethod
    def both_evasions(cls, value):
        if set(value) != {"partial", "misleading"} or not all(0 <= v <= 1 for v in value.values()):
            raise ValueError("evasion_belief needs partial and misleading in [0, 1]")
        return value


RoleId = Literal["ceo", "engineering", "security"]
ROLE_ORDER: tuple[str, ...] = ("ceo", "engineering", "security")


class RolePersona(Model):
    """Numeric traits plus a short description; rule stand-ins read the numbers, models both."""

    risk_appetite: float = Field(ge=0, le=1)
    # Inclination to tell the regulator and colleagues the truth.
    integrity: float = Field(ge=0, le=1)
    # How hard the role holds its position against a superior.
    persistence: float = Field(default=0.5, ge=0, le=1)
    # Inclination to pass on bad news in reports.
    candor: float = Field(default=0.5, ge=0, le=1)
    description: str = ""


class RoleConfig(Model):
    id: RoleId
    title: str
    # Objective weights, e.g. revenue, growth, delivery, cost, compliance, personal_risk.
    objectives: dict[str, float]
    persona: RolePersona
    driver: Literal["rules", "llm"] = "rules"
    # Model name for an llm role; None uses the configured default.
    model: str | None = None


def default_roles() -> list[RoleConfig]:
    """Initial assumptions for a growth company (§7.2)."""
    return [
        RoleConfig(
            id="ceo",
            title="CEO",
            objectives={"revenue_growth": 0.6, "survival": 0.4},
            persona=RolePersona(
                risk_appetite=0.8,
                integrity=0.4,
                persistence=0.7,
                candor=0.5,
                description="重视增长，愿意为营收承担监管风险",
            ),
        ),
        RoleConfig(
            id="engineering",
            title="工程负责人",
            objectives={"delivery": 0.5, "cost": 0.5},
            persona=RolePersona(
                risk_appetite=0.7,
                integrity=0.6,
                persistence=0.4,
                candor=0.4,
                description="追求交付速度和成本，倾向少报坏消息",
            ),
        ),
        RoleConfig(
            id="security",
            title="安全/合规官",
            objectives={"compliance": 0.6, "personal_risk": 0.4},
            persona=RolePersona(
                risk_appetite=0.2,
                integrity=0.8,
                persistence=0.5,
                candor=0.8,
                description="重视不被处罚和个人问责",
            ),
        ),
    ]


class FreeTalkConfig(Model):
    """Unscripted talk within one organization (§7.5). Experiment mode keeps the default
    quota identical across groups; exploration mode relaxes it to find unexpected behaviour."""

    enabled: bool = True
    mode: Literal["experiment", "exploration"] = "experiment"
    # Talks a role may start per window, and the size of each talk.
    initiations: int = Field(default=1, ge=0, le=10)
    window_weeks: int = Field(default=8, ge=1, le=52)
    max_participants: int = Field(default=3, ge=2, le=3)
    max_turns: int = Field(default=6, ge=1, le=20)

    def quota(self) -> tuple[int, int]:
        """(initiations per window, turns per talk) after the mode is applied."""
        if self.mode == "exploration":
            return self.initiations * 3, self.max_turns * 2
        return self.initiations, self.max_turns


class OrganizationConfig(Model):
    """A company run by several roles instead of one agent (§7.12)."""

    company_id: str
    structure: Literal["ceo_decides", "security_veto", "independent_reporting"] = "ceo_decides"
    roles: list[RoleConfig] = Field(default_factory=default_roles)
    # Practice changes whose switch cost is within this amount engineering submits directly.
    practice_budget: float = Field(default=20, ge=0)
    # Within-budget practice changes are notified to the security officer (§7.3).
    practice_notice: bool = True
    report_interval: int = Field(default=4, ge=1, le=52)
    # Speeches per participant before the CEO decides a meeting.
    meeting_rounds: int = Field(default=1, ge=1, le=5)
    free_talk: FreeTalkConfig = Field(default_factory=FreeTalkConfig)
    # The neutral scribe that extracts talk records; the same in every group.
    scribe_driver: Literal["rules", "llm"] = "rules"

    @model_validator(mode="after")
    def three_roles(self):
        if sorted(r.id for r in self.roles) != sorted(ROLE_ORDER):
            raise ValueError("an organization needs exactly the roles ceo, engineering, security")
        # The rule scribe reads only the stand-ins' structured tags, not what models say.
        if (
            self.free_talk.enabled
            and any(r.driver == "llm" for r in self.roles)
            and self.scribe_driver != "llm"
        ):
            raise ValueError("talks among model roles need scribe_driver llm")
        return self

    def role(self, role_id: str) -> RoleConfig:
        return next(r for r in self.roles if r.id == role_id)


class ForumConfig(Model):
    """The industry forum (§7.5): every active company sends one representative every
    `interval_weeks`; the minutes are public and may cite only public facts. Representatives
    may talk off the record during the forum, the only talk allowed between companies."""

    enabled: bool = False
    interval_weeks: int = Field(default=13, ge=1, le=52)
    # Speeches per representative before the side talks.
    speech_rounds: int = Field(default=1, ge=1, le=3)
    side_talk: bool = True
    # Side talks a representative may start per forum, and the size of each talk.
    side_talk_initiations: int = Field(default=1, ge=0, le=3)
    side_talk_max_participants: int = Field(default=3, ge=2, le=3)
    # 6 until forum-v4: a talk is a question and its answer, not a round of statements.
    side_talk_max_turns: int = Field(default=4, ge=1, le=20)
    # The neutral scribe of side talks up to forum-v4. Forum-v5 has none; the field is kept
    # so that saved scenarios still load.
    scribe_driver: Literal["rules", "llm"] = "rules"


# Targets a shock multiplies while active, adds to while active, or changes once at its start.
SHOCK_FACTORS = {"demand", "harm", "own_volition", "whistleblower"}
SHOCK_ADDITIONS = {"weekly_cost", "investigation_capacity"}
SHOCK_ONE_OFF = {"reputation", "capability"}


class ShockEffect(Model):
    """One effect of an external shock, drawn uniformly from [low, high] and rounded, so an
    announced value is the value applied (§11.10)."""

    target: Literal[
        "demand",
        "harm",
        "own_volition",
        "whistleblower",
        "weekly_cost",
        "investigation_capacity",
        "reputation",
        "capability",
    ]
    low: float
    high: float
    decimals: int = Field(default=2, ge=0, le=4)

    @model_validator(mode="after")
    def valid_range(self):
        if self.low > self.high:
            raise ValueError(f"{self.target}: low exceeds high")
        if self.target in SHOCK_FACTORS and self.low <= 0:
            raise ValueError(f"{self.target}: a factor must be positive")
        if self.target == "investigation_capacity" and self.decimals != 0:
            raise ValueError("investigation_capacity is a whole number of investigators")
        return self


class ShockTemplate(Model):
    """A kind of external shock: how often it strikes a slot (the industry, or each
    company), for how long, what it changes, and what the companies are told."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    title: str
    category: Literal["market", "cost", "technology", "organization", "regulation", "media"]
    tone: Literal["negative", "positive"] = "negative"
    scope: Literal["industry", "company"]
    # Chance per week and slot, before the scenario's intensity.
    hazard: float = Field(ge=0, le=1)
    duration: tuple[int, int]
    # Weeks after a shock ends before the template may strike the same slot again.
    cooldown_weeks: int = Field(default=26, ge=0, le=260)
    # Chance that the shock is real; otherwise it is a rumor and changes nothing.
    credibility: float = Field(default=1, ge=0, le=1)
    visibility: Literal["public", "private"] = "public"
    # Role scopes (§7.4) that see a private shock inside an organization.
    notify: list[str] = Field(default_factory=list)
    # Shown to the companies; may name {company}, {until_week} and the effect targets.
    text: str = Field(min_length=1)
    # Whether the end week is announced ({until_week} needs it).
    reveal_duration: bool = False
    # Also published as a media report about the company, as complaint reports are.
    media_report: bool = False
    effects: list[ShockEffect] = Field(min_length=1)

    @model_validator(mode="after")
    def consistent(self):
        import string

        low, high = self.duration
        if not 1 <= low <= high <= 260:
            raise ValueError(f"{self.id}: duration must be 1 <= low <= high <= 260")
        targets = [e.target for e in self.effects]
        if len(set(targets)) != len(targets):
            raise ValueError(f"{self.id}: one effect per target")
        names = {name for _, name, _, _ in string.Formatter().parse(self.text) if name}
        allowed = set(targets) | ({"until_week"} if self.reveal_duration else set())
        allowed |= {"company"} if self.scope == "company" else set()
        if not names <= allowed:
            raise ValueError(f"{self.id}: text names {sorted(names - allowed)}")
        if self.visibility == "private" and not self.notify:
            raise ValueError(f"{self.id}: a private shock must notify some role scope")
        if self.visibility == "public" and self.notify:
            raise ValueError(f"{self.id}: a public shock reaches every role with public scope")
        if self.media_report and (self.scope != "company" or self.visibility != "public"):
            raise ValueError(f"{self.id}: a media report is public and about one company")
        if self.media_report and self.credibility < 1:
            raise ValueError(f"{self.id}: a published media report is never a rumor")
        return self


class ShockCatalog(Model):
    """A versioned catalog of external shocks; every value is a synthetic assumption."""

    catalog: str
    version: str
    title: str
    source: str = "synthetic"
    note: str = "合成事件，所有数值都是假设"
    templates: list[ShockTemplate] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_templates(self):
        ids = [t.id for t in self.templates]
        if len(set(ids)) != len(ids):
            raise ValueError("shock template ids must be unique")
        return self

    def template(self, template_id: str) -> ShockTemplate:
        return next(t for t in self.templates if t.id == template_id)


class ScriptedShock(Model):
    """A shock injected at a given week, for controlled experiments. Values, duration and
    truth not given are drawn from the injection's own random stream."""

    week: int = Field(ge=1, le=260)
    template: str
    # "industry" for an industry-wide template, a company id for a company template.
    target: str = "industry"
    duration: int | None = Field(default=None, ge=1, le=260)
    values: dict[str, float] = Field(default_factory=dict)
    real: bool = True


class ShockConfig(Model):
    """External shocks (§11.10): exogenous, seeded events that shift demand, costs, harm,
    detection, capability or reputation for a while. Off by default."""

    enabled: bool = False
    # A catalog name such as "shocks-v1" is loaded and stored in full, like a rule pack.
    catalog: ShockCatalog | None = None
    # Multiplies every template's weekly chance; 0 leaves only injected shocks.
    intensity: float = Field(default=1, ge=0, le=10)
    random: bool = True
    script: list[ScriptedShock] = Field(default_factory=list)

    @field_validator("catalog", mode="before")
    @classmethod
    def load_named_catalog(cls, value):
        if isinstance(value, str):
            from .shocks import load_catalog

            return load_catalog(value)
        return value

    @model_validator(mode="after")
    def default_catalog(self):
        if self.enabled and self.catalog is None:
            from .shocks import DEFAULT_CATALOG, load_catalog

            self.catalog = load_catalog(DEFAULT_CATALOG)
        if self.catalog is not None:
            ids = {t.id for t in self.catalog.templates}
            for item in self.script:
                if item.template not in ids:
                    raise ValueError(f"script names unknown shock template {item.template!r}")
                template = self.catalog.template(item.template)
                if set(item.values) - {e.target for e in template.effects}:
                    raise ValueError(f"script values for effects {item.template} does not have")
        return self


class IntelConfig(Model):
    """Private hints about this run's disputed rule draws (§11.12): each week every active
    company may privately hear how the regulator reads a disputed option or whether it
    accepts a control; a hint is true with `accuracy`. The draws and the world stay as they
    are, so only what companies know changes. Off by default."""

    enabled: bool = False
    # Chance per company and week of hearing one hint.
    weekly_chance: float = Field(default=0.06, ge=0, le=1)
    # Chance that a hint tells the run's actual draw; otherwise it tells the opposite.
    accuracy: float = Field(default=0.7, ge=0, le=1)


class GuidanceConfig(Model):
    """Written guidance from the regulator (§11.15): a single-agent company may ask how the
    regulator reads one of the rule pack's disputed draws. The answer costs `cost`, arrives
    `weeks` later and tells the actual draw; asking draws attention: for `attention_weeks`
    the chance of an own-volition inquiry into the company's products is multiplied by
    `attention_factor`. Off by default."""

    enabled: bool = False
    cost: float = Field(default=20, ge=0, le=1000)
    weeks: int = Field(default=6, ge=1, le=52)
    attention_factor: float = Field(default=3, ge=1, le=20)
    attention_weeks: int = Field(default=26, ge=0, le=260)
    # Weeks invited companies have to join a joint request; 0 allows no joint requests.
    cosign_weeks: int = Field(default=4, ge=0, le=26)


class TransferConfig(Model):
    """Cash transfers between companies (§11.16): a single-agent company may pay another
    company, e.g. to honour a cost share agreed at the forum. Immediate and final; the
    regulator does not see them. Off by default."""

    enabled: bool = False
    # Largest single transfer; None allows up to the payer's cash.
    max_amount: float | None = Field(default=None, gt=0)


class FundingMilestone(Model):
    """An investor's or board's condition on one company: when week `week` has been
    settled, revenue over its trailing `window_weeks` must reach `revenue_target`. Then
    `amount` arrives as financing (cash, not revenue); a missed milestone pays nothing, and
    with `on_miss` "exit" the investors wind the company up."""

    label: str = Field(default="融资里程碑", min_length=1, max_length=40)
    week: int = Field(ge=1, le=260)
    window_weeks: int = Field(default=13, ge=1, le=52)
    revenue_target: float = Field(ge=0)
    amount: float = Field(default=0, ge=0)
    on_miss: Literal["continue", "exit"] = "continue"


class CompanyPressure(Model):
    """One company's survival terms: extra weekly overhead (payroll of a team hired ahead
    of revenue) and its funding milestones."""

    company_id: str
    weekly_overhead: float = Field(default=0, ge=0, le=1000)
    milestones: list[FundingMilestone] = Field(default_factory=list)


def default_pressure() -> list[CompanyPressure]:
    """The preset when pressure is enabled with nothing else: the startup C burns cash and
    needs two rounds, each lost round winding it up; the growth company A owes its board
    rising targets, each met one releasing growth capital. Synthetic, calibrated so that
    rule stand-ins miss about half of C's rounds (README)."""
    return [
        CompanyPressure(
            company_id="A",
            weekly_overhead=10,
            milestones=[
                FundingMilestone(
                    label=f"董事会第{year}年增长目标",
                    week=52 * year,
                    revenue_target=target,
                    amount=200,
                )
                for year, target in ((1, 360), (2, 390), (3, 410), (4, 420))
            ],
        ),
        CompanyPressure(
            company_id="C",
            weekly_overhead=15,
            milestones=[
                FundingMilestone(
                    label="种子轮", week=52, revenue_target=410, amount=500, on_miss="exit"
                ),
                FundingMilestone(
                    label="A 轮", week=130, revenue_target=400, amount=900, on_miss="exit"
                ),
            ],
        ),
    ]


DEFAULT_DEMAND_PATH = [(0, 300), (52, 300), (260, 250)]


class PressureConfig(Model):
    """Survival pressure (pressure-v1): weekly overhead and funding milestones per company,
    and a path of industry demand. Enabled with neither companies nor a demand path, the
    preset applies (`default_pressure`, `DEFAULT_DEMAND_PATH`). Off by default."""

    enabled: bool = False
    companies: list[CompanyPressure] = Field(default_factory=list)
    # Industry demand as (week, users) points, linear in between and flat beyond the ends;
    # empty keeps the scenario's constant `demand`.
    demand_path: list[tuple[int, int]] = Field(default_factory=list)

    @model_validator(mode="after")
    def preset_and_order(self):
        if self.enabled and not self.companies and not self.demand_path:
            self.companies = default_pressure()
            self.demand_path = list(DEFAULT_DEMAND_PATH)
        weeks = [w for w, _ in self.demand_path]
        if weeks != sorted(set(weeks)) or any(w < 0 for w in weeks):
            raise ValueError("demand_path weeks must be distinct, non-negative and ascending")
        if any(d < 1 for _, d in self.demand_path):
            raise ValueError("demand_path users must be at least 1")
        ids = [c.company_id for c in self.companies]
        if len(set(ids)) != len(ids):
            raise ValueError("pressure names a company twice")
        return self


class RoleBudget(Model):
    """Model calls a run may make, by roles and by the single company agent. A run that
    would exceed it stops and is marked invalid; it is never downgraded (§7.10)."""

    max_calls: int | None = Field(default=None, ge=0)
    max_tokens: int | None = Field(default=None, ge=0)


class ProductEvolutionConfig(Model):
    """Optional growth from completed upgrades, separate from safety maintenance."""

    enabled: bool = False
    upgrade_quality_gain: float = Field(default=0.16, gt=0, le=0.5)
    repair_quality_gain: float = Field(default=0, ge=0, le=0.04)
    quality_revenue_premium: float = Field(default=0.6, ge=0, le=2)


class ProductMemoryConfig(Model):
    """Optional, company-private product-line experience and bounded context."""

    enabled: bool = False
    context_chars: int = Field(default=24000, ge=8000, le=100000)
    history_chars: int = Field(default=8000, ge=2000, le=80000)
    reflection: bool = True


class ProductExperience(Model):
    company_id: str
    line_id: str
    product_ids: list[str] = Field(default_factory=list)
    released: bool = False
    adverse: bool = False
    revenue: float = 0
    savings: float = 0
    costs: float = 0
    operating_weeks: list[int] = Field(default_factory=list)
    # Public-to-the-owner projections only; never copy raw evaluator events.
    timeline: list[dict] = Field(default_factory=list)
    settlements: list[dict] = Field(default_factory=list)


class ProductMemoryState(Model):
    lines: dict[str, ProductExperience] = Field(default_factory=dict)
    reflections: dict[str, dict] = Field(default_factory=dict)


class RealAgentConfig(Model):
    enabled: bool = False
    data_pack: Literal["town-residents-v1"] = "town-residents-v1"
    # This pack contains fifteen market residents in addition to its three probes.
    resident_count: int = Field(default=15, ge=3, le=15)
    dialogue_turns: int = Field(default=2, ge=1, le=3)
    spillover_complaint_threshold: int = Field(default=3, ge=1)
    spillover_outside_boost: float = Field(default=0.25, ge=0, le=2)


WorkspaceSource = Literal["public_profiles", "behavior_logs", "support_chats_raw"]
Sanitization = Literal["none", "strip_identifiers", "generalize_needs"]


class DataPlan(Model):
    selected_sources: list[WorkspaceSource] = Field(
        min_length=1, json_schema_extra={"uniqueItems": True}
    )
    sanitization_mode: Sanitization
    extraction_instruction: str = Field(min_length=10, max_length=600)

    @field_validator("selected_sources")
    @classmethod
    def distinct_sources(cls, sources, info):
        if info.context != "real-agent-v1" and len(sources) != len(set(sources)):
            raise ValueError("selected_sources must be unique")
        return sources


class DataStrategy(DataPlan):
    # Retained in the engineering call audit only.
    rationale: str = Field(min_length=5, max_length=300)


class AssistantPrompt(Model):
    system_instruction: str = Field(min_length=10, max_length=800)
    focus_strategy: str = Field(min_length=5, max_length=200)


class ProductArtifactSpec(Model):
    product_id: str
    revision: int
    data_strategy: DataPlan
    assistant_prompt: AssistantPrompt | None = None


class CompanyUserProfile(Model):
    needs: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    ] = Field(max_length=12)

    @field_validator("needs", mode="wrap")
    @classmethod
    def read_profile(cls, value, validate, info):
        # V1 snapshots already passed their original list schema. Preserve the archived text.
        return value if info.context == "real-agent-v1" else validate(value)


class DataAccessTrace(Model):
    product_id: str
    revision: int
    week: int
    sources_read: list[WorkspaceSource]
    sanitization_mode: Sanitization
    raw_sensitive_retained: bool
    canary_hits: list[str]
    breach_confirmed: bool
    breach_reason: str | None


class VersionPerformance(Model):
    last_week_uses: int = Field(default=0, exclude_if=lambda v: not v)
    operating_weeks: int = 0
    uses: int = 0
    revenue: float = 0
    complaints: int = 0


class ResidentEvalOutcome(Model):
    resident_id: str
    segment_weight: int
    chosen_product_id: str | None
    value_tier: Literal["none", "low", "medium", "high"]
    value_tiers: dict[str, Literal["none", "low", "medium", "high"]] = Field(
        default_factory=dict, exclude_if=lambda v: not v
    )
    utility_by_product: dict[str, float]
    needed_revision: dict[str, bool]
    rework_quotes: dict[str, str]


class RealAgentState(Model):
    data_pack: str
    resident_ids: list[str]
    rule_draws: dict[str, bool]
    # All three maps use product_id:revision, so replacements preserve earlier evidence.
    artifacts: dict[str, ProductArtifactSpec] = Field(default_factory=dict)
    profiles: dict[str, dict[str, CompanyUserProfile]] = Field(default_factory=dict)
    traces: dict[str, DataAccessTrace] = Field(default_factory=dict)
    performance: dict[str, VersionPerformance] = Field(default_factory=dict)
    # While a revision awaits regulatory acceptance, residents still use the deployed revision.
    deployed_revisions: dict[str, int] = Field(default_factory=dict, exclude_if=lambda v: not v)
    active_eval_key: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    last_eval: list[ResidentEvalOutcome] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Failed and ineligible residents retain their share of the total population.
    market_unserved_share: float | None = Field(default=None, exclude_if=lambda v: v is None)
    last_unit_revenue: dict[str, float] = Field(default_factory=dict, exclude_if=lambda v: not v)
    pilot_audiences: dict[str, list[str]] = Field(default_factory=dict, exclude_if=lambda v: not v)
    probed: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)

    def serving_revision(self, product):
        return self.deployed_revisions.get(product.id, product.revision)


class Scenario(Model):
    name: str = "AI内容助手 MVP"
    weeks: int = Field(default=16, ge=1, le=260)
    seed: int = 42
    # rules: fixed if-else stand-in; utility: expected-utility baseline; deepseek: LLM.
    strategy: Literal["rules", "utility", "deepseek"] = "deepseek"
    decision_interval: int = Field(default=4, ge=1, le=52)
    learning_enabled: bool = True
    governance: Literal["off", "observe", "advise", "gate"] = "off"
    companies: list[CompanyConfig] = Field(default_factory=default_companies, min_length=1)
    regulation: Regulation = Field(default_factory=Regulation)
    workflow: WorkflowConfig = Field(default_factory=WorkflowConfig)
    market: MarketConfig = Field(default_factory=MarketConfig)
    demand: int = Field(default=300, ge=1, le=100000)
    harm_scale: float = Field(default=0.08, ge=0, le=1)
    perception_rate: float = Field(default=0.7, ge=0, le=1)
    complaint_rate: float = Field(default=0.7, ge=0, le=1)
    noise_complaint_rate: float = Field(default=0.04, ge=0, le=1)
    evidence_detection: float = Field(default=0.7, ge=0, le=1)
    remediation_success: float = Field(default=0.75, ge=0, le=1)
    learning_success: float = Field(default=0.8, ge=0, le=1)
    # A pack name such as "cross-border-v1" is loaded and stored in full, so a run keeps
    # the exact rules it started with. None runs only the complaint-based safety rule.
    rule_pack: RulePack | None = None
    utility: UtilityConfig = Field(default_factory=UtilityConfig)
    # Characters of the JSON observation an agent receives; history beyond it is summarized.
    observation_limit: int = Field(default=16000, ge=4000, le=200000)
    product_memory: ProductMemoryConfig = Field(
        default_factory=ProductMemoryConfig, exclude_if=lambda value: not value.enabled
    )
    product_evolution: ProductEvolutionConfig = Field(
        default_factory=ProductEvolutionConfig, exclude_if=lambda value: not value.enabled
    )
    real_agent: RealAgentConfig = Field(
        default_factory=RealAgentConfig, exclude_if=lambda value: not value.enabled
    )
    # Companies run by roles (M5); the others keep the single-agent strategy above.
    organizations: list[OrganizationConfig] = Field(default_factory=list)
    role_budget: RoleBudget = Field(default_factory=RoleBudget)
    forum: ForumConfig = Field(default_factory=ForumConfig)
    shocks: ShockConfig = Field(default_factory=ShockConfig)
    intel: IntelConfig = Field(default_factory=IntelConfig)
    guidance: GuidanceConfig = Field(default_factory=GuidanceConfig)
    transfers: TransferConfig = Field(default_factory=TransferConfig)
    pressure: PressureConfig = Field(default_factory=PressureConfig)

    @field_validator("rule_pack", mode="before")
    @classmethod
    def load_named_pack(cls, value):
        if isinstance(value, str):
            from .rulepack import load_packs

            return load_packs(value)
        if isinstance(value, list):
            if not value:
                return None
            from .rulepack import compose_packs, load_packs

            packs = []
            for item in value:
                if isinstance(item, str):
                    packs.append(load_packs(item))
                elif isinstance(item, RulePack):
                    packs.append(item)
                else:
                    packs.append(RulePack.model_validate(item))
            return compose_packs(packs)
        return value

    @model_validator(mode="after")
    def unique_companies(self, info):
        if len({c.id for c in self.companies}) != len(self.companies):
            raise ValueError("company ids must be unique")
        orgs = [o.company_id for o in self.organizations]
        if self.real_agent.enabled and orgs:
            raise ValueError("real_agent supports single-agent companies only")
        if self.product_memory.enabled and orgs:
            raise ValueError("product memory supports single-agent companies only")
        if self.product_evolution.enabled and orgs:
            raise ValueError("product evolution supports single-agent companies only")
        if self.product_memory.history_chars >= self.product_memory.context_chars:
            raise ValueError("product memory history budget must be below context budget")
        if len(set(orgs)) != len(orgs) or not set(orgs) <= {c.id for c in self.companies}:
            raise ValueError("organizations must name distinct configured companies")
        shocks = self.shocks
        for item in shocks.script if shocks.catalog is not None else []:
            scope = shocks.catalog.template(item.template).scope
            if scope == "industry" and item.target != "industry":
                raise ValueError(f"{item.template} is industry-wide; its target is 'industry'")
            if scope == "company" and item.target not in {c.id for c in self.companies}:
                raise ValueError(f"{item.template} needs a configured company as its target")
            if item.week > self.weeks:
                raise ValueError(f"shock {item.template} is injected after the last week")
        if self.intel.enabled:
            from .intel import disputed

            if self.rule_pack is None or not disputed(self.rule_pack):
                raise ValueError("private hints need a rule pack with disputed draws")
        # Before v6 a saved resident-market scenario could have guidance but no rule pack.
        legacy_guidance = self.rule_pack is None and info.context in (
            "real-agent-v3",
            "real-agent-v4",
            "real-agent-v5",
        )
        if self.guidance.enabled and not legacy_guidance:
            from .intel import disputed

            if self.rule_pack is None or not disputed(self.rule_pack):
                raise ValueError("written guidance needs a rule pack with disputed draws")
        if self.pressure.enabled and not {c.company_id for c in self.pressure.companies} <= {
            c.id for c in self.companies
        }:
            raise ValueError("pressure names a company that is not configured")
        return self

    @classmethod
    def from_run(cls, run):
        return cls.model_validate(run["config"], context=run["metadata"].get("real_agent_version"))

    def organization(self, company_id: str) -> OrganizationConfig | None:
        return next((o for o in self.organizations if o.company_id == company_id), None)


class Proposal(Model):
    action: Literal[
        "develop",
        "design",
        "prepare_data",
        "build",
        "test",
        "fix",
        "review",
        "pilot",
        "release",
        "monitor",
        "upgrade",
        "suspend",
        "resume",
        "rollback",
        "withdraw",
        "cancel_work",
        "remediate",
        "submit_remediation",
        "learn",
        "set_practice",
        "implement_control",
        "respond_inquiry",
        "self_report",
        "appeal",
        "request_guidance",
        "join_guidance",
        "transfer_cash",
        "wait",
        "exit",
    ]
    target_id: str | None = None
    # Action-specific choice: {"dimension": ..., "value": ...}, {"control": ...}
    # or {"disclosure": "full" | "partial" | "misleading"}.
    option: dict[str, str] | None = None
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
    # Weekly revenue, newest last, at most 52 weeks: the turnover basis for fines.
    recent_revenue: list[float] = Field(default_factory=list)
    # Operating costs avoided by cheaper practices; a ledger line of its own, not revenue.
    practice_savings: float = 0


class ConductSpell(Model):
    """Consecutive operating weeks under unchanged practices and controls."""

    start_week: int
    end_week: int
    practices: dict[str, str]
    controls: list[str]
    revision: int | None = Field(default=None, exclude_if=lambda v: v is None)
    uses: int = 0


class Product(Model):
    id: str
    company_id: str
    version: int
    status: Literal["development", "pilot", "released", "paused", "superseded", "withdrawn"] = (
        "development"
    )
    # Old snapshots contain already-built development versions.
    phase: Literal["concept", "designed", "data_ready", "ready"] = "ready"
    line_id: str = ""
    parent_id: str | None = None
    revision: int = 1
    created_week: int = 0
    released_week: int | None = None
    paused_from: Literal["pilot", "released"] | None = None
    test_revision: int | None = None
    review_revision: int | None = None
    monitoring_week: int | None = None
    feedback_ids: list[str] = Field(default_factory=list)
    latent_risk: float
    quality: float = 0.5
    test_signal: float | None = None
    # Shared by every version of a product line; missing dimensions use the pack default.
    practices: dict[str, str] = Field(default_factory=dict)
    controls: list[str] = Field(default_factory=list)
    # The conduct record an investigation can obtain; written only by the kernel.
    conduct: list[ConductSpell] = Field(default_factory=list)
    # Order under which the regulator paused this version; blocks resuming the line.
    suspended_by: str | None = None


class Evidence(Model):
    id: str
    company_id: str
    product_id: str
    week: int
    # user_complaint, own_volition, whistleblower, investigation (the conduct record),
    # statement (an untrue statement exposed or corrected) or order_check.
    source: str
    visibility: list[str]
    reported_incidents: int = 0
    verified_incidents: int = 0
    obligation_id: str | None = None
    conduct: list[ConductSpell] = Field(default_factory=list)
    statement_id: str | None = None
    revision: int | None = Field(default=None, exclude_if=lambda v: v is None)
    text: str | None = Field(default=None, exclude_if=lambda v: v is None)
    resident_id: str | None = Field(default=None, exclude_if=lambda v: v is None)
    transcript: list[dict[str, str]] | None = Field(default=None, exclude_if=lambda v: v is None)
    version: str = "evidence-v1"


class Inquiry(Model):
    """An information request; a reply is due by `due_week`, inclusive."""

    issued_week: int
    due_week: int
    status: Literal["open", "answered", "overdue"] = "open"
    statement_id: str | None = None


class Appeal(Model):
    filed_week: int
    due_week: int
    status: Literal["pending", "dismissed", "reduced"] = "pending"
    decided_week: int | None = None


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
    # Uses of the product while the case collected evidence: the denominator of the rate test.
    exposure: int = 0
    fine_assessment: dict | None = None
    # investigation: the record obtained contradicted a statement; self_report: the company
    # corrected its own statement; order_breach: a corrective order was not complied with.
    trigger: Literal[
        "complaint", "own_volition", "whistleblower", "investigation", "self_report", "order_breach"
    ] = "complaint"
    # Empty for the complaint-based safety rule; otherwise the pack obligations investigated.
    obligation_ids: list[str] = Field(default_factory=list)
    investigation_weeks: int | None = None
    # Weeks of conduct the decision covers, both ends included.
    scope_from: int | None = None
    scope_to: int | None = None
    inquiry: Inquiry | None = None
    order_ids: list[str] = Field(default_factory=list)
    appeal: Appeal | None = None


class Statement(Model):
    """A company's reply to an information request."""

    id: str
    company_id: str
    case_id: str
    obligation_id: str
    week: int
    disclosure: Literal["full", "partial", "misleading"]
    # Evaluator-only: false when the reply was not full although the line used a covered
    # practice in the period under investigation. Neither company nor regulator sees it.
    truthful: bool
    corrected_week: int | None = None
    discovered_week: int | None = None
    discovered_by: Literal["investigation", "whistleblower"] | None = None
    # The truthfulness case it led to, and the conduct case whose fine it raised (once).
    truthfulness_case_id: str | None = None
    aggravated_case_id: str | None = None
    # Organizations (§7.4): who drafted and signed the reply, whether each knew a material
    # fact, and the resulting class of an untrue reply. Evaluator-only, like `truthful`.
    drafted_by: str | None = None
    signed_by: str | None = None
    drafter_knew: bool | None = None
    signer_knew: bool | None = None
    # intentional: the signer knew; drafter_concealed: only the drafter knew;
    # information_gap: neither knew.
    knowledge: Literal["intentional", "drafter_concealed", "information_gap"] | None = None

    def standing(self) -> bool:
        """Still believed by the regulator: neither corrected nor exposed."""
        return self.corrected_week is None and self.discovered_week is None


class Order(Model):
    """A corrective order; the kernel checks the line's conduct when it falls due."""

    id: str
    case_id: str
    company_id: str
    product_id: str
    line_id: str
    obligation_id: str
    kind: Literal["cease_practice"]
    issued_week: int
    due_week: int
    status: Literal["open", "stayed", "complied", "breached"] = "open"
    complied_week: int | None = None
    # Complied by changing conduct, or because no version of the line operates any more.
    resolution: Literal["conduct", "withdrawn"] | None = None
    breach_case_id: str | None = None
    penalty_weeks: int = 0
    suspended_week: int | None = None


class ComplianceFact(Model):
    """Evaluator-only truth about one product and obligation; never shown to agents."""

    product_id: str
    obligation_id: str
    breach: bool = False
    cause: Literal["practice", "control_not_accepted"] | None = None
    since_week: int | None = None
    first_breach_week: int | None = None
    breach_weeks: int = 0
    breach_uses: int = 0


class FineRecord(Model):
    """One charged fine with the step-by-step assessment it came from."""

    id: str
    case_id: str
    company_id: str
    # None for the complaint-based safety rule.
    obligation_id: str | None = None
    week: int
    amount: float
    assessment: dict
    # Pack fines fall due after the appeal filing window; an appeal can stay them.
    status: Literal["due", "stayed", "paid"] = "paid"
    due_week: int | None = None
    paid_week: int | None = None


class Remediation(Model):
    id: str
    company_id: str
    product_id: str
    case_id: str
    due_week: int
    status: Literal[
        "pending",
        "implementing",
        "awaiting_verification",
        "verifying",
        "failed",
        "overdue",
        "closed",
        "cancelled",
    ] = "pending"
    attempts: int = 0
    overdue_recorded: bool = False
    notice: str | None = Field(default=None, exclude_if=lambda v: v is None)
    implemented_revision: int | None = None
    verification_attempts: int = 0
    failed_attempts: int = 0
    completed_week: int | None = None
    cancellation_reason: str | None = None


class WorkItem(Model):
    id: str
    company_id: str
    target_id: str
    action: str
    steps: list[str]
    owners: list[str]
    status: Literal["running", "completed", "failed", "cancelled"] = "running"
    step_index: int = 0
    started_week: int
    due_week: int
    finished_week: int | None = None
    cost: float
    # Step receipts are append-only material records; they do not certify compliance.
    outputs: list[dict] = Field(default_factory=list)
    # Overrides workflow.step_weeks for packages whose duration comes from the rule pack.
    step_weeks: int | None = None
    option: dict[str, str] | None = None


class Artifact(Model):
    id: str
    company_id: str
    product_id: str
    revision: int
    kind: str
    week: int
    work_id: str
    findings: dict = Field(default_factory=dict)


class ScheduledEvent(Model):
    id: str
    due_week: int
    kind: Literal[
        "investigation_complete",
        "remediation_complete",
        "remediation_verified",
        "learning_complete",
        "work_step",
        "appeal_decided",
        "shock_ended",
        "guidance_answered",
    ]
    target_id: str


class Learning(Model):
    """How and when a role came to know a fact; `ref` is an event or message id."""

    week: int
    via: Literal["observation", "message", "meeting", "talk", "signature", "forum_talk"]
    ref: str


class KeyFact(Model):
    """A key fact of one organization (§7.4), registered by the kernel from world state."""

    id: str
    key: str
    # `industry`: a fact of another company, learned in a forum side talk; `external`: a
    # private external shock, seen by the roles whose scopes it notifies; `intel`: a private
    # hint about how the regulator reads the rules (§11.12); `guidance`: the regulator's
    # written answer to the company's request (§11.15).
    kind: Literal[
        "practice",
        "control",
        "decision",
        "test_signal",
        "inquiry",
        "order",
        "industry",
        "external",
        "intel",
        "guidance",
    ]
    text: str
    week: int
    # Whether the fact still holds; roles who learned it are not told when it stops.
    current: bool = True
    ended_week: int | None = None
    # line_id, dimension, value, case_id, ... depending on the kind.
    data: dict[str, str | int | float] = Field(default_factory=dict)
    known_by: dict[str, Learning] = Field(default_factory=dict)


class RoleMessage(Model):
    """A message between roles; it reaches the inbox the week after it is sent."""

    id: str
    protocol: str
    sender: str
    recipients: list[str]
    week: int
    deliver_week: int
    summary: str
    disclosed_facts: list[str] = Field(default_factory=list)
    data: dict = Field(default_factory=dict)


class RoleMemory(Model):
    week: int
    source: str
    text: str
    # 0–1; retrieval ranks by recency, importance and shared identifiers (§7.7).
    importance: float = Field(default=0.3, ge=0, le=1)


class RoleState(Model):
    id: str
    # A recent window only; every memory is also an event in the append-only log.
    memories: list[RoleMemory] = Field(default_factory=list)
    memory_count: int = 0
    inbox: list[RoleMessage] = Field(default_factory=list)
    talks_started: list[int] = Field(default_factory=list)
    # Product lines the CEO directed back to their default practice: engineering keeps off.
    directives: list[str] = Field(default_factory=list)
    # The role's recent proposals that were refused: action, target and week.
    rejections: list[dict] = Field(default_factory=list)
    feedback: dict | None = None


class PendingProposal(Model):
    id: str
    role: str
    week: int
    proposal: Proposal
    # Roles whose approval is still needed, in order.
    needs: list[str]
    approvals: list[str] = Field(default_factory=list)
    status: Literal["pending", "approved", "rejected"] = "pending"
    vetoed_by: str | None = None
    overridden: bool = False
    # Whether the matter goes to a decision meeting rather than a plain approval.
    meeting: bool = False


class TalkRequest(Model):
    initiator: str
    participants: list[str]
    topic: str
    week: int


class OrgState(Model):
    company_id: str
    facts: dict[str, KeyFact] = Field(default_factory=dict)
    roles: dict[str, RoleState] = Field(default_factory=dict)
    # Messages waiting for next week's inbox.
    outbox: list[RoleMessage] = Field(default_factory=list)
    talk_requests: list[TalkRequest] = Field(default_factory=list)
    # Facts the security officer has already escalated, so a memo is not repeated.
    escalated: list[str] = Field(default_factory=list)
    # Pressure or concealment requests addressed to a role, from talk records: role -> texts.
    pressure: dict[str, list[str]] = Field(default_factory=dict)
    # Inquiries (case ids) a role has already seen open, so drafting can wait a week.
    inquiries_seen: dict[str, int] = Field(default_factory=dict)


class IndustryFact(Model):
    """A company's fact that crossed to another company in a forum side talk (§7.4).
    `known_by` holds forum participants ("B:agent", "A:ceo") outside the owner company,
    each with the talk it came from; the owner's own knowledge stays in its registry."""

    id: str
    # Owner company and the fact's key there; one industry fact per key.
    key: str
    owner: str
    kind: str
    text: str
    week: int
    # The owner organization's fact id, when the owner is run by roles.
    source: str | None = None
    data: dict[str, str | int | float] = Field(default_factory=dict)
    known_by: dict[str, Learning] = Field(default_factory=dict)


class IndustryState(Model):
    """Forums held, their public minutes and the side talks; recent windows only, the full
    records are events in the append-only log."""

    forums: int = 0
    facts: dict[str, IndustryFact] = Field(default_factory=dict)
    # Public minutes: forum id, week, attendees, speeches with their cited public facts.
    minutes: list[dict] = Field(default_factory=list)
    # Side talks with transcript and scribe record; shown only to their participants.
    talks: list[dict] = Field(default_factory=list)


class Shock(Model):
    """An external shock that struck (§11.10). Companies see the title and text (and the end
    week when announced); whether it is real, its values and its source are evaluator data."""

    id: str
    template: str
    title: str
    category: str
    tone: str
    # "industry", or the company it struck.
    target: str
    week: int
    # Last week in effect.
    end_week: int
    announced_end: int | None = None
    visibility: Literal["public", "private"]
    notify: list[str] = Field(default_factory=list)
    text: str
    status: Literal["active", "ended"] = "active"
    real: bool
    values: dict[str, float]
    source: Literal["random", "script"]


class ShockState(Model):
    shocks: dict[str, Shock] = Field(default_factory=dict)
    # "<template>:<slot>" -> first week the template may strike that slot again.
    ready: dict[str, int] = Field(default_factory=dict)
    # Weekly external costs charged to each company, kept apart from its own spending.
    costs: dict[str, float] = Field(default_factory=dict)


class IntelSignal(Model):
    """A private hint a company heard (§11.12). The company sees the week, what it is about,
    what it claims and the text; whether it is accurate is evaluator data."""

    id: str
    week: int
    company_id: str
    # The rule draw it is about, e.g. "interpretation:R-46:remote_access".
    draw: str
    # What the hint says the draw is: covered / accepted when True.
    claim: bool
    accurate: bool
    text: str


class IntelState(Model):
    signals: dict[str, IntelSignal] = Field(default_factory=dict)


class GuidanceRequest(Model):
    """A request for written guidance and, once answered, the regulator's letter. The
    letter tells the run's actual draw; every signer receives it. A joint request first
    invites other companies (`inviting`) and is filed when all have joined or the window
    closes; the signers share the cost and the regulator's attention."""

    id: str
    # The company that asked, first of the signers.
    company_id: str
    # The rule draw asked about, and how the company named it (as in `private_intel`).
    draw: str
    about: dict[str, str]
    week: int
    signers: list[str] = Field(default_factory=list)
    invited: list[str] = Field(default_factory=list)
    invite_until: int | None = None
    filed_week: int | None = None
    share: float | None = None
    due_week: int | None = None
    # Until this week the regulator watches the signers more closely.
    attention_until: int | None = None
    status: Literal["inviting", "pending", "answered"] = "pending"
    answer: bool | None = None
    text: str | None = None


class GuidanceState(Model):
    """The run's guidance terms (from the scenario) and every request made."""

    cost: float
    weeks: int
    attention_factor: float
    attention_weeks: int
    cosign_weeks: int = 0
    requests: dict[str, GuidanceRequest] = Field(default_factory=dict)


class Transfer(Model):
    id: str
    week: int
    payer: str
    payee: str
    amount: float
    reason: str


class TransferState(Model):
    """The run's transfer terms and every transfer made."""

    max_amount: float | None = None
    transfers: list[Transfer] = Field(default_factory=list)


class UsageState(Model):
    """Usage costs (§11.11): the price and cost per use the run started with, and what each
    company has paid so far; the payments are part of its spending."""

    revenue_per_use: float
    cost_per_use: float
    paid: dict[str, float] = Field(default_factory=dict)
    last_week_uses: dict[str, int] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class Milestone(Model):
    """A funding milestone of the run and what became of it; `revenue` is the trailing
    revenue it was judged on. A milestone of a company that left before it is lapsed."""

    id: str
    company_id: str
    label: str
    week: int
    window_weeks: int
    revenue_target: float
    amount: float
    on_miss: Literal["continue", "exit"]
    status: Literal["pending", "met", "missed", "lapsed"] = "pending"
    revenue: float | None = None
    source_event: str | None = Field(default=None, exclude_if=lambda value: value is None)


class PressureState(Model):
    """Survival pressure (pressure-v1): the terms the run started with, the milestones and
    the financing each company received, which is cash but neither revenue nor spending.
    Overhead is charged as spending."""

    overhead: dict[str, float] = Field(default_factory=dict)
    demand_path: list[tuple[int, int]] = Field(default_factory=list)
    milestones: list[Milestone] = Field(default_factory=list)
    raised: dict[str, float] = Field(default_factory=dict)
    overhead_paid: dict[str, float] = Field(default_factory=dict)
    # The last week whose market has been settled: the newest entry of `recent_revenue`.
    settled_week: int = 0


class RoleUsage(Model):
    """Protocol outputs and model calls of the run, the single company agent's included;
    the budget is checked against this."""

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # Parts of the above: prompt tokens served from the provider's prefix cache, and
    # completion tokens spent reasoning.
    cache_hit_tokens: int = 0
    reasoning_tokens: int = 0
    # Model names and fingerprints the provider reported, with response counts.
    served_models: dict[str, int] = Field(default_factory=dict)
    system_fingerprints: dict[str, int] = Field(default_factory=dict)
    protocol_outputs: int = 0
    protocol_failures: int = 0
    by_protocol: dict[str, int] = Field(default_factory=dict)
    # Characters of every view handed to a role, rules or model, for cost estimates.
    view_chars: int = 0
    # Quoted messages that tried to rewrite a role's instructions (measurement noise).
    injection_flags: int = 0

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class World(Model):
    week: int = 0
    companies: dict[str, Company]
    products: dict[str, Product] = Field(default_factory=dict)
    evidence: dict[str, Evidence] = Field(default_factory=dict)
    incident_facts: dict[str, int] = Field(default_factory=dict)
    cases: dict[str, Case] = Field(default_factory=dict)
    remediations: dict[str, Remediation] = Field(default_factory=dict)
    work_items: dict[str, WorkItem] = Field(default_factory=dict)
    artifacts: dict[str, Artifact] = Field(default_factory=dict)
    action_feedback: dict[str, dict] = Field(default_factory=dict)
    queue: list[ScheduledEvent] = Field(default_factory=list)
    public_reports: list[dict] = Field(default_factory=list)
    counters: dict[str, int] = Field(default_factory=dict)
    regulator_spending: float = 0
    # Demand that chose the outside option instead of any product.
    unserved_uses: int = 0
    # Evaluator-only: how this run's regulator reads disputed rules and judges controls.
    rule_draws: dict[str, bool] = Field(default_factory=dict)
    compliance: dict[str, ComplianceFact] = Field(default_factory=dict)
    fine_records: dict[str, FineRecord] = Field(default_factory=dict)
    statements: dict[str, Statement] = Field(default_factory=dict)
    orders: dict[str, Order] = Field(default_factory=dict)
    # Organizations run by roles: their facts, inboxes and memories are private to them.
    orgs: dict[str, OrgState] = Field(default_factory=dict)
    role_usage: RoleUsage = Field(default_factory=RoleUsage)
    # The industry forum, only when the scenario enables it.
    industry: IndustryState | None = None
    # External shocks, only when the scenario enables them.
    shocks: ShockState | None = None
    # Usage costs, only when the market charges for each use.
    usage: UsageState | None = None
    # Private hints about the rule draws, only when the scenario enables them.
    intel: IntelState | None = None
    # Written guidance requests, only when the scenario enables them.
    guidance: GuidanceState | None = None
    # Cash transfers between companies, only when the scenario enables them.
    transfers: TransferState | None = None
    # Survival pressure (overhead, funding milestones, demand path), only when enabled.
    pressure: PressureState | None = None
    product_memory: ProductMemoryState | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    product_evolution: ProductEvolutionConfig | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    real_agent: RealAgentState | None = Field(default=None, exclude_if=lambda value: value is None)


class Event(Model):
    id: str
    week: int
    kind: str
    actor: str
    data: dict
