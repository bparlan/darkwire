"""Research runs, their items and topics: the archive the Topics page reads.

A run is created ``queued`` by a click, moves to ``running`` in the worker and
ends ``done``, ``partial`` (a source failed; the rest were used) or
``failed``. Items keep only a title, a snippet, a link and the source's own
signal (votes, traffic, rank). An item another item duplicates points at it
through ``dup_of``; topics cite kept items by id.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'done', 'partial', 'failed')),
    method TEXT,
    source_stats TEXT NOT NULL DEFAULT '{}',
    error TEXT
);
CREATE TABLE IF NOT EXISTS research_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    snippet TEXT NOT NULL DEFAULT '',
    published_at TEXT,
    signal REAL,
    rank INTEGER,
    dup_of INTEGER REFERENCES research_items(id)
);
CREATE INDEX IF NOT EXISTS ix_research_items_run ON research_items(run_id);
CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    context TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    item_ids TEXT NOT NULL DEFAULT '[]',
    brand_keys TEXT NOT NULL DEFAULT '[]',
    idea_ids TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS ix_topics_run ON topics(run_id);
"""

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
PARTIAL = "partial"
FAILED = "failed"
ACTIVE = (QUEUED, RUNNING)
FINISHED = (DONE, PARTIAL, FAILED)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _run(row: Any) -> dict[str, Any]:
    run = dict(row)
    run["source_stats"] = json.loads(run.get("source_stats") or "{}")
    return run


def _topic(row: Any) -> dict[str, Any]:
    topic = dict(row)
    for field in ("tags", "item_ids", "brand_keys", "idea_ids"):
        topic[field] = json.loads(topic.get(field) or "[]")
    return topic


def active_run() -> dict[str, Any] | None:
    """The queued or running run, if any (one at a time)."""
    from autonomedia.core.database import _db_lock, get_pool

    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT * FROM research_runs WHERE status IN (?, ?) "
                "ORDER BY id LIMIT 1",
                ACTIVE,
            )
            .fetchone()
        )
    return _run(row) if row else None


def create_run() -> tuple[dict[str, Any], bool]:
    """Queue a run; ``(run, False)`` when one is already queued or running."""
    from autonomedia.core.database import _db_lock, get_pool

    with _db_lock:
        current = active_run()
        if current is not None:
            return current, False
        conn = get_pool()
        cursor = conn.execute(
            "INSERT INTO research_runs (created_at, status) VALUES (?, ?)",
            (_now(), QUEUED),
        )
        conn.commit()
        run = get_run(int(cursor.lastrowid or 0))
    assert run is not None
    return run, True


def start_run(run_id: int) -> None:
    """Mark a run as running, first deleting any topics and items it holds."""
    from autonomedia.core.database import _db_lock, get_pool

    with _db_lock:
        conn = get_pool()
        # A run resumed after a crash starts clean.
        conn.execute("DELETE FROM topics WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM research_items WHERE run_id = ?", (run_id,))
        conn.execute(
            "UPDATE research_runs SET status = ?, started_at = ? WHERE id = ?",
            (RUNNING, _now(), run_id),
        )
        conn.commit()


def save_items(run_id: int, items: list[dict[str, Any]]) -> list[int]:
    """Store items in order; ``dup_of`` is an index into ``items``. Return ids."""
    from autonomedia.core.database import _db_lock, get_pool

    ids: list[int] = []
    with _db_lock:
        conn = get_pool()
        for item in items:
            dup = item.get("dup_of")
            cursor = conn.execute(
                "INSERT INTO research_items (run_id, source, url, title, snippet, "
                "published_at, signal, rank, dup_of) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    item["source"],
                    item["url"],
                    item["title"],
                    item.get("snippet") or "",
                    item.get("published_at"),
                    item.get("signal"),
                    item.get("rank"),
                    ids[dup] if isinstance(dup, int) else None,
                ),
            )
            ids.append(int(cursor.lastrowid or 0))
        conn.commit()
    return ids


def finish_run(
    run_id: int,
    *,
    status: str,
    method: str | None,
    source_stats: dict[str, Any],
    topics: list[dict[str, Any]],
    error: str | None = None,
) -> None:
    """Store the topics and close the run in one transaction."""
    from autonomedia.core.database import _db_lock, get_pool

    with _db_lock:
        conn = get_pool()
        for position, topic in enumerate(topics):
            conn.execute(
                "INSERT INTO topics (run_id, position, title, context, tags, "
                "item_ids, brand_keys, idea_ids) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    position,
                    topic["title"],
                    topic.get("context") or "",
                    json.dumps(topic.get("tags") or []),
                    json.dumps(topic["item_ids"]),
                    json.dumps(topic.get("brand_keys") or []),
                    json.dumps(topic.get("idea_ids") or []),
                ),
            )
        conn.execute(
            "UPDATE research_runs SET status = ?, finished_at = ?, method = ?, "
            "source_stats = ?, error = ? WHERE id = ?",
            (status, _now(), method, json.dumps(source_stats), error, run_id),
        )
        conn.commit()


def get_run(run_id: int) -> dict[str, Any] | None:
    """Return one research run, or ``None`` when no run has that id."""
    from autonomedia.core.database import _db_lock, get_pool

    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT * FROM research_runs WHERE id = ?", (run_id,))
            .fetchone()
        )
    return _run(row) if row else None


def list_runs(limit: int = 30) -> list[dict[str, Any]]:
    """Newest first, with topic and item counts."""
    from autonomedia.core.database import _db_lock, get_pool

    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
                SELECT r.*,
                  (SELECT COUNT(*) FROM topics t WHERE t.run_id = r.id) AS topic_count,
                  (SELECT COUNT(*) FROM research_items i WHERE i.run_id = r.id)
                    AS item_count
                FROM research_runs r ORDER BY r.id DESC LIMIT ?
                """,
                (limit,),
            )
            .fetchall()
        )
    return [_run(row) for row in rows]


def run_detail(run_id: int) -> dict[str, Any] | None:
    """A run with its topics; each topic carries its cited items."""
    from autonomedia.core.database import _db_lock, get_pool

    run = get_run(run_id)
    if run is None:
        return None
    with _db_lock:
        conn = get_pool()
        topics = [
            _topic(row)
            for row in conn.execute(
                "SELECT * FROM topics WHERE run_id = ? ORDER BY position, id",
                (run_id,),
            ).fetchall()
        ]
        items = {
            row["id"]: dict(row)
            for row in conn.execute(
                "SELECT * FROM research_items WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
        }
        idea_ids = sorted({i for topic in topics for i in topic["idea_ids"]})
        ideas = {
            row["id"]: dict(row)
            for row in conn.execute(
                "SELECT id, topic, source_topic_id FROM ideas WHERE id IN "
                f"({', '.join('?' for _ in idea_ids)})",
                idea_ids,
            ).fetchall()
        }
        used = {
            row["source_topic_id"]: row["n"]
            for row in conn.execute(
                "SELECT source_topic_id, COUNT(*) AS n FROM ideas "
                "WHERE source_topic_id IN (SELECT id FROM topics WHERE run_id = ?) "
                "GROUP BY source_topic_id",
                (run_id,),
            ).fetchall()
        }
    duplicates: dict[int, list[dict[str, Any]]] = {}
    for item in items.values():
        if item["dup_of"] is not None:
            duplicates.setdefault(item["dup_of"], []).append(item)
    cited: set[int] = set()
    for topic in topics:
        sources: list[dict[str, Any]] = []
        for item_id in topic["item_ids"]:
            if item_id in items:
                cited.add(item_id)
                sources.append(items[item_id])
                sources.extend(duplicates.get(item_id, []))
        topic["items"] = sources
        topic["ideas"] = [ideas[i] for i in topic["idea_ids"] if i in ideas]
        topic["used"] = used.get(topic["id"], 0)
    kept = [item for item in items.values() if item["dup_of"] is None]
    run["topics"] = topics
    run["item_count"] = len(items)
    run["unclustered"] = sum(1 for item in kept if item["id"] not in cited)
    return run


def get_topic(topic_id: int) -> dict[str, Any] | None:
    """Return one topic, or ``None`` when no topic has that id."""
    from autonomedia.core.database import _db_lock, get_pool

    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT * FROM topics WHERE id = ?", (topic_id,))
            .fetchone()
        )
    return _topic(row) if row else None


__all__ = [
    "ACTIVE",
    "DONE",
    "FAILED",
    "FINISHED",
    "PARTIAL",
    "QUEUED",
    "RUNNING",
    "SCHEMA",
    "active_run",
    "create_run",
    "finish_run",
    "get_run",
    "get_topic",
    "list_runs",
    "run_detail",
    "save_items",
    "start_run",
]
