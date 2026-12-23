"""A small durable job queue (plan §4): one table, one worker, no broker.

A job is ``(kind, key)``: at most one queued or running job per pair, so
planning the same work twice is a no-op. The worker claims one due job at a
time; a failure is retried with backoff up to ``MAX_ATTEMPTS``, then kept as
``failed`` with a ``job.failed`` event. A job left ``running`` by a crash is
queued again at the next start. Handlers live with the work they do (for
example ``autonomedia.reserve``); this module only stores and hands out jobs.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'done', 'failed')),
    run_after TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_jobs_active ON jobs(kind, key)
    WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS ix_jobs_due ON jobs(status, run_after);
"""

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"

MAX_ATTEMPTS = 3
BACKOFF = timedelta(minutes=10)


def _now(now: datetime | None) -> str:
    return (now or datetime.now(UTC)).isoformat()


def _row(row: Any) -> dict[str, Any]:
    job = dict(row)
    job["payload"] = json.loads(job["payload"] or "{}")
    return job


def enqueue(
    kind: str,
    key: str,
    payload: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> int | None:
    """Queue one job; ``None`` when the same (kind, key) is already active."""
    from autonomedia.core import database

    stamp = _now(now)
    with database._db_lock:
        conn = database.get_pool()
        cursor = conn.execute(
            "INSERT OR IGNORE INTO jobs (kind, key, payload, run_after, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (kind, key, json.dumps(payload or {}), stamp, stamp),
        )
        conn.commit()
        if not cursor.rowcount or cursor.lastrowid is None:
            return None
        return int(cursor.lastrowid)


def claim_next(kind: str, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Mark the oldest due job of ``kind`` running and return it."""
    from autonomedia.core import database

    stamp = _now(now)
    with database._db_lock:
        conn = database.get_pool()
        row = conn.execute(
            "SELECT * FROM jobs WHERE kind = ? AND status = ? AND run_after <= ? "
            "AND attempts < ? ORDER BY run_after, id LIMIT 1",
            (kind, QUEUED, stamp, MAX_ATTEMPTS),
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE jobs SET status = ?, attempts = attempts + 1 WHERE id = ?",
            (RUNNING, row["id"]),
        )
        conn.commit()
        claimed = conn.execute(
            "SELECT * FROM jobs WHERE id = ?", (row["id"],)
        ).fetchone()
        return _row(claimed)


def finish(job_id: int, *, now: datetime | None = None) -> None:
    """Mark a job done, stamp ``finished_at`` and clear its last error."""
    from autonomedia.core import database

    with database._db_lock:
        conn = database.get_pool()
        conn.execute(
            "UPDATE jobs SET status = ?, finished_at = ?, last_error = NULL "
            "WHERE id = ?",
            (DONE, _now(now), job_id),
        )
        conn.commit()


def fail(job_id: int, error: str, *, now: datetime | None = None) -> str:
    """Retry with backoff, or give up after ``MAX_ATTEMPTS``; return the status."""
    from autonomedia.core import database, events

    current = now or datetime.now(UTC)
    with database._db_lock:
        conn = database.get_pool()
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return FAILED
        if row["attempts"] >= MAX_ATTEMPTS:
            conn.execute(
                "UPDATE jobs SET status = ?, last_error = ?, finished_at = ? "
                "WHERE id = ?",
                (FAILED, error, current.isoformat(), job_id),
            )
            events.insert(
                conn,
                "job.failed",
                job=row["kind"],
                key=row["key"],
                attempts=row["attempts"],
                error=error,
            )
            status = FAILED
        else:
            retry_at = current + BACKOFF * (2 ** (row["attempts"] - 1))
            conn.execute(
                "UPDATE jobs SET status = ?, last_error = ?, run_after = ? "
                "WHERE id = ?",
                (QUEUED, error, retry_at.isoformat(), job_id),
            )
            status = QUEUED
        conn.commit()
        return status


def failed_since(kind: str, since: datetime) -> set[str]:
    """Keys of the ``kind`` jobs that gave up after ``since``."""
    from autonomedia.core import database

    with database._db_lock:
        rows = (
            database.get_pool()
            .execute(
                "SELECT DISTINCT key FROM jobs WHERE kind = ? AND status = ? "
                "AND finished_at > ?",
                (kind, FAILED, since.astimezone(UTC).isoformat()),
            )
            .fetchall()
        )
    return {str(row["key"]) for row in rows}


def recover(*, now: datetime | None = None) -> int:
    """Queue again every job a crash left running; return how many.

    A job that already used ``MAX_ATTEMPTS`` fails instead, so one that
    crashes the process cannot loop across restarts (audit v2.0 B13).
    """
    from autonomedia.core import database

    with database._db_lock:
        conn = database.get_pool()
        conn.execute(
            "UPDATE jobs SET status = ?, finished_at = ?, "
            "last_error = COALESCE(last_error, 'interrupted too many times') "
            "WHERE status = ? AND attempts >= ?",
            (FAILED, _now(now), RUNNING, MAX_ATTEMPTS),
        )
        cursor = conn.execute(
            "UPDATE jobs SET status = ? WHERE status = ?", (QUEUED, RUNNING)
        )
        conn.commit()
        return int(cursor.rowcount)


def active(kind: str | None = None) -> list[dict[str, Any]]:
    """Queued and running jobs, oldest first."""
    from autonomedia.core import database

    sql = "SELECT * FROM jobs WHERE status IN (?, ?)"
    params: list[Any] = [QUEUED, RUNNING]
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    with database._db_lock:
        rows = database.get_pool().execute(sql + " ORDER BY run_after, id", params)
        return [_row(row) for row in rows.fetchall()]


__all__ = [
    "DONE",
    "FAILED",
    "MAX_ATTEMPTS",
    "QUEUED",
    "RUNNING",
    "SCHEMA",
    "active",
    "claim_next",
    "enqueue",
    "fail",
    "failed_since",
    "finish",
    "recover",
]
