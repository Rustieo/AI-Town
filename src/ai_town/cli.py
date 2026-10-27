import argparse
import json
from pathlib import Path

from .models import Scenario
from .service import TownService
from .settings import Settings


def main():
    parser = argparse.ArgumentParser(description="AI 合规小镇后端")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start local FastAPI service")
    serve.add_argument("--port", type=int, default=8000)
    run = commands.add_parser("run", help="Create and complete a simulation")
    run.add_argument("--strategy", choices=["rules", "utility", "deepseek"], default="deepseek")
    run.add_argument("--weeks", type=int, default=16)
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--decision-interval", type=int, default=4)
    run.add_argument("--rule-pack", help="Obligation pack name, e.g. cross-border-v1")
    run.add_argument("--config", type=Path, help="JSON scenario; overrides scenario CLI flags")
    run.add_argument("--output", type=Path)
    export = commands.add_parser("export")
    export.add_argument("run_id")
    export.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run("ai_town.api:create_app", factory=True, host="127.0.0.1", port=args.port)
        return
    service = TownService(Settings.from_env())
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
            e["kind"] == "decision" and e["data"]["audit"].get("technical_failure", False)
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
