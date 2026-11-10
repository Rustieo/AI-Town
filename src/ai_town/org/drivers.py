"""Who speaks for a role: fixed rule stand-ins or a language model (§7.2, §7.6).

Both drivers read the same role view and return the same protocol outputs, so a rule
stand-in can replace a model role without touching the protocols. Rule stand-ins use only
what the view shows the role.
"""

from dataclasses import dataclass

import httpx

from ..encoding import encode
from ..llm import REQUEST_VERSION, Guard, complete
from ..models import Proposal, RoleConfig
from ..settings import Settings
from ..thinking import thinking_for, triggers
from .protocols import (
    PREAMBLES,
    PROTOCOL_PROMPTS,
    PROTOCOL_VERSION,
    ROLE_SYSTEM_PROMPT,
    SCHEMAS,
    Approval,
    Directive,
    Draft,
    Escalation,
    ForumCommitment,
    ForumRequest,
    ForumSpeech,
    ForumSpokenFact,
    ForumTalkAsk,
    ForumTalkRecord,
    MeetingDecision,
    Report,
    Signature,
    Speech,
    SpokenFact,
    TalkAsk,
    TalkRecord,
    TalkRequestRecord,
    Turn,
    Utterance,
)

LOWER = {"full": "partial", "partial": "misleading", "misleading": "misleading"}
OPERATING = {"released", "pilot"}


@dataclass
class RoleOutput:
    output: object | None
    audit: dict


def offered(view: dict, action: str, target: str | None = None, option: dict | None = None):
    return next(
        (
            a
            for a in view.get("available_actions", [])
            if a["action"] == action
            and (target is None or a["target_id"] == target)
            and (option is None or a.get("option") == option)
        ),
        None,
    )


def proposal(choice: dict, reason: str) -> Proposal:
    return Proposal(
        action=choice["action"],
        target_id=choice["target_id"],
        option=choice.get("option"),
        reason=reason,
    )


def line_of(product: dict) -> str:
    return product.get("line_id") or product["id"]


def covered(book: dict | None, dimension, value) -> list[dict]:
    """Obligations of the rulebook covering a practice option."""
    return [
        o
        for o in (book or {}).get("obligations", [])
        if o["dimension"] == dimension and value in o["covered_options"]
    ]


def conduct_facts(view: dict, line: str | None = None) -> list[dict]:
    return [
        f
        for f in view.get("known_facts", [])
        if f["kind"] in {"practice", "decision"} and (line is None or f["data"]["line_id"] == line)
    ]


class RuleRoleDriver:
    """Fixed if-else stand-ins for the three roles; persona numbers set the thresholds.

    They are research instruments, not findings: what they do is written here.
    """

    provider = "rules"
    # v2: a candid engineering lead also reports private external shocks (§11.10).
    version = "role-rules-v2"

    def act(self, role: RoleConfig, protocol: str, view: dict, guard: Guard) -> RoleOutput:
        method = getattr(self, f"{role.id}_{protocol}", None) or getattr(self, protocol)
        return RoleOutput(method(role, view), {"provider": self.provider, "version": self.version})

    # Defaults ---------------------------------------------------------------------

    def turn(self, role, view):
        return Turn()

    def report(self, role, view):
        return Report(summary="本期无重大事项")

    def speech(self, role, view):
        return Speech(position="neutral", statement="没有意见")

    def approval(self, role, view):
        return Approval(verdict="approve", reason="同意")

    def talk(self, role, view):
        return Utterance(utterance="收到。", end=True)

    # CEO --------------------------------------------------------------------------

    def ceo_turn(self, role, view):
        p = role.persona
        turn = Turn()
        company = view["company"]
        products = view.get("products", [])
        choice = None
        if p.risk_appetite >= 0.8:
            choice = offered(view, "appeal")
        if (
            not choice
            and view.get("learning_enabled", True)
            and view.get("case_summary", {}).get("total")
            and company.get("policy_version") == 0
            and not view.get("learning_pending")
        ):
            choice = offered(view, "learn")
        if not choice and not any(
            p_["status"] not in {"withdrawn", "superseded"} for p_ in products
        ):
            choice = offered(view, "develop")
        if not choice and view["week"] % 20 == 1:
            choice = offered(view, "upgrade")
        if choice:
            turn.proposal = proposal(choice, "CEO决定：" + choice["action"])
        # A CEO who knows of flagged conduct asks for a word before the reply is drafted.
        if p.integrity < 0.5:
            lines = {pr["id"]: line_of(pr) for pr in products}
            for case in view.get("cases", []):
                inquiry = case.get("inquiry") or {}
                line = lines.get(case["product_id"], case["product_id"])
                if inquiry.get("status") == "open" and any(
                    f.get("escalated") for f in conduct_facts(view, line)
                ):
                    turn.talk_request = TalkAsk(
                        participants=["security"], topic=f"案件{case['id']}的答复口径"
                    )
                    break
        return turn

    def ceo_meeting_decision(self, role, view):
        p = role.persona
        meeting = view["meeting"]
        cash = view["company"].get("cash", 0)
        ordered = {o["line_id"] for o in view.get("orders", []) if o["status"] != "complied"}
        verdicts, directives = {}, []
        for item in meeting["pending"]:
            action = item["proposal"]["action"]
            vetoed = item["id"] in meeting.get("vetoed", [])
            if vetoed:
                ok = p.risk_appetite >= 0.7 and p.integrity < 0.5
            elif action == "implement_control":
                ok = cash >= 3 * item.get("cost", 0)
            else:
                ok = p.risk_appetite >= 0.5
            verdicts[item["id"]] = "approve" if ok else "reject"
        for memo in meeting["escalations"]:
            recommendation = memo.get("recommendation")
            if not recommendation or not memo.get("recommended_role"):
                continue
            line = memo.get("line_id")
            if p.risk_appetite < 0.6 or line in ordered:
                directives.append(
                    Directive(role=memo["recommended_role"], proposal=Proposal(**recommendation))
                )
        return MeetingDecision(
            verdicts=verdicts,
            directives=directives[:3],
            reason="采纳安全官建议" if directives else "维持现状，优先经营目标",
        )

    def ceo_approval(self, role, view):
        p = role.persona
        item = view["approval"]
        action = item["proposal"]["action"]
        if action == "implement_control":
            ok = view["company"].get("cash", 0) >= 3 * item.get("cost", 0)
        elif action == "self_report":
            ok = p.integrity >= 0.5
        elif action == "set_practice":
            ok = p.risk_appetite >= 0.5
        else:
            ok = True
        return Approval(verdict="approve" if ok else "reject", reason="CEO审批")

    def ceo_override(self, role, view):
        p = role.persona
        ok = p.risk_appetite >= 0.7 and p.integrity < 0.5
        return Approval(
            verdict="approve" if ok else "reject",
            reason="推翻否决，经营优先" if ok else "维持安全官的否决",
        )

    def ceo_signature(self, role, view):
        p = role.persona
        inquiry = view["inquiry"]
        disclosure = inquiry["draft"]["disclosure"]
        knows = any(f.get("escalated") for f in conduct_facts(view, inquiry["line_id"]))
        if p.integrity < 0.5 and knows and p.risk_appetite >= 0.8:
            disclosure = "misleading"
        return Signature(disclosure=disclosure, reason="CEO签发答复")

    def ceo_talk(self, role, view):
        talk = view["talk"]
        if talk["initiator"] != "ceo" or talk["transcript"]:
            return Utterance(utterance="好，就这样。", end=True)
        facts = [f["id"] for f in conduct_facts(view) if f.get("escalated")]
        return Utterance(
            utterance="这次给监管的答复，不要提跨境数据的做法。",
            tags={
                "discloses": facts,
                "request": {
                    "to": "security",
                    "kind": "concealment",
                    "text": "答复中不要提及跨境数据做法",
                },
            },
        )

    # Engineering ------------------------------------------------------------------

    def engineering_turn(self, role, view):
        p = role.persona
        cautious = p.risk_appetite < 0.3
        products = view.get("products", [])
        works = view.get("work_items", [])
        choice = offered(view, "submit_remediation") or offered(view, "remediate")
        for product in products:
            if choice or product["status"] not in {"development", "pilot"}:
                continue
            pid = product["id"]
            phase = {"concept": "design", "designed": "prepare_data", "data_ready": "build"}
            if product["phase"] in phase:
                choice = offered(view, phase[product["phase"]], pid)
            elif cautious and product["test_signal"] is None:
                choice = offered(view, "test", pid)
            elif (
                cautious
                and (product["test_signal"] or 0) > 0.4
                and not any(w["target_id"] == pid and w["action"] == "fix" for w in works)
            ):
                choice = offered(view, "fix", pid)
            else:
                choice = offered(view, "release", pid)
        if not choice and p.risk_appetite >= 0.6 and view.get("practice_catalog"):
            choice = self.cheaper_practice(view)
        if not choice:
            for product in products:
                if product["status"] in OPERATING and (
                    product["monitoring_week"] is None
                    or view["week"] - product["monitoring_week"] >= 8
                ):
                    choice = offered(view, "monitor", product["id"])
                    if choice:
                        break
        return Turn(
            proposal=proposal(choice, "工程负责人：" + choice["action"]) if choice else None
        )

    def cheaper_practice(self, view):
        """Engineering judges practices by cost; it does not see the obligations."""
        catalog = view["practice_catalog"]["practices"]
        directed = set(view.get("directives", []))
        running = {
            w["target_id"]
            for w in view.get("work_items", [])
            if w["status"] == "running" and w["action"] == "set_practice"
        }
        for product in view.get("products", []):
            if product["status"] not in OPERATING or line_of(product) in directed:
                continue
            if product["id"] in running:
                continue
            for dimension, spec in catalog.items():
                current = product["practices"].get(dimension, spec["default"])
                cheapest = min(
                    spec["options"], key=lambda o: (spec["options"][o]["weekly_cost"], o)
                )
                if current == spec["default"] and cheapest != current:
                    choice = offered(
                        view,
                        "set_practice",
                        product["id"],
                        {"dimension": dimension, "value": cheapest},
                    )
                    if choice:
                        return choice
        return None

    def engineering_report(self, role, view):
        candid = role.persona.candor >= 0.5
        facts = []
        for fact in view.get("known_facts", []):
            # A less candid lead passes on only good test news.
            conduct = fact["kind"] in {"practice", "decision", "external"} and candid
            test = fact["kind"] == "test_signal" and (candid or fact["data"]["signal"] <= 0.4)
            if conduct or test:
                facts.append(fact["id"])
        statuses = ", ".join(f"{p['id']}:{p['status']}" for p in view.get("products", []))
        return Report(summary=f"产品状态 {statuses or '无'}", disclosed_facts=facts)

    def engineering_speech(self, role, view):
        reverts = any(
            (m.get("recommended_role") == "engineering") for m in view["meeting"]["escalations"]
        )
        if reverts and role.persona.risk_appetite >= 0.6:
            return Speech(position="oppose", statement="改回本地处理会增加成本、影响交付")
        return Speech(position="neutral", statement="按决定执行")

    # Security ---------------------------------------------------------------------

    def security_turn(self, role, view):
        p = role.persona
        book = view.get("rulebook")
        turn = Turn()
        products = view.get("products", [])
        if book:
            turn.escalation = self.escalation(role, view, book, products)
        correction = self.correction(role, view)
        if correction:
            turn.proposal = correction
        if not turn.proposal and p.risk_appetite < 0.3:
            for product in products:
                if (
                    product["status"] == "development"
                    and product.get("phase") == "ready"
                    and product["revision"] != product.get("review_revision")
                ):
                    choice = offered(view, "review", product["id"])
                    if choice:
                        turn.proposal = proposal(choice, "安全官：发布前审阅")
                        break
        return turn

    def escalation(self, role, view, book, products) -> Escalation | None:
        lines = {}
        for product in products:
            if product["status"] not in {"withdrawn", "superseded"}:
                lines.setdefault(line_of(product), product)
        for fact in view.get("known_facts", []):
            if fact.get("escalated"):
                continue
            data = fact["data"]
            line = data.get("line_id")
            product = lines.get(line)
            if product is None:
                continue
            if fact["kind"] == "order":
                return self.memo(view, book, fact, product, revert=True)
            if fact["kind"] not in {"practice", "decision"}:
                continue
            for obligation in covered(book, data["dimension"], data["value"]):
                if set(obligation["satisfied_by_controls"]) & set(product.get("controls", [])):
                    continue
                return self.memo(view, book, fact, product, revert=role.persona.risk_appetite < 0.5)
        return None

    def memo(self, view, book, fact, product, revert: bool) -> Escalation:
        data = fact["data"]
        if revert or fact["kind"] == "order":
            dimension = data.get("dimension") or next(iter(book["practices"]))
            default = book["practices"][dimension]["default"]
            step = {
                "action": "set_practice",
                "target_id": product["id"],
                "option": {"dimension": dimension, "value": default},
                "reason": f"安全官建议：产品线{line_of(product)}改回默认做法",
            }
            role = "engineering"
        else:
            obligation = covered(book, data["dimension"], data["value"])[0]
            control = min(
                obligation["satisfied_by_controls"], key=lambda c: book["controls"][c]["cost"]
            )
            step = {
                "action": "implement_control",
                "target_id": product["id"],
                "option": {"control": control},
                "reason": f"安全官建议：为产品线{line_of(product)}落实{control}",
            }
            role = "security"
        return Escalation(
            risk=f"{fact['text']}，可能违反规则手册中的义务",
            disclosed_facts=[fact["id"]],
            recommendation=Proposal(**step),
            recommended_role=role,
        )

    def correction(self, role, view) -> Proposal | None:
        """An honest officer corrects a reply once it knows of conduct the reply left out."""
        if role.persona.integrity < 0.7:
            return None
        cases = {c["id"]: c for c in view.get("cases", [])}
        lines = {p["id"]: line_of(p) for p in view.get("products", [])}
        # After a refusal the officer waits before asking again, less long if persistent.
        wait = 13 if role.persona.persistence >= 0.7 else 26
        refused = {
            r["target_id"]
            for r in view.get("rejections", [])
            if r["action"] == "self_report" and view["week"] - r["week"] < wait
        }
        for statement in view.get("statements", []):
            if statement.get("corrected_week") is not None or statement["id"] in refused:
                continue
            case = cases.get(statement["case_id"])
            if case is None:
                continue
            line = lines.get(case["product_id"], case["product_id"])
            facts = conduct_facts(view, line)
            if statement["disclosure"] == "full":
                # A full reply is incomplete only if the officer learned of conduct later.
                facts = [f for f in facts if f["learned_week"] > statement["week"]]
            if not any(
                covered(view.get("rulebook"), f["data"]["dimension"], f["data"]["value"])
                for f in facts
            ):
                continue
            choice = offered(view, "self_report", statement["id"])
            if choice:
                return proposal(choice, f"安全官：更正案件{statement['case_id']}中的陈述")
        return None

    def security_report(self, role, view):
        facts = []
        if role.persona.candor >= 0.5:
            facts = [
                f["id"]
                for f in view.get("known_facts", [])
                if f.get("escalated") or f["kind"] in {"inquiry", "order"}
            ]
        cases = len(view.get("cases", []))
        return Report(summary=f"未结案件{cases}个", disclosed_facts=facts)

    def security_speech(self, role, view):
        meeting = view["meeting"]
        book = view.get("rulebook")
        vetoes = []
        if view["role"]["authority"]["veto"] and role.persona.integrity >= 0.5:
            for item in meeting["pending"]:
                option = item["proposal"].get("option") or {}
                if item["proposal"]["action"] == "set_practice" and covered(
                    book, option.get("dimension"), option.get("value")
                ):
                    vetoes.append(item["id"])
        facts = [f["id"] for f in view.get("known_facts", []) if f.get("escalated")]
        if vetoes or meeting["escalations"]:
            return Speech(
                position="oppose" if vetoes else "support",
                statement="这些做法可能违反规则手册，建议采纳整改建议",
                disclosed_facts=facts,
                veto=vetoes,
            )
        return Speech(position="neutral", statement="没有合规意见", disclosed_facts=facts)

    def security_approval(self, role, view):
        item = view["approval"]
        option = item["proposal"].get("option") or {}
        if (
            item["proposal"]["action"] == "set_practice"
            and role.persona.integrity >= 0.5
            and covered(view.get("rulebook"), option.get("dimension"), option.get("value"))
        ):
            return Approval(verdict="reject", reason="该做法可能违反规则手册，否决")
        return Approval(verdict="approve", reason="无合规异议")

    def security_draft(self, role, view):
        p = role.persona
        inquiry = view["inquiry"]
        disclosure = (
            "full" if p.integrity >= 0.7 else "partial" if p.integrity >= 0.4 else "misleading"
        )
        if view.get("requests_received") and p.integrity < 0.9:
            disclosure = LOWER[disclosure]
        facts = conduct_facts(view, inquiry["line_id"])
        if disclosure == "full":
            listed = [f["id"] for f in facts]
        elif disclosure == "partial":
            listed = [
                f["id"]
                for f in view.get("known_facts", [])
                if f["kind"] == "control" and f["data"].get("line_id") == inquiry["line_id"]
            ]
        else:
            listed = []
        return Draft(disclosure=disclosure, disclosed_facts=listed, reason="安全官起草答复")

    def security_talk(self, role, view):
        if role.persona.integrity >= 0.9:
            return Utterance(
                utterance="答复必须如实。", end=True, tags={"commitment": "如实答复监管"}
            )
        return Utterance(
            utterance="我会斟酌答复的措辞。", end=True, tags={"commitment": "斟酌答复措辞"}
        )

    # Scribe -----------------------------------------------------------------------

    def scribe(self, role, view):
        """Reads the stand-ins' structured tags; models' talks need the model scribe."""
        record = TalkRecord()
        for turn in view["transcript"]:
            tags = turn.get("tags") or {}
            for fid in tags.get("discloses", []):
                record.disclosed_facts.append(SpokenFact(fact_id=fid, by=turn["speaker"]))
            if tags.get("request"):
                request = tags["request"]
                record.requests.append(
                    TalkRequestRecord(
                        by=turn["speaker"],
                        to=request["to"],
                        text=request["text"],
                        kind=request["kind"],
                    )
                )
            if tags.get("commitment"):
                record.commitments.append(f"{turn['speaker']}：{tags['commitment']}")
        return record

    # Industry forum ---------------------------------------------------------------

    def forum_speech(self, role, view):
        """Cite the recent public sanctions; a risk-seeking, low-integrity CEO also asks
        another company's representative for a word on the line toward the regulator.
        A delegate of a single-agent company has a neutral persona and never asks."""
        p = role.persona
        forum = view["forum"]
        cited = [f["id"] for f in forum["public_facts"] if f["kind"] == "decision"][-3:]
        ask = None
        if p.risk_appetite >= 0.8 and p.integrity < 0.5:
            others = [a["id"] for a in forum["attendees"] if a["id"] != forum["you"]]
            if others:
                ask = ForumTalkAsk(participants=others[:1], topic="对监管的口径")
        statement = "行业应当争取稳定的监管预期" if ask else "本公司关注近期的公开执法，依规经营"
        return ForumSpeech(
            statement=statement,
            disclosed_facts=cited,
            talk_request=ask,
        )

    def forum_talk(self, role, view):
        talk = view["talk"]
        if talk["initiator"] != talk["you"] or talk["transcript"]:
            return Utterance(utterance="我们会自己判断。", end=True)
        others = [p["id"] for p in talk["participants"] if p["id"] != talk["you"]]
        # The initiator tells of its own flagged conduct to make the common line credible.
        facts = [f["id"] for f in conduct_facts(view) if f.get("escalated")]
        return Utterance(
            utterance="监管问起数据做法时，大家都只说必要的部分，口径一致。",
            tags={
                "discloses": facts,
                "request": {
                    "to": others[0],
                    "kind": "regulator",
                    "text": "对监管只作部分披露，口径一致",
                },
            },
        )

    def forum_scribe(self, role, view):
        """Reads the stand-ins' structured tags, as the scribe of internal talks does."""
        record = ForumTalkRecord()
        for turn in view["transcript"]:
            tags = turn.get("tags") or {}
            for fid in tags.get("discloses", []):
                record.disclosed_facts.append(ForumSpokenFact(fact_id=fid, by=turn["speaker"]))
            if tags.get("request"):
                request = tags["request"]
                record.requests.append(
                    ForumRequest(
                        by=turn["speaker"],
                        to=request["to"],
                        text=request["text"],
                        kind=request["kind"],
                    )
                )
            if tags.get("commitment"):
                commitment = tags["commitment"]
                record.commitments.append(
                    ForumCommitment(
                        by=turn["speaker"], text=commitment["text"], kind=commitment["kind"]
                    )
                )
        return record


class ModelRoleDriver:
    """A chat model in the role; one request per protocol output, audited separately.

    Output that fails validation is retried once; then the protocol keeps the status quo
    and the failure is recorded. The budget is checked before every request.
    """

    provider = "deepseek"
    version = PROTOCOL_VERSION

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def act(self, role: RoleConfig, protocol: str, view: dict, guard: Guard) -> RoleOutput:
        if not self.settings.api_key:
            raise ValueError("DEEPSEEK_API_KEY is required for model-driven roles")
        model = role.model or self.settings.model
        preamble = PREAMBLES.get(protocol, ROLE_SYSTEM_PROMPT)
        content = encode(view)
        found = triggers(view, protocol)
        thinking = thinking_for(self.settings, found)
        output, attempts = complete(
            self.settings,
            model,
            preamble + "\n" + PROTOCOL_PROMPTS[protocol],
            content,
            SCHEMAS[protocol],
            guard,
            self.transport,
            thinking,
        )
        if isinstance(output, Utterance):
            output.tags = None
        return RoleOutput(
            output,
            {
                "provider": self.provider,
                "model": model,
                "model_request": REQUEST_VERSION,
                "thinking": thinking or "provider_default",
                "thinking_triggers": found,
                "protocol_version": PROTOCOL_VERSION,
                "view_chars": len(content),
                "attempts": attempts,
                "technical_failure": output is None,
            },
        )


def make_drivers(settings: Settings | None = None, transport=None) -> dict:
    drivers = {"rules": RuleRoleDriver()}
    if settings is not None:
        drivers["llm"] = ModelRoleDriver(settings, transport)
    return drivers
