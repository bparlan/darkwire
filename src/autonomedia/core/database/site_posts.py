"""``site_posts``: the posts of the operator's website (M42S1).

A row is never deleted: a post that left the site's list gets ``gone_at``.
Whether a post is shared is not stored; it follows from the ideas' links.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.schema import _sqlite_now
from autonomedia.core.status import ATTEMPTING, NEEDS_REVIEW, POSTED, PUBLISHED

_FIELDS = (
    "url",
    "text_url",
    "title",
    "description",
    "lang",
    "date",
    "section",
    "series",
    "tags",
    "categories",
    "image",
    "translation",
    "shareable",
)


class FewerPosts(ValueError):
    """The list lost more than half of the posts known before."""


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _stored(post: dict[str, Any]) -> list[Any]:
    lists = {
        name: json.dumps(post[name], ensure_ascii=False)
        for name in ("tags", "categories")
    }
    row = {**post, **lists}
    return [row[name] for name in _FIELDS]


def sync_site_posts(
    posts: Sequence[dict[str, Any]], host: str, *, accept_fewer: bool = False
) -> dict[str, int]:
    """Make the stored posts those of the list, in one step.

    Args:
        posts: every post of the list, parsed by ``site.feed``.
        host: the site they are from; posts of another host are gone.
        accept_fewer: store it also when most known posts are missing.

    Returns:
        ``posts`` in the list, how many are ``new``, and how many are ``gone`` now.

    Raises:
        FewerPosts: more than half of the known posts are missing; nothing changed.
    """
    names = {post["name"] for post in posts}
    now = _sqlite_now()
    with _db_lock:
        conn = get_pool()
        rows = conn.execute("SELECT name, url, gone_at FROM site_posts").fetchall()
        here = {row["name"] for row in rows if row["gone_at"] is None}
        same_site = {row["name"] for row in rows if _host(row["url"]) == host} & here
        missing = len(same_site - names)
        if missing * 2 > len(same_site) and not accept_fewer:
            raise FewerPosts(
                f"the new list lacks {missing} of the {len(same_site)} known posts"
            )
        columns = ", ".join(_FIELDS)
        changes = ", ".join(f"{name} = excluded.{name}" for name in _FIELDS)
        conn.executemany(
            f"INSERT INTO site_posts (name, {columns}, seen_at) "
            f"VALUES (?, {', '.join('?' for _ in _FIELDS)}, ?) "
            f"ON CONFLICT(name) DO UPDATE SET {changes}, "
            "seen_at = excluded.seen_at, gone_at = NULL",
            [(post["name"], *_stored(post), now) for post in posts],
        )
        gone = here - names
        conn.executemany(
            "UPDATE site_posts SET gone_at = ? WHERE name = ?",
            [(now, name) for name in gone],
        )
        conn.commit()
    known = {row["name"] for row in rows}
    return {"posts": len(posts), "new": len(names - known), "gone": len(gone)}


def list_site_posts() -> list[dict[str, Any]]:
    """Every stored post, those that left the site included."""
    with _db_lock:
        rows = get_pool().execute("SELECT * FROM site_posts ORDER BY name").fetchall()
    return [
        {
            **dict(row),
            "tags": json.loads(row["tags"]),
            "categories": json.loads(row["categories"]),
            "shareable": bool(row["shareable"]),
        }
        for row in rows
    ]


def site_post_at(url: str) -> dict[str, Any] | None:
    """Title and description of the post at exactly this address, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT title, description FROM site_posts WHERE url = ?", (url,))
            .fetchone()
        )
    return dict(row) if row else None


def ideas_by_link() -> list[tuple[str, dict[str, str]]]:
    """``(link, {id, topic})`` of ideas in use or posted; those in use, newest first."""
    out = (POSTED, PUBLISHED, ATTEMPTING, NEEDS_REVIEW)
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT i.id, i.topic, i.link_url FROM ideas i "
                "WHERE COALESCE(i.link_url, '') != '' AND (i.archived_at IS NULL OR "
                "EXISTS (SELECT 1 FROM post_history p WHERE p.idea_id = i.id "
                f"AND p.status IN ({', '.join('?' for _ in out)}))) "
                "ORDER BY i.archived_at IS NULL DESC, i.created_at DESC, i.rowid DESC",
                out,
            )
            .fetchall()
        )
    return [
        (str(row["link_url"]), {"id": row["id"], "topic": row["topic"]}) for row in rows
    ]


__all__ = [
    "FewerPosts",
    "ideas_by_link",
    "list_site_posts",
    "site_post_at",
    "sync_site_posts",
]
