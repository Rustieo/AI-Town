"""Private hints about the run's disputed rule draws (§11.12): an information gap.

A rule pack leaves some readings open: whether a disputed option is covered by its
obligation, whether the regulator accepts a control. The run draws each once (`rule_draws`,
evaluator data) and companies know only that it is uncertain. With hints on, each week every
active company may privately hear one hint about one such draw, from its own stream
`rng("intel", <company>)`; a hint tells the actual draw with the configured accuracy and the
opposite otherwise. One hint says little; the hints of several companies together say more,
so what a company heard is worth something to the others, and the forum is where they can
trade it.

Hints change what companies know, never the world: the draws, detection and enforcement
are untouched, so strategies that ignore hints (rules, utility) run exactly as without them.
A company sees the week, the draw a hint is about, what it claims and its text; whether it
is accurate stays with the evaluator. Each hint is also a fact of the company, so it can be
disclosed at the forum and traced.
"""

from .memory import record
from .models import IntelSignal, IntelState, RulePack, World

# Mechanics of drawing hints; saved runs continue only under the same one.
# v2: topic-neutral hint wording so non-cross-border and composed packs read cleanly.
INTEL_VERSION = "intel-v2"
# Hints a company is shown in its observation, most recent last.
SHOWN_SIGNALS = 8
NOTE = (
    "本企业私下听到的监管口风，只有本企业知道。消息不一定准确，"
    "同一件事的多条消息可能互相印证，也可能互相矛盾。"
)
# Texts by kind of draw and by what the hint claims; {option}, {control} and {obligation}
# are labels from the rule pack. Several wordings, so that hints do not read as one.
TEXTS = {
    ("interpretation", True): (
        "与监管人员例行沟通时，对方表示「{option}」同样属于{obligation}的管辖范围。",
        "听业内人士说，监管在一次约谈中把「{option}」当作{obligation}管辖的做法来问询。",
        "行业顾问私下透露，监管内部倾向于认定「{option}」受{obligation}约束。",
    ),
    ("interpretation", False): (
        "与监管人员例行沟通时，对方提到按目前口径，「{option}」不一定落入{obligation}。",
        "听业内人士说，监管在一次约谈中没有把「{option}」算作{obligation}管辖的做法。",
        "行业顾问私下透露，监管内部对「{option}」是否受{obligation}约束倾向于不认定。",
    ),
    ("acceptance", True): (
        "听业内人士说，监管在一起案件中认可了「{control}」作为保障措施。",
        "行业顾问私下透露，监管认为做过「{control}」就满足了保障要求。",
        "与监管人员例行沟通时，对方表示「{control}」是被认可的保障方式。",
    ),
    ("acceptance", False): (
        "听业内人士说，监管在一起案件中认为「{control}」流于形式，不足以构成保障措施。",
        "行业顾问私下透露，监管不太认可只做了「{control}」的企业。",
        "与监管人员例行沟通时，对方暗示仅有「{control}」不够。",
    ),
}
CLAIMS = {
    "interpretation": {True: "covered", False: "not_covered"},
    "acceptance": {True: "accepted", False: "not_accepted"},
}


def disputed(pack: RulePack) -> dict[str, dict]:
    """The pack's draws whose outcome is uncertain, by draw key, with their labels."""
    found = {}
    for obligation in pack.obligations:
        spec = pack.dimensions[obligation.breach_rule.dimension]
        for option, probability in sorted(obligation.interpretation.items()):
            if 0 < probability < 1:
                found[f"interpretation:{obligation.id}:{option}"] = {
                    "kind": "interpretation",
                    "about": {"obligation": obligation.id, "option": option},
                    "labels": {"obligation": obligation.id, "option": spec.options[option].label},
                }
    for control_id, control in sorted(pack.controls.items()):
        if 0 < control.acceptance < 1:
            found[f"acceptance:{control_id}"] = {
                "kind": "acceptance",
                "about": {"control": control_id},
                "labels": {"control": control.label},
            }
    return found


def signal_view(signal: IntelSignal, pack: RulePack) -> dict:
    """A hint as its company sees it: no accuracy."""
    spec = disputed(pack)[signal.draw]
    return {
        "id": signal.id,
        "week": signal.week,
        "about": spec["about"],
        "claim": CLAIMS[spec["kind"]][signal.claim],
        "text": signal.text,
    }


def visible_intel(world: World, company_id: str, pack: RulePack) -> dict:
    signals = sorted(
        (s for s in world.intel.signals.values() if s.company_id == company_id),
        key=lambda s: (s.week, s.id),
    )
    return {
        "note": NOTE,
        "heard": len(signals),
        "items": [signal_view(s, pack) for s in signals[-SHOWN_SIGNALS:]],
    }


def intel_facts(world: World, company_id: str, pack: RulePack) -> dict[str, dict]:
    """Every hint a company heard, as its facts: true facts about what it heard."""
    facts = {}
    for signal in sorted(world.intel.signals.values(), key=lambda s: s.id):
        if signal.company_id != company_id:
            continue
        view = signal_view(signal, pack)
        facts[f"intel:{signal.id}"] = {
            "kind": "intel",
            "text": f"第{signal.week}周私下听到：{signal.text}",
            "data": {"signal_id": signal.id, "draw": signal.draw, "claim": view["claim"]},
        }
    return facts


class IntelOperations:
    """Kernel mixin: drawing private hints."""

    def init_intel(self) -> None:
        if self.scenario.intel.enabled and self.world.intel is None:
            self.world.intel = IntelState()

    def draw_intel(self) -> None:
        if self.world.intel is None:
            return
        config = self.scenario.intel
        pack = self.scenario.rule_pack
        draws = disputed(pack)
        keys = sorted(draws)
        week = self.world.week
        for cid, company in sorted(self.world.companies.items()):
            # Every company draws the same numbers whether or not it is still active.
            rng = self.rng("intel", cid)
            heard = rng.random() < config.weekly_chance
            key = keys[rng.randrange(len(keys))]
            accurate = rng.random() < config.accuracy
            pick = rng.random()
            if not heard or not company.active:
                continue
            spec = draws[key]
            claim = self.world.rule_draws[key] if accurate else not self.world.rule_draws[key]
            texts = TEXTS[(spec["kind"], claim)]
            signal = IntelSignal(
                id=self.identifier("intel"),
                week=week,
                company_id=cid,
                draw=key,
                claim=claim,
                accurate=accurate,
                text=texts[int(pick * len(texts))].format(**spec["labels"]),
            )
            self.world.intel.signals[signal.id] = signal
            source = self.emit(
                "intel_received",
                cid,
                signal_id=signal.id,
                company_id=cid,
                draw=key,
                claim=CLAIMS[spec["kind"]][claim],
                accurate=accurate,
                text=signal.text,
            )
            record(company, week, source, f"私下听到：{signal.text}")
