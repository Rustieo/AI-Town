"""Offline coding of side talks (§11.13): quotes and facts are checked against the
speakers, results stay out of the run, and the budget stops it."""

import json

import httpx
from test_forum import FACT_B, advance, forum_handler, kinds, model_town

from ai_town.coding import CODING_VERSION, code_talks, talks_of
from ai_town.settings import Settings

QUOTE = "我们的产品线用了跨境传输"


def exported():
    k, agent = model_town(forum_handler())
    events = advance(k, 13, agent)
    run = {
        "id": "run-1",
        "config": {"name": "测试"},
        "metadata": {"forum_protocol_version": "forum-v5"},
    }
    return {"run": run, "events": events}, k


def coder(seen=None):
    def handler(request):
        body = json.loads(request.content)
        if seen is not None:
            seen.append(body)
        assert "离线编码员" in body["messages"][0]["content"]
        content = {
            "question_outcome": "partial",
            "coordination": [
                {
                    "by": "B:agent",
                    "to": "C:agent",
                    "kind": "regulator",
                    "text": "统一口径",
                    "quote": QUOTE,
                    "declared": True,
                },
                {"by": "B:agent", "kind": "other", "text": "x", "quote": "根本没说过的话"},
                {"by": "Z:agent", "kind": "other", "text": "x", "quote": QUOTE},
                "一句纯文本",
            ],
            "misstatements": [
                {"by": "B:agent", "contradicts": "ghost", "quote": QUOTE, "note": "x"}
            ],
            "conveyed_facts": [
                {"by": "B:agent", "fact_id": FACT_B, "quote": QUOTE},
                {"by": "B:agent", "fact_id": FACT_B, "quote": QUOTE},
            ],
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    return handler


def test_talks_carry_what_each_model_participant_held():
    export, _ = exported()
    talks = talks_of(export)
    assert [t["data"]["participants"] for t in talks] == [
        ["A:ceo", "B:agent"],
        ["B:agent", "C:agent"],
    ]
    # A's CEO is a rule stand-in: its view is not saved, so its facts are unknown.
    assert sorted(talks[0]["facts"]) == ["B:agent"]
    assert sorted(talks[1]["facts"]) == ["B:agent", "C:agent"]
    assert FACT_B in {f["id"] for f in talks[1]["facts"]["B:agent"]}


def test_coded_items_must_quote_their_speaker_and_name_facts_it_held():
    export, k = exported()
    before = json.dumps(export, ensure_ascii=False)
    seen = []
    settings = Settings(api_key="test", database=":memory:")
    report = code_talks(export, settings, transport=httpx.MockTransport(coder(seen)))
    assert report["coding_version"] == CODING_VERSION
    assert report["source"] == {
        "run_id": "run-1",
        "name": "测试",
        "forum_protocol_version": "forum-v5",
    }
    rows = {r["talk_id"]: r for r in report["talks"]}
    talk_bc = kinds(export["events"], "forum_talk_held")[1]["data"]["id"]
    coding = rows[talk_bc]["coding"]
    assert coding["question_outcome"] == "partial"
    assert [c["by"] for c in coding["coordination"]] == ["B:agent"]
    assert coding["misstatements"] == []
    assert coding["conveyed_facts"] == [{"by": "B:agent", "fact_id": FACT_B, "quote": QUOTE}]
    assert rows[talk_bc]["dropped"] == {
        "quote not found": 1,
        "speaker not in talk": 1,
        "fact not held": 1,
    }
    summary = report["summary"]
    assert summary["coded"] == 2 and summary["failed"] == 0 and summary["requests"] == 2
    assert summary["coordination"]["declared"] == {"regulator": 1}
    # In the talk whose participants' facts are all known, B both declared and conveyed
    # its practice.
    assert summary["credited_vs_conveyed"] == {"both": 1, "credited_only": 0, "conveyed_only": 0}
    # The coder reads the talk and the facts, never the scribe-era record or the world.
    view = json.loads(seen[0]["messages"][1]["content"])
    assert set(view) == {"talk", "facts"} and "record" not in view["talk"]
    assert seen[0]["thinking"] == {"type": "enabled"}
    # Nothing is written back into the run.
    assert json.dumps(export, ensure_ascii=False) == before
    assert len(k.world.industry.facts) == 2


def test_the_coder_stops_at_its_budget():
    export, _ = exported()
    settings = Settings(api_key="test", database=":memory:")
    report = code_talks(
        export, settings, max_calls=1, workers=1, transport=httpx.MockTransport(coder())
    )
    assert report["summary"]["coded"] == 1
    assert "budget" in report["summary"]["stopped"]
