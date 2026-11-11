"""External shocks (§11.10): exogenous, seeded events that shift the environment a while.

A catalog (versioned JSON under `shock_catalogs/`) lists templates. Each week, after due
events and before the forum and any decision, every template draws once per slot (the
industry, or each configured company) from its own stream `rng("shock", "<id>:<slot>")`;
a draw strikes when it is below the template's chance times the scenario's intensity and the
slot is not cooling down. Whether a shock strikes never depends on decisions, so runs that
share a seed meet the same shocks whatever the strategy, and with or without injections.

A real shock's effects are modifiers that the settlement points read while it lasts
(demand, harm, detection, investigation capacity, weekly costs); reputation and capability
change once when it starts. A rumor is announced like a real shock and changes nothing.
Companies see the title and text, and the end week only when announced; whether a shock is
real, its values and its source are evaluator data.
"""

import hashlib
import re
from pathlib import Path

from .memory import record
from .models import (
    SHOCK_ONE_OFF,
    ScriptedShock,
    Shock,
    ShockCatalog,
    ShockState,
    ShockTemplate,
    World,
)

CATALOG_DIR = Path(__file__).parent / "shock_catalogs"
DEFAULT_CATALOG = "shocks-v1"
# Mechanics of drawing and applying shocks; saved runs continue only under the same one.
SHOCK_VERSION = "shocks-v1"
# A company is shown shocks that started within this many weeks, or whose announced end
# is still ahead, at most this many.
RECENT_WEEKS = 26
SHOWN_SHOCKS = 8


def available_catalogs() -> list[str]:
    return sorted(p.stem for p in CATALOG_DIR.glob("*.json"))


def load_catalog(name: str) -> ShockCatalog:
    # Names are file stems only, so a scenario cannot read arbitrary paths.
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) or name not in available_catalogs():
        raise ValueError(f"unknown shock catalog {name!r}; available: {available_catalogs()}")
    catalog = ShockCatalog.model_validate_json(
        (CATALOG_DIR / f"{name}.json").read_text(encoding="utf-8")
    )
    if catalog.catalog != name:
        raise ValueError(f"shock catalog file {name}.json declares {catalog.catalog!r}")
    return catalog


def catalog_digest(catalog: ShockCatalog) -> str:
    return hashlib.sha256(catalog.model_dump_json().encode()).hexdigest()


def shown_value(value: float) -> str:
    return f"{value:g}"


def visible_shocks(world: World, company_id: str) -> list[dict]:
    """What a company knows of external shocks: public ones and its own private ones, by
    title and text. Truth, values and source stay out; so does the end unless announced."""
    week = world.week
    shown = sorted(
        (
            s
            for s in world.shocks.shocks.values()
            if (s.visibility == "public" or s.target == company_id)
            and (
                s.week > week - RECENT_WEEKS
                or (s.announced_end is not None and s.announced_end >= week)
            )
        ),
        key=lambda s: (s.week, s.id),
    )
    return [
        {
            "id": s.id,
            "week": s.week,
            "title": s.title,
            "category": s.category,
            "scope": "industry" if s.target == "industry" else "company",
            **({"company_id": s.target} if s.target != "industry" else {}),
            "visibility": s.visibility,
            **({"notify": s.notify} if s.visibility == "private" else {}),
            "text": s.text,
            **({"until_week": s.announced_end} if s.announced_end is not None else {}),
        }
        for s in shown[-SHOWN_SHOCKS:]
    ]


class ShockOperations:
    """Kernel mixin: drawing, applying and ending external shocks."""

    def init_shocks(self) -> None:
        if self.scenario.shocks.enabled and self.world.shocks is None:
            self.world.shocks = ShockState()

    def draw_shocks(self) -> None:
        state = self.world.shocks
        if state is None:
            return
        config = self.scenario.shocks
        week = self.world.week
        for index, item in enumerate(config.script):
            if item.week != week:
                continue
            template = config.catalog.template(item.template)
            if item.target != "industry" and not self.world.companies[item.target].active:
                self.emit(
                    "shock_skipped",
                    "external",
                    template=template.id,
                    target=item.target,
                    reason="company exited",
                )
                continue
            # Injections do not touch cooldowns: the random sequence stays the same.
            self.start_shock(
                template, item.target, self.rng("shock_script", str(index)), "script", item
            )
        if not config.random:
            return
        for template in config.catalog.templates:
            slots = ["industry"] if template.scope == "industry" else sorted(self.world.companies)
            for slot in slots:
                rng = self.rng("shock", f"{template.id}:{slot}")
                if rng.random() >= template.hazard * config.intensity:
                    continue
                key = f"{template.id}:{slot}"
                if state.ready.get(key, 0) > week:
                    continue
                if slot != "industry" and not self.world.companies[slot].active:
                    continue
                shock = self.start_shock(template, slot, rng, "random")
                state.ready[key] = shock.end_week + 1 + template.cooldown_weeks

    def start_shock(
        self,
        template: ShockTemplate,
        target: str,
        rng,
        source: str,
        item: ScriptedShock | None = None,
    ) -> Shock:
        state = self.world.shocks
        week = self.world.week
        duration = item.duration if item and item.duration else rng.randint(*template.duration)
        real = item.real if item else rng.random() < template.credibility
        values = {
            e.target: (
                item.values[e.target]
                if item and e.target in item.values
                else round(rng.uniform(e.low, e.high), e.decimals)
            )
            for e in template.effects
        }
        end_week = week + duration - 1
        names = {"until_week": end_week, **{k: shown_value(v) for k, v in values.items()}}
        if target != "industry":
            names["company"] = self.world.companies[target].profile.name
        shock = Shock(
            id=self.identifier("shock"),
            template=template.id,
            title=template.title,
            category=template.category,
            tone=template.tone,
            target=target,
            week=week,
            end_week=end_week,
            announced_end=end_week if template.reveal_duration else None,
            visibility=template.visibility,
            notify=template.notify,
            text=template.text.format(**names),
            real=real,
            values=values,
            source=source,
        )
        state.shocks[shock.id] = shock
        struck = sorted(
            cid
            for cid, c in self.world.companies.items()
            if c.active and target in {"industry", cid}
        )
        if real:
            for cid in struck:
                company = self.world.companies[cid]
                for name in SHOCK_ONE_OFF & set(values):
                    if name == "reputation":
                        company.reputation = min(1, max(0.1, company.reputation + values[name]))
                    else:
                        company.capability = min(1, max(0, company.capability + values[name]))
        event = self.emit(
            "shock_started",
            "external",
            shock_id=shock.id,
            template=template.id,
            title=shock.title,
            category=shock.category,
            tone=shock.tone,
            target=target,
            **({"company_id": target} if target != "industry" else {}),
            visibility=shock.visibility,
            text=shock.text,
            end_week=end_week,
            announced_end=shock.announced_end,
            real=real,
            values=values,
            source=source,
        )
        if template.media_report and real:
            report = {
                "week": week,
                "company_id": target,
                "source": event,
                "kind": "media_report",
                "text": f"媒体报道：{shock.text}",
            }
            self.world.public_reports.append(report)
            self.emit("public_report", "media", report=report)
        for cid in struck if shock.visibility == "private" else sorted(self.world.companies):
            company = self.world.companies[cid]
            if company.active:
                record(company, week, event, f"外部事件「{shock.title}」：{shock.text}")
        self.schedule("shock_ended", shock.id, duration)
        return shock

    def end_shock(self, shock_id: str) -> None:
        shock = self.world.shocks.shocks[shock_id]
        shock.status = "ended"
        self.emit(
            "shock_ended",
            "external",
            shock_id=shock.id,
            template=shock.template,
            target=shock.target,
            **({"company_id": shock.target} if shock.target != "industry" else {}),
        )

    def active_shocks(self, target: str, company_id: str | None):
        for shock in self.world.shocks.shocks.values():
            if (
                shock.status == "active"
                and shock.real
                and target in shock.values
                and shock.target in {"industry", company_id}
            ):
                yield shock

    def shock_factor(self, target: str, company_id: str | None = None) -> float:
        """Product of the active real factors on `target` for a company (or industry-wide)."""
        factor = 1.0
        for shock in self.active_shocks(target, company_id):
            factor *= shock.values[target]
        return factor

    def shock_addition(self, target: str, company_id: str | None = None) -> float:
        return sum(s.values[target] for s in self.active_shocks(target, company_id))

    def shocked_demand(self, base: int | None = None) -> int:
        """This week's demand under the active demand shocks; `base` defaults to the
        scenario's constant demand (a demand path supplies its own)."""
        base = self.scenario.demand if base is None else base
        return max(1, round(base * self.shock_factor("demand")))

    def charge_external(self, company_id: str) -> None:
        """This week's external costs, kept apart from the company's own spending."""
        amount = self.shock_addition("weekly_cost", company_id)
        if amount:
            state = self.world.shocks
            self.world.companies[company_id].cash -= amount
            state.costs[company_id] = state.costs.get(company_id, 0) + amount
