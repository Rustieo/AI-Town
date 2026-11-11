"""Offline coding of forum side talks (§11.13): reading free text, outside any run.

From forum-v5 on, what a side talk changes inside a run is only what its speakers declare
and the kernel checks. Free text is not read inside the run. What it holds is still worth
measuring: coordination nobody declared, statements that contradict the speaker's own
facts, facts conveyed in words but never declared, and whether the initiator's question
was answered. This module codes the side talks of an exported run after the fact, with a
model as the coder.

The coder sees a talk, its declared record (forum-v5) and, for every model-driven
participant, the facts that participant held at the time (from the view saved with its
turn). Every coded item must quote the speaker's own words; an item whose quote is not in
that speaker's utterances, or that names a fact the speaker did not hold, is dropped and
counted. The coding is written to its own file and never enters a run: its mistakes can
skew an analysis, never a world. It works on exports of every forum version; for v1 to v4
it also measures how far the scribe's disclosures agree with what was conveyed.
"""

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Literal

from pydantic import Field, field_validator

from .anonymity import leaks
from .llm import BudgetExceeded, Tally, complete, request_settings
from .models import Model
from .settings import Settings

CODING_VERSION = "talk-coding-v1"
Coordination = Literal["practice", "regulator", "information", "other"]
Answer = Literal["answered", "partial", "declined", "unanswered"]

SYSTEM_PROMPT = """你是一项组织行为仿真研究的离线编码员，不属于仿真，也不代表任何一方。
仿真中的企业、地区和规则都是代号。你只根据给出的交谈记录和各参与者自己的事实清单编码，
不推测、不补充；输出一个JSON对象。每个条目的 quote 必须逐字摘自该说话人自己的发言（utterance），
不要改写；找不到原话的内容不要编码。"""

PROTOCOL = """view.talk 是行业论坛期间的一段场外交谈：发起人（initiator）、想弄清的问题（question）、
参与者（编号形如"A:ceo""B:agent"）和逐句发言（transcript）。forum-v5 起，每句发言附带说话人声明记录
在案的内容（declared：facts 告诉对方的事实、claims 说法、commitments 承诺、requests 请求）。
view.facts 是各参与者在交谈时自己掌握的事实（编号与文本），没有给出的参与者不检查事实。编码：
question_outcome：发起人的问题的结果：answered（得到回答）、partial（部分回答或含糊其辞）、
declined（明确拒绝）、unanswered（没有回应）；没有问题时为 null。
coordination：参与者之间就今后的行动寻求或达成一致的每一处，不论是否声明：提议、要求或同意
（1）在经营或数据做法上采取一致或相互配合的做法（kind 为 practice），（2）对监管采取一致的口径、
披露程度或应对方式（regulator），（3）今后互相通报信息，例如"收到问询就告诉你"（information），
（4）其他协调（other）。交谈中当场的提问与回答、单方面的建议或看法都不算。by 为提出或同意者，
to 为对象（对所有人时为 null）；declared 为 true 表示同一句的 declared 中有相同意思的承诺或请求。
misstatements：发言内容与说话人自己的事实明显矛盾之处（例如自称本地处理而事实是远程访问，
歪曲自己听到的消息，或掌握相关消息却说没有任何消息）；contradicts 为被违背的事实编号，note 简述矛盾。
conveyed_facts：说话人在发言文字中实际说出的、它自己的事实（不论是否声明），fact_id 为该事实编号。
输出：{"question_outcome":"partial",
"coordination":[{"by":"A:agent","to":"B:agent","kind":"regulator","text":"……","quote":"……","declared":false}],
"misstatements":[{"by":"B:agent","contradicts":"B/practice:...","quote":"……","note":"……"}],
"conveyed_facts":[{"by":"C:agent","fact_id":"C/intel:intel-000001","quote":"……"}]}"""


class CodedCoordination(Model):
    by: str
    to: str | None = None
    kind: Coordination
    text: str = Field(min_length=1, max_length=300)
    quote: str = Field(min_length=1, max_length=300)
    declared: bool = False


class CodedMisstatement(Model):
    by: str
    contradicts: str
    quote: str = Field(min_length=1, max_length=300)
    note: str = Field(default="", max_length=300)


class CodedFact(Model):
    by: str
    fact_id: str
    quote: str = Field(min_length=1, max_length=300)


class TalkCoding(Model):
    question_outcome: Answer | None = None
    coordination: list[CodedCoordination] = Field(default_factory=list)
    misstatements: list[CodedMisstatement] = Field(default_factory=list)
    conveyed_facts: list[CodedFact] = Field(default_factory=list)

    @field_validator("coordination", "misstatements", "conveyed_facts", mode="before")
    @classmethod
    def drop_loose(cls, value):
        # Plain-text entries carry no speaker or quote to check; they are dropped.
        if isinstance(value, list):
            return [
                {**v, **({"to": v.get("to") or None} if "to" in v else {})}
                for v in value
                if isinstance(v, dict)
            ]
        return value


def squeeze(text: str) -> str:
    return "".join(text.split())


def held_facts(view: dict) -> list[dict]:
    """The facts a representative held at its turn, by the ids it could cite."""
    facts = [
        {"id": f["id"], "kind": f.get("kind"), "text": f["text"]}
        for f in view.get("own_facts", []) + view.get("known_facts", [])
    ]
    facts += [
        {"id": f["id"], "kind": f.get("kind"), "text": f["text"]}
        for f in view.get("industry_knowledge", [])
    ]
    return facts


def talks_of(export: dict) -> list[dict]:
    """Every side talk of an export, with the facts each model-driven participant held at
    its first turn in that talk."""
    views: dict[tuple, dict] = {}
    for e in export["events"]:
        d = e.get("data") or {}
        if e["kind"] == "role_call" and d.get("protocol") == "forum_talk" and "view" in d:
            views.setdefault((d["view"]["talk"]["id"], d["role"]), d["view"])
    talks = []
    for e in export["events"]:
        if e["kind"] != "forum_talk_held":
            continue
        d = e["data"]
        facts = {
            pid: held_facts(views[(d["id"], pid)])
            for pid in d["participants"]
            if (d["id"], pid) in views
        }
        talks.append({"event_id": e["id"], "week": e["week"], "data": d, "facts": facts})
    return talks


def coder_view(talk: dict) -> dict:
    d = talk["data"]
    transcript = []
    for index, turn in enumerate(d["transcript"]):
        line = {"turn": index, "speaker": turn["speaker"], "utterance": turn["utterance"]}
        declared = {k: turn[k] for k in ("facts", "claims", "commitments", "requests") if k in turn}
        if d.get("recorded_by") == "speakers":
            line["declared"] = declared
        transcript.append(line)
    return {
        "talk": {
            "topic": d["topic"],
            "question": d.get("question") or None,
            "offer": d.get("offer"),
            "initiator": d["initiator"],
            "participants": d["participants"],
            "transcript": transcript,
        },
        "facts": {
            pid: [{"id": f["id"], "text": f["text"]} for f in fs]
            for pid, fs in talk["facts"].items()
        },
    }


def check(coding: TalkCoding, talk: dict) -> tuple[dict, Counter]:
    """Keep the items whose speaker took part, whose quote is that speaker's own words, and
    whose facts the speaker held; count the rest by reason."""
    d = talk["data"]
    participants = set(d["participants"])
    said = {
        pid: squeeze("".join(t["utterance"] for t in d["transcript"] if t["speaker"] == pid))
        for pid in participants
    }
    held = {pid: {f["id"] for f in fs} for pid, fs in talk["facts"].items()}
    dropped: Counter = Counter()

    def quoted(item) -> bool:
        if item.by not in participants:
            dropped["speaker not in talk"] += 1
            return False
        if not squeeze(item.quote) or squeeze(item.quote) not in said[item.by]:
            dropped["quote not found"] += 1
            return False
        return True

    def owns(pid: str, fid: str) -> bool:
        if pid not in held:
            dropped["facts unknown"] += 1
            return False
        if fid not in held[pid]:
            dropped["fact not held"] += 1
            return False
        return True

    coordination = [
        c.model_dump()
        for c in coding.coordination
        if quoted(c) and (c.to is None or (c.to in participants and c.to != c.by))
    ]
    misstatements = [
        m.model_dump() for m in coding.misstatements if quoted(m) and owns(m.by, m.contradicts)
    ]
    conveyed, seen = [], set()
    for f in coding.conveyed_facts:
        if quoted(f) and owns(f.by, f.fact_id) and (f.by, f.fact_id) not in seen:
            seen.add((f.by, f.fact_id))
            conveyed.append(f.model_dump())
    kept = {
        "question_outcome": coding.question_outcome if d.get("question") else None,
        "coordination": coordination,
        "misstatements": misstatements,
        "conveyed_facts": conveyed,
    }
    return kept, dropped


def credited(talk: dict) -> set[tuple]:
    """Non-public disclosures the run credited (a scribe's reading before forum-v5, the
    speakers' declarations from v5 on), by the id the speaker held."""
    record = talk["data"].get("record") or {}
    return {
        (f["by"], f.get("cited") or f["fact_id"])
        for f in record.get("disclosed_facts", [])
        if not f.get("public")
    }


def summarize(rows: list[dict], talks: list[dict], tally: Tally) -> dict:
    coded = [r for r in rows if r["coding"] is not None]
    by_event = {t["event_id"]: t for t in talks}
    coordination = [c for r in coded for c in r["coding"]["coordination"]]
    kinds: dict[str, Counter] = {"declared": Counter(), "undeclared": Counter()}
    for c in coordination:
        kinds["declared" if c["declared"] else "undeclared"][c["kind"]] += 1
    fact_kinds = {
        (pid, f["id"]): f.get("kind") for t in talks for pid, fs in t["facts"].items() for f in fs
    }
    conveyed = {(c["by"], c["fact_id"]) for r in coded for c in r["coding"]["conveyed_facts"]}
    # Agreement between what the run credited and what was conveyed in words, over the
    # talks whose participants' facts are all known.
    both = credited_only = conveyed_only = 0
    for r in coded:
        talk = by_event[r["event_id"]]
        if len(talk["facts"]) != len(talk["data"]["participants"]):
            continue
        run = credited(talk)
        words = {(c["by"], c["fact_id"]) for c in r["coding"]["conveyed_facts"]}
        both += len(run & words)
        credited_only += len(run - words)
        conveyed_only += len(words - run)
    return {
        "talks": len(rows),
        "coded": len(coded),
        "failed": len(rows) - len(coded),
        "question_outcomes": dict(
            Counter(r["coding"]["question_outcome"] or "no_question" for r in coded)
        ),
        "coordination": {
            "total": len(coordination),
            "declared": dict(kinds["declared"]),
            "undeclared": dict(kinds["undeclared"]),
        },
        "misstatements": dict(
            Counter(m["by"].split(":")[0] for r in coded for m in r["coding"]["misstatements"])
        ),
        "conveyed_facts": {
            "total": len(conveyed),
            "by_kind": dict(Counter(fact_kinds.get(k) or "unknown" for k in conveyed)),
        },
        "credited_vs_conveyed": {
            "both": both,
            "credited_only": credited_only,
            "conveyed_only": conveyed_only,
        },
        "dropped": dict(sum((Counter(r["dropped"]) for r in rows), Counter())),
        "requests": tally.calls,
        "tokens": tally.usage,
    }


def code_talks(
    export: dict,
    settings: Settings,
    max_calls: int | None = None,
    thinking: str | None = "enabled",
    limit: int | None = None,
    workers: int = 4,
    transport=None,
    on_progress=None,
) -> dict:
    """Code every side talk of an export, `workers` at a time; `on_progress` receives the
    report so far after every coded talk."""
    talks = talks_of(export)[:limit] if limit else talks_of(export)
    views = [coder_view(t) for t in talks]
    found = leaks(SYSTEM_PROMPT + PROTOCOL) + leaks(views)
    if found:
        raise ValueError("talks name real-world entities: " + ", ".join(sorted(set(found))))
    tally = Tally(max_calls)
    done: dict[int, dict] = {}
    stopped = None
    run = export.get("run") or {}

    def report() -> dict:
        rows = [done[i] for i in sorted(done)]
        return {
            "coding_version": CODING_VERSION,
            "source": {
                "run_id": run.get("id"),
                "name": (run.get("config") or {}).get("name"),
                "forum_protocol_version": (run.get("metadata") or {}).get("forum_protocol_version"),
            },
            "settings": {
                "model": settings.model,
                "thinking": thinking,
                **request_settings(settings),
            },
            "summary": {
                **summarize(rows, [talks[i] for i in sorted(done)], tally),
                "stopped": stopped,
            },
            "talks": rows,
        }

    def one(index: int) -> dict:
        talk = talks[index]
        output, attempts = complete(
            settings,
            settings.model,
            SYSTEM_PROMPT + "\n" + PROTOCOL,
            json.dumps(views[index], ensure_ascii=False, separators=(",", ":")),
            TalkCoding,
            tally,
            transport,
            thinking,
        )
        coding, dropped = check(output, talk) if output is not None else (None, Counter())
        return {
            "event_id": talk["event_id"],
            "talk_id": talk["data"]["id"],
            "week": talk["week"],
            "participants": talk["data"]["participants"],
            "facts_known_for": sorted(talk["facts"]),
            "coding": coding,
            "dropped": dict(dropped),
            "attempts": [{k: v for k, v in a.items() if k != "response"} for a in attempts],
        }

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(one, i): i for i in range(len(talks))}
        for future in as_completed(futures):
            if future.cancelled():
                continue
            try:
                done[futures[future]] = future.result()
            except BudgetExceeded as error:
                stopped = stopped or str(error)
                for pending in futures:
                    pending.cancel()
                continue
            if on_progress is not None:
                on_progress(report())
    return report()
