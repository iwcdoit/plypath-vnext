from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from .domain import DomainError, new_id, now

# Indexed columns are copied from the same row payload on every write. There is
# one record per entity, never another component's independently mutable state.
COLUMNS = {
    "projects": (),
    "agent_profiles": (),
    "account_connections": (),
    "native_sessions": (),
    "tasks": ("project_id", "epoch", "status", "revision"),
    "runs": ("task_id", "epoch", "state", "profile_id", "worktree_id"),
    "delegations": ("task_id", "owner_run_id", "request_id", "epoch", "worker_run_id", "state"),
    "worktrees": ("task_id", "writer_run_id"),
    "deliverables": ("task_id", "epoch", "run_id"),
    "evidence": ("task_id", "deliverable_id"),
    "human_actions": ("task_id", "deliverable_id", "state", "idempotency_key"),
    "attachments": ("task_id", "checksum"),
    "project_knowledge": ("project_id", "trust_state"),
    "messages": ("task_id", "epoch"),
    "user_presets": (),
    "workspace_preferences": (),
}


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=10000")
        for table, cols in COLUMNS.items():
            definitions = ", ".join(
                f"{col} {'INTEGER' if col in {'epoch', 'revision'} else 'TEXT'}" for col in cols
            )
            self.conn.execute(
                f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, "
                f"{definitions + ', ' if definitions else ''}data TEXT NOT NULL)"
            )
            if "task_id" in cols:
                self.conn.execute(f"CREATE INDEX IF NOT EXISTS {table}_task ON {table}(task_id)")
        self.conn.executescript("""
            CREATE UNIQUE INDEX IF NOT EXISTS delegation_request
                ON delegations(task_id, owner_run_id, request_id);
            CREATE UNIQUE INDEX IF NOT EXISTS action_key ON human_actions(idempotency_key);
            CREATE UNIQUE INDEX IF NOT EXISTS attachment_hash ON attachments(task_id, checksum);
            CREATE UNIQUE INDEX IF NOT EXISTS one_delivery_per_run ON deliverables(run_id);
            CREATE INDEX IF NOT EXISTS runs_state ON runs(task_id, state);
            CREATE TABLE IF NOT EXISTS task_events (
                task_id TEXT NOT NULL, seq INTEGER NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY (task_id, seq)
            );
            CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY);
            INSERT OR IGNORE INTO schema_version VALUES (1);
        """)

    @contextmanager
    def transaction(self):
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def get(self, table: str, entity_id: str) -> dict:
        self._table(table)
        with self.lock:
            row = self.conn.execute(f"SELECT data FROM {table} WHERE id=?", (entity_id,)).fetchone()
        if not row:
            raise DomainError("not_found", f"找不到 {table}/{entity_id}", 404)
        return json.loads(row[0])

    def list(self, table: str, **filters) -> list[dict]:
        self._table(table)
        if any(key not in (*COLUMNS[table], "id") for key in filters):
            raise ValueError("Only indexed fields may be queried")
        where = " AND ".join(f"{key} IS NULL" if value is None else f"{key}=?" for key, value in filters.items())
        with self.lock:
            rows = self.conn.execute(
                f"SELECT data FROM {table}" + (f" WHERE {where}" if where else "") + " ORDER BY rowid",
                tuple(value for value in filters.values() if value is not None),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def insert(self, table: str, value: dict) -> dict:
        self._table(table)
        keys = ["id", *COLUMNS[table], "data"]
        self.conn.execute(
            f"INSERT INTO {table} ({','.join(keys)}) VALUES ({','.join('?' for _ in keys)})",
            [value["id"], *(value.get(key) for key in COLUMNS[table]), self._json(value)],
        )
        return value

    def patch(self, table: str, entity_id: str, **updates) -> dict:
        value = self.get(table, entity_id)
        value.update(updates)
        keys = [*COLUMNS[table], "data"]
        self.conn.execute(
            f"UPDATE {table} SET {','.join(f'{key}=?' for key in keys)} WHERE id=?",
            [*(value.get(key) for key in COLUMNS[table]), self._json(value), entity_id],
        )
        return value

    def event(self, task_id: str, kind: str, payload: dict | None = None, run_id: str | None = None) -> dict:
        if not self.conn.in_transaction:
            raise RuntimeError("Events and state must commit in the same transaction")
        task = self.get("tasks", task_id)
        seq = self.conn.execute(
            "SELECT COALESCE(MAX(seq),0)+1 FROM task_events WHERE task_id=?", (task_id,)
        ).fetchone()[0]
        epoch = self.get("runs", run_id)["epoch"] if run_id else task["epoch"]
        event = dict(
            event_id=new_id("EV"),
            seq=seq,
            task_id=task_id,
            run_id=run_id,
            instruction_epoch=epoch,
            kind=kind,
            ts=now(),
            payload=payload or {},
        )
        self.conn.execute("INSERT INTO task_events VALUES (?,?,?)", (task_id, seq, self._json(event)))
        self.patch("tasks", task_id, revision=task["revision"] + 1, updated_at=event["ts"])
        return event

    def events(self, task_id: str, after: int = 0, limit: int = 500) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT data FROM task_events WHERE task_id=? AND seq>? ORDER BY seq LIMIT ?",
                (task_id, after, limit),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def close(self):
        with self.lock:
            self.conn.close()

    @staticmethod
    def _json(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _table(table):
        if table not in COLUMNS:
            raise ValueError("Unknown entity table")
