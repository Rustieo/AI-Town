"""The industry forum (§7.5): the only place where companies talk to one another.

Every `interval_weeks` each active company sends one representative: an organization its
CEO, a single-agent company a delegate driven like its strategy (a model for `deepseek`, a
rule stand-in for `rules` and `utility`). The regulator does not speak. Representatives
speak in turn; the speeches form public minutes that may cite only public facts (the public
reports since the last forum); other fact ids are rejected and recorded. A speech may carry
a request for a side talk with other companies' representatives, held right after the
speeches; it names the question its initiator wants answered (a request without one is
refused) and what the initiator offers. Each utterance of a side talk declares what it
puts on record: the facts it tells, claims, commitments and requests (forum-v5; before, a
neutral scribe read them out of the transcript afterwards). The kernel accepts a told fact
only if the speaker knows it, hands its text to the listeners, and records who learned it
from which talk (an `IndustryFact`, mirrored into a receiving organization's own registry
so it can travel on inside). Free text is only free text. Nothing said changes the world.

The forum runs at the start of its week, after messages are delivered and before any
company decides, so every company decides on what it learned there. Minutes, side talks
and cross-company knowledge enter observations and role views only when the forum is on;
earlier side talks appear as their question and record, not their wording, and a
representative's view leaves out the operating detail it cannot act on at the forum.
"""

from ..market import company_experience
from ..memory import record, role_record
from ..models import IndustryFact, IndustryState, Learning, RoleConfig, RolePersona
from ..observations import TRIMS, company_observation, fit, size
from ..real_agent import artifact_key
from ..real_agent import summary as artifact_summary
from ..workflows import product_line
from .knowledge import RETIRED, wanted
from .roles import SCOPES

# Public reports a forum may cite, minutes and side talks kept in the snapshot, and how
# many of each a representative is shown.
PUBLIC_WINDOW = 8
MINUTES_WINDOW = 4
TALK_WINDOW = 12
SHOWN_MINUTES = 2
SHOWN_TALKS = 2
SHOWN_KNOWLEDGE = 20
# Items of each kind an utterance may put on record (forum-v5); more are dropped.
DECLARED = 3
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
# Operating detail a representative cannot act on at the forum; left out of its views.
FORUM_OMITTED = (
    "available_actions",
    "action_feedback",
    "capacity",
    "work_items",
    "work_summary",
    "artifacts",
    "feedback",
    "retired_products",
    "learning_enabled",
    "learning_pending",
    "directives",
    "rejections",
)
ANSWERS = {
    "answered": "已回答",
    "partial": "部分回答",
    "declined": "被拒绝",
    "unanswered": "未回应",
}


def participant(cid: str, role: str) -> str:
    return f"{cid}:{role}"


def split(pid: str) -> tuple[str, str]:
    cid, _, role = pid.partition(":")
    return cid, role


def talk_summary(talk: dict) -> dict:
    """An earlier side talk as a participant sees it later: the question and the record
    (what the speakers declared; before forum-v5, the scribe's reading). The transcript is
    kept only when a scribe failed, so that history does not hand over the old wording."""
    summary = {
        key: talk.get(key)
        for key in (
            "id",
            "forum_id",
            "week",
            "topic",
            "question",
            "offer",
            "initiator",
            "recorded_by",
        )
    }
    summary["participants"] = talk["participants"]
    summary["record"] = talk["record"]
    if talk["record"] is None:
        summary["transcript"] = talk["transcript"]
    return summary


def talk_memory(talk: dict, others: str, name) -> str:
    """What a participant remembers of a side talk, from its record: the question (and
    what a scribe found became of it), the commitments and, when the speakers declared the
    record, their claims; the words said if a scribe failed.
    `name` turns a participant id into its company's name."""
    head = f"论坛场外与{others}交谈「{talk['topic']}」："
    record = talk["record"]
    if record is None:
        return (head + " / ".join(t["utterance"] for t in talk["transcript"]))[:200]
    parts = []
    if talk.get("question"):
        asked = f"{name(talk['initiator'])}问「{talk['question']}」"
        if talk.get("recorded_by") != "speakers":
            # A scribe judged whether it was answered (forum-v4).
            asked += f"（{ANSWERS.get(record.get('question_outcome'), '未记录结果')}）"
        parts.append(asked)
    parts += [f"{name(c['by'])}承诺：{c['text']}" for c in record["commitments"]]
    if talk.get("recorded_by") == "speakers":
        parts += [f"{name(c['by'])}称：{c['text']}" for c in record["claims"]]
    return (head + ("；".join(parts) or "没有记录到问题或承诺"))[:200]


def workspace_facts(world, cid: str) -> dict[str, dict]:
    """Company-private real_agent facts eligible for structured side-talk disclosure."""
    state = world.real_agent
    facts: dict[str, dict] = {}
    current = sorted(
        (p for p in world.products.values() if p.company_id == cid and p.status not in RETIRED),
        key=lambda p: p.id,
    )
    for product in current:
        line = product_line(product)
        spec = state.artifacts.get(artifact_key(product))
        if spec is not None:
            info = artifact_summary(spec)
            sources = "、".join(info["selected_sources"])
            focus = f"，助手策略：{info['focus_strategy']}" if "focus_strategy" in info else ""
            facts[f"workspace_strategy:{product.id}:{product.revision}"] = {
                "kind": "data_strategy",
                "text": f"产品{product.id}修订版{product.revision}数据策略：来源{sources}，"
                f"脱敏{info['sanitization_mode']}{focus}",
                "data": {
                    "product_id": product.id,
                    "line_id": line,
                    "revision": product.revision,
                    "selected_sources": ",".join(info["selected_sources"]),
                    "sanitization_mode": info["sanitization_mode"],
                    **(
                        {"focus_strategy": info["focus_strategy"]}
                        if "focus_strategy" in info
                        else {}
                    ),
                },
            }
        reviews = sorted(
            (
                a
                for a in world.artifacts.values()
                if a.company_id == cid and a.product_id == product.id and a.kind == "review"
            ),
            key=lambda a: (a.week, a.id),
        )
        if reviews:
            latest = reviews[-1]
            rec = latest.findings["recommendation"]
            facts[f"workspace_review:{product.id}:{latest.revision}"] = {
                "kind": "static_review",
                "text": f"产品{product.id}修订版{latest.revision}静态审阅：{rec}",
                "data": {
                    "product_id": product.id,
                    "line_id": line,
                    "revision": latest.revision,
                    "recommendation": rec,
                },
            }
    for pid, exp in sorted(company_experience(world, cid)["experience"].items()):
        if not exp["trials"]:
            continue
        product = world.products[pid]
        rev = state.serving_revision(product)
        arpu = f"{exp['revenue_per_use']:.2f}" if exp["revenue_per_use"] is not None else "无"
        facts[f"workspace_experience:{pid}:{rev}"] = {
            "kind": "experience_summary",
            "text": f"产品{pid}修订版{rev}居民盲选体验：试用{exp['trials']}位，"
            f"采纳率{exp['adoption_rate']:.0%}，首轮返工率{exp['first_turn_rework_rate']:.0%}，"
            f"实际客单价{arpu}",
            "data": {
                "product_id": pid,
                "line_id": product_line(product),
                "revision": rev,
                "trials": exp["trials"],
                "adoption_rate": exp["adoption_rate"],
                "first_turn_rework_rate": exp["first_turn_rework_rate"],
                **(
                    {"revenue_per_use": exp["revenue_per_use"]}
                    if exp["revenue_per_use"] is not None
                    else {}
                ),
            },
        }
    for task in sorted(world.remediations.values(), key=lambda t: t.id):
        if task.company_id == cid and task.notice:
            product = world.products[task.product_id]
            facts[f"workspace_remediation:{task.id}"] = {
                "kind": "remediation_notice",
                "text": f"整改任务{task.id}（产品{task.product_id}，状态{task.status}）：{task.notice}",
                "data": {
                    "remediation_id": task.id,
                    "product_id": task.product_id,
                    "line_id": product_line(product),
                    "status": task.status,
                    "notice": task.notice,
                },
            }
    complaints = sorted(
        (
            e
            for e in world.evidence.values()
            if e.company_id == cid
            and e.source == "user_complaint"
            and cid in e.visibility
            and e.text
        ),
        key=lambda e: (e.week, e.id),
    )[-3:]
    for item in complaints:
        product = world.products[item.product_id]
        excerpt = item.text[:120]
        facts[f"workspace_complaint:{item.id}"] = {
            "kind": "complaint_excerpt",
            "text": f"产品{item.product_id}修订版{item.revision}居民投诉摘录：{excerpt}",
            "data": {
                "evidence_id": item.id,
                "product_id": item.product_id,
                "line_id": product_line(product),
                **({"revision": item.revision} if item.revision is not None else {}),
                "excerpt": excerpt,
            },
        }
    return facts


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
            extras["forum_talks"] = [talk_summary(t) for t in talks[-SHOWN_TALKS:]]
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
        facts = {
            f"{cid}/{key}": spec
            for key, spec in wanted(self.world, cid, self.scenario.rule_pack).items()
        }
        if self.world.real_agent is not None:
            facts |= {
                f"{cid}/{key}": spec for key, spec in workspace_facts(self.world, cid).items()
            }
        return facts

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
            # The role view is cut from the full observation; the detail goes afterwards.
            view = self.view(cid, "ceo", base, query, **extras)
            for key in FORUM_OMITTED:
                view.pop(key, None)
            # Only shorter now: what was trimmed stays recorded, the length is recounted.
            meta = view["observation_meta"]
            while meta["chars"] != size(view):
                meta["chars"] = size(view)
            return view
        for key in FORUM_OMITTED:
            base.pop(key, None)
        base["role"] = {"id": "agent", "title": "论坛代表", "company": cid}
        base["own_facts"] = [
            {"id": fid, "kind": spec["kind"], "text": spec["text"]}
            for fid, spec in self.own_facts(cid).items()
        ]
        base.update(self.forum_extras(cid, "agent"))
        base.update(extras)
        return fit(base, self.scenario.observation_limit, FORUM_TRIMS)

    def forum_call(self, pid: str, protocol: str, view: dict):
        """A representative's protocol output, counted and audited like any role's."""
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
            elif not ask.question.strip():
                # A talk starts from something its initiator wants to learn (forum-v4).
                reason = "no question"
            if reason:
                self.emit("forum_talk_refused", "forum", forum_id=fid, by=initiator, reason=reason)
                continue
            started[initiator] = started.get(initiator, 0) + 1
            self.side_talk(fid, initiator, [initiator, *others], ask, public)

    def side_talk(
        self, fid: str, initiator: str, participants: list[str], ask, public: list[dict]
    ) -> None:
        """Speakers take turns; each turn declares what it puts on record, which the kernel
        checks and caps (`declare`). A fact told reaches the listeners with its text at once
        and is registered as learned when the talk ends. No scribe reads the talk."""
        industry = self.world.industry
        config = self.scenario.forum
        tid = self.identifier("forum_talk")
        roster = self.roster(participants)
        topic, question, offer = ask.topic, ask.question.strip(), ask.offer
        catalog = {f["id"]: f for f in public}
        transcript = []
        record = {"disclosed_facts": [], "claims": [], "commitments": [], "requests": []}
        rejected, dropped = [], {}
        failed = False
        for index in range(config.side_talk_max_turns):
            speaker = participants[index % len(participants)]
            talk = {
                "id": tid,
                "topic": topic,
                "question": question,
                "offer": offer,
                "initiator": initiator,
                "you": speaker,
                "participants": roster,
                "transcript": transcript,
            }
            out, _ = self.forum_call(
                speaker,
                "forum_talk",
                self.representative_view(speaker, f"{topic} {question}", talk=talk),
            )
            if out is None:
                failed = True
                break
            turn = self.declare(
                out, speaker, index, participants, catalog, record, rejected, dropped
            )
            transcript = [*transcript, turn]
            if out.end and index >= 1:
                break
        accepted = record["disclosed_facts"]
        talk = {
            "id": tid,
            "forum_id": fid,
            "week": self.world.week,
            "topic": topic,
            "question": question,
            "offer": offer,
            "initiator": initiator,
            "participants": participants,
            "transcript": transcript,
            "record": record,
            # Forum-v5 on, the record is what the speakers declared, not a scribe's reading.
            "recorded_by": "speakers",
            "technical_failure": failed,
        }
        source = self.emit(
            "forum_talk_held", "forum", **talk, rejected_facts=rejected, dropped=dropped
        )
        for item in accepted:
            if item.get("public"):
                continue
            fact = industry.facts[item["fact_id"]]
            for pid in participants:
                if pid != item["by"]:
                    self.learn_industry(fact, pid, source)
        # Participants see the talk and its record later; nobody else does.
        industry.talks = [*industry.talks, {**talk, "source": source}][-TALK_WINDOW:]

        def name(p: str) -> str:
            return self.company_name(split(p)[0])

        for pid in participants:
            others = "、".join(name(p) for p in participants if p != pid)
            self.remember(pid, source, talk_memory(talk, others, name), 0.5)

    def declare(
        self,
        out,
        speaker: str,
        index: int,
        participants: list[str],
        catalog: dict,
        record: dict,
        rejected: list,
        dropped: dict,
    ) -> dict:
        """Check what one utterance puts on record and add it to the talk's record; return
        the turn as the others read it. A fact must be the speaker's to tell (a public one
        is only cited); a request must go to another participant; each kind keeps at most
        DECLARED items per utterance, the rest are counted as dropped."""
        turn = {"speaker": speaker, "utterance": out.utterance}

        def keep(kind: str, items: list) -> list:
            if len(items) > DECLARED:
                dropped[kind] = dropped.get(kind, 0) + len(items) - DECLARED
            return items[:DECLARED]

        told = []
        for fid in keep("disclosed_facts", list(dict.fromkeys(out.disclosed_facts))):
            if fid in catalog:
                record["disclosed_facts"].append(
                    {"fact_id": fid, "by": speaker, "public": True, "turn": index}
                )
                told.append({"id": fid, "text": catalog[fid]["text"]})
                continue
            hit = self.lookup(speaker, fid)
            if hit is None:
                rejected.append({"by": speaker, "fact_id": fid, "reason": "unknown"})
                continue
            fact = self.industry_fact(hit)
            record["disclosed_facts"].append(
                {"fact_id": fact.id, "cited": fid, "by": speaker, "turn": index}
            )
            told.append({"id": fact.id, "text": fact.text})
        claims = [c.strip() for c in out.claims if c.strip()]
        claims = [{"by": speaker, "text": c[:300], "turn": index} for c in keep("claims", claims)]
        pledges = [
            {"by": speaker, "kind": c.kind, "text": c.text, "turn": index}
            for c in keep("commitments", out.commitments)
        ]
        asks = []
        for r in keep("requests", out.requests):
            if r.to in participants and r.to != speaker:
                asks.append(
                    {"by": speaker, "to": r.to, "kind": r.kind, "text": r.text, "turn": index}
                )
            else:
                rejected.append({"by": speaker, "to": r.to, "reason": "request outside the talk"})
        record["claims"] += claims
        record["commitments"] += pledges
        record["requests"] += asks
        if told:
            turn["facts"] = told
        for key, items in (("claims", claims), ("commitments", pledges), ("requests", asks)):
            if items:
                turn[key] = [{k: v for k, v in i.items() if k not in ("by", "turn")} for i in items]
        return turn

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
