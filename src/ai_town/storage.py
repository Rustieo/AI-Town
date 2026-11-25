"""Atomic weekly commits, append-only events, historical snapshots, optimistic locking."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .journal import evaluation_week_view, journal_step
from .models import Event, Scenario, World


class ConflictError(Exception):
    pass


class Store:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, config TEXT NOT NULL, metadata TEXT NOT NULL,
                    status TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    run_id TEXT NOT NULL REFERENCES runs(id), week INTEGER NOT NULL,
                    state TEXT NOT NULL, PRIMARY KEY (run_id, week)
                );
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES runs(id), event_id TEXT NOT NULL,
                    week INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
                    UNIQUE (run_id, event_id)
                );
                CREATE TABLE IF NOT EXISTS role_views (
                    run_id TEXT NOT NULL, event_id TEXT NOT NULL, view TEXT NOT NULL,
                    PRIMARY KEY (run_id,event_id),
                    FOREIGN KEY (run_id,event_id) REFERENCES events(run_id,event_id)
                );
                CREATE INDEX IF NOT EXISTS events_run_seq ON events(run_id, sequence);
                CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
                BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
                BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, run_id: str, config: Scenario, metadata: dict, world: World) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO runs (id,config,metadata,status) VALUES (?,?,?,?)",
                (run_id, config.model_dump_json(), json.dumps(metadata), "ready"),
            )
            db.execute("INSERT INTO snapshots VALUES (?,?,?)", (run_id, 0, world.model_dump_json()))

    def get(self, run_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            return {
                **dict(row),
                "config": json.loads(row["config"]),
                "metadata": json.loads(row["metadata"]),
            }

    def list_runs(self) -> list[dict]:
        with self.connect() as db:
            return [
                {
                    "id": row["id"],
                    "status": row["status"],
                    "revision": row["revision"],
                    "created_at": row["created_at"],
                    "name": json.loads(row["config"])["name"],
                }
                for row in db.execute(
                    "SELECT id,status,revision,created_at,config FROM runs "
                    "ORDER BY created_at DESC,id"
                )
            ]

    def snapshot(self, run_id: str, week: int | None = None) -> World:
        run = self.get(run_id)
        with self.connect() as db:
            if week is None:
                row = db.execute(
                    "SELECT state FROM snapshots WHERE run_id=? ORDER BY week DESC LIMIT 1",
                    (run_id,),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT state FROM snapshots WHERE run_id=? AND week=?", (run_id, week)
                ).fetchone()
            if row is None:
                raise KeyError(f"snapshot week {week}")
            return World.model_validate_json(
                row["state"], context=run["metadata"].get("real_agent_version")
            )

    def commit(
        self,
        run_id: str,
        revision: int,
        world: World,
        events: list[Event],
        completed: bool,
        role_views: dict[str, str] | None = None,
    ) -> int:
        with self.connect() as db:
            changed = db.execute(
                "UPDATE runs SET revision=revision+1,status=? WHERE id=? AND revision=? "
                "AND status IN ('ready','running')",
                ("completed" if completed else "running", run_id, revision),
            ).rowcount
            if changed != 1:
                raise ConflictError("run changed or paused; tick was not committed")
            db.executemany(
                "INSERT INTO events(run_id,event_id,week,kind,payload) VALUES (?,?,?,?,?)",
                [(run_id, e.id, e.week, e.kind, e.model_dump_json()) for e in events],
            )
            if role_views:
                db.executemany(
                    "INSERT INTO role_views VALUES (?,?,?)",
                    [(run_id, event_id, view) for event_id, view in role_views.items()],
                )
            db.execute(
                "INSERT INTO snapshots VALUES (?,?,?)",
                (run_id, world.week, world.model_dump_json()),
            )
        return revision + 1

    def set_status(self, run_id: str, status: str, note: dict | None = None) -> dict:
        """Completed and invalid runs keep their status; `note` is merged into metadata."""
        run = self.get(run_id)
        with self.connect() as db:
            db.execute(
                "UPDATE runs SET status=?,revision=revision+1,metadata=? WHERE id=? "
                "AND status NOT IN ('completed','invalid')",
                (status, json.dumps({**run["metadata"], **(note or {})}), run_id),
            )
        return self.get(run_id)

    def events(self, run_id: str, after: int = 0, limit: int = 100) -> list[dict]:
        self.get(run_id)
        with self.connect() as db:
            rows = db.execute(
                "SELECT sequence,payload FROM events WHERE run_id=? AND sequence>? "
                "ORDER BY sequence LIMIT ?",
                (run_id, after, limit),
            )
            return [{"sequence": r["sequence"], **json.loads(r["payload"])} for r in rows]

    def decision_journal(
        self,
        run_id: str,
        company: str,
        week: int | None,
        after: int,
        limit: int,
        kind: str | None = None,
    ):
        """Read committed inputs in event order, including a company's forum delegate."""
        run = self.get(run_id)
        if not any(c["id"] == company for c in run["config"]["companies"]):
            raise KeyError(company)
        kind_clauses = {
            None: "e.kind IN ('decision','role_call','product_memory_reflected','workspace_call')",
            "all": "e.kind IN ('decision','role_call','product_memory_reflected','workspace_call')",
            "main": (
                "e.kind IN ('decision','role_call','product_memory_reflected','workspace_call') "
                "AND NOT (e.kind='workspace_call' AND json_extract(e.payload,'$.data.stage')='profile')"
            ),
            "decision": "e.kind IN ('decision','role_call','product_memory_reflected')",
            "workspace": "e.kind = 'workspace_call'",
            "profile": (
                "e.kind = 'workspace_call' AND json_extract(e.payload,'$.data.stage') = 'profile'"
            ),
        }
        if kind not in kind_clauses:
            raise ValueError(f"unknown journal kind filter: {kind}")
        where_kind = kind_clauses[kind]
        where_week = "AND e.week = ?" if week is not None else ""
        args = [run_id, after, company + ":agent", company + ":ceo", company]
        if week is not None:
            args.append(week)
        with self.connect() as db:
            db.execute("BEGIN")
            latest_week = db.execute(
                "SELECT MAX(week) FROM snapshots WHERE run_id=?", (run_id,)
            ).fetchone()[0]
            rows = db.execute(
                f"""SELECT e.sequence,e.payload,v.view FROM events e
                    LEFT JOIN role_views v USING (run_id,event_id)
                    WHERE e.run_id=? AND e.sequence>?
                    AND {where_kind}
                    AND CASE WHEN e.kind='role_call' AND json_extract(e.payload,'$.actor')='forum'
                        AND instr(json_extract(e.payload,'$.data.role'), ':') > 0
                        THEN json_extract(e.payload,'$.data.role') IN (?,?)
                        ELSE json_extract(e.payload,'$.actor')=? END
                    {where_week}
                    ORDER BY e.sequence LIMIT ?""",
                [*args, limit + 1],
            ).fetchall()
        events = []
        for row in rows[:limit]:
            event = json.loads(row["payload"])
            if row["view"] is not None:
                event["data"]["view"] = json.loads(row["view"])
            events.append(journal_step(event, run["metadata"]))
        return {
            "latest_week": latest_week,
            "events": events,
            "next_after": rows[limit - 1]["sequence"] if len(rows) > limit else None,
        }

    def resident_evaluations(
        self,
        run_id: str,
        week: int | None = None,
        up_to_week: int | None = None,
        company: str | None = None,
        resident: str | None = None,
    ) -> dict:
        """Read macro-cycle resident trials, blind choices, complaints and canary probes."""
        run = self.get(run_id)
        if company is not None and not any(c["id"] == company for c in run["config"]["companies"]):
            raise KeyError(company)
        with self.connect() as db:
            db.execute("BEGIN")
            latest_week = db.execute(
                "SELECT MAX(week) FROM snapshots WHERE run_id=?", (run_id,)
            ).fetchone()[0]
            enabled = bool((run["config"].get("real_agent") or {}).get("enabled"))
            if not enabled:
                return {
                    "enabled": False,
                    "latest_week": latest_week,
                    "weeks": [],
                    "week": None,
                    "summary": None,
                    "products": {},
                    "residents": [],
                }
            cap_week = min(latest_week, up_to_week) if up_to_week is not None else latest_week
            eval_rows = db.execute(
                "SELECT week, payload FROM events WHERE run_id=? AND kind='resident_evaluation' "
                "AND week <= ? ORDER BY week, sequence",
                (run_id, cap_week),
            ).fetchall()
            canary_rows = db.execute(
                "SELECT week, payload FROM events WHERE run_id=? AND kind='canary_detected' "
                "AND week <= ? ORDER BY week, sequence",
                (run_id, cap_week),
            ).fetchall()
            canaries_by_week: dict[int, list[dict]] = {}
            for row in canary_rows:
                canaries_by_week.setdefault(row["week"], []).append(json.loads(row["payload"]))
            eval_by_week = {row["week"]: json.loads(row["payload"]) for row in eval_rows}
            weeks = [
                {
                    "week": w,
                    "signature": list(ev["data"].get("signature") or ()),
                    "completed": ev["data"].get("completed", 0),
                    "failed_residents": list(ev["data"].get("failed_residents") or ()),
                    "complaints": dict(ev["data"].get("complaints") or {}),
                    "canary_detections": [c["data"] for c in canaries_by_week.get(w, ())],
                }
                for w, ev in eval_by_week.items()
            ]
            if week is not None:
                selected_week = week if week <= cap_week else None
            else:
                selected_week = weeks[-1]["week"] if weeks else None
            if selected_week is None:
                return {
                    "enabled": True,
                    "latest_week": latest_week,
                    "weeks": weeks,
                    "week": None,
                    "summary": None,
                    "products": {},
                    "residents": [],
                }
            call_rows = db.execute(
                "SELECT payload FROM events WHERE run_id=? AND kind='resident_call' "
                "AND week=? ORDER BY sequence",
                (run_id, selected_week),
            ).fetchall()
        resident_calls = [json.loads(row["payload"]) for row in call_rows]
        if not resident_calls and selected_week not in eval_by_week:
            return {
                "enabled": True,
                "latest_week": latest_week,
                "weeks": weeks,
                "week": selected_week,
                "summary": None,
                "products": {},
                "residents": [],
            }
        try:
            world = self.snapshot(run_id, selected_week)
        except KeyError:
            world = self.snapshot(run_id)
        detail = evaluation_week_view(
            selected_week,
            eval_by_week.get(selected_week),
            resident_calls,
            canaries_by_week.get(selected_week, []),
            world,
            run["metadata"],
        )
        residents = detail["residents"]
        if company is not None:
            residents = [
                r for r in residents if any(t.get("company_id") == company for t in r["trials"])
            ]
        if resident is not None:
            residents = [r for r in residents if r["resident_id"] == resident]
        detail["residents"] = residents
        return {
            "enabled": True,
            "latest_week": latest_week,
            "weeks": weeks,
            **detail,
        }
