"""SQLite WAL-checkpointed durable state store with idempotency ledger."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .models import ApprovalStatus, StepStatus, TaskStatus

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    total_cost_usd REAL NOT NULL DEFAULT 0.0,
    completed_steps_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS steps (
    task_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    status TEXT NOT NULL,
    args_json TEXT NOT NULL,
    output_json TEXT,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (task_id, step_id),
    FOREIGN KEY (task_id) REFERENCES tasks(task_id)
);

CREATE TABLE IF NOT EXISTS idempotency_effects (
    idempotency_key TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    output_json TEXT NOT NULL,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    committed_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    task_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    reviewer TEXT,
    note TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (task_id, step_id),
    FOREIGN KEY (task_id) REFERENCES tasks(task_id)
);
"""


class CheckpointStore:
    """Crash-safe SQLite store configured with WAL + FULL synchronous mode."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._configure_pragmas()
        self._init_schema()

    def _configure_pragmas(self) -> None:
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=FULL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._conn.execute("PRAGMA busy_timeout=5000;")

    def _init_schema(self) -> None:
        self._conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        """Close the underlying SQLite connection cleanly."""
        self._conn.close()

    def ensure_task(self, task_id: str) -> dict[str, Any]:
        """Create a task row if absent, otherwise return the existing task state."""
        now = time.time()
        self._conn.execute(
            """
            INSERT OR IGNORE INTO tasks (
                task_id, status, total_tokens, total_cost_usd,
                completed_steps_count, error, created_at, updated_at
            ) VALUES (?, ?, 0, 0.0, 0, NULL, ?, ?)
            """,
            (task_id, TaskStatus.SUBMITTED.value, now, now),
        )
        return self.get_task(task_id)

    def get_task(self, task_id: str) -> dict[str, Any]:
        """Fetch a task row as a dictionary."""
        row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown task_id: {task_id}")
        return dict(row)

    def set_task_status(
        self,
        task_id: str,
        status: TaskStatus,
        error: str | None = None,
    ) -> None:
        """Persist task lifecycle state transition."""
        self._conn.execute(
            "UPDATE tasks SET status = ?, error = ?, updated_at = ? WHERE task_id = ?",
            (status.value, error, time.time(), task_id),
        )

    def get_step(self, task_id: str, step_id: str) -> dict[str, Any] | None:
        """Fetch a step record if present."""
        row = self._conn.execute(
            "SELECT * FROM steps WHERE task_id = ? AND step_id = ?",
            (task_id, step_id),
        ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["args"] = json.loads(data["args_json"])
        data["output"] = json.loads(data["output_json"]) if data["output_json"] else None
        return data

    def upsert_step(
        self,
        *,
        task_id: str,
        step_id: str,
        tool_name: str,
        idempotency_key: str,
        status: StepStatus,
        args: dict[str, Any],
        attempts: int = 0,
        last_error: str | None = None,
    ) -> None:
        """Create or update a step checkpoint before/during execution."""
        self._conn.execute(
            """
            INSERT INTO steps (
                task_id, step_id, tool_name, idempotency_key, status,
                args_json, attempts, last_error, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_id, step_id) DO UPDATE SET
                status = excluded.status,
                args_json = excluded.args_json,
                attempts = excluded.attempts,
                last_error = excluded.last_error,
                updated_at = excluded.updated_at
            """,
            (
                task_id,
                step_id,
                tool_name,
                idempotency_key,
                status.value,
                json.dumps(args, sort_keys=True),
                attempts,
                last_error,
                time.time(),
            ),
        )

    def get_committed_effect(self, idempotency_key: str) -> dict[str, Any] | None:
        """Return a previously committed tool effect for an idempotency key."""
        row = self._conn.execute(
            "SELECT * FROM idempotency_effects WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["output"] = json.loads(data["output_json"])
        return data

    def commit_step_success(
        self,
        *,
        task_id: str,
        step_id: str,
        tool_name: str,
        idempotency_key: str,
        args: dict[str, Any],
        output: dict[str, Any],
        tokens_used: int,
        cost_usd: float,
        attempts: int,
        charge_budget: bool,
    ) -> None:
        """Atomically record idempotency effect, step completion, and task budget totals."""
        now = time.time()
        output_json = json.dumps(output, sort_keys=True)
        args_json = json.dumps(args, sort_keys=True)
        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO idempotency_effects (
                    idempotency_key, task_id, step_id, tool_name,
                    output_json, tokens_used, cost_usd, committed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (idempotency_key, task_id, step_id, tool_name, output_json, tokens_used, cost_usd, now),
            )
            self._conn.execute(
                """
                INSERT INTO steps (
                    task_id, step_id, tool_name, idempotency_key, status,
                    args_json, output_json, tokens_used, cost_usd,
                    attempts, last_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                ON CONFLICT(task_id, step_id) DO UPDATE SET
                    status = excluded.status,
                    output_json = excluded.output_json,
                    tokens_used = excluded.tokens_used,
                    cost_usd = excluded.cost_usd,
                    attempts = excluded.attempts,
                    last_error = NULL,
                    updated_at = excluded.updated_at
                """,
                (
                    task_id,
                    step_id,
                    tool_name,
                    idempotency_key,
                    StepStatus.COMPLETED.value,
                    args_json,
                    output_json,
                    tokens_used,
                    cost_usd,
                    attempts,
                    now,
                ),
            )
            if charge_budget:
                self._conn.execute(
                    """
                    UPDATE tasks
                    SET total_tokens = total_tokens + ?,
                        total_cost_usd = total_cost_usd + ?,
                        completed_steps_count = completed_steps_count + 1,
                        updated_at = ?
                    WHERE task_id = ?
                    """,
                    (tokens_used, cost_usd, now, task_id),
                )
            self._conn.execute("COMMIT;")
        except Exception:
            self._conn.execute("ROLLBACK;")
            raise

    def request_approval(self, task_id: str, step_id: str, reason: str) -> None:
        """Persist a pending HITL approval request."""
        self._conn.execute(
            """
            INSERT INTO approvals (task_id, step_id, status, reason, reviewer, note, updated_at)
            VALUES (?, ?, ?, ?, NULL, NULL, ?)
            ON CONFLICT(task_id, step_id) DO UPDATE SET
                status = excluded.status,
                reason = excluded.reason,
                updated_at = excluded.updated_at
            """,
            (task_id, step_id, ApprovalStatus.PENDING.value, reason, time.time()),
        )

    def resolve_approval(
        self,
        task_id: str,
        step_id: str,
        decision: ApprovalStatus,
        reviewer: str,
        note: str = "",
    ) -> None:
        """Record an operator's approve/reject decision."""
        self._conn.execute(
            """
            UPDATE approvals
            SET status = ?, reviewer = ?, note = ?, updated_at = ?
            WHERE task_id = ? AND step_id = ?
            """,
            (decision.value, reviewer, note, time.time(), task_id, step_id),
        )

    def get_approval(self, task_id: str, step_id: str) -> dict[str, Any] | None:
        """Return the approval record for a task/step pair."""
        row = self._conn.execute(
            "SELECT * FROM approvals WHERE task_id = ? AND step_id = ?",
            (task_id, step_id),
        ).fetchone()
        return dict(row) if row is not None else None

    def list_completed_steps(self, task_id: str) -> list[dict[str, Any]]:
        """List all completed steps for a task in execution order."""
        rows = self._conn.execute(
            "SELECT * FROM steps WHERE task_id = ? AND status = ? ORDER BY updated_at ASC",
            (task_id, StepStatus.COMPLETED.value),
        ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["output"] = json.loads(item["output_json"]) if item["output_json"] else {}
            results.append(item)
        return results
