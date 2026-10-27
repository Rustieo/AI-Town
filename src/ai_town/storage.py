"""Atomic weekly commits, append-only events, historical snapshots, optimistic locking."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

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
        self.get(run_id)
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
            return World.model_validate_json(row["state"])

    def commit(
        self, run_id: str, revision: int, world: World, events: list[Event], completed: bool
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
