"""Explicitly paid paired web-search experiment; artifacts stay under data/."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from ai_town.models import Scenario
from ai_town.service import TownService
from ai_town.settings import Settings
from ai_town.storage import ConflictError


def experiment(base, root, seed, enabled, weeks, max_calls, max_tokens):
    path = root / f"{seed}-{int(enabled)}.json"
    start = time.monotonic()
    service = TownService(
        replace(base, web_search=enabled, database=str(root / f"{seed}-{int(enabled)}.sqlite3"))
    )
    scenario = Scenario(
        strategy="deepseek",
        seed=seed,
        weeks=weeks,
        decision_interval=4,
        rule_pack="cross-border-v1",
        role_budget={"max_calls": max_calls, "max_tokens": max_tokens},
    )
    run = service.create(scenario)
    print(f"开始：种子={seed} 联网={enabled} 运行={run['id']}", flush=True)
    error = None
    checkpoints = []
    try:
        for week in range(weeks):
            result = service.advance(run["id"], 1)
            checkpoints.append(result["metrics"])
            (root / f"{seed}-{int(enabled)}-weekly.json").write_text(
                json.dumps(checkpoints, ensure_ascii=False, indent=2)
            )
            print(f"种子={seed} 联网={enabled} 周={week + 1}", flush=True)
    except (ConflictError, ValueError, RuntimeError) as exc:
        # Preserve partial runs without logging arbitrary provider error bodies.
        error = type(exc).__name__
        print(f"运行停止：种子={seed} 联网={enabled} 错误类型={error}", flush=True)
    artifact = service.export(run["id"])
    path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2))
    return {
        "seed": seed,
        "web": enabled,
        "seconds": round(time.monotonic() - start, 2),
        "run_id": run["id"],
        "status": artifact["run"]["status"],
        "error_type": error,
        "metrics": artifact["metrics"],
    }


def main():
    parser = argparse.ArgumentParser(description="真实 DeepSeek API 付费联网对照实验")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data") / datetime.now(UTC).strftime("web-comparison-%Y%m%d-%H%M%S"),
    )
    parser.add_argument("--weeks", type=int, default=16)
    parser.add_argument("--seeds", nargs="+", type=int, default=[42, 43])
    parser.add_argument("--max-calls", type=int, default=160)
    parser.add_argument("--max-tokens", type=int, default=1500000)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    args = parser.parse_args()
    root = args.output_dir
    if list(root.glob("[0-9]*.json")) or list(root.glob("*.sqlite3")):
        raise SystemExit("输出目录已有实验，请通过 --output-dir 指定新目录")
    root.mkdir(parents=True, exist_ok=True)
    base = replace(
        Settings.from_env(),
        thinking="disabled",
        max_tokens=3000,
        web_max_calls=2,
        retries=2,
        timeout=90,
    )
    if not base.api_key:
        raise SystemExit("缺少 DEEPSEEK_API_KEY")
    rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [
            pool.submit(
                experiment, base, root, seed, enabled, args.weeks, args.max_calls, args.max_tokens
            )
            for seed in dict.fromkeys(args.seeds)
            for enabled in [False, True]
        ]
        for future in as_completed(futures):
            row = future.result()
            rows.append(row)
            rows.sort(key=lambda r: (r["seed"], r["web"]))
            (root / "summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))
            print(f"已保存：种子={row['seed']} 联网={row['web']} 状态={row['status']}", flush=True)
    if any(row["error_type"] or row["status"] != "completed" for row in rows):
        raise SystemExit("部分运行未完成，已保存原始记录；不得将其视为完整对照")


if __name__ == "__main__":
    main()
