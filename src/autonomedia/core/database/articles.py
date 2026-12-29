"""``articles`` and ``article_versions``: texts for the operator's website (M43S1).

The newest version is the article: there is no second copy of its text. An
article may hold private words, so no event or log here has a text or a title.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from typing import Any

from autonomedia.core import origin as work_origin
from autonomedia.core.database.article_posts import (
    ENDED,
    PUBLISHED,
    PUBLISHING,
    STUCK,
    post_of,
    posts_by_article,
)
from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.notes import require_own_words
from autonomedia.core.database.schema import _sqlite_now
from autonomedia.core.events import insert as _event

_TEXTS = (
    "name",
    "title",
    "description",
    "lang",
    "section",
    "series",
    "translation_of",
    "image",
)
_LISTS = ("categories", "tags")
_FIELDS = (*_TEXTS, *_LISTS, "body")
_NOW = "number = (SELECT MAX(number) FROM article_versions WHERE article_id = a.id)"
_ABOUT = (
    "a.id, a.source_note_id, a.agents_may_read, a.created_at, a.archived_at, "
    "a.approved_version, a.approved_at, a.approved_hash"
)
_VERSION = "v.number AS version, v.origin, v.saved_at"


class UnknownArticle(LookupError):
    """There is no such article, or no such version of it."""


class ArticleRefused(ValueError):
    """The article's state does not allow this."""


class ArticleChanged(ValueError):
    """Another version was saved since the one this change is based on."""


def _public(row: sqlite3.Row) -> dict[str, Any]:
    found = {key: row[key] for key in row.keys()}  # noqa: SIM118
    for name in _LISTS:
        if name in found:
            found[name] = json.loads(found[name])
    if "agents_may_read" in found:
        found["agents_may_read"] = bool(found["agents_may_read"])
        # An approval is for one version; a newer one is not approved.
        found["approved"] = found["approved_version"] == found["version"]
    return found


def _find(conn: sqlite3.Connection, article_id: str) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT {_ABOUT}, {_VERSION}, {', '.join('v.' + name for name in _FIELDS)} "
        f"FROM articles a JOIN article_versions v ON v.article_id = a.id AND v.{_NOW} "
        "WHERE a.id = ?",
        (article_id,),
    ).fetchone()
    if row is None:
        raise UnknownArticle(f"no article {article_id}")
    return {**_public(row), "post": post_of(conn, article_id)}


def _require_here(article: Mapping[str, Any]) -> None:
    """Refuse a change once the article is on its way or on the website."""
    state = article["post"]["state"] if article["post"] else None
    if state in (PUBLISHING, STUCK):
        raise ArticleRefused("this article is being published")
    if state == PUBLISHED:
        raise ArticleRefused(
            "this article is published; its file on your site is the true one now"
        )


def _add_version(
    conn: sqlite3.Connection, article_id: str, number: int, fields: Mapping[str, Any]
) -> None:
    values = [
        json.dumps(fields[name], ensure_ascii=False) if name in _LISTS else fields[name]
        for name in _FIELDS
    ]
    conn.execute(
        f"INSERT INTO article_versions (article_id, number, origin, saved_at, "
        f"{', '.join(_FIELDS)}) VALUES (?, ?, ?, ?{', ?' * len(_FIELDS)})",
        (article_id, number, work_origin.current(), _sqlite_now(), *values),
    )


def create_article(
    fields: Mapping[str, Any], *, note_id: str | None = None, agents_may_read: bool
) -> dict[str, Any]:
    """Store a new article with every field, as version 1.

    Args:
        fields: all fields, as ``articles.fields.clean`` gives them.
        note_id: the open note it is made from.
        agents_may_read: whether agents see it from the start.

    Raises:
        UnknownNote, NoteRefused: the note is missing, used or dropped.
    """
    article_id = str(uuid.uuid4())
    with _db_lock:
        conn = get_pool()
        if note_id is not None:
            require_own_words(conn, note_id)
        conn.execute(
            "INSERT INTO articles (id, source_note_id, agents_may_read, created_at) "
            "VALUES (?, ?, ?, ?)",
            (article_id, note_id, agents_may_read, _sqlite_now()),
        )
        _add_version(conn, article_id, 1, fields)
        _event(conn, "article.created", article_id=article_id)
        conn.commit()
        return _find(conn, article_id)


def get_article(article_id: str) -> dict[str, Any]:
    """The article as it is now; raises ``UnknownArticle``."""
    with _db_lock:
        return _find(get_pool(), article_id)


def _newest(conn: sqlite3.Connection, article_id: str, seen: int) -> dict[str, Any]:
    """The article, if it can be changed and ``seen`` is its newest version."""
    now = _find(conn, article_id)
    if now["archived_at"] is not None:
        raise ArticleRefused("this article is archived; restore it first")
    _require_here(now)
    if now["version"] != seen:
        raise ArticleChanged(
            f"version {now['version']} was saved since you opened version "
            f"{seen}; nothing was changed"
        )
    return now


def save_article(
    article_id: str, fields: Mapping[str, Any], based_on: int
) -> dict[str, Any]:
    """Save every field as the next version; the same again changes nothing.

    Args:
        article_id: the article.
        fields: all fields, as ``articles.fields.clean`` gives them.
        based_on: the version the change was made to.

    Raises:
        UnknownArticle: there is no such article.
        ArticleRefused: it is archived.
        ArticleChanged: ``based_on`` is not the newest version.
    """
    with _db_lock:
        conn = get_pool()
        now = _newest(conn, article_id, based_on)
        if any(now[name] != fields[name] for name in _FIELDS):
            _add_version(conn, article_id, based_on + 1, fields)
            _event(conn, "article.saved", article_id=article_id, version=based_on + 1)
            conn.commit()
        return _find(conn, article_id)


def list_articles(
    *, archived: bool = False, for_agents: bool = False
) -> list[dict[str, Any]]:
    """The articles without their text, last saved first.

    ``for_agents`` leaves out those that agents may not read.
    """
    with _db_lock:
        posts = posts_by_article(get_pool())
        rows = (
            get_pool()
            .execute(
                f"SELECT {_ABOUT}, {_VERSION}, "
                f"{', '.join('v.' + name for name in (*_TEXTS, *_LISTS))}, "
                "LENGTH(v.body) AS chars "
                "FROM articles a JOIN article_versions v "
                f"ON v.article_id = a.id AND v.{_NOW} "
                f"WHERE a.archived_at IS {'NOT ' if archived else ''}NULL "
                f"{'AND a.agents_may_read = 1 ' if for_agents else ''}"
                "ORDER BY v.saved_at DESC, a.rowid DESC"
            )
            .fetchall()
        )
    return [{**_public(row), "post": posts.get(row["id"])} for row in rows]


def count_archived_articles() -> int:
    """How many articles are archived."""
    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT COUNT(*) FROM articles WHERE archived_at IS NOT NULL")
            .fetchone()
        )
    return int(row[0])


def article_versions(article_id: str) -> list[dict[str, Any]]:
    """Every version, newest first, without its text."""
    with _db_lock:
        conn = get_pool()
        _find(conn, article_id)
        rows = conn.execute(
            f"SELECT {_VERSION}, v.title, LENGTH(v.body) AS chars "
            "FROM article_versions v WHERE v.article_id = ? ORDER BY v.number DESC",
            (article_id,),
        ).fetchall()
    return [_public(row) for row in rows]


def article_version(article_id: str, number: int) -> dict[str, Any]:
    """One version with all its fields; raises ``UnknownArticle``."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                f"SELECT {_VERSION}, {', '.join('v.' + name for name in _FIELDS)} "
                "FROM article_versions v WHERE v.article_id = ? AND v.number = ?",
                (article_id, number),
            )
            .fetchone()
        )
    if row is None:
        raise UnknownArticle(f"no version {number} of article {article_id}")
    return _public(row)


_NOT_APPROVED = dict.fromkeys(("approved_version", "approved_at", "approved_hash"))


def _set(
    conn: sqlite3.Connection, article_id: str, event: str, **values: object
) -> dict[str, Any]:
    changes = ", ".join(f"{name} = ?" for name in values)
    conn.execute(
        f"UPDATE articles SET {changes} WHERE id = ?", (*values.values(), article_id)
    )
    _event(conn, event, article_id=article_id)
    conn.commit()
    return _find(conn, article_id)


def _change(article_id: str, event: str, **values: object) -> dict[str, Any]:
    with _db_lock:
        conn = get_pool()
        _find(conn, article_id)
        return _set(conn, article_id, event, **values)


def approve_article(article_id: str, version: int, file_hash: str) -> dict[str, Any]:
    """Approve one version, which must be the newest.

    Args:
        article_id: the article.
        version: the version the operator read.
        file_hash: the hash of the file it makes.

    Raises:
        UnknownArticle: there is no such article.
        ArticleRefused: it is archived.
        ArticleChanged: ``version`` is not the newest one.
    """
    with _db_lock:
        conn = get_pool()
        _newest(conn, article_id, version)
        return _set(
            conn,
            article_id,
            "article.approved",
            approved_version=version,
            approved_at=_sqlite_now(),
            approved_hash=file_hash,
        )


def unapprove_article(article_id: str) -> dict[str, Any]:
    """Take the approval back, unless the article is on its way."""
    with _db_lock:
        conn = get_pool()
        _require_here(_find(conn, article_id))
        return _set(conn, article_id, "article.unapproved", **_NOT_APPROVED)


def start_article_post(
    article_id: str,
    version: int,
    *,
    repository: str,
    branch: str,
    path: str,
    file_sha: str,
    url: str,
) -> dict[str, Any]:
    """Put an approved version on its way to the website, one article at a time.

    Raises:
        UnknownArticle, ArticleChanged: there is none, or a newer version.
        ArticleRefused: not approved, archived, published, or another is on its way.
    """
    with _db_lock:
        conn = get_pool()
        if not _newest(conn, article_id, version)["approved"]:
            raise ArticleRefused("approve the article first")
        states = {post["state"] for post in posts_by_article(conn).values()}
        if states - {ENDED, PUBLISHED}:
            raise ArticleRefused("another article is being published; wait for it")
        conn.execute(
            "INSERT OR REPLACE INTO article_posts (article_id, version, repository, "
            "branch, path, file_sha, url, started_at, step_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                *(article_id, version, repository, branch, path, file_sha, url),
                *(_sqlite_now(), _sqlite_now()),
            ),
        )
        _event(conn, "article.publishing", article_id=article_id, version=version)
        conn.commit()
        return _find(conn, article_id)["post"]  # type: ignore[no-any-return]


def archive_article(article_id: str) -> dict[str, Any]:
    """Put an article away, unapproved; its note, if any, is open again.

    Raises:
        UnknownArticle, ArticleRefused: there is none, or it is being published.
    """
    with _db_lock:
        conn = get_pool()
        post = _find(conn, article_id)["post"]
        if post and post["state"] in (PUBLISHING, STUCK):
            raise ArticleRefused("this article is being published")
        return _set(
            conn,
            article_id,
            "article.archived",
            archived_at=_sqlite_now(),
            **_NOT_APPROVED,
        )


def restore_article(article_id: str) -> dict[str, Any]:
    """Take an article back from the archive."""
    return _change(article_id, "article.restored", archived_at=None)


def open_to_agents(article_id: str, allowed: bool) -> dict[str, Any]:
    """Say whether agents may read and edit this article."""
    return _change(article_id, "article.agents", agents_may_read=allowed)


def delete_article(article_id: str) -> None:
    """Delete an archived article and its versions for good.

    Older backups keep it until they expire.
    """
    with _db_lock:
        conn = get_pool()
        if _find(conn, article_id)["archived_at"] is None:
            raise ArticleRefused("only an archived article can be deleted")
        conn.execute("DELETE FROM article_posts WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM article_versions WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
        _event(conn, "article.deleted", article_id=article_id)
        conn.commit()


__all__ = [
    "ArticleChanged",
    "ArticleRefused",
    "UnknownArticle",
    "approve_article",
    "archive_article",
    "article_version",
    "article_versions",
    "count_archived_articles",
    "create_article",
    "delete_article",
    "get_article",
    "list_articles",
    "open_to_agents",
    "restore_article",
    "save_article",
    "start_article_post",
    "unapprove_article",
]
