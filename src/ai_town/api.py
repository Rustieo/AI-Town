import asyncio
import json
import mimetypes
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from .evaluation import metrics
from .kernel import Kernel
from .models import ROLE_ORDER, Model, Scenario
from .observations import company_observation
from .product_memory import assemble
from .service import TownService
from .settings import Settings
from .storage import ConflictError

# Windows 注册表可能把 .js 映射为 text/plain，浏览器会拒绝加载 ES 模块。
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")


class StepRequest(Model):
    steps: int = Field(default=1, ge=1, le=260)


def create_app(settings: Settings | None = None) -> FastAPI:
    service = TownService(settings or Settings.from_env())
    app = FastAPI(
        title="AI 合规小镇 MVP",
        version="0.1.0",
        description="本地研究后台；state/events/export 为研究者全量视角。HopSpec 尚未实现。",
    )
    app.state.service = service
    web_root = Path(__file__).parent / "web"
    app.mount("/static", StaticFiles(directory=web_root), name="static")

    @app.get("/", include_in_schema=False)
    def town_ui():
        return FileResponse(web_root / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/journal", include_in_schema=False)
    def journal_ui():
        return FileResponse(web_root / "journal.html", headers={"Cache-Control": "no-cache"})

    @app.exception_handler(KeyError)
    async def missing(request: Request, error: KeyError):
        return JSONResponse(
            status_code=404, content={"detail": "Run, company or snapshot not found"}
        )

    @app.exception_handler(ConflictError)
    async def conflict(request: Request, error: ConflictError):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(ValueError)
    async def invalid(request: Request, error: ValueError):
        return JSONResponse(status_code=400, content={"detail": str(error)})

    @app.get("/health")
    def health():
        # Which provider and model the model strategy would use; never the key.
        return {
            "status": "ok",
            "governance_implemented": False,
            "model_provider": service.settings.provider,
            "model": service.settings.model,
        }

    @app.post("/runs", status_code=201)
    def create_run(scenario: Scenario):
        return service.create(scenario)

    @app.get("/runs")
    def list_runs():
        return service.store.list_runs()

    @app.get("/runs/{run_id}")
    def get_run(run_id: str):
        return service.store.get(run_id)

    @app.post("/runs/{run_id}/step")
    def step(run_id: str, command: StepRequest):
        return service.advance(run_id, command.steps)

    @app.post("/runs/{run_id}/pause")
    def pause(run_id: str):
        return service.store.set_status(run_id, "paused")

    @app.post("/runs/{run_id}/resume")
    def resume(run_id: str):
        return service.store.set_status(run_id, "ready")

    @app.get("/runs/{run_id}/state")
    def state(run_id: str, week: int | None = Query(default=None, ge=0)):
        return service.store.snapshot(run_id, week).model_dump()

    @app.get("/runs/{run_id}/companies/{company_id}/observation")
    def observation(run_id: str, company_id: str):
        scenario = Scenario.from_run(service.store.get(run_id))
        world = service.store.snapshot(run_id)
        result = company_observation(
            world,
            company_id,
            scenario.learning_enabled,
            scenario.rule_pack,
            None if scenario.product_memory.enabled else scenario.observation_limit,
            scenario.utility.horizon_weeks,
        )
        if scenario.product_memory.enabled:
            return assemble(world, company_id, result, scenario.product_memory)
        return result

    @app.get("/runs/{run_id}/companies/{company_id}/roles/{role_id}/observation")
    def role_observation(run_id: str, company_id: str, role_id: str):
        """What one role of a multi-role company sees this week (§7.4)."""
        scenario = Scenario.from_run(service.store.get(run_id))
        if scenario.organization(company_id) is None or role_id not in ROLE_ORDER:
            raise KeyError(role_id)
        kernel = Kernel(scenario, service.store.snapshot(run_id))
        base = company_observation(
            kernel.world,
            company_id,
            scenario.learning_enabled,
            scenario.rule_pack,
            None,
            scenario.utility.horizon_weeks,
        )
        return kernel.view(company_id, role_id, base)

    @app.get("/runs/{run_id}/metrics")
    def get_metrics(run_id: str):
        return metrics(service.store.snapshot(run_id))

    @app.get("/runs/{run_id}/journal")
    def journal(
        run_id: str,
        company: str,
        week: int | None = Query(default=None, ge=0),
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=12, ge=1, le=50),
        kind: str | None = Query(default=None),
    ):
        return service.store.decision_journal(run_id, company, week, after, limit, kind=kind)

    @app.get("/runs/{run_id}/evaluations")
    def evaluations(
        run_id: str,
        week: int | None = Query(default=None, ge=0),
        up_to_week: int | None = Query(default=None, ge=0),
        company: str | None = Query(default=None),
        resident: str | None = Query(default=None),
    ):
        return service.store.resident_evaluations(
            run_id, week=week, up_to_week=up_to_week, company=company, resident=resident
        )

    @app.get("/runs/{run_id}/events")
    def events(
        run_id: str,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=1000),
    ):
        return service.store.events(run_id, after, limit)

    @app.get("/runs/{run_id}/stream")
    def stream(run_id: str, request: Request, after: int = Query(default=0, ge=0)):
        service.store.get(run_id)

        async def generate():
            cursor = after
            while not await request.is_disconnected():
                batch = await asyncio.to_thread(service.store.events, run_id, cursor, 100)
                for event in batch:
                    cursor = event["sequence"]
                    yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                run = await asyncio.to_thread(service.store.get, run_id)
                if run["status"] == "completed" and not batch:
                    yield "event: end\ndata: {}\n\n"
                    return
                if not batch:
                    yield ": heartbeat\n\n"
                    await asyncio.sleep(1)

        return StreamingResponse(generate(), media_type="text/event-stream")

    @app.get("/runs/{run_id}/export")
    def export(run_id: str):
        return service.export(run_id)

    return app
