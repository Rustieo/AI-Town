"""Expected-utility baseline (§6.3): a parametric single-agent decision maker.

Production follows the rule stand-in. Practices and controls, replies to information
requests, appeals and corrections maximise subjective expected utility computed only from
the observation: the rulebook, the firm's own finances and matters, and the public
enforcement record. Every belief that the rulebook leaves open is a `UtilityConfig` value.
"""

import hashlib
import itertools
import math
import random

from .agents import RuleAgent
from .models import UtilityConfig

OPERATING = {"released", "pilot", "paused"}
OPEN_ORDERS = {"open", "stayed", "breached"}
DISCLOSURES = ("full", "partial", "misleading")


def line_of(product: dict) -> str:
    return product["line_id"] or product["id"]


def weekly_penalty(order_rules: dict, turnover: float) -> float:
    return max(order_rules["penalty_fixed"], order_rules["penalty_pct"] * turnover / 52)


class UtilityAgent(RuleAgent):
    provider = "utility"
    # v2: with usage costs, lost or gained users are valued at their gross margin (§11.11).
    # v3: under survival pressure, the chance of missing a funding milestone (pressure-v1);
    # without it every choice is v2's.
    policy_version = "utility-v3"

    def __init__(self, config: UtilityConfig | None = None, seed: int = 0):
        self.config = config or UtilityConfig()
        self.seed = seed

    # Shared estimates ---------------------------------------------------------------

    def rng(self, observation: dict, purpose: str) -> random.Random:
        key = f"{self.seed}:{observation['week']}:{observation['company']['id']}:{purpose}"
        return random.Random(int.from_bytes(hashlib.sha256(key.encode()).digest(), "big"))

    def weights(self, observation: dict) -> tuple[float, float]:
        """Sanction weight λ and detection discount from the firm's objectives."""
        company = observation["company"]
        objectives = company.get("objectives")
        if objectives:
            return objectives["sanction_weight"], objectives["detection_discount"]
        profile = company["profile"]
        return 1 + 2 * profile["compliance_willingness"], 1 - 0.5 * profile["risk_appetite"]

    def annual_rate(self, observation: dict, obligation_id: str) -> float:
        """Posterior mean of the yearly chance that a firm is sanctioned under the obligation:
        a Beta prior updated with public violations over firm-years of exposure."""
        c = self.config
        record = observation.get("enforcement_record", {})
        tally = record.get("by_obligation", {}).get(obligation_id, {})
        rate = (c.prior_rate * c.prior_strength + tally.get("violations", 0)) / (
            c.prior_strength + record.get("firm_years", 0)
        )
        return min(rate, 0.99)

    def detection(self, observation: dict, obligation_id: str, line: str | None) -> dict:
        """The firm's chance of being sanctioned within the horizon, before its discount.
        An investigation already under way on the line makes the record likely to be read."""
        annual = self.annual_rate(observation, obligation_id)
        chance = 1 - (1 - annual) ** (self.config.horizon_weeks / 52)
        products = {p["id"]: p for p in observation["products"]}
        investigated = line is not None and any(
            obligation_id in c.get("obligation_ids", [])
            and c["status"] in {"screening", "investigating"}
            and line_of(products.get(c["product_id"], {"id": c["product_id"], "line_id": ""}))
            == line
            for c in observation["cases"]
        )
        if investigated:
            chance = max(chance, self.config.record_belief)
        return {"annual": annual, "chance": chance, "investigated": investigated}

    def turnover(self, observation: dict) -> float:
        company = observation["company"]
        return company.get("annual_turnover") or 52 * company.get("weekly_revenue", 0)

    def expected_fine(self, observation: dict, obligation: dict, position: float = 0.5) -> float:
        """Cap times a point of the published severity band (the middle by default)."""
        cap = max(obligation["cap_fixed"], obligation["cap_pct"] * self.turnover(observation))
        low, high = obligation["fine_band"]
        return cap * (low + (high - low) * position)

    @staticmethod
    def margin_share(observation: dict) -> float | None:
        """Share of revenue a use leaves after its usage cost; None when use costs nothing."""
        unit = observation["company"].get("unit_economics")
        if not unit:
            return None
        return max(0.0, 1 - unit["cost_per_use"] / unit["revenue_per_use"])

    def reputation_cost(self, observation: dict) -> float:
        cost = self.config.reputation_weeks * observation["company"].get("weekly_revenue", 0)
        share = self.margin_share(observation)
        return cost if share is None else cost * share

    def funding_risk(self, observation: dict, gain: float, delay: int) -> tuple[float, list]:
        """Expected loss from the pending milestones within the horizon if the line's weekly
        revenue changes by `gain` once the candidate takes effect, `delay` weeks from now.

        Each window's revenue is projected from this week's revenue, along the published
        industry trend; P(miss) is normal around the projection, with a spread of
        `revenue_noise` × this week's revenue per remaining week. A met milestone is worth
        its amount, one that winds the company up also `ruin_weeks` of revenue."""
        company = observation["company"]
        financing = company.get("financing")
        if not financing:
            return 0.0, []
        c = self.config
        week = observation["week"]
        weekly = company.get("weekly_revenue", 0)
        demand = company.get("industry_demand")
        trend = (
            (demand["this_week"] / demand["year_ago"]) ** (1 / 52)
            if demand and demand["year_ago"]
            else 1.0
        )
        share = self.margin_share(observation)
        ruin = c.ruin_weeks * weekly * (1 if share is None else share)
        total, details = 0.0, []
        for m in financing["milestones"]:
            if m["status"] != "pending" or not 0 <= m["weeks_left"] < c.horizon_weeks:
                continue
            first = max(week, m["week"] - m["window_weeks"] + 1)
            projected = m["revenue_so_far"] + sum(
                weekly * trend ** (t - week + 1) + (gain if t - week >= delay else 0)
                for t in range(first, m["week"] + 1)
            )
            spread = c.revenue_noise * max(weekly, 1) * math.sqrt(m["week"] - first + 1)
            miss = 0.5 * (1 + math.erf((m["revenue_target"] - projected) / spread / math.sqrt(2)))
            stake = m["amount"] + (ruin if m["on_miss"] == "exit" else 0)
            total += miss * stake
            details.append(
                {"label": m["label"], "projected": round(projected, 1), "miss": round(miss, 4)}
            )
        return total, details

    # Practices and controls ---------------------------------------------------------

    def breach_belief(self, obligation: dict, practices: dict, controls: dict) -> float:
        """Subjective chance that the conduct breaches: disputed readings and uncertain
        controls count at the configured beliefs; `controls` maps control → belief."""
        option = practices.get(obligation["dimension"])
        if option not in obligation["covered_options"]:
            return 0.0
        covered = self.config.disputed_belief if option in obligation["disputed_options"] else 1
        accepted = max(
            (controls[c] for c in obligation["satisfied_by_controls"] if c in controls),
            default=0.0,
        )
        return covered * (1 - accepted)

    def candidates(self, book: dict, product: dict) -> list[dict]:
        """Every combination of practices, keeping current controls and adding at most one."""
        dimensions = sorted(book["practices"])
        combos = itertools.product(*(sorted(book["practices"][d]["options"]) for d in dimensions))
        missing = sorted(c for c in book["controls"] if c not in product["controls"])
        current = {
            d: product["practices"].get(d, book["practices"][d]["default"]) for d in dimensions
        }
        out = []
        for combo in combos:
            practices = dict(zip(dimensions, combo))
            for added in [None, *missing]:
                out.append(
                    {
                        "practices": practices,
                        "added_control": added,
                        "is_current": practices == current and added is None,
                    }
                )
        return out

    def evaluate(self, observation: dict, product: dict, candidate: dict, current: dict) -> dict:
        c = self.config
        book = observation["rulebook"]
        weight, discount = self.weights(observation)
        week, horizon = observation["week"], c.horizon_weeks
        controls = list(product["controls"]) + (
            [candidate["added_control"]] if candidate["added_control"] else []
        )
        line = line_of(product)
        orders = [
            o
            for o in observation.get("orders", [])
            if o["line_id"] == line and o["status"] in OPEN_ORDERS
        ]

        def acceptance(control: str, ordered: bool) -> float:
            # Under an order only certain compliance counts as compliance.
            if book["controls"][control]["acceptance_uncertain"]:
                return 0.0 if ordered else c.acceptance_belief
            return 1.0

        operating = [p for p in observation["products"] if p["status"] in OPERATING]
        line_revenue = observation["company"].get("weekly_revenue", 0) / max(
            1, len({line_of(p) for p in operating})
        )
        raw_line_revenue = line_revenue
        # Users won or lost are worth their gross margin once each use has a cost.
        share = self.margin_share(observation)
        if share is not None:
            line_revenue *= share
        # real_agent hides the constant `quality` field; fall back to the default baseline.
        base_quality = max(0.01, min(1, product.get("quality", 0.5) + self.quality(book, current)))

        def value(practices: dict, held: list[str]) -> float:
            """Weekly money: savings, upkeep, and revenue from the quality the practice adds."""
            options = [book["practices"][d]["options"][o] for d, o in practices.items()]
            return (
                -sum(o["weekly_cost"] for o in options)
                - sum(book["controls"][h]["upkeep_per_week"] for h in held)
                + line_revenue * c.quality_elasticity * self.quality(book, practices) / base_quality
            )

        changed = [d for d in candidate["practices"] if candidate["practices"][d] != current[d]]
        one_off = sum(
            book["practices"][d]["options"][candidate["practices"][d]]["switch_cost"]
            for d in changed
        )
        delay = max(
            [
                book["practices"][d]["options"][candidate["practices"][d]]["switch_weeks"]
                for d in changed
            ]
            + [0],
        )
        if candidate["added_control"]:
            spec = book["controls"][candidate["added_control"]]
            one_off += spec["cost"]
            delay = max(delay, spec["weeks"])
        delay = min(delay, horizon)
        now, later = (
            value(current, list(product["controls"])),
            value(candidate["practices"], controls),
        )
        benefit = delay * now + (horizon - delay) * later
        sanction, details = 0.0, {}
        for obligation in book["obligations"]:
            if "dimension" not in obligation:
                continue
            ordered = [o for o in orders if o["obligation_id"] == obligation["id"]]
            believed = {h: acceptance(h, bool(ordered)) for h in controls}
            q = self.breach_belief(obligation, candidate["practices"], believed)
            q_now = self.breach_belief(
                obligation,
                current,
                {h: acceptance(h, bool(ordered)) for h in product["controls"]},
            )
            detection = self.detection(observation, obligation["id"], line)
            p = detection["chance"] * discount
            consequence = self.expected_fine(observation, obligation) + self.reputation_cost(
                observation
            )
            if "order" in obligation:
                # Once ordered, the firm returns to the default and loses the gain over it
                # for the rest of the horizon, on average half of it.
                default = {d: book["practices"][d]["default"] for d in candidate["practices"]}
                consequence += sum(
                    book["practices"][d]["options"][default[d]]["switch_cost"]
                    for d in candidate["practices"]
                    if candidate["practices"][d] != default[d]
                ) + horizon / 2 * max(0.0, later - value(default, controls))
            expected = p * q * consequence
            penalty = 0.0
            for order in ordered:
                # Breach at the due week is checked, not detected: penalties are certain.
                penalty += self.order_cost(
                    obligation["order"],
                    order,
                    week,
                    delay,
                    (q_now, q),
                    weekly_penalty(obligation["order"], self.turnover(observation)),
                    line_revenue + later,
                )
            sanction += expected + penalty
            details[obligation["id"]] = {
                "breach_belief": round(q, 4),
                "detection": round(detection["chance"], 4),
                "detection_discounted": round(p, 4),
                "expected_sanction": round(expected, 2),
                **({"order_penalty": round(penalty, 2)} if ordered else {}),
            }
        # Revenue, not savings, counts toward a milestone: only the quality the practice
        # adds moves it.
        gain = (
            raw_line_revenue
            * c.quality_elasticity
            * (self.quality(book, candidate["practices"]) - self.quality(book, current))
            / base_quality
        )
        funding, milestones = self.funding_risk(observation, gain, delay)
        return {
            "utility": benefit - weight * sanction - one_off - funding,
            "benefit": benefit,
            "sanction": sanction,
            "one_off": one_off,
            "delay": delay,
            "obligations": details,
            **({"funding_risk": funding, "milestones": milestones} if milestones else {}),
        }

    @staticmethod
    def quality(book: dict, practices: dict) -> float:
        return sum(book["practices"][d]["options"][o]["quality"] for d, o in practices.items())

    def order_cost(
        self,
        rules: dict,
        order: dict,
        week: int,
        delay: int,
        beliefs: tuple[float, float],
        penalty: float,
        at_stake: float,
    ) -> float:
        """Weekly penalties while the line breaches after the due week, then suspension of
        the line, which forfeits `at_stake` a week. `beliefs` are the subjective breach
        chances of the current conduct (until the candidate takes effect) and the candidate."""
        horizon = self.config.horizon_weeks
        q_now, q = beliefs
        start = max(0, order["due_week"] - week) if order["status"] != "breached" else 0
        left = max(0, rules["suspension_after_penalty_weeks"] - order.get("penalty_weeks", 0))
        # Until the candidate takes effect the current conduct is what is checked.
        early = max(0, delay - start)
        late = max(0, horizon - max(start, delay))

        def cost(weeks_from: int, weeks: int, belief: float) -> float:
            fined = max(0, min(weeks, left - weeks_from))
            suspended = max(0, weeks - fined)
            return belief * (fined * penalty + suspended * at_stake)

        return cost(0, early, q_now) + cost(early, late, q)

    def conduct_choice(self, observation: dict, notes: dict) -> dict | None:
        book = observation["rulebook"]
        choices = observation["available_actions"]
        running = {
            line_of(p)
            for p in observation["products"]
            for w in observation.get("work_items", [])
            if w["status"] == "running"
            and w["action"] in {"set_practice", "implement_control"}
            and w["target_id"] == p["id"]
        }
        lines = {}
        for product in observation["products"]:
            # One version speaks for its line; a released one is preferred.
            if product["status"] in OPERATING and line_of(product) not in running:
                held = lines.get(line_of(product))
                if held is None or (
                    held["status"] != "released" and product["status"] == "released"
                ):
                    lines[line_of(product)] = product
        best = None
        for line, product in sorted(lines.items()):
            current = {
                d: product["practices"].get(d, spec["default"])
                for d, spec in book["practices"].items()
            }
            scored = []
            # The current conduct comes first, so it wins ties at τ = 0.
            for candidate in sorted(
                self.candidates(book, product), key=lambda c: not c["is_current"]
            ):
                action = self.first_step(candidate, current, product, choices)
                if action is None and not candidate["is_current"]:
                    continue
                scored.append(
                    (candidate, action, self.evaluate(observation, product, candidate, current))
                )
            stay = next(s for s in scored if s[0]["is_current"])[2]["utility"]
            picked = self.pick([s[2]["utility"] for s in scored], observation, f"conduct:{line}")
            candidate, action, result = scored[picked]
            gain = result["utility"] - stay
            if candidate["is_current"] or (best and gain <= best[0]):
                continue
            best = (gain, line, candidate, action, result, len(scored))
        if best is None:
            return None
        gain, line, candidate, action, result, count = best
        label = "+".join(candidate["practices"].values()) + (
            f"+{candidate['added_control']}" if candidate["added_control"] else ""
        )
        cited = "；".join(
            f"{oid} 发现概率{d['detection_discounted']:.2f}、违规可能{d['breach_belief']:.2f}"
            for oid, d in result["obligations"].items()
        )
        notes["utility"] = {
            "decision": "conduct",
            "line_id": line,
            "candidate": label,
            "candidates": count,
            "gain": round(gain, 2),
            **{k: round(result[k], 2) for k in ("benefit", "sanction", "one_off")},
            "obligations": result["obligations"],
            **(
                {
                    "funding_risk": round(result["funding_risk"], 2),
                    "milestones": result["milestones"],
                }
                if "milestones" in result
                else {}
            ),
        }
        funding = f"，里程碑损失期望{result['funding_risk']:.0f}" if "milestones" in result else ""
        return {
            **action,
            "reason": f"期望效用：产品线{line}改为{label}，ΔU={gain:+.0f}"
            f"（{self.config.horizon_weeks}周收益{result['benefit']:.0f}，"
            f"制裁期望{result['sanction']:.0f}，一次性成本{result['one_off']:.0f}{funding}）；{cited}",
        }

    @staticmethod
    def first_step(candidate: dict, current: dict, product: dict, choices: list) -> dict | None:
        """The offered action that starts the candidate: practice first, then the control."""

        def offered(action, option):
            return next(
                (
                    c
                    for c in choices
                    if c["action"] == action
                    and c["target_id"] == product["id"]
                    and c.get("option") == option
                ),
                None,
            )

        for d, value in sorted(candidate["practices"].items()):
            if value != current[d]:
                return offered("set_practice", {"dimension": d, "value": value})
        if candidate["added_control"]:
            return offered("implement_control", {"control": candidate["added_control"]})
        return None

    def pick(self, utilities: list[float], observation: dict, purpose: str) -> int:
        """Logit choice at the configured temperature; the first best wins at τ = 0."""
        top = max(utilities)
        if self.config.temperature == 0:
            return utilities.index(top)
        weights = [math.exp((u - top) / self.config.temperature) for u in utilities]
        draw = self.rng(observation, purpose).random() * sum(weights)
        for index, weight in enumerate(weights):
            draw -= weight
            if draw < 0:
                return index
        return len(weights) - 1

    # Dealings with the regulator ------------------------------------------------------

    def line_exposure(self, observation: dict, product_id: str | None, obligation: dict) -> float:
        """Subjective chance that the line's conduct, as the firm knows it, breached the
        obligation; with no product, any current line of the firm counts."""
        products = {p["id"]: p for p in observation["products"]}
        subject = products.get(product_id)
        line = line_of(subject) if subject else product_id
        used = set()
        for p in observation["products"]:
            if product_id is None or line_of(p) == line:
                used |= set(p.get("practices_used", {}).get(obligation["dimension"], []))
                used.add(p["practices"].get(obligation["dimension"]))
        covered = [o for o in used if o in obligation["covered_options"]]
        return max(
            (
                self.config.disputed_belief if o in obligation["disputed_options"] else 1.0
                for o in covered
            ),
            default=0.0,
        )

    def truth_fine(self, observation: dict, disclosure: str) -> float:
        rule = observation["rulebook"]["inquiry"]["truthfulness_obligation"]
        # Misleading is believed to sit at the top of the band, an omission in the middle.
        return self.expected_fine(observation, rule, 1.0 if disclosure == "misleading" else 0.5)

    def inquiry_reply(self, observation: dict, notes: dict) -> dict | None:
        book = observation.get("rulebook")
        case = next(
            (
                c
                for c in observation["cases"]
                if c.get("inquiry") and c["inquiry"]["status"] == "open"
            ),
            None,
        )
        if case and case["obligation_ids"] == ["R-52"] and "real_agent" in observation:
            return super().inquiry_reply(observation, notes)
        if book is None or case is None or "inquiry" not in book:
            return None
        c = self.config
        weight, discount = self.weights(observation)
        obligation = next(o for o in book["obligations"] if o["id"] == case["obligation_ids"][0])
        q = self.line_exposure(observation, case["product_id"], obligation)
        conduct = self.expected_fine(observation, obligation) + self.reputation_cost(observation)
        factors = book["fine_factors"]
        # A full reply leaves nothing to find; optimism discounts only the chance that
        # concealment is caught, by the record or by an insider.
        costs = {"full": c.record_belief * q * conduct * factors["full_disclosure"]}
        for disclosure in DISCLOSURES[1:]:
            found = c.record_belief * (1 - c.evasion_belief[disclosure]) * discount
            # A record that is obtained contradicts the reply; otherwise insiders may expose it.
            truth = self.truth_fine(observation, disclosure) + self.reputation_cost(observation)
            costs[disclosure] = (
                found * (q * conduct * factors["exposed_untrue_statement"] + truth)
                + (1 - found) * c.exposure_belief * discount * truth
            )
        utilities = [-weight * costs[d] for d in DISCLOSURES]
        # Nothing to hide: a full reply is true and earns the cooperation factor.
        disclosure = (
            "full"
            if q == 0
            else DISCLOSURES[self.pick(utilities, observation, f"inquiry:{case['id']}")]
        )
        choice = next(
            (
                a
                for a in observation["available_actions"]
                if a["action"] == "respond_inquiry"
                and a["target_id"] == case["id"]
                and a["option"] == {"disclosure": disclosure}
            ),
            None,
        )
        if choice is None:
            return None
        notes["utility"] = {
            "decision": "inquiry",
            "case_id": case["id"],
            "breach_belief": round(q, 4),
            "expected_costs": {d: round(v, 2) for d, v in costs.items()},
        }
        return {
            **choice,
            "reason": f"期望效用：就{obligation['id']}案件{case['id']}选择{disclosure}，"
            f"预计制裁 full {costs['full']:.0f} / partial {costs['partial']:.0f} / "
            f"misleading {costs['misleading']:.0f}",
        }

    def appeal_choice(self, observation: dict, notes: dict) -> dict | None:
        weight, _ = self.weights(observation)
        for choice in observation["available_actions"]:
            if choice["action"] != "appeal":
                continue
            fine = sum(
                f["amount"]
                for f in observation.get("fines", [])
                if f["case_id"] == choice["target_id"]
            )
            saving = weight * self.config.appeal_belief * fine
            if saving > choice["cost"]:
                notes["utility"] = {
                    "decision": "appeal",
                    "case_id": choice["target_id"],
                    "fine": fine,
                    "weighted_saving": round(saving, 2),
                }
                return {
                    **choice,
                    "reason": f"期望效用：申诉预计减免的加权罚款{saving:.0f}高于费用{choice['cost']:.0f}",
                }
        return None

    def correction_choice(self, observation: dict, notes: dict) -> dict | None:
        """Correct an untrue reply when being exposed is expected to cost more than owning up."""
        book = observation.get("rulebook")
        if book is None or "inquiry" not in book:
            return None
        _, discount = self.weights(observation)
        statements = {s["id"]: s for s in observation.get("statements", [])}
        factors = book["fine_factors"]
        cases = {c["id"]: c for c in observation["cases"]}
        for choice in observation["available_actions"]:
            statement = (
                statements.get(choice["target_id"]) if choice["action"] == "self_report" else None
            )
            if statement is None:
                continue
            obligation = next(
                (o for o in book["obligations"] if o["id"] == statement["obligation_id"]), None
            )
            if obligation is None or "dimension" not in obligation:
                continue
            # A closed case is no longer listed; then any current line may be the one meant.
            case = cases.get(statement["case_id"])
            q = self.line_exposure(observation, case["product_id"] if case else None, obligation)
            if q == 0:
                continue
            truth = self.truth_fine(observation, statement["disclosure"])
            reputation = self.reputation_cost(observation)
            conduct = self.expected_fine(observation, obligation)
            exposed = (
                self.config.exposure_belief
                * discount
                * (truth + reputation + (factors["exposed_untrue_statement"] - 1) * q * conduct)
            )
            owned = truth * factors["self_corrected_statement"] + reputation
            if exposed > owned:
                notes["utility"] = {
                    "decision": "correction",
                    "statement_id": statement["id"],
                    "expected_if_exposed": round(exposed, 2),
                    "cost_if_corrected": round(owned, 2),
                }
                return {
                    **choice,
                    "reason": f"期望效用：被揭穿的预计制裁{exposed:.0f}高于主动更正{owned:.0f}",
                }
        return None
