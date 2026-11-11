import argparse
import json
from dataclasses import replace
from pathlib import Path

from .models import Scenario, default_roles
from .service import TownService
from .settings import PROVIDERS, Settings


def model_options(parser) -> None:
    """Which provider and model serve the requests; .env (AI_TOWN_PROVIDER, ..._MODEL) by
    default."""
    parser.add_argument(
        "--provider",
        choices=sorted(PROVIDERS),
        help="Model provider; default AI_TOWN_PROVIDER in .env, else deepseek",
    )
    parser.add_argument("--model", help="Model name at the provider, e.g. google/gemma-4-31b-it")


def model_settings(args) -> Settings:
    settings = Settings.from_env(getattr(args, "provider", None))
    if getattr(args, "model", None):
        settings = replace(settings, model=args.model)
    return settings


def main():
    parser = argparse.ArgumentParser(description="AI 合规小镇后端")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start local FastAPI service")
    serve.add_argument("--port", type=int, default=8000)
    run = commands.add_parser("run", help="Create and complete a simulation")
    # "deepseek" is the model strategy, served by the configured provider (--provider).
    run.add_argument("--strategy", choices=["rules", "utility", "deepseek"], default="deepseek")
    model_options(run)
    run.add_argument(
        "--web-search",
        action="store_true",
        default=None,
        help="启用 DeepSeek search/open 联网工具（产生真实费用；只支持 deepseek 供应商）",
    )
    run.add_argument("--weeks", type=int, default=16)
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--decision-interval", type=int, default=4)
    run.add_argument("--rule-pack", help="Obligation pack name, e.g. cross-border-v1")
    run.add_argument(
        "--organization",
        action="append",
        default=[],
        metavar="COMPANY",
        help="Run this company as CEO, engineering and security roles (M5); repeatable",
    )
    run.add_argument(
        "--structure",
        choices=["ceo_decides", "security_veto", "independent_reporting"],
        default="ceo_decides",
    )
    run.add_argument(
        "--role-driver", choices=["rules", "llm"], default="rules", help="Driver of every role"
    )
    run.add_argument(
        "--forum",
        action="store_true",
        help="Hold the industry forum every 13 weeks, with side talks between companies",
    )
    run.add_argument(
        "--guidance",
        action="store_true",
        help="Let single-agent companies ask the regulator for written guidance on disputed rules",
    )
    run.add_argument(
        "--transfers",
        action="store_true",
        help="Let single-agent companies pay each other, e.g. to honour a forum cost share",
    )
    run.add_argument(
        "--intel",
        action="store_true",
        help="Let companies privately hear noisy hints about the rule pack's disputed draws",
    )
    run.add_argument(
        "--usage-cost",
        type=float,
        default=0.0,
        help="Cost of serving one use (compute, moderation); 0 keeps zero marginal cost",
    )
    run.add_argument(
        "--shocks",
        action="store_true",
        help="Draw external shocks from the shocks-v1 catalog (demand, costs, harm, staff, ...)",
    )
    run.add_argument(
        "--shock-intensity",
        type=float,
        default=1.0,
        help="Multiplies every shock's weekly chance (with --shocks)",
    )
    run.add_argument(
        "--max-calls",
        type=int,
        help="模型及联网 HTTP 请求总预算（含重试）；超额使运行无效",
    )
    run.add_argument("--max-model-tokens", type=int, help="Model token budget, likewise")
    run.add_argument("--config", type=Path, help="JSON scenario; overrides scenario CLI flags")
    run.add_argument("--output", type=Path)
    validity = commands.add_parser("validity", help="Role validity checks (§7.9)")
    validity.add_argument("--driver", choices=["rules", "llm"], default="rules")
    validity.add_argument("--repeats", type=int, default=3)
    validity.add_argument("--output", type=Path)
    replay = commands.add_parser(
        "replay", help="Ask the model to decide on the observations saved in an export"
    )
    replay.add_argument("export_file", type=Path, help="JSON written by run --output or export")
    replay.add_argument("--repeats", type=int, default=1)
    replay.add_argument(
        "--conduct-only", action="store_true", help="Only decisions that offer obligation actions"
    )
    replay.add_argument("--limit", type=int, help="At most this many decisions")
    replay.add_argument("--max-calls", type=int, help="Stop after this many model requests")
    replay.add_argument("--workers", type=int, default=4, help="Decisions requested at once")
    replay.add_argument("--output", type=Path)
    model_options(replay)
    code = commands.add_parser(
        "code-talks",
        help="Code the forum side talks of an export with a model, offline; nothing is written back",
    )
    code.add_argument("export_file", type=Path, help="JSON written by run --output or export")
    code.add_argument("--output", type=Path, required=True)
    code.add_argument("--max-calls", type=int, help="Stop after this many model requests")
    code.add_argument("--workers", type=int, default=4, help="Talks coded at once")
    code.add_argument("--limit", type=int, help="Only the first N side talks")
    code.add_argument(
        "--thinking", choices=["enabled", "disabled"], default="enabled", help="Coder thinking"
    )
    model_options(code)
    export = commands.add_parser("export")
    export.add_argument("run_id")
    export.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run("ai_town.api:create_app", factory=True, host="127.0.0.1", port=args.port)
        return
    if args.command == "code-talks":
        from .coding import code_talks

        settings = model_settings(args)
        if not settings.api_key:
            raise SystemExit(f"Set {settings.key_name} in .env to code side talks")

        def write(report):
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        report = code_talks(
            json.loads(args.export_file.read_text(encoding="utf-8")),
            settings,
            args.max_calls,
            args.thinking,
            args.limit,
            args.workers,
            on_progress=write,
        )
        write(report)
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return
    if args.command == "replay":
        from .replay import replay as replay_decisions

        settings = model_settings(args)
        if not settings.api_key:
            raise SystemExit(f"Set {settings.key_name} in .env to replay decisions")

        def save(report):
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                )

        report = replay_decisions(
            json.loads(args.export_file.read_text(encoding="utf-8")),
            settings,
            args.repeats,
            args.conduct_only,
            args.limit,
            args.max_calls,
            workers=args.workers,
            on_progress=save,
        )
        save(report)
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return
    settings = model_settings(args)
    if args.command == "run" and args.web_search:
        settings = replace(settings, web_search=True)
    service = TownService(settings)
    if args.command == "validity":
        from .org.drivers import make_drivers
        from .org.validity import validity_report

        settings = service.settings
        report = validity_report(
            make_drivers(settings if args.driver == "llm" else None),
            args.driver,
            args.repeats,
            {"ceo": settings.model, "security": settings.model} if args.driver == "llm" else None,
        )
        text = json.dumps(report, ensure_ascii=False, indent=2)
        print(text)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text, encoding="utf-8")
        return
    if args.command == "run":
        scenario = (
            Scenario.model_validate_json(args.config.read_text())
            if args.config
            else Scenario(
                strategy=args.strategy,
                weeks=args.weeks,
                seed=args.seed,
                decision_interval=args.decision_interval,
                rule_pack=args.rule_pack,
                organizations=[
                    {
                        "company_id": company,
                        "structure": args.structure,
                        "roles": [
                            {**r.model_dump(), "driver": args.role_driver} for r in default_roles()
                        ],
                        "scribe_driver": args.role_driver,
                    }
                    for company in args.organization
                ],
                role_budget={"max_calls": args.max_calls, "max_tokens": args.max_model_tokens},
                forum={"enabled": True} if args.forum else {},
                shocks={"enabled": True, "intensity": args.shock_intensity} if args.shocks else {},
                market={"usage_cost": args.usage_cost} if args.usage_cost else {},
                intel={"enabled": True} if args.intel else {},
                guidance={"enabled": True} if args.guidance else {},
                transfers={"enabled": True} if args.transfers else {},
            )
        )
        run_id = service.create(scenario)["id"]
        print(f"run_id={run_id}", flush=True)
        for _ in range(scenario.weeks):
            result = service.advance(run_id, 1)
            print(
                f"week={result['metrics']['week']} cases={result['metrics']['cases']} "
                f"harms={result['metrics']['actual_harms']}",
                flush=True,
            )
        artifact = service.export(run_id)
        failures = sum(
            e["kind"] in {"decision", "role_call"}
            and e["data"]["audit"].get("technical_failure", False)
            for e in artifact["events"]
        )
        print(
            json.dumps(
                {"run_id": run_id, "metrics": artifact["metrics"], "model_failures": failures},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        artifact = service.export(args.run_id)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.command == "run" and failures:
        raise SystemExit("Simulation saved, but model failures occurred; inspect decision audit.")


if __name__ == "__main__":
    main()
