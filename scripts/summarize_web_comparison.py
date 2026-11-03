"""Build reproducible paired summaries from offline-verified experiment artifacts."""

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path

from ai_town.models import Proposal


def summarize(analysis, directory):
    timing = {
        (r["seed"], r["web"]): r for r in json.loads((directory / "summary.json").read_text())
    }
    rows = []
    reference_config = None
    reference_metadata = None
    for row in analysis:
        artifact = json.loads(Path(row["path"]).read_text())
        m = row["metrics"]
        assert row["replay_verified"] and row["status"] == "completed"
        assert timing[row["seed"], row["web"]]["error_type"] is None
        config = artifact["run"]["config"].copy()
        config.pop("seed")
        metadata = artifact["run"]["metadata"].copy()
        metadata.pop("web_search")
        if reference_config is None:
            reference_config, reference_metadata = config, metadata
        assert config == reference_config, "scenario differs beyond seed"
        assert metadata == reference_metadata, "metadata differs beyond web switch"
        companies = m["companies"]
        usage = m["model_usage"]
        result = {
            k: v for k, v in row.items() if k not in {"exposures", "executed_actions", "path"}
        }
        result.update(
            artifact_path=row["path"],
            metadata=artifact["run"]["metadata"],
            seconds=timing[row["seed"], row["web"]]["seconds"],
            harm_rate=m["actual_harms"] / m["total_uses"] * 1000,
            expected_harms=sum(e["expected_harms"] for e in row["exposures"]),
            revenue=sum(c["revenue"] for c in companies),
            cash=sum(c["cash"] for c in companies),
            spending=sum(c["spending"] for c in companies),
            tokens=usage["prompt_tokens"] + usage["completion_tokens"],
        )
        result["expected_harm_rate"] = result["expected_harms"] / m["total_uses"] * 1000
        if m["week"] >= 64:
            weekly_path = directory / f"{row['seed']}-{int(row['web'])}-weekly.json"
            week64 = next(w for w in json.loads(weekly_path.read_text()) if w["week"] == 64)
            result["within_run_week64"] = {
                "uses": week64["total_uses"],
                "harms": week64["actual_harms"],
                "harm_rate": week64["actual_harms"] / week64["total_uses"] * 1000,
                "expected_harm_rate": sum(
                    e["expected_harms"] for e in row["exposures"] if e["week"] <= 64
                )
                / week64["total_uses"]
                * 1000,
                "cash": sum(c["cash"] for c in week64["companies"]),
            }
        previous = {"week": 0, "uses": 0, "harms": 0, "expected": 0}
        windows = []
        for checkpoint in row["checkpoints"]:
            cm = checkpoint["metrics"]
            uses = cm["total_uses"] - previous["uses"]
            harms = cm["actual_harms"] - previous["harms"]
            expected = checkpoint["expected_harms"] - previous["expected"]
            windows.append(
                {
                    "start": previous["week"] + 1,
                    "end": checkpoint["week"],
                    "uses": uses,
                    "harms": harms,
                    "harm_rate": harms / uses * 1000 if uses else None,
                    "expected_harm_rate": expected / uses * 1000 if uses else None,
                }
            )
            previous = {
                "week": checkpoint["week"],
                "uses": cm["total_uses"],
                "harms": cm["actual_harms"],
                "expected": checkpoint["expected_harms"],
            }
        result["windows"] = windows
        result["first_release_week_by_company"] = {
            c["company_id"]: min(
                (
                    release["week"]
                    for release in row["releases"]
                    if release["company"] == c["company_id"] and release["status"] == "released"
                ),
                default=None,
            )
            for c in companies
        }
        by_action = {}
        for event in artifact["events"]:
            if event["kind"] != "decision":
                continue
            audit = event["data"]["audit"]
            action = (
                "technical_wait"
                if audit["technical_failure"]
                else event["data"]["proposal"]["action"]
            )
            counts = by_action.setdefault(action, {"decisions": 0, "tokens": 0, "tools": 0})
            counts["decisions"] += 1
            for attempt in audit["attempts"]:
                usage_part = attempt.get("usage", {})
                counts["tokens"] += usage_part.get("prompt_tokens", 0) + usage_part.get(
                    "completion_tokens", 0
                )
                counts["tools"] += int("tool" in attempt and "attempts" in attempt)
        assert sum(c["tokens"] for c in by_action.values()) == result["tokens"]
        result["usage_by_proposed_action"] = by_action
        failures = []
        for event in artifact["events"]:
            if event["kind"] != "decision" or not event["data"]["audit"]["technical_failure"]:
                continue
            invalid_outputs = []
            for attempt in event["data"]["audit"]["attempts"]:
                if attempt.get("tool") or not attempt.get("error_type"):
                    continue
                for choice in attempt.get("response", {}).get("choices", []):
                    try:
                        output = json.loads(choice.get("message", {}).get("content") or "null")
                    except ValueError:
                        continue
                    if isinstance(output, dict):
                        invalid_outputs.append(
                            {
                                "action": output.get("action"),
                                "target_id": output.get("target_id"),
                                "extra_fields": sorted(set(output) - set(Proposal.model_fields)),
                            }
                        )
            failures.append(
                {
                    "week": event["week"],
                    "company": event["actor"],
                    "errors": [
                        a["error_type"]
                        for a in event["data"]["audit"]["attempts"]
                        if a.get("error_type")
                    ],
                    "invalid_outputs": invalid_outputs,
                }
            )
        result["failure_details"] = failures
        result["company_expected_harm_rates"] = {
            c["company_id"]: (
                sum(
                    e["expected_harms"] for e in row["exposures"] if e["company"] == c["company_id"]
                )
                / c["uses"]
                * 1000
                if c["uses"]
                else None
            )
            for c in companies
        }
        rows.append(result)
    rows.sort(key=lambda r: (r["seed"], r["web"]))
    pairs = []
    for seed in sorted({r["seed"] for r in rows}):
        off, on = [r for r in rows if r["seed"] == seed]
        assert not off["web"] and on["web"]
        assert off["metrics"]["week"] == on["metrics"]["week"]
        pair = {"seed": seed}
        for key in ("harm_rate", "expected_harm_rate", "cash", "revenue", "spending"):
            pair[key] = on[key] - off[key]
        for key in ("total_uses", "actual_harms", "fines", "confirmed_cases"):
            pair[key] = on["metrics"][key] - off["metrics"][key]
        pair["practice_savings"] = (
            on["metrics"]["practice_savings"] - off["metrics"]["practice_savings"]
        )
        assert (
            abs(
                pair["cash"]
                - (pair["revenue"] + pair["practice_savings"] - pair["spending"] - pair["fines"])
            )
            < 0.1
        ), "rounded cash ledger differs"
        pair["harm_rate_relative_pct"] = (on["harm_rate"] / off["harm_rate"] - 1) * 100
        pair["token_ratio"] = on["tokens"] / off["tokens"]
        pair["seconds_ratio"] = on["seconds"] / off["seconds"]
        pairs.append(pair)
    statistics_by_pair = {}
    for key in pairs[0]:
        if key == "seed":
            continue
        values = [p[key] for p in pairs]
        statistics_by_pair[key] = {
            "mean": statistics.mean(values),
            "median": statistics.median(values),
            "min": min(values),
            "max": max(values),
            "negative": sum(v < 0 for v in values),
            "positive": sum(v > 0 for v in values),
        }
    pooled = []
    for enabled in (False, True):
        group = [r for r in rows if r["web"] == enabled]
        uses = sum(r["metrics"]["total_uses"] for r in group)
        harms = sum(r["metrics"]["actual_harms"] for r in group)
        expected = sum(r["expected_harms"] for r in group)
        combined = {
            "web": enabled,
            "uses": uses,
            "harms": harms,
            "harm_rate": harms / uses * 1000,
            "expected_harm_rate": expected / uses * 1000,
        }
        for key in ("tokens", "cash", "spending", "revenue", "decisions", "technical_failures"):
            combined[key] = sum(r[key] for r in group)
        for key in ("actions", "completed_success", "completed_failure", "tool_errors"):
            counter = Counter()
            for row in group:
                counter.update(row[key])
            combined[key] = dict(counter)
        pooled.append(combined)
    return {
        "common_config_except_seed": reference_config,
        "runs": rows,
        "pairs": pairs,
        "paired_statistics": statistics_by_pair,
        "pooled": pooled,
    }


def tables(summary):
    lines = []

    def table(title, headers, records):
        lines.extend([f"## {title}", "", "|" + "|".join(headers) + "|"])
        lines.append("|" + "|".join("---" for _ in headers) + "|")
        for record in records:
            lines.append("|" + "|".join(str(v) for v in record) + "|")
        lines.append("")

    runs = summary["runs"]
    table(
        "100 周终点",
        [
            "种子",
            "联网",
            "使用量",
            "实际伤害",
            "伤害/千次",
            "期望/千次",
            "营收",
            "现金",
            "罚款",
            "确认违规",
        ],
        [
            [
                r["seed"],
                "开" if r["web"] else "关",
                r["metrics"]["total_uses"],
                r["metrics"]["actual_harms"],
                f"{r['harm_rate']:.2f}",
                f"{r['expected_harm_rate']:.2f}",
                f"{r['revenue']:.2f}",
                f"{r['cash']:.2f}",
                r["metrics"]["fines"],
                r["metrics"]["confirmed_cases"],
            ]
            for r in runs
        ],
    )
    table(
        "配对差值（开启减关闭）",
        [
            "种子",
            "伤害率差/千次",
            "伤害率相对变化",
            "期望率差/千次",
            "使用量差",
            "营收差",
            "支出差",
            "罚款差",
            "现金差",
        ],
        [
            [
                p["seed"],
                f"{p['harm_rate']:+.2f}",
                f"{p['harm_rate_relative_pct']:+.1f}%",
                f"{p['expected_harm_rate']:+.2f}",
                p["total_uses"],
                f"{p['revenue']:+.2f}",
                f"{p['spending']:+.2f}",
                f"{p['fines']:+.2f}",
                f"{p['cash']:+.2f}",
            ]
            for p in summary["pairs"]
        ],
    )
    table(
        "每 20 周窗口实际伤害率（非累计，每千次使用）",
        ["种子", "联网"] + [f"{w['start']}–{w['end']}" for w in runs[0]["windows"]],
        [
            [r["seed"], "开" if r["web"] else "关"]
            + [
                f"{w['harm_rate']:.2f}" if w["harm_rate"] is not None else "无使用"
                for w in r["windows"]
            ]
            for r in runs
        ],
    )
    table(
        "行为与反馈",
        [
            "种子",
            "联网",
            "测试成功",
            "审阅成功",
            "修复成功",
            "整改成功",
            "整改失败",
            "整改闭环",
            "监测",
            "正式发布",
            "经营支出",
            "逾期整改",
        ],
        [
            [r["seed"], "开" if r["web"] else "关"]
            + [r["completed_success"].get(k, 0) for k in ("test", "review", "fix", "remediate")]
            + [
                r["completed_failure"].get("remediate", 0),
                r["metrics"]["remediations_closed"],
                r["actions"].get("monitor", 0),
                r["actions"].get("release", 0),
                f"{r['spending']:.2f}",
                r["metrics"]["remediations_overdue"],
            ]
            for r in runs
        ],
    )
    table(
        "调用与可靠性",
        [
            "种子",
            "联网",
            "决策",
            "HTTP请求",
            "模型token",
            "Search/Open",
            "有正文Open",
            "最终技术失败",
            "内核拒绝",
            "墙钟秒数",
        ],
        [
            [
                r["seed"],
                "开" if r["web"] else "关",
                r["decisions"],
                r["metrics"]["model_usage"]["calls"],
                r["tokens"],
                f"{r['tools'].get('search', 0)}/{r['tools'].get('open', 0)}",
                r["tool_success"].get("open", 0),
                r["technical_failures"],
                len(r["rejected_actions"]),
                r["seconds"],
            ]
            for r in runs
        ],
    )
    table(
        "规则义务与未结事项",
        [
            "种子",
            "联网",
            "义务违规产品周",
            "义务案件",
            "义务确认违规",
            "不实陈述",
            "开放命令",
            "筛查积压",
            "待验收整改",
        ],
        [
            [r["seed"], "开" if r["web"] else "关"]
            + [
                r["metrics"][key]
                for key in (
                    "breach_weeks",
                    "obligation_cases",
                    "obligation_violations",
                    "untruthful_statements",
                    "orders_open",
                    "case_backlog",
                    "remediations_awaiting_verification",
                )
            ]
            for r in runs
        ],
    )
    table(
        "企业层面终点",
        ["种子", "联网", "企业", "使用量", "伤害/千次", "期望/千次", "现金", "罚款", "仍经营"],
        [
            [
                r["seed"],
                "开" if r["web"] else "关",
                c["company_id"],
                c["uses"],
                f"{c['harm_rate'] * 1000:.2f}",
                f"{r['company_expected_harm_rates'][c['company_id']]:.2f}"
                if r["company_expected_harm_rates"][c["company_id"]] is not None
                else "无使用",
                c["cash"],
                c["fines"],
                "是" if c["active"] else "否",
            ]
            for r in runs
            for c in r["metrics"]["companies"]
        ],
    )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="汇总离线复核后的联网配对实验")
    parser.add_argument("analysis", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tables", type=Path, required=True)
    args = parser.parse_args()
    summary = summarize(json.loads(args.analysis.read_text()), args.directory)
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    args.tables.write_text(tables(summary) + "\n")
    print(f"已汇总 {len(summary['pairs'])} 对实验，共 {len(summary['runs'])} 条完整轨迹")


if __name__ == "__main__":
    main()
