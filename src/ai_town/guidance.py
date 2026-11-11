"""Written guidance from the regulator (§11.15, §11.16): asking how a disputed rule is read.

The private hints of §11.12 are hearsay, and companies at the forum kept asking each other
for something in writing; one proposed a joint letter to the regulator, which the run had
no way to send. With guidance on, a single-agent company may request a written opinion on
one of the rule pack's disputed draws (`request_guidance`, option as in `private_intel`'s
`about`). It pays `cost` at once; `weeks` later the regulator answers in writing, and the
answer tells the run's actual draw. Asking draws attention: until `attention_until` the
chance of an own-volition inquiry into any of the company's products is multiplied by
`attention_factor`, whatever the company does meanwhile. One request per draw may be pending
at a time for each company.

A request may name other single-agent companies as `cosigners` ("B,C"). It is then an
invitation: each invited company may join (`join_guidance`) within `cosign_weeks`. When all
have joined, or the window closes, the request is filed with whoever signed; the signers
share the cost equally (charged at filing), each receives the letter and each is watched.
If nobody joins, the company that asked files alone and pays the whole cost.

The letter is each signer's own fact ("监管书面答复……"), private until a signer tells it
at the forum, where the kernel delivers its exact text; so one company's question can
answer everyone's, and whoever asks bears the attention. Organizations cannot ask or join
yet: a role's authority lists its actions, and adding one would change their views when
guidance is off. The rule stand-ins and the utility baseline never ask.
"""

from .intel import disputed
from .memory import record
from .models import GuidanceRequest, GuidanceState, RulePack, World

# Mechanics of requests, answers and attention; saved runs continue only under the same one.
# v2: joint requests (cosigners, join_guidance, shared cost and attention).
# v3: every signer remembers the filing, with its share and the week of the answer.
GUIDANCE_VERSION = "guidance-v3"
ACTION = "request_guidance"
JOIN = "join_guidance"
# The regulator's letters, by kind of draw and by the actual draw.
TEXTS = {
    ("interpretation", True): (
        "监管书面答复：「{option}」属于{obligation}的管辖范围，采用这种做法须具备被认可的保障措施。"
    ),
    ("interpretation", False): "监管书面答复：「{option}」不属于{obligation}的管辖范围。",
    ("acceptance", True): "监管书面答复：「{control}」可以作为{obligation}要求的保障措施。",
    ("acceptance", False): "监管书面答复：仅有「{control}」不足以构成{obligation}要求的保障措施。",
}
NOTE = (
    "可以就规则手册中的争议事项（disputed_options、acceptance_uncertain 的控制措施）向监管申请"
    "书面意见：动作 request_guidance，option 写成 options 中列出的形式。答复是监管的正式口径，"
    "只有申请者收到，可以在论坛上告诉别家。申请会让监管更关注申请者，此后一段时间其产品"
    "被主动调查的可能增加。"
)
JOINT_NOTE = (
    '可以联合申请：在 option 中再加 "cosigners": "B,C"（其他企业 id，逗号分隔）。被邀请的企业'
    "在 join_weeks 周内可用 join_guidance（target_id 为申请 id）加入；全部加入或期满后正式提交，"
    "费用由签署方平摊，答复每家一份，监管关注也落到每一家；无人加入则由发起方独自承担全部费用。"
)


def items(pack: RulePack) -> dict[str, dict]:
    """What a company may ask about: the pack's disputed draws, with the obligation a
    control answers to."""
    found = {}
    for key, spec in disputed(pack).items():
        labels = dict(spec["labels"])
        if spec["kind"] == "acceptance":
            control = spec["about"]["control"]
            labels["obligation"] = next(
                o.id for o in pack.obligations if control in o.breach_rule.unless_controls
            )
        found[key] = {**spec, "labels": labels}
    return found


def split_option(option: dict | None) -> tuple[dict, list[str]]:
    """A request option as what it asks about and the companies it invites."""
    option = dict(option or {})
    cosigners = option.pop("cosigners", "")
    names = [c.strip() for c in str(cosigners).split(",") if c.strip()]
    return option, names


def draw_of(pack: RulePack, about: dict | None) -> str | None:
    """The draw a request option names (invitations aside), or None."""
    asked, _ = split_option(about)
    return next((k for k, s in items(pack).items() if s["about"] == asked), None)


def pending(world: World, company_id: str) -> set[str]:
    """Draws on which a company has signed a request not yet answered."""
    return {
        r.draw
        for r in world.guidance.requests.values()
        if company_id in r.signers and r.status in {"inviting", "pending"}
    }


def invitations(world: World, company_id: str) -> list[GuidanceRequest]:
    """Open invitations a company may still accept."""
    return [
        r
        for r in sorted(world.guidance.requests.values(), key=lambda r: r.id)
        if r.status == "inviting"
        and company_id in r.invited
        and company_id not in r.signers
        and world.week <= r.invite_until
    ]


def visible_guidance(world: World, company_id: str, pack: RulePack) -> dict:
    """The company's requests, invitations and letters, and the terms of asking."""
    state = world.guidance
    own = sorted(
        (r for r in state.requests.values() if company_id in r.signers), key=lambda r: r.id
    )
    return {
        "note": NOTE + (JOINT_NOTE if state.cosign_weeks else ""),
        "cost": state.cost,
        "answer_weeks": state.weeks,
        **({"join_weeks": state.cosign_weeks} if state.cosign_weeks else {}),
        "options": [s["about"] for s in items(pack).values()],
        "pending": [
            {
                "id": r.id,
                "about": r.about,
                "status": r.status,
                "signers": r.signers,
                **(
                    {"invited": r.invited, "invite_until": r.invite_until}
                    if r.status == "inviting"
                    else {"due_week": r.due_week, "share": r.share}
                ),
            }
            for r in own
            if r.status in {"inviting", "pending"}
        ],
        "invitations": [
            {
                "id": r.id,
                "from": r.company_id,
                "about": r.about,
                "signers": r.signers,
                "invited": r.invited,
                "join_until": r.invite_until,
                "share_if_all_join": round(state.cost / (len(r.invited) + 1), 2),
            }
            for r in invitations(world, company_id)
        ],
        "letters": [
            {"id": r.id, "about": r.about, "week": r.due_week, "signers": r.signers, "text": r.text}
            for r in own
            if r.status == "answered"
        ],
    }


def guidance_facts(world: World, company_id: str) -> dict[str, dict]:
    """Every letter a company received, as its facts."""
    return {
        f"guidance:{r.id}": {
            "kind": "guidance",
            "text": f"第{r.due_week}周{r.text}",
            "data": {"request_id": r.id, "draw": r.draw},
        }
        for r in sorted(world.guidance.requests.values(), key=lambda r: r.id)
        if company_id in r.signers and r.status == "answered"
    }


class GuidanceOperations:
    """Kernel mixin: requests and invitations, filing, answers and attention."""

    def init_guidance(self) -> None:
        config = self.scenario.guidance
        if config.enabled and self.world.guidance is None:
            self.world.guidance = GuidanceState(
                cost=config.cost,
                weeks=config.weeks,
                attention_factor=config.attention_factor,
                attention_weeks=config.attention_weeks,
                cosign_weeks=config.cosign_weeks,
            )

    def request_guidance(self, cid: str, option: dict) -> None:
        """A solo request is filed at once (its cost was charged with the action); a joint
        one invites its cosigners first."""
        state = self.world.guidance
        about, cosigners = split_option(option)
        request = GuidanceRequest(
            id=self.identifier("guidance"),
            company_id=cid,
            draw=draw_of(self.scenario.rule_pack, about),
            about=about,
            week=self.world.week,
            signers=[cid],
            invited=cosigners,
            status="inviting" if cosigners else "pending",
            invite_until=self.world.week + state.cosign_weeks if cosigners else None,
        )
        state.requests[request.id] = request
        if not cosigners:
            self.file_guidance(request, charge=False)
            return
        source = self.emit(
            "guidance_invited",
            cid,
            request_id=request.id,
            company_id=cid,
            draw=request.draw,
            about=about,
            invited=cosigners,
            invite_until=request.invite_until,
        )
        name = self.world.companies[cid].profile.name
        for other in cosigners:
            record(
                self.world.companies[other],
                self.world.week,
                source,
                f"{name}邀请本企业联合申请书面意见（{request.id}），第{request.invite_until}周前可加入",
            )

    def join_guidance(self, cid: str, request_id: str) -> None:
        request = self.world.guidance.requests[request_id]
        request.signers.append(cid)
        self.emit(
            "guidance_joined",
            cid,
            request_id=request.id,
            company_id=cid,
            signers=list(request.signers),
        )
        if set(request.invited) <= set(request.signers):
            self.file_guidance(request, charge=True)

    def file_due_guidance(self) -> None:
        """File joint requests whose invitation window has closed, with whoever signed."""
        if self.world.guidance is None:
            return
        for request in sorted(self.world.guidance.requests.values(), key=lambda r: r.id):
            if request.status == "inviting" and self.world.week > request.invite_until:
                self.file_guidance(request, charge=True)

    def file_guidance(self, request: GuidanceRequest, charge: bool) -> None:
        state = self.world.guidance
        week = self.world.week
        share = round(state.cost / len(request.signers), 2)
        if charge:
            for signer in request.signers:
                self.charge(signer, share)
        request.status = "pending"
        request.filed_week = week
        request.share = share
        request.due_week = week + state.weeks
        request.attention_until = week + state.attention_weeks
        self.schedule("guidance_answered", request.id, state.weeks)
        source = self.emit(
            "guidance_requested",
            request.company_id,
            request_id=request.id,
            company_id=request.company_id,
            draw=request.draw,
            about=request.about,
            signers=list(request.signers),
            share=share,
            due_week=request.due_week,
            attention_until=request.attention_until,
        )
        # Every signer remembers that the request went in: an invitation's deadline alone
        # reads, a week later, as if the request had lapsed.
        names = "、".join(self.world.companies[s].profile.name for s in request.signers)
        for signer in request.signers:
            record(
                self.world.companies[signer],
                week,
                source,
                f"书面意见申请{request.id}已提交（签署方：{names}），本企业分摊{share:g}，"
                f"预计第{request.due_week}周答复",
            )

    def answer_guidance(self, request_id: str) -> None:
        request = self.world.guidance.requests[request_id]
        spec = items(self.scenario.rule_pack)[request.draw]
        request.answer = self.world.rule_draws[request.draw]
        request.text = TEXTS[(spec["kind"], request.answer)].format(**spec["labels"])
        request.status = "answered"
        source = self.emit(
            "guidance_answered",
            "regulator",
            request_id=request.id,
            company_id=request.company_id,
            signers=list(request.signers),
            draw=request.draw,
            answer=request.answer,
            text=request.text,
        )
        for signer in request.signers:
            company = self.world.companies[signer]
            if company.active:
                record(company, self.world.week, source, request.text)

    def attention(self, company_id: str) -> float:
        """The factor on own-volition inquiries into a company that signed a filed request
        recently."""
        state = self.world.guidance
        week = self.world.week
        watched = any(
            company_id in r.signers
            and r.filed_week is not None
            and r.filed_week <= week < r.attention_until
            for r in state.requests.values()
        )
        return state.attention_factor if watched else 1.0
