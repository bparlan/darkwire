"""``article_posts``: how far an article is on its way to the website (M43S3).

One row per article, from the operator's *Publish* on. Its state follows from
its times; nothing here talks to the network. No event holds a word of the text.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.schema import _sqlite_now
from autonomedia.core.events import insert as _event

PUBLISHING = "publishing"
#: It needs the operator: whether it is live is not proven, or a step is stuck.
STUCK = "stuck"
#: Over, and nothing of it is on the website.
ENDED = "ended"
PUBLISHED = "published"

#: What a step may record.
_STEPS = frozenset(
    {
        "commit_sha",
        "pull_number",
        "pull_url",
        "merged_at",
        "published_at",
        "removal_url",
        "note",
        "step_at",
    }
)


def _public(row: sqlite3.Row) -> dict[str, Any]:
    post = {key: row[key] for key in row.keys()}  # noqa: SIM118
    if post["published_at"]:
        post["state"] = PUBLISHED
    elif post["ended_at"]:
        post["state"] = ENDED
    else:
        post["state"] = STUCK if post["stuck_at"] else PUBLISHING
    return post


def post_of(conn: sqlite3.Connection, article_id: str) -> dict[str, Any] | None:
    """The article's row, inside the caller's lock."""
    row = conn.execute(
        "SELECT * FROM article_posts WHERE article_id = ?", (article_id,)
    ).fetchone()
    return _public(row) if row else None


def posts_by_article(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Every row by article, inside the caller's lock."""
    rows = conn.execute("SELECT * FROM article_posts").fetchall()
    return {row["article_id"]: _public(row) for row in rows}


def get_article_post(article_id: str) -> dict[str, Any] | None:
    """How far the article is, or ``None`` when *Publish* was never pressed."""
    with _db_lock:
        return post_of(get_pool(), article_id)


def articles_on_their_way() -> list[str]:
    """The articles whose next step is due, oldest first."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT article_id FROM article_posts WHERE published_at IS NULL "
                "AND stuck_at IS NULL AND ended_at IS NULL ORDER BY started_at"
            )
            .fetchall()
        )
    return [str(row["article_id"]) for row in rows]


def count_stuck_articles() -> int:
    """How many articles wait for the operator on their way."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT COUNT(*) FROM article_posts WHERE stuck_at IS NOT NULL "
                "AND published_at IS NULL AND ended_at IS NULL"
            )
            .fetchone()
        )
    return int(row[0])


def _update(
    article_id: str, event: str | None, data: dict[str, Any], values: dict[str, Any]
) -> dict[str, Any]:
    with _db_lock:
        conn = get_pool()
        changes = ", ".join(f"{name} = ?" for name in values)
        conn.execute(
            f"UPDATE article_posts SET {changes} WHERE article_id = ?",
            (*values.values(), article_id),
        )
        if event is not None:
            _event(conn, event, article_id=article_id, **data)
        conn.commit()
        post = post_of(conn, article_id)
    if post is None:
        raise LookupError(f"article {article_id} is not being published")
    return post


def record_article_step(article_id: str, **values: object) -> dict[str, Any]:
    """Store what a step reached; the next one starts now, unless it only waits."""
    if unknown := set(values) - _STEPS:
        raise ValueError(f"no such step value: {', '.join(sorted(unknown))}")
    event = "article.published" if values.get("published_at") else None
    return _update(article_id, event, {}, dict(values))


def park_article_post(article_id: str, reason: str) -> dict[str, Any]:
    """Stop and wait for the operator; nothing is tried again by itself."""
    values = {"stuck_at": _sqlite_now(), "reason": reason, "note": None}
    return _update(article_id, "article.stuck", {"reason": reason}, values)


def resume_article_post(article_id: str) -> dict[str, Any]:
    """Look again, from the step it stopped at."""
    values = {"stuck_at": None, "reason": None, "step_at": _sqlite_now()}
    return _update(article_id, None, {}, values)


def end_article_post(article_id: str, reason: str) -> dict[str, Any]:
    """Give up before anything went live; the article needs a new approval."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE articles SET approved_version = NULL, approved_at = NULL, "
            "approved_hash = NULL WHERE id = ?",
            (article_id,),
        )
        conn.commit()
    values = {"ended_at": _sqlite_now(), "reason": reason, "note": None}
    return _update(article_id, "article.not_published", {"reason": reason}, values)


__all__ = [
    "ENDED",
    "PUBLISHED",
    "PUBLISHING",
    "STUCK",
    "articles_on_their_way",
    "count_stuck_articles",
    "end_article_post",
    "get_article_post",
    "park_article_post",
    "post_of",
    "posts_by_article",
    "record_article_step",
    "resume_article_post",
]
