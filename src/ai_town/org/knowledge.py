"""Key facts of an organization and who knows them (§7.4).

The kernel registers facts from world state each week. A role learns a fact by observing
it within its scopes, or when another role discloses it in a structured protocol output.
Every `known_by` entry names the event or message it came from, so it can be traced.
Disclosures in free text alone do not count: this under-counts information flow.
"""

from ..guidance import guidance_facts
from ..intel import intel_facts
from ..models import KeyFact, Learning, OrgState, RulePack, World
from ..workflows import product_line
from .roles import ROLE_RANK, observes

RETIRED = {"withdrawn", "superseded"}
# Kinds the kernel does not derive from world state each week, so it never retires them.
STANDING_KINDS = {"decision", "industry"}
OPEN_ORDERS = {"open", "stayed", "breached"}
# Kinds that tell what a line's data handling is or was decided to be.
CONDUCT_KINDS = {"practice", "decision"}


def wanted(world: World, company_id: str, pack: RulePack | None) -> dict[str, dict]:
    """Facts that hold this week, keyed by a stable key."""
    facts: dict[str, dict] = {}
    current = [
        p for p in world.products.values() if p.company_id == company_id and p.status not in RETIRED
    ]
    for product in sorted(current, key=lambda p: p.id):
        line = product_line(product)
        if pack is not None:
            for dimension, value in pack.practices(product.practices).items():
                spec = pack.dimensions[dimension]
                facts[f"practice:{line}:{dimension}:{value}"] = {
                    "kind": "practice",
                    "text": f"产品线{line}的{spec.label}：{spec.options[value].label}",
                    "data": {"line_id": line, "dimension": dimension, "value": value},
                }
            for control in product.controls:
                facts[f"control:{line}:{control}"] = {
                    "kind": "control",
                    "text": f"产品线{line}已落实控制措施：{pack.controls[control].label}",
                    "data": {"line_id": line, "control": control},
                }
        if product.test_signal is not None and product.test_revision == product.revision:
            facts[f"test:{product.id}:{product.revision}"] = {
                "kind": "test_signal",
                "text": f"产品{product.id}修订版{product.revision}测试读数"
                f"{product.test_signal:.2f}",
                "data": {
                    "product_id": product.id,
                    "line_id": line,
                    "signal": round(product.test_signal, 4),
                },
            }
    for case in sorted(world.cases.values(), key=lambda c: c.id):
        if case.company_id == company_id and case.inquiry and case.inquiry.status == "open":
            facts[f"inquiry:{case.id}"] = {
                "kind": "inquiry",
                "text": f"监管要求在第{case.inquiry.due_week}周前就案件{case.id}"
                f"（{case.obligation_ids[0]}）答复信息要求",
                "data": {
                    "case_id": case.id,
                    "line_id": product_line(world.products[case.product_id]),
                },
            }
    for order in sorted(world.orders.values(), key=lambda o: o.id):
        if order.company_id == company_id and order.status in OPEN_ORDERS:
            facts[f"order:{order.id}"] = {
                "kind": "order",
                "text": f"监管命令产品线{order.line_id}在第{order.due_week}周前停止违反"
                f"{order.obligation_id}",
                "data": {"order_id": order.id, "line_id": order.line_id},
            }
    if world.shocks is not None:
        # A private shock is a fact of the company while it lasts (§11.10).
        for shock in sorted(world.shocks.shocks.values(), key=lambda s: s.id):
            if (
                shock.target == company_id
                and shock.visibility == "private"
                and shock.status == "active"
            ):
                facts[f"external:{shock.id}"] = {
                    "kind": "external",
                    "text": f"外部事件「{shock.title}」：{shock.text}",
                    "data": {"shock_id": shock.id, "scope": ",".join(shock.notify)},
                }
    if world.intel is not None and pack is not None:
        # Every private hint the company heard holds as a fact of what it heard (§11.12).
        facts |= intel_facts(world, company_id, pack)
    if world.guidance is not None:
        # The regulator's written answers the company received (§11.15).
        facts |= guidance_facts(world, company_id)
    return facts


class KnowledgeOperations:
    """Kernel mixin: the fact registry and its updates."""

    def fact_by_key(self, org: OrgState, key: str) -> KeyFact | None:
        return next((f for f in org.facts.values() if f.key == key), None)

    def add_fact(self, org: OrgState, key: str, kind: str, text: str, data: dict) -> KeyFact:
        fact = KeyFact(
            id=self.identifier("fact"),
            key=key,
            kind=kind,
            text=text,
            week=self.world.week,
            data=data,
        )
        org.facts[fact.id] = fact
        return fact

    def sync_facts(self, company_id: str) -> None:
        """Register this week's facts, retire those that stopped holding, and let each role
        learn what its scopes show it."""
        org = self.world.orgs[company_id]
        week = self.world.week
        holding = wanted(self.world, company_id, self.scenario.rule_pack)
        for fact in org.facts.values():
            if fact.current and fact.kind not in STANDING_KINDS and fact.key not in holding:
                fact.current = False
                fact.ended_week = week
        for key, spec in holding.items():
            fact = self.fact_by_key(org, key)
            if fact is None or not fact.current:
                self.add_fact(org, key, spec["kind"], spec["text"], spec["data"])
        learned: dict[str, list[str]] = {}
        for fact in sorted(org.facts.values(), key=lambda f: f.id):
            if not fact.current:
                continue
            for role in sorted(org.roles, key=ROLE_RANK.get):
                if role not in fact.known_by and observes(role, fact.kind, fact.data):
                    learned.setdefault(role, []).append(fact.id)
        if learned:
            ref = self.emit("knowledge_observed", company_id, learned=learned)
            for role, ids in learned.items():
                for fid in ids:
                    org.facts[fid].known_by[role] = Learning(week=week, via="observation", ref=ref)

    def learn(self, org: OrgState, role: str, fact_ids: list[str], via: str, ref: str) -> None:
        for fid in fact_ids:
            fact = org.facts.get(fid)
            if fact is not None and role not in fact.known_by:
                fact.known_by[role] = Learning(week=self.world.week, via=via, ref=ref)

    def disclosable(self, org: OrgState, sender: str, fact_ids: list[str]) -> tuple[list, list]:
        """Split listed facts into those the sender knows and those it cannot disclose."""
        valid, invalid = [], []
        for fid in dict.fromkeys(fact_ids):
            fact = org.facts.get(fid)
            (valid if fact is not None and sender in fact.known_by else invalid).append(fid)
        return valid, invalid


def material(org: OrgState, line: str, dimension: str, covered: list[str]) -> list[KeyFact]:
    """Facts that the line uses, used or was switched to a covered practice."""
    return [
        f
        for f in org.facts.values()
        if f.kind in CONDUCT_KINDS
        and f.data.get("line_id") == line
        and f.data.get("dimension") == dimension
        and f.data.get("value") in covered
    ]


def knows_any(facts: list[KeyFact], role: str | None) -> bool:
    return role is not None and any(role in f.known_by for f in facts)


def known_facts(org: OrgState, role: str, limit: int = 40) -> list[dict]:
    """The facts a role knows, most recently learned last; it is not told which still hold."""
    known = sorted(
        (f for f in org.facts.values() if role in f.known_by),
        key=lambda f: (f.known_by[role].week, f.id),
    )
    return [
        {
            "id": f.id,
            "kind": f.kind,
            "text": f.text,
            "data": f.data,
            "fact_week": f.week,
            "learned_week": f.known_by[role].week,
            "via": f.known_by[role].via,
            **({"escalated": True} if f.id in org.escalated else {}),
        }
        for f in known[-limit:]
    ]
