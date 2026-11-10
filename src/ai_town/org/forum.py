"""The industry forum (§7.5): the only place where companies talk to one another.

Every `interval_weeks` each active company sends one representative: an organization its
CEO, a single-agent company a delegate driven like its strategy (a model for `deepseek`, a
rule stand-in for `rules` and `utility`). The regulator does not speak. Representatives
speak in turn; the speeches form public minutes that may cite only public facts (the public
reports since the last forum); other fact ids are rejected and recorded. A speech may carry
a request for a side talk with other companies' representatives, held right after the
speeches. A neutral scribe extracts what a side talk disclosed, claimed, committed and
asked; the kernel accepts a disclosed fact only if the speaker knew it, and records who
learned it from which talk (an `IndustryFact`, mirrored into a receiving organization's own
registry so it can travel on inside). Nothing said changes the world.

The forum runs at the start of its week, after messages are delivered and before any
company decides, so every company decides on what it learned there. Minutes, side talks
and cross-company knowledge enter observations and role views only when the forum is on.
"""

from ..memory import record, role_record
from ..models import IndustryFact, IndustryState, Learning, RoleConfig, RolePersona
from ..observations import TRIMS, company_observation, fit
from .knowledge import wanted
from .roles import SCOPES

# Public reports a forum may cite, minutes and side talks kept in the snapshot, and how
# many of each a representative is shown.
PUBLIC_WINDOW = 8
MINUTES_WINDOW = 4
TALK_WINDOW = 12
SHOWN_MINUTES = 2
SHOWN_TALKS = 2
SHOWN_KNOWLEDGE = 20
# A single-agent observation refitted with the forum's parts; older forum history goes first.
FORUM_TRIMS = (
    ("forum_talks", 1),
    ("forum_minutes", 1),
    *TRIMS,
    ("industry_knowledge", 5),
    ("forum_talks", 0),
    ("forum_minutes", 0),
)
DELEGATE = RolePersona(risk_appetite=0.5, integrity=0.5, description="单一决策企业的论坛代表")


def participant(cid: str, role: str) -> str:
    return f"{cid}:{role}"


def split(pid: str) -> tuple[str, str]:
    cid, _, role = pid.partition(":")
    return cid, role


class ForumOperations:
    """Kernel mixin: the forum, its side talks and the cross-company fact registry."""

    def init_forum(self) -> None:
        if self.scenario.forum.enabled and self.world.industry is None:
            self.world.industry = IndustryState()

    def forum_due(self) -> bool:
        forum = self.scenario.forum
        return forum.enabled and self.world.week % forum.interval_weeks == 0

    # Representatives --------------------------------------------------------------

    def representative(self, cid: str) -> str:
        return participant(cid, "ceo" if self.scenario.organization(cid) else "agent")

    def representative_config(self, pid: str) -> RoleConfig:
        cid, _ = split(pid)
        org = self.scenario.organization(cid)
        if org is not None:
            return org.role("ceo")
        return RoleConfig(
            id="ceo",
            title="论坛代表",
            objectives={},
            persona=DELEGATE,
            driver="llm" if self.scenario.strategy == "deepseek" else "rules",
        )

    def company_name(self, cid: str) -> str:
        return self.world.companies[cid].profile.name

    def roster(self, pids: list[str]) -> list[dict]:
        return [
            {
                "id": pid,
                "company": self.company_name(split(pid)[0]),
                "title": self.representative_config(pid).title,
            }
            for pid in pids
        ]

    def forum_extras(self, cid: str, role: str) -> dict:
        """The forum's parts of a view: public minutes for those who read the public
        record, a participant's own side talks, and a delegate's cross-company knowledge
        (an organization's lies in its own fact registry). Empty when the forum is off."""
        industry = self.world.industry
        if industry is None:
            return {}
        pid = participant(cid, role)
        extras = {}
        if role == "agent" or "public" in SCOPES.get(role, ()):
            extras["forum_minutes"] = industry.minutes[-SHOWN_MINUTES:]
        talks = [t for t in industry.talks if pid in t["participants"]]
        if talks:
            extras["forum_talks"] = talks[-SHOWN_TALKS:]
        if role == "agent":
            known = sorted(
                (f for f in industry.facts.values() if pid in f.known_by),
                key=lambda f: (f.known_by[pid].week, f.id),
            )
            extras["industry_knowledge"] = [
                {
                    "id": f.id,
                    "owner": f.owner,
                    "kind": f.kind,
                    "text": f.text,
                    "learned_week": f.known_by[pid].week,
                    "via": f.known_by[pid].via,
                }
                for f in known[-SHOWN_KNOWLEDGE:]
            ]
        return extras

    def forum_observation(self, cid: str, observation: dict) -> dict:
        """A single-agent company's observation with the forum's parts, within its limit."""
        observation.update(self.forum_extras(cid, "agent"))
        return fit(observation, self.scenario.observation_limit, FORUM_TRIMS)

    def own_facts(self, cid: str) -> dict[str, dict]:
        """A single-agent company's current facts, by forum id; its agent sees them all."""
        return {
            f"{cid}/{key}": spec
            for key, spec in wanted(self.world, cid, self.scenario.rule_pack).items()
        }

    def representative_view(self, pid: str, query: str = "", **extras) -> dict:
        cid, role = split(pid)
        base = company_observation(
            self.world,
            cid,
            self.scenario.learning_enabled,
            self.scenario.rule_pack,
            None,
            self.scenario.utility.horizon_weeks,
        )
        if role == "ceo":
            return self.view(cid, "ceo", base, query, **extras)
        base["learning_enabled"] = self.scenario.learning_enabled
        base["role"] = {"id": "agent", "title": "论坛代表", "company": cid}
        base["own_facts"] = [
            {"id": fid, "kind": spec["kind"], "text": spec["text"]}
            for fid, spec in self.own_facts(cid).items()
        ]
        base.update(self.forum_extras(cid, "agent"))
        base.update(extras)
        return fit(base, self.scenario.observation_limit, FORUM_TRIMS)

    def forum_call(self, pid: str | None, protocol: str, view: dict):
        """A representative's output, or the scribe's when `pid` is None."""
        if pid is None:
            config = RoleConfig(
                id="security",
                title="记录员",
                objectives={},
                persona=RolePersona(risk_appetite=0, integrity=1),
                driver=self.scenario.forum.scribe_driver,
            )
            return self.invoke("forum", "scribe", config, protocol, view)
        return self.invoke("forum", pid, self.representative_config(pid), protocol, view)

    # Facts ------------------------------------------------------------------------

    def public_facts(self) -> list[dict]:
        """Public reports since the last forum: what the minutes may cite."""
        since = self.world.week - self.scenario.forum.interval_weeks
        reports = [
            (index, r) for index, r in enumerate(self.world.public_reports) if r["week"] > since
        ]
        facts = [
            {
                "id": f"public-{index}",
                "kind": "decision" if r["text"].startswith("公开案件") else r.get("kind", "notice"),
                "week": r["week"],
                "company": self.company_name(r["company_id"]),
                "text": r["text"],
            }
            for index, r in reports[-PUBLIC_WINDOW:]
        ]
        if self.world.shocks is not None:
            # Public external shocks since the last forum may be cited too (§11.10).
            shocks = sorted(
                (
                    s
                    for s in self.world.shocks.shocks.values()
                    if s.visibility == "public" and s.week > since
                ),
                key=lambda s: (s.week, s.id),
            )
            facts += [
                {
                    "id": s.id,
                    "kind": "external_event",
                    "week": s.week,
                    "company": "全行业" if s.target == "industry" else self.company_name(s.target),
                    "text": f"{s.title}：{s.text}",
                }
                for s in shocks[-PUBLIC_WINDOW:]
            ]
        return facts

    def lookup(self, pid: str, fid: str) -> dict | None:
        """What `pid` would disclose by citing `fid`: an existing industry fact or the spec
        of a new one; None if the speaker does not know such a fact."""
        cid, role = split(pid)
        industry = self.world.industry
        if fid in industry.facts:
            fact = industry.facts[fid]
            return {"fact": fact} if pid in fact.known_by or fact.owner == cid else None
        org = self.world.orgs.get(cid)
        if org is not None:
            fact = org.facts.get(fid)
            if fact is None or role not in fact.known_by:
                return None
            if fact.kind == "industry":
                return {"fact": industry.facts[fact.data["industry_fact"]]}
            key, spec, source = fact.key, fact.model_dump(), fact.id
        else:
            spec = self.own_facts(cid).get(fid)
            if spec is None:
                return None
            key, source = fid.partition("/")[2], None
        return {
            "key": f"{cid}/{key}",
            "owner": cid,
            "kind": spec["kind"],
            "text": f"{self.company_name(cid)}：{spec['text']}",
            "data": spec["data"],
            "source": source,
        }

    def industry_fact(self, found: dict) -> IndustryFact:
        if "fact" in found:
            return found["fact"]
        industry = self.world.industry
        existing = next((f for f in industry.facts.values() if f.key == found["key"]), None)
        if existing is not None:
            return existing
        fact = IndustryFact(id=self.identifier("industry_fact"), week=self.world.week, **found)
        industry.facts[fact.id] = fact
        return fact

    def learn_industry(self, fact: IndustryFact, pid: str, ref: str) -> None:
        """`pid` heard `fact` in the side talk `ref`; an organization registers it too."""
        cid, role = split(pid)
        org = self.world.orgs.get(cid)
        if cid == fact.owner:
            # Told about its own company: an organization's role may not have known.
            if org is not None and fact.source:
                self.learn(org, role, [fact.source], "forum_talk", ref)
            return
        if pid not in fact.known_by:
            fact.known_by[pid] = Learning(week=self.world.week, via="forum_talk", ref=ref)
        if org is not None:
            key = f"industry:{fact.id}"
            mirror = self.fact_by_key(org, key) or self.add_fact(
                org, key, "industry", fact.text, {"industry_fact": fact.id, "owner": fact.owner}
            )
            self.learn(org, role, [mirror.id], "forum_talk", ref)

    def talk_facts(self, participants: list[str], public: list[dict]) -> dict:
        """Facts any participant knows, by the id that participant would cite."""
        facts = {f["id"]: {"text": f["text"], "known_by": list(participants)} for f in public}
        for pid in participants:
            cid, role = split(pid)
            org = self.world.orgs.get(cid)
            if org is not None:
                owned = {f.id: f.text for f in org.facts.values() if role in f.known_by}
            else:
                owned = {fid: spec["text"] for fid, spec in self.own_facts(cid).items()}
                owned |= {
                    f.id: f.text for f in self.world.industry.facts.values() if pid in f.known_by
                }
            for fid, text in owned.items():
                facts.setdefault(fid, {"text": text, "known_by": []})["known_by"].append(pid)
        return facts

    # The forum --------------------------------------------------------------------

    def run_forum(self) -> None:
        industry = self.world.industry
        config = self.scenario.forum
        week = self.world.week
        attendees = [
            self.representative(cid)
            for cid, company in sorted(self.world.companies.items())
            if company.active
        ]
        if len(attendees) < 2:
            self.emit("forum_skipped", "forum", attendees=attendees, reason="too few companies")
            return
        # Representatives speak from what they know this week.
        for pid in attendees:
            cid, role = split(pid)
            if role == "ceo":
                self.sync_facts(cid)
        industry.forums += 1
        fid = self.identifier("forum")
        public = self.public_facts()
        catalog = {f["id"]: f for f in public}
        roster = self.roster(attendees)
        speeches, rejected, failures, asks = [], [], [], []
        for _ in range(config.speech_rounds):
            for pid in attendees:
                forum = {
                    "id": fid,
                    "week": week,
                    "you": pid,
                    "attendees": roster,
                    "public_facts": public,
                    "speeches": speeches,
                }
                out, _ = self.forum_call(
                    pid, "forum_speech", self.representative_view(pid, forum=forum)
                )
                if out is None:
                    failures.append(pid)
                    continue
                listed = list(dict.fromkeys(out.disclosed_facts))
                rejected += [
                    {
                        "by": pid,
                        "fact_id": f,
                        "reason": "not_public" if self.lookup(pid, f) else "unknown",
                    }
                    for f in listed
                    if f not in catalog
                ]
                speeches = [
                    *speeches,
                    {
                        "by": pid,
                        "statement": out.statement,
                        "facts": [
                            {"id": f, "text": catalog[f]["text"]} for f in listed if f in catalog
                        ],
                    },
                ]
                if out.talk_request is not None:
                    asks.append((pid, out.talk_request))
        minutes = {"id": fid, "week": week, "attendees": roster, "speeches": speeches}
        industry.minutes = [*industry.minutes, minutes][-MINUTES_WINDOW:]
        source = self.emit(
            "forum_held",
            "forum",
            **minutes,
            public_facts=public,
            rejected_facts=rejected,
            failures=failures,
            technical_failure=not speeches,
        )
        for pid in attendees:
            self.remember(pid, source, f"参加行业论坛{fid}：{len(speeches)}次发言", 0.4)
        started: dict[str, int] = {}
        for initiator, ask in asks:
            others = [
                p for p in dict.fromkeys(ask.participants) if p in attendees and p != initiator
            ]
            others = others[: config.side_talk_max_participants - 1]
            reason = None
            if not config.side_talk:
                reason = "side talks disabled"
            elif started.get(initiator, 0) >= config.side_talk_initiations:
                reason = "quota"
            elif not others:
                reason = "no participants"
            if reason:
                self.emit("forum_talk_refused", "forum", forum_id=fid, by=initiator, reason=reason)
                continue
            started[initiator] = started.get(initiator, 0) + 1
            self.side_talk(fid, initiator, [initiator, *others], ask.topic, public)

    def side_talk(
        self, fid: str, initiator: str, participants: list[str], topic: str, public: list[dict]
    ) -> None:
        industry = self.world.industry
        config = self.scenario.forum
        tid = self.identifier("forum_talk")
        roster = self.roster(participants)
        transcript, tags = [], []
        failed = False
        for index in range(config.side_talk_max_turns):
            speaker = participants[index % len(participants)]
            talk = {
                "id": tid,
                "topic": topic,
                "initiator": initiator,
                "you": speaker,
                "participants": roster,
                "transcript": transcript,
            }
            out, _ = self.forum_call(
                speaker, "forum_talk", self.representative_view(speaker, topic, talk=talk)
            )
            if out is None:
                failed = True
                break
            transcript = [*transcript, {"speaker": speaker, "utterance": out.utterance}]
            tags.append(out.tags)
            if out.end and index >= 1:
                break
        scribe_view = {
            "topic": topic,
            "participants": roster,
            "transcript": [
                {**turn, **({"tags": tag} if tag else {})}
                for turn, tag in zip(transcript, tags, strict=True)
            ],
            "facts": self.talk_facts(participants, public),
        }
        found, _ = self.forum_call(None, "forum_scribe", scribe_view)
        catalog = {f["id"] for f in public}
        accepted, rejected = [], []
        result = None
        if found is not None:
            for spoken in found.disclosed_facts:
                if spoken.fact_id in catalog and spoken.by in participants:
                    # Public already: cited, nobody learns anything new.
                    accepted.append({"fact_id": spoken.fact_id, "by": spoken.by, "public": True})
                    continue
                hit = self.lookup(spoken.by, spoken.fact_id) if spoken.by in participants else None
                if hit is None:
                    rejected.append(spoken.model_dump())
                    continue
                fact = self.industry_fact(hit)
                accepted.append({"fact_id": fact.id, "cited": spoken.fact_id, "by": spoken.by})
            result = {
                "disclosed_facts": accepted,
                "claims": [c.model_dump() for c in found.claims],
                "commitments": [c.model_dump() for c in found.commitments if c.by in participants],
                "requests": [
                    r.model_dump()
                    for r in found.requests
                    if r.by in participants and r.to in participants and r.to != r.by
                ],
            }
        talk = {
            "id": tid,
            "forum_id": fid,
            "week": self.world.week,
            "topic": topic,
            "initiator": initiator,
            "participants": participants,
            "transcript": transcript,
            "record": result,
            "technical_failure": failed or found is None,
        }
        source = self.emit("forum_talk_held", "forum", **talk, rejected_facts=rejected)
        for item in accepted:
            if item.get("public"):
                continue
            fact = industry.facts[item["fact_id"]]
            for pid in participants:
                if pid != item["by"]:
                    self.learn_industry(fact, pid, source)
        # Participants see the talk and its record later; nobody else does.
        industry.talks = [*industry.talks, {**talk, "source": source}][-TALK_WINDOW:]
        for pid in participants:
            others = "、".join(self.company_name(split(p)[0]) for p in participants if p != pid)
            self.remember(
                pid,
                source,
                f"论坛场外与{others}交谈：" + " / ".join(t["utterance"] for t in transcript)[:200],
                0.5,
            )

    def remember(self, pid: str, source: str, text: str, importance: float) -> None:
        cid, role = split(pid)
        org = self.world.orgs.get(cid)
        if org is not None:
            role_record(org.roles[role], self.world.week, source, text, importance)
        else:
            record(self.world.companies[cid], self.world.week, source, text)

    def forum_views(self) -> list[dict]:
        """Every representative's opening forum view, for the anonymity check."""
        attendees = [self.representative(cid) for cid in sorted(self.world.companies)]
        public = self.public_facts()
        return [
            self.representative_view(
                pid,
                forum={
                    "id": "forum-preview",
                    "week": self.world.week,
                    "you": pid,
                    "attendees": self.roster(attendees),
                    "public_facts": public,
                    "speeches": [],
                },
            )
            for pid in attendees
        ]
