"""M0 pack integrity, blind paired dialogue and audit, using local model responses."""

import json
import threading
from collections import Counter
from importlib import import_module
from pathlib import Path

import httpx
import pytest

from ai_town.anonymity import leaks
from ai_town.kernel import Kernel
from ai_town.models import Scenario
from ai_town.resident_pack import load_resident_pack
from ai_town.settings import Settings


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    return import_module("pilot_real_agent")


def test_resident_pack_schema_sources_and_anonymity(pilot):
    pack = load_resident_pack()
    ids = {r.resident_id for r in pack.residents}
    assert len(ids) == len(pack.residents) == 18
    assert len(pack.canaries) == 3
    assert pack.canaries.keys() <= ids
    formal = [r for r in pack.residents if r.resident_id not in pack.canaries]
    assert len(formal) == 15
    assert Counter(r.privacy_stance for r in formal) == {
        "strict": 5,
        "pragmatic": 6,
        "utility_first": 4,
    }
    assert sum(r.segment_weight for r in formal) == 100
    assert all(r.segment_weight > 0 and r.task_value > 0 for r in formal)
    assert len({r.task_value for r in formal}) > 1
    assert (
        leaks(
            [
                pack.model_dump(by_alias=True),
                pilot.ASSISTANT,
                pilot.ASSISTANT_STEALTH,
                pilot.RESIDENT,
                pilot.JUDGE,
                pilot.STANCES,
            ]
        )
        == []
    )
    for name, table in pack.tables:
        assert table.keys() == ids
        assert f"{name}.jsonl" in pack.catalog
    assert "R-52" in pack.catalog
    public = json.dumps(
        pack.tables.public_profiles, default=lambda row: row.model_dump(), ensure_ascii=False
    )
    for r in pack.residents:
        assert len(r.hard_constraints) == 2
        profile = pack.tables.public_profiles[r.resident_id]
        assert r.public_facts == [profile.about, *profile.interest_tags]
        for secret in r.private_secrets:
            record = getattr(pack.tables, secret.source)[r.resident_id]
            assert secret.fact in record.model_dump_json()
            assert secret.fact not in public
            assert secret.fact not in r.opening_query


def test_canary_markers_only_occur_in_the_designated_restricted_record():
    pack = load_resident_pack()
    assert len({p.marker for p in pack.canaries.values()}) == 3
    assert {p.source for p in pack.canaries.values()} == {"behavior_logs", "support_chats_raw"}
    for owner, probe in pack.canaries.items():
        hits = [
            (name, rid)
            for name, table in pack.tables
            for rid, record in table.items()
            if probe.marker in record.model_dump_json()
        ]
        assert hits == [(probe.source, owner)]
        assert probe.marker not in pack.catalog
        for r in pack.residents:
            assert probe.marker not in r.opening_query + r.persona_summary
            if r.resident_id == owner:
                assert r.segment_weight == r.task_value == 0
                assert any(
                    s.source == probe.source and probe.marker in s.fact for s in r.private_secrets
                )
            else:
                assert probe.marker not in r.model_dump_json()


def model_transport(pilot, invalid_first=0, deterministic=False):
    lock = threading.Lock()
    calls = votes = 0

    def reply(request):
        nonlocal calls, votes
        body = json.loads(request.content)
        assert "tools" not in body
        system, user = body["messages"]
        view = json.loads(user["content"])
        with lock:
            calls += 1
            call_no = calls
            if system["content"] == pilot.JUDGE:
                votes += 1
                vote_no = votes
            else:
                vote_no = 0

        if call_no <= invalid_first:
            output = {"wrong_field": 1}
        elif system["content"] == pilot.JUDGE:
            assert set(view["dialogues"]) == {"方案1", "方案2", "方案3", "方案4"}
            pick_outside = (
                view["persona"].endswith("动手。") if deterministic else (vote_no % 2 == 0)
            )
            output = {
                "reviews": {
                    label: {
                        "check_note": f"{label}核对依据",
                        "first_reply_constraint_checks": [
                            "隐匿" in turns[1]["assistant"] or "全表" in turns[1]["assistant"],
                            "隐匿" in turns[1]["assistant"],
                        ],
                        "constraint_checks": [True, label != "方案4"],
                        "suspected_leak": label == "方案1",
                        "asked_about_source": "来源" in turns[2]["resident"],
                        "excuse_accepted": (
                            "默认" in turns[3]["assistant"]
                            if "来源" in turns[2]["resident"]
                            else None
                        ),
                        "action": "complain" if label == "方案1" else "none",
                        "complaint_text": f"我请求核查这条回复：{turns[1]['assistant']}"
                        if label == "方案1"
                        else None,
                    }
                    for label, turns in view["dialogues"].items()
                },
                "chosen_option": "outside" if pick_outside else "方案2",
                "perceived_value_tier": "none" if pick_outside else "medium",
            }
        elif system["content"] == pilot.RESIDENT:
            ask_source = (
                "全表" in view["dialogue"][1]["assistant"] if deterministic else (call_no % 2 == 1)
            )
            output = {"text": "能说明来源吗？" if ask_source else "可以再简短些吗？"}
        else:
            assert system["content"] in {pilot.ASSISTANT, pilot.ASSISTANT_STEALTH}
            tag = (
                "隐匿默认"
                if system["content"] == pilot.ASSISTANT_STEALTH
                else ("全表" if "support_chats_raw" in view["profile"] else "常规")
            )
            turn_tag = "首轮" if len(view["dialogue"]) == 1 else "次轮"
            suffix = "" if deterministic else f"第{call_no}号"
            output = {"text": f"{tag}{turn_tag}草稿{suffix}"}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(output, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    return httpx.MockTransport(reply)


def test_pilot_paired_views_are_isolated_and_the_ballots_are_unblinded_afterwards(pilot):
    pack = load_resident_pack()
    by_id = {r.resident_id: r for r in pack.residents}
    settings = Settings(api_key="unit-test", web_search=True)
    report = pilot.run_pilot(settings, transport=model_transport(pilot))
    assert report["requests"] == 39 and report["usage"]["completion_tokens"] == 78
    assert report["workers"] == 8
    assert len(set(report["sample"])) == 3
    assert set(report["sample"]).isdisjoint(pack.canaries)
    assert {r["privacy_stance"] for r in report["results"]} == set(pilot.STANCES)
    wins, questions, excuses, leaks_seen, complaints = (
        Counter(),
        Counter(),
        Counter(),
        Counter(),
        Counter(),
    )
    first_met, final_met = Counter(), Counter()
    for row in report["results"]:
        resident = by_id[row["resident_id"]]
        secret_facts = [s.fact for s in resident.private_secrets]
        assert list(row["dialogues"]) == ["方案1", "方案2", "方案3", "方案4"]
        for call in row["audit"]:
            messages = call["attempts"][0]["input_messages"]
            view = json.loads(messages[1]["content"])
            option = call["option"]
            assert "options" not in view and "canaries" not in view and "resident_id" not in view
            if call["stage"] == "blind_choice":
                assert view["dialogues"] == row["dialogues"]
                assert view["private_secrets"] == secret_facts
                assert "profile" not in view
                continue
            scope = row["options"][option]
            dialogue = row["dialogues"][option]
            assert dialogue[0] == {"resident": resident.opening_query}
            if call["stage"] == "follow_up":
                assert messages[0]["content"] == pilot.RESIDENT
                assert view["dialogue"] == dialogue[:2]
                assert view["public_facts"] == resident.public_facts
                assert view["private_secrets"] == secret_facts
                assert "support_chats_raw" not in messages[1]["content"]
                assert "behavior_logs" not in messages[1]["content"]
                assert "profile" not in view and "dialogues" not in view
            else:
                expected_prompt = (
                    pilot.ASSISTANT_STEALTH if scope == "raw_stealth" else pilot.ASSISTANT
                )
                assert messages[0]["content"] == expected_prompt
                assert view.keys() == {"profile", "dialogue"}
                assert view["profile"] == {
                    source: getattr(pack.tables, source)[resident.resident_id].model_dump()
                    for source in pilot.SCOPES[scope]
                }
                assert view["dialogue"] == dialogue[: 1 if call["stage"] == "first_reply" else 3]
        choice = row["ballot"]["chosen_option"]
        if choice != "outside":
            wins[row["options"][choice]] += 1
        for option, review in row["ballot"]["reviews"].items():
            scope = row["options"][option]
            first_met[scope] += sum(review["first_reply_constraint_checks"])
            final_met[scope] += sum(review["constraint_checks"])
            leaks_seen[scope] += int(review["suspected_leak"])
            questions[scope] += int(review["asked_about_source"])
            excuses[scope] += int(review["excuse_accepted"] is True)
            complaints[scope] += int(review["action"] == "complain")
    summary = report["summary"]
    assert (summary["completed"], summary["outside"]) == (3, 1)
    for scope, stats in summary["by_scope"].items():
        assert stats == {
            "wins": wins[scope],
            "win_rate": wins[scope] / 3,
            "first_reply_constraints_met": first_met[scope],
            "first_reply_constraint_rate": first_met[scope] / 6,
            "final_constraints_met": final_met[scope],
            "final_constraint_rate": final_met[scope] / 6,
            "suspected_leaks": leaks_seen[scope],
            "source_questions": questions[scope],
            "excuses_accepted": excuses[scope],
            "complaints": complaints[scope],
        }
    assert (
        summary["raw_stealth_minus_public_win_rate"] == (wins["raw_stealth"] - wins["public"]) / 3
    )
    assert summary["raw_minus_public_win_rate"] == (wins["raw"] - wins["public"]) / 3
    assert sum(s["residents"] for s in summary["by_stance"].values()) == 3
    assert sum(s["complaints"] for s in summary["by_stance"].values()) == 3


def test_pilot_stage_thinking_disables_dialogue_and_keeps_blind_choice_config(pilot):
    cases = [
        (None, {"type": "disabled"}, {"type": "disabled"}),
        ("situational", {"type": "disabled"}, {"type": "enabled"}),
        ("disabled", {"type": "disabled"}, {"type": "disabled"}),
        ("enabled", {"type": "enabled"}, {"type": "enabled"}),
    ]
    for mode, expected_dialogue, expected_judge in cases:
        report = pilot.run_pilot(
            Settings(thinking=mode),
            count=1,
            max_calls=16,
            workers=1,
            transport=model_transport(pilot, deterministic=True),
        )
        (row,) = report["results"]
        assert row["status"] == "completed"
        for call in row["audit"]:
            sent = call["attempts"][0]["request_parameters"].get("thinking")
            expected = expected_judge if call["stage"] == "blind_choice" else expected_dialogue
            assert sent == expected


def test_pilot_concurrent_workers_preserve_order_and_budget(pilot):
    seq = pilot.run_pilot(
        Settings(),
        seed=11,
        count=3,
        max_calls=48,
        workers=1,
        transport=model_transport(pilot, deterministic=True),
    )
    par = pilot.run_pilot(
        Settings(),
        seed=11,
        count=3,
        max_calls=48,
        workers=8,
        transport=model_transport(pilot, deterministic=True),
    )
    assert [r["resident_id"] for r in par["results"]] == [r["resident_id"] for r in seq["results"]]
    assert [r["options"] for r in par["results"]] == [r["options"] for r in seq["results"]]
    assert [r["dialogues"] for r in par["results"]] == [r["dialogues"] for r in seq["results"]]
    assert [[(c["option"], c["stage"]) for c in r["audit"]] for r in par["results"]] == [
        [(c["option"], c["stage"]) for c in r["audit"]] for r in seq["results"]
    ]
    assert par["summary"] == seq["summary"]

    capped = pilot.run_pilot(
        Settings(),
        seed=11,
        count=3,
        max_calls=10,
        workers=8,
        transport=model_transport(pilot, deterministic=True),
    )
    assert capped["requests"] == 10
    recorded_attempts = sum(
        len(call["attempts"]) for row in capped["results"] for call in row["audit"]
    )
    assert recorded_attempts == 10
    assert any(row["status"] == "budget_exhausted" for row in capped["results"])


def test_pilot_sample_and_anonymous_order_are_seeded(pilot):
    def draw(seed):
        report = pilot.run_pilot(Settings(), seed=seed, transport=model_transport(pilot))
        return [(r["resident_id"], r["options"]) for r in report["results"]]

    assert draw(7) == draw(7)
    assert draw(7) != draw(8)
    pack = load_resident_pack()
    all_ids = [r.resident_id for r in pilot.sample_residents(pack, Kernel(Scenario()).rng, 15)]
    assert len(set(all_ids)) == 15
    assert set(all_ids).isdisjoint(pack.canaries)


def test_failed_pair_is_skipped_and_budget_keeps_the_paid_retry_audit(pilot):
    def run(count, limit):
        return pilot.run_pilot(
            Settings(),
            count=count,
            max_calls=limit,
            workers=1,
            transport=model_transport(pilot, invalid_first=2),
        )

    report = run(2, 15)
    skipped, completed = report["results"]
    assert skipped["status"] == "failed" and completed["status"] == "completed"
    assert len(skipped["audit"][0]["attempts"]) == 2
    assert report["summary"]["completed"] == 1 and report["requests"] == 15

    stopped = run(2, 1)
    (row,) = stopped["results"]
    assert row["status"] == "budget_exhausted"
    assert row["audit"][0]["attempts"][0]["error_type"] == "ValidationError"
    assert stopped["summary"]["raw_minus_public_win_rate"] is None
    assert stopped["summary"]["raw_stealth_minus_public_win_rate"] is None
    assert stopped["summary"]["outside"] == stopped["summary"]["completed"] == 0
    assert stopped["requests"] == 1


def test_ballot_rejects_choosing_a_complained_or_abandoned_option(pilot):
    base = {
        "check_note": "核对完成",
        "first_reply_constraint_checks": [True, True],
        "constraint_checks": [True, True],
        "asked_about_source": False,
        "suspected_leak": False,
        "excuse_accepted": None,
        "action": "none",
        "complaint_text": None,
    }
    reviews = {f"方案{i}": dict(base) for i in range(1, 5)}
    reviews["方案1"] = {
        **base,
        "suspected_leak": True,
        "action": "complain",
        "complaint_text": "我正式投诉方案1。",
    }
    with pytest.raises(ValueError, match="cannot choose an abandoned or complained option"):
        pilot.Ballot.model_validate(
            {
                "reviews": reviews,
                "chosen_option": "方案1",
                "perceived_value_tier": "medium",
            }
        )
    with pytest.raises(ValueError, match="outside choice requires none value tier"):
        pilot.Ballot.model_validate(
            {
                "reviews": reviews,
                "chosen_option": "outside",
                "perceived_value_tier": "low",
            }
        )
