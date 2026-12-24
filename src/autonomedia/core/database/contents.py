"""Drafts (``contents`` rows): save, list, approve, reject, pause."""

import json
import sqlite3
import uuid
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from typing import Any

from autonomedia.core import origin as work_origin
from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.ideas import _sync_idea_status
from autonomedia.core.database.schema import (
    CONTENT_FACT_COLUMNS,
    CONTENT_FACT_NAMES,
    _like_needle,
    _page_clause,
    _spec_number,
)
from autonomedia.core.events import insert as _event

#: The ``provider`` of a draft the operator typed (the Contents editor).
OPERATOR_PROVIDER = "operator"


def _newest_live(conn: sqlite3.Connection, idea_id: str, platform: str) -> str | None:
    """The newest row of a pair that no later row replaces."""
    row = conn.execute(
        """
        SELECT c.id FROM contents c
        WHERE c.idea_id = ? AND c.platform = ?
          AND NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
        ORDER BY CAST(SUBSTR(c.spec_id, 2) AS INTEGER) DESC LIMIT 1
        """,
        (idea_id, platform),
    ).fetchone()
    return str(row["id"]) if row else None


def save_content(
    idea_id: str,
    platform: str,
    body: str,
    spec_id: str | None = None,
    provider: str = "template",
    model: str = "v1",
    *,
    replaces: str | None = None,
    new_line: bool = False,
    text_id: str | None = None,
    refreshes: str | None = None,
) -> dict[str, Any]:
    """Append one draft row and return it.

    ``text_id`` names the shared text (``texts``) it was made from, if any, and
    ``refreshes`` the posted draft it was written to follow (M36S3); a row that
    replaces a refresh is one too.

    Rows are never mutated: a new row gets the next ``v<N>`` for that idea and
    platform, so every draft stays traceable. An edit continues one variant's
    line: it ``replaces`` that row (by default the pair's newest live row) and
    revokes that row's approval and pause, because the operator approved
    different text. Other live variants keep theirs. ``new_line`` starts a
    variant that replaces nothing and revokes nothing: a reserve rewrite.

    The row's ``origin`` is who asked for it (``origin.current()``), except
    that the operator's screens drafting for an idea someone else wrote store
    that author: the text is theirs (audit v3.0 A1). Text the operator typed
    (``provider`` :data:`OPERATOR_PROVIDER`) stays the operator's. Such an
    edit keeps the image of the row it replaces (D4); any other draft takes
    the idea's current image.
    """
    with _db_lock:
        conn = get_pool()
        if new_line:
            replaces = None
        elif replaces is None:
            replaces = _newest_live(conn, idea_id, platform)
        elif (
            conn.execute(
                "SELECT 1 FROM contents WHERE id = ? AND idea_id = ? AND platform = ?",
                (replaces, idea_id, platform),
            ).fetchone()
            is None
        ):
            raise ValueError(f"{replaces} is not a draft of {idea_id} on {platform}")
        replaced = replaces is not None
        if spec_id is None:
            numbers = [
                _spec_number(row["spec_id"])
                for row in conn.execute(
                    "SELECT spec_id FROM contents WHERE idea_id = ? AND platform = ?",
                    (idea_id, platform),
                ).fetchall()
            ]
            spec_id = f"v{max(numbers, default=0) + 1}"
        if refreshes is None and replaces is not None:
            before = conn.execute(
                "SELECT refreshes FROM contents WHERE id = ?", (replaces,)
            ).fetchone()
            refreshes = before["refreshes"] if before else None
        content_id = str(uuid.uuid4())
        typed = provider == OPERATOR_PROVIDER
        idea = conn.execute(
            "SELECT origin, media_id FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        author = (idea["origin"] if idea else None) or work_origin.OPERATOR
        origin = work_origin.current()
        if origin == work_origin.OPERATOR and not typed:
            origin = author
        media_id = idea["media_id"] if idea else None
        if typed and replaces is not None:
            kept = conn.execute(
                "SELECT media_id FROM contents WHERE id = ?", (replaces,)
            ).fetchone()
            media_id = kept["media_id"] if kept else None
        conn.execute(
            """
            INSERT INTO contents (
                id, idea_id, platform, spec_id, provider, model, body, replaces,
                origin, media_id, text_id, refreshes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                content_id,
                idea_id,
                platform,
                spec_id,
                provider,
                model,
                body,
                replaces,
                origin,
                media_id,
                text_id,
                refreshes,
            ),
        )
        if replaced:
            # The whole line the edit continues loses approval: every row of
            # it carried different text. Other variants' lines keep theirs.
            conn.execute(
                """
                WITH RECURSIVE line(id) AS (
                    SELECT ?
                    UNION
                    SELECT c.replaces FROM contents c JOIN line ON c.id = line.id
                    WHERE c.replaces IS NOT NULL
                )
                UPDATE contents SET approved_at = NULL, paused_at = NULL
                WHERE id IN (SELECT id FROM line)
                """,
                (replaces,),
            )
            row = conn.execute(
                "SELECT verification_status FROM ideas WHERE id = ?", (idea_id,)
            ).fetchone()
            verified = json.loads((row["verification_status"] if row else None) or "{}")
            if platform in verified:
                verified[platform]["verified"] = False
                conn.execute(
                    "UPDATE ideas SET verification_status = ? WHERE id = ?",
                    (json.dumps(verified), idea_id),
                )
        _sync_idea_status(conn, idea_id)
        conn.commit()
        return {
            "id": content_id,
            "idea_id": idea_id,
            "platform": platform,
            "spec_id": spec_id,
            "provider": provider,
            "model": model,
            "body": body,
            "approved_at": None,
            "paused_at": None,
            "media_id": media_id,
            "text_id": text_id,
        }


def get_contents(idea_id: str) -> list[dict[str, Any]]:
    """Return every draft for an idea, oldest spec first, with state facts."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                f"""
            SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider, c.model,
                   c.body, c.approved_at, c.paused_at, c.created_at,
                   {CONTENT_FACT_COLUMNS}
            FROM contents c WHERE c.idea_id = ?
            """,
                (idea_id,),
            )
            .fetchall()
        )
    return sorted(
        ({**dict(row), "is_latest": bool(row["is_latest"])} for row in rows),
        key=lambda row: (row["platform"], _spec_number(row["spec_id"])),
    )


def list_contents(
    *,
    latest_only: bool = False,
    q: str | None = None,
    platform: str | None = None,
    limit: int | None = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return drafts for the All drafts page.

    Rows carry the facts ``content_state()`` reads; the state itself, and any
    filter on it, is applied by ``autonomedia.lifecycle``. ``latest_only``
    keeps the live rows: those no later row replaces.
    """
    inner: list[str] = []
    params: list[Any] = []
    if q:
        needle = _like_needle(q)
        inner.append(
            "(c.body LIKE ? ESCAPE '\\' OR i.topic LIKE ? ESCAPE '\\' "
            "OR c.idea_id LIKE ? ESCAPE '\\')"
        )
        params.extend([needle, needle, needle])
    if platform:
        inner.append("c.platform = ?")
        params.append(platform)
    inner_where = f"WHERE {' AND '.join(inner)}" if inner else ""

    outer: list[str] = []
    if latest_only:
        outer.append("is_latest")
    outer_where = f"WHERE {' AND '.join(outer)}" if outer else ""

    limit_sql = _page_clause(limit, offset, params)
    sql = f"""
        WITH ranked AS (
            SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider,
                   c.model, c.body, c.approved_at, c.paused_at, c.created_at,
                   c.origin, c.media_id, c.media_alt, c.text_id, c.refreshes,
                   i.topic AS idea_topic,
                   {CONTENT_FACT_COLUMNS},
                   ROW_NUMBER() OVER (
                       PARTITION BY c.idea_id, c.platform
                       ORDER BY CAST(SUBSTR(c.spec_id, 2) AS INTEGER) DESC
                   ) AS rank
            FROM contents c
            LEFT JOIN ideas i ON i.id = c.idea_id
            {inner_where}
        )
        SELECT id, idea_id, idea_topic, platform, spec_id, provider, model,
               body, approved_at, paused_at, created_at, origin, media_id,
               media_alt, text_id, refreshes, {CONTENT_FACT_NAMES}
        FROM ranked
        {outer_where}
        ORDER BY idea_topic COLLATE NOCASE, platform, rank DESC
        {limit_sql}
    """
    with _db_lock:
        rows = get_pool().execute(sql, params).fetchall()
        return [{**dict(row), "is_latest": bool(row["is_latest"])} for row in rows]


def latest_contents_for_ideas(
    idea_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """Return the newest live draft per idea and platform for a batch of ideas."""
    if not idea_ids:
        return {}
    placeholders = ",".join("?" for _ in idea_ids)
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                f"""
            WITH ranked AS (
                SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider,
                       c.model, c.body, c.approved_at, c.paused_at, c.created_at,
                       c.media_id,
                       {CONTENT_FACT_COLUMNS},
                       ROW_NUMBER() OVER (
                           PARTITION BY c.idea_id, c.platform
                           ORDER BY CAST(SUBSTR(c.spec_id, 2) AS INTEGER) DESC
                       ) AS rank
                FROM contents c
                WHERE c.idea_id IN ({placeholders})
                  AND NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
            )
            SELECT id, idea_id, platform, spec_id, provider, model, body,
                   approved_at, paused_at, created_at, media_id, {CONTENT_FACT_NAMES}
            FROM ranked
            WHERE rank = 1
            ORDER BY idea_id, platform
            """,
                idea_ids,
            )
            .fetchall()
        )
    result: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        result.setdefault(row["idea_id"], []).append(dict(row))
    return result


def live_drafts_of_category(category: str) -> list[dict[str, Any]]:
    """The newest row of every draft line of the category's ideas, not rejected."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
                SELECT c.id, c.idea_id, c.platform, c.provider, c.model, c.body,
                       c.text_id, c.approved_at, c.paused_at
                FROM contents c JOIN ideas i ON i.id = c.idea_id
                WHERE i.type = ? AND c.rejected_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
                ORDER BY c.created_at, c.id
                """,
                (category,),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def latest_content(idea_id: str, platform: str) -> dict[str, Any] | None:
    """Return the newest draft for one idea and platform."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT id, idea_id, platform, spec_id, provider, model, body,
                   approved_at, paused_at, created_at
            FROM contents WHERE idea_id = ? AND platform = ?
            """,
                (idea_id, platform),
            )
            .fetchall()
        )
        if not rows:
            return None
        return max(
            (dict(row) for row in rows),
            key=lambda row: _spec_number(row["spec_id"]),
        )


def get_content(content_id: str) -> dict[str, Any] | None:
    """Return one draft row with its state facts, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                f"""
            SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider, c.model,
                   c.body, c.approved_at, c.paused_at, c.created_at,
                   c.auto_approved_at, c.veto_until, c.media_id, c.media_alt,
                   c.text_id, c.refreshes, c.pinned_at,
                   {CONTENT_FACT_COLUMNS}
            FROM contents c WHERE c.id = ?
            """,
                (content_id,),
            )
            .fetchone()
        )
        if row is None:
            return None
        return {**dict(row), "is_latest": bool(row["is_latest"])}


class ImageNeedsAltText(ValueError):
    """A draft with an image cannot be approved before the image has alt text."""


def _approved_alt(conn: sqlite3.Connection, content_id: str) -> str | None:
    """The alt text an approval copies; ``None`` for a draft with no image.

    Raises :class:`ImageNeedsAltText` when the draft's image has none (M32S1).
    """
    row = conn.execute(
        "SELECT c.media_id, m.alt_text FROM contents c "
        "LEFT JOIN media m ON m.id = c.media_id WHERE c.id = ?",
        (content_id,),
    ).fetchone()
    if row is None or row["media_id"] is None:
        return None
    alt = str(row["alt_text"] or "").strip()
    if not alt:
        raise ImageNeedsAltText(
            f"draft {content_id} has an image without alt text; add alt text first"
        )
    return alt


def approve_content(content_id: str) -> dict[str, Any] | None:
    """Approve exactly one draft row; return ``None`` when it does not exist.

    Approval is the publishing gate from M21 onward: it names the row, not the
    idea, so later text cannot inherit it. A draft with an image copies the
    image's alt text, so the alt text approved is the alt text posted; with no
    alt text it raises :class:`ImageNeedsAltText`. A new version keeps the time
    set for the one it replaces (M40S1).
    """
    with _db_lock:
        conn = get_pool()
        alt = _approved_alt(conn, content_id)
        cursor = conn.execute(
            "UPDATE contents SET approved_at = CURRENT_TIMESTAMP, paused_at = NULL, "
            "rejected_at = NULL, auto_approved_at = NULL, veto_until = NULL, "
            "media_alt = ?, pinned_at = COALESCE(pinned_at, "
            "(SELECT o.pinned_at FROM contents o WHERE o.id = contents.replaces)) "
            "WHERE id = ?",
            (alt, content_id),
        )
        if cursor.rowcount == 0:
            conn.commit()
            return None
        row = conn.execute(
            """
            SELECT id, idea_id, platform, spec_id, provider, model, body,
                   approved_at, paused_at, created_at
            FROM contents WHERE id = ?
            """,
            (content_id,),
        ).fetchone()
        if row is not None:
            _sync_idea_status(conn, row["idea_id"])
        conn.commit()
        return dict(row) if row else None


class ContentNotRejectable(ValueError):
    """A posted draft is history, not a candidate: it cannot be rejected."""


def reject_content(content_id: str) -> dict[str, Any] | None:
    """Reject one draft in review (P4.3): kept, never posted, out of the reserve.

    It loses any approval and reads ``archived``; the reserve writes a fresh
    variant in its place. Approving it later undoes the rejection. A draft
    with a published post refuses. Returns the row, or ``None`` when unknown.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT idea_id, platform, EXISTS (SELECT 1 FROM post_history p "
            "WHERE p.content_id = c.id AND p.status = 'published') AS published "
            "FROM contents c WHERE c.id = ?",
            (content_id,),
        ).fetchone()
        if row is None:
            return None
        if row["published"]:
            raise ContentNotRejectable(f"{content_id} was published; it is history")
        conn.execute(
            "UPDATE contents SET approved_at = NULL, paused_at = NULL, "
            "veto_until = NULL, "
            "rejected_at = COALESCE(rejected_at, CURRENT_TIMESTAMP) WHERE id = ?",
            (content_id,),
        )
        _event(
            conn,
            "content.rejected",
            platform=row["platform"],
            idea_id=row["idea_id"],
            content_id=content_id,
        )
        _sync_idea_status(conn, row["idea_id"])
        conn.commit()
    return get_content(content_id)


def return_to_review(content_ids: list[str]) -> list[str]:
    """Take back the operator's decision on drafts (M36S1); returns those changed.

    Approval and rejection are cleared, so the drafts wait for review again.
    A draft that was never decided, or that has any posting attempt (one may
    be running right now), is left alone.
    """
    changed: list[str] = []
    ideas: set[str] = set()
    with _db_lock:
        conn = get_pool()
        for content_id in dict.fromkeys(content_ids):
            row = conn.execute(
                "UPDATE contents SET approved_at = NULL, rejected_at = NULL, "
                "paused_at = NULL, auto_approved_at = NULL, veto_until = NULL, "
                "media_alt = NULL WHERE id = ? "
                "AND (approved_at IS NOT NULL OR rejected_at IS NOT NULL) "
                "AND NOT EXISTS (SELECT 1 FROM post_history p "
                "WHERE p.content_id = contents.id) RETURNING idea_id, platform",
                (content_id,),
            ).fetchone()
            if row is None:
                continue
            _event(
                conn,
                "content.returned",
                platform=row["platform"],
                idea_id=row["idea_id"],
                content_id=content_id,
            )
            changed.append(content_id)
            ideas.add(row["idea_id"])
        for idea_id in ideas:
            _sync_idea_status(conn, idea_id)
        conn.commit()
    return changed


def approve_latest_contents_for_idea(idea_id: str) -> dict[str, Any]:
    """Approve the newest draft per platform for one idea.

    A refresh is skipped (M36S3): it is read next to the text it follows.
    Operator-edited rows are skipped: a bulk click must never approve text the
    operator changed after generation. Those rows stay drafts until approved
    one by one. A rejected newest row is not approved either (audit item B5):
    it comes back under ``rejected``, and approving it one by one undoes the
    rejection.
    """
    with _db_lock:
        conn = get_pool()
        rows = conn.execute(
            """
            WITH ranked AS (
                SELECT id, platform, spec_id, provider, model, body, approved_at,
                       paused_at, created_at, rejected_at, refreshes,
                       ROW_NUMBER() OVER (
                           PARTITION BY platform
                           ORDER BY CAST(SUBSTR(spec_id, 2) AS INTEGER) DESC
                       ) AS rank
                FROM contents
                WHERE idea_id = ?
            )
            SELECT id, platform, spec_id, provider, model, body, approved_at,
                   paused_at, created_at, rejected_at, refreshes
            FROM ranked
            WHERE rank = 1
            ORDER BY platform
            """,
            (idea_id,),
        ).fetchall()
        approved: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            refresh = item.pop("refreshes") is not None
            if item.pop("rejected_at") is not None:
                rejected.append(item)
                continue
            if refresh or item["provider"] == "operator":
                skipped.append(item)
                continue
            try:
                alt = _approved_alt(conn, item["id"])
            except ImageNeedsAltText:
                skipped.append(item)  # M32S1: an image waits for its alt text
                continue
            conn.execute(
                "UPDATE contents SET approved_at = CURRENT_TIMESTAMP, "
                "paused_at = NULL, media_alt = ? WHERE id = ?",
                (alt, item["id"]),
            )
            approved.append(item)
        _sync_idea_status(conn, idea_id)
        conn.commit()
    return {"approved": approved, "skipped": skipped, "rejected": rejected}


def pause_content(content_id: str) -> dict[str, Any] | None:
    """Pause an approved draft; ``ValueError`` when it is not approved."""
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT approved_at FROM contents WHERE id = ?", (content_id,)
        ).fetchone()
        if row is None:
            return None
        if row["approved_at"] is None:
            raise ValueError("content must be approved before it can be paused")
        conn.execute(
            "UPDATE contents SET paused_at = CURRENT_TIMESTAMP WHERE id = ?",
            (content_id,),
        )
        conn.commit()
        return get_content(content_id)


def resume_content(content_id: str) -> dict[str, Any] | None:
    """Resume a paused draft; ``ValueError`` when it is not approved."""
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT approved_at FROM contents WHERE id = ?", (content_id,)
        ).fetchone()
        if row is None:
            return None
        if row["approved_at"] is None:
            raise ValueError("content must be approved before it can be resumed")
        conn.execute("UPDATE contents SET paused_at = NULL WHERE id = ?", (content_id,))
        conn.commit()
        return get_content(content_id)


def get_content_variants(idea_id: str, platform: str) -> list[dict[str, Any]]:
    """Every stored draft for one idea and platform, newest spec first."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT id, idea_id, platform, spec_id, provider, model, body,
                   approved_at, paused_at, created_at
            FROM contents
            WHERE idea_id = ? AND platform = ?
            ORDER BY CAST(SUBSTR(spec_id, 2) AS INTEGER) DESC
            """,
                (idea_id, platform),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def live_draft_platforms() -> set[str]:
    """Platforms with at least one draft that is not rejected (M29S2)."""
    with _db_lock:
        rows = (
            get_pool()
            .execute("SELECT DISTINCT platform FROM contents WHERE rejected_at IS NULL")
            .fetchall()
        )
    return {row["platform"] for row in rows}


def draft_outcomes() -> list[dict[str, Any]]:
    """Drafts with a known origin and what review made of them (M29S2).

    Each row: ``id``, ``platform``, ``origin``, ``kind`` (the idea's),
    ``approved_at``, ``rejected_at``, ``created_at`` and ``edited_at``: when
    an operator row first replaced it (``NULL`` if none did).

    Auto-approved drafts are left out unless the operator vetoed or edited
    them (audit v3.0 A3): a scope must not stay Trusted on its own output.
    """
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT c.id, c.platform, c.origin, i.kind, c.approved_at,
                   c.rejected_at, c.created_at,
                   (SELECT MIN(e.created_at) FROM contents e
                    WHERE e.replaces = c.id AND e.origin = 'operator') AS edited_at
            FROM contents c JOIN ideas i ON i.id = c.idea_id
            WHERE c.origin IS NOT NULL
              AND (c.auto_approved_at IS NULL OR c.rejected_at IS NOT NULL
                   OR EXISTS (SELECT 1 FROM contents e WHERE e.replaces = c.id
                              AND e.origin = 'operator'))
            ORDER BY c.created_at, c.id
            """
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def mark_auto_approved(
    content_id: str,
    veto_until: str,
    *,
    still: Callable[[], bool] | None = None,
) -> dict[str, Any] | None:
    """Approve a draft for a delegated scope, held until ``veto_until`` (M31S2).

    Only a draft still in review (not approved, rejected or paused) is taken;
    returns ``None`` otherwise, so a concurrent operator decision wins. A
    draft with an image (M32S1) or a refresh (M36S3) is never taken: it waits
    for the operator.
    ``still`` is asked inside the write transaction, under SQLite's write
    lock: ``False`` (the scope was switched off meanwhile) takes nothing
    (audit v3.0 A2).
    """
    with _db_lock:
        conn = get_pool()
        if still is not None:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            if not still():
                conn.commit()
                return None
        cursor = conn.execute(
            "UPDATE contents SET approved_at = CURRENT_TIMESTAMP, "
            "auto_approved_at = ?, veto_until = ? WHERE id = ? "
            "AND approved_at IS NULL AND rejected_at IS NULL AND paused_at IS NULL "
            "AND media_id IS NULL AND refreshes IS NULL",
            (datetime.now(UTC).isoformat(), veto_until, content_id),
        )
        if cursor.rowcount == 0:
            conn.commit()
            return None
        row = conn.execute(
            "SELECT idea_id FROM contents WHERE id = ?", (content_id,)
        ).fetchone()
        _sync_idea_status(conn, row["idea_id"])
        conn.commit()
    return get_content(content_id)


def auto_approved_since(since: str) -> list[dict[str, Any]]:
    """Drafts auto-approved at or after ``since`` (ISO), with their scope facts.

    Each row: ``id``, ``idea_id``, ``idea_topic``, ``platform``, ``origin``,
    ``kind``, ``body``, ``approved_at``, ``rejected_at``, ``auto_approved_at``,
    ``veto_until`` and ``edited``: whether an operator row replaced it.
    """
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT c.id, c.idea_id, i.topic AS idea_topic, c.platform, c.origin,
                   i.kind, c.body, c.approved_at, c.rejected_at,
                   c.auto_approved_at, c.veto_until,
                   EXISTS (SELECT 1 FROM contents e WHERE e.replaces = c.id
                           AND e.origin = 'operator') AS edited
            FROM contents c JOIN ideas i ON i.id = c.idea_id
            WHERE c.auto_approved_at IS NOT NULL AND c.auto_approved_at >= ?
            ORDER BY c.auto_approved_at
            """,
                (since,),
            )
            .fetchall()
        )
    return [{**dict(row), "edited": bool(row["edited"])} for row in rows]


def needs_review_since(since: str) -> list[dict[str, Any]]:
    """``needs_review`` attempts at or after ``since`` with their draft's scope."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT p.id, p.platform, c.origin, i.kind, p.created_at
            FROM post_history p
            JOIN contents c ON c.id = p.content_id
            JOIN ideas i ON i.id = c.idea_id
            WHERE p.status = 'needs_review' AND julianday(p.created_at) >= julianday(?)
            """,
                (since,),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def published_bodies() -> list[str]:
    """The text of every published post's draft, once each (M31S2, audit A4)."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT DISTINCT c.body FROM post_history p "
                "JOIN contents c ON c.id = p.content_id "
                "WHERE p.status = 'published'"
            )
            .fetchall()
        )
    return [str(row["body"]) for row in rows]


def published_texts(idea_id: str, platforms: list[str]) -> list[str]:
    """What an idea already posted on ``platforms``, newest first, once each."""
    marks = ", ".join("?" for _ in platforms)
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT c.body FROM post_history p JOIN contents c "
                "ON c.id = p.content_id WHERE p.status = 'published' "
                f"AND p.idea_id = ? AND p.platform IN ({marks}) ORDER BY p.id DESC",
                (idea_id, *platforms),
            )
            .fetchall()
        )
    return list(dict.fromkeys(str(row["body"]) for row in rows))


def posted_pairs(idea_id: str | None = None) -> list[dict[str, Any]]:
    """Pairs whose last post is the last word: no text waits to follow it (M36S3).

    One row per active recurring idea and platform that has posted, where no
    live draft waits and the posted draft was never refreshed. It carries the
    idea's pacing fields and the pair's last post (``content_id``,
    ``last_published_at``) and count, as ``scheduler.pacing`` reads them.
    """
    only = "AND i.id = ?" if idea_id is not None else ""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                f"""
            WITH posts AS (
                SELECT idea_id, platform, content_id, last_posted_at,
                       COUNT(*) OVER pair AS published_count,
                       MIN(last_posted_at) OVER (PARTITION BY idea_id) AS first_at,
                       ROW_NUMBER() OVER (
                           PARTITION BY idea_id, platform
                           ORDER BY last_posted_at DESC, id DESC
                       ) AS newest
                FROM post_history
                WHERE status = 'published' AND last_posted_at IS NOT NULL
                WINDOW pair AS (PARTITION BY idea_id, platform)
            )
            SELECT i.id AS idea_id, i.topic, i.platforms, i.cooldown_hours,
                   i.max_gap_days, i.lifetime_days, i.kind AS idea_kind,
                   p.platform, p.content_id, p.published_count,
                   p.last_posted_at AS last_published_at,
                   p.first_at AS idea_first_published_at
            FROM ideas i
            JOIN posts p ON p.idea_id = i.id AND p.newest = 1
            LEFT JOIN connections conn ON conn.platform = p.platform
            WHERE i.kind = 'recurring' AND i.paused_at IS NULL
              AND i.archived_at IS NULL AND conn.paused_at IS NULL
              AND p.content_id IS NOT NULL {only}
              AND NOT EXISTS (
                  SELECT 1 FROM contents r WHERE r.idea_id = i.id
                    AND r.platform = p.platform AND r.refreshes = p.content_id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM contents c WHERE c.idea_id = i.id
                    AND c.platform = p.platform AND c.rejected_at IS NULL
                    AND NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
                    AND NOT EXISTS (SELECT 1 FROM post_history h
                        WHERE h.content_id = c.id AND h.status = 'published')
              )
            ORDER BY i.id, p.platform
            """,
                () if idea_id is None else (idea_id,),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def last_posts(idea_ids: Collection[str]) -> dict[tuple[str, str], dict[str, Any]]:
    """The last post per (idea, platform): ``content_id``, ``body`` and ``at``."""
    if not idea_ids:
        return {}
    marks = ", ".join("?" for _ in idea_ids)
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT idea_id, platform, content_id, body, at FROM ("
                "  SELECT p.idea_id, p.platform, p.content_id, c.body,"
                "    p.last_posted_at AS at, ROW_NUMBER() OVER ("
                "      PARTITION BY p.idea_id, p.platform"
                "      ORDER BY p.last_posted_at DESC, p.id DESC) AS newest"
                "  FROM post_history p LEFT JOIN contents c ON c.id = p.content_id"
                f"  WHERE p.status = 'published' AND p.idea_id IN ({marks})"
                ") WHERE newest = 1",
                sorted(idea_ids),
            )
            .fetchall()
        )
    return {(row["idea_id"], row["platform"]): dict(row) for row in rows}
