"""Ideas: create, edit, target platforms, approve, archive, status."""

import json
import sqlite3
import uuid
from typing import Any

from autonomedia.core import origin as work_origin
from autonomedia.core.database.categories import follow_category
from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.notes import require_own_words
from autonomedia.core.database.schema import (
    COLUMNS_STR,
    CONTENT_FACT_COLUMNS,
    _like_needle,
    _page_clause,
    _spec_number,
    _sqlite_now,
)
from autonomedia.core.events import insert as _event
from autonomedia.core.idea_kind import KINDS, ONE_SHOT, kind_for_type
from autonomedia.core.status import (
    NEEDS_REVIEW,
    PENDING_REWRITE,
    READY_TO_POST,
)

#: The type of an idea nobody put in a category.
DEFAULT_CATEGORY = "idea"


def _verified_platforms(raw: str | None) -> set[str]:
    """Return verified platform names from a verification_status payload.

    Accepts both the canonical ``{platform: {"verified": bool}}`` shape and
    the legacy ``{platform: bool}`` shape.
    """
    data = json.loads(raw or "{}")

    def verified(value: Any) -> bool:
        if isinstance(value, dict):
            return bool(value.get("verified", False))
        return bool(value)

    return {platform for platform, value in data.items() if verified(value)}


def store_idea(
    topic: str,
    base_content: str,
    platforms: list[str],
    cooldown_hours: float = 168.0,
    lifetime_days: float | None = None,
    kind: str = ONE_SHOT,
    max_gap_days: float | None = None,
    source_topic_id: int | None = None,
    *,
    category: str = DEFAULT_CATEGORY,
    follow: bool = False,
    link_url: str | None = None,
    hashtags: list[str] | None = None,
    source_note_id: str | None = None,
    post_language: str | None = None,
    right_away: bool = False,
) -> str:
    """Store a new idea and return its ID.

    ``category`` is its type (M35). With ``follow`` the idea takes the
    category's rhythm and keeps following it; the rhythm arguments are ignored.

    ``lifetime_days`` is the repeat window measured from the idea's first
    published appearance; ``None`` means evergreen. ``kind`` and
    ``max_gap_days`` are described in :mod:`autonomedia.core.idea_kind`.
    The idea records who wrote it (``origin.current()``, audit v3.0 A1).
    ``source_note_id`` names the open note it is made from (M41); any other
    note raises ``NoteRefused`` or ``UnknownNote`` and stores nothing.
    ``post_language`` (``en``, ``tr``) is what its posts are written in; ``None``
    keeps the language of the text. ``right_away`` sends a one-time idea
    everywhere at once instead of over a week (M47S2).
    """
    idea_id = str(uuid.uuid4())
    with _db_lock:
        conn = get_pool()
        if source_note_id is not None:
            require_own_words(conn, source_note_id)
        conn.execute(
            f"""
            INSERT INTO ideas (
                id, topic, base_content, platforms, cooldown_hours,
                lifetime_days, kind, max_gap_days, source_topic_id, type, status,
                origin, link_url, hashtags, source_note_id, post_language,
                right_away
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {PENDING_REWRITE!r},
                    ?, ?, ?, ?, ?, ?)
            """,
            (
                idea_id,
                topic,
                base_content,
                json.dumps(platforms),
                cooldown_hours,
                lifetime_days,
                kind,
                max_gap_days,
                source_topic_id,
                category,
                work_origin.current(),
                link_url,
                json.dumps(hashtags or []),
                source_note_id,
                post_language,
                int(right_away),
            ),
        )
        if follow:
            follow_category(conn, idea_id)
        conn.commit()
    return idea_id


def set_idea_policy(
    idea_id: str,
    cooldown_hours: float,
    lifetime_days: float | None,
) -> dict[str, Any] | None:
    """Set one idea's repeat cadence and lifetime window.

    The policy is forward-looking: approved drafts keep their approvals and
    published history is untouched. Returns the updated idea, or ``None`` when
    the idea does not exist.
    """
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE ideas SET cooldown_hours = ?, lifetime_days = ?, "
            "own_frequency = 1 WHERE id = ?",
            (cooldown_hours, lifetime_days, idea_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_idea(idea_id)


def follow_category_rhythm(idea_id: str) -> dict[str, Any] | None:
    """Give an idea its category's rhythm again; it follows from now on."""
    with _db_lock:
        conn = get_pool()
        follow_category(conn, idea_id)
        conn.commit()
    return get_idea(idea_id)


_UNCHANGED: Any = object()


def set_idea_kind(
    idea_id: str,
    kind: str,
    max_gap_days: float | None = _UNCHANGED,
    *,
    right_away: bool = False,
) -> dict[str, Any] | None:
    """Set one idea's kind and, when given, its longest gap (``None`` = setting).

    ``right_away`` is for a one-time idea: everywhere at once, not over a week.

    Forward-looking like the policy: approvals, drafts and history stay.
    Returns the updated idea, or ``None`` when the idea does not exist.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown idea kind {kind!r}; expected one of {KINDS}")
    with _db_lock:
        conn = get_pool()
        if max_gap_days is _UNCHANGED:
            cursor = conn.execute(
                "UPDATE ideas SET kind = ?, right_away = ?, own_frequency = 1 "
                "WHERE id = ?",
                (kind, int(right_away), idea_id),
            )
        else:
            cursor = conn.execute(
                "UPDATE ideas SET kind = ?, max_gap_days = ?, right_away = ?, "
                "own_frequency = 1 WHERE id = ?",
                (kind, max_gap_days, int(right_away), idea_id),
            )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_idea(idea_id)


def upsert_imported_idea(
    idea_id: str,
    topic: str,
    base_content: str,
    platforms: list[str],
    *,
    idea_type: str,
    batch_id: str,
    link_url: str | None = None,
    hashtags: list[str] | None = None,
    mentions: list[str] | None = None,
    status: str = PENDING_REWRITE,
    cooldown_hours: float = 168.0,
    follow: bool = False,
) -> bool:
    """Insert one CSV row under its original id; return True when it is new.

    With ``follow`` a new row takes its category's rhythm (M35).

    A repeated import is a no-op: the row keeps its status, approvals and
    drafts, so re-running the exporter never resets editorial state.
    """
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            """
            INSERT INTO ideas (
                id, topic, base_content, platforms, cooldown_hours, type, kind,
                status, source_idea, link_url, batch_id, hashtags, mentions, origin
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (
                idea_id,
                topic,
                base_content,
                json.dumps(platforms),
                cooldown_hours,
                idea_type,
                kind_for_type(idea_type),
                status,
                "csv-import",
                link_url,
                batch_id,
                json.dumps(hashtags or []),
                json.dumps(mentions or []),
                work_origin.current(),
            ),
        )
        if cursor.rowcount > 0 and follow:
            follow_category(conn, idea_id)
        conn.commit()
        return cursor.rowcount > 0


def idea_origin(idea_id: str) -> str:
    """Who wrote the idea; an unknown idea or an older row reads ``operator``."""
    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT origin FROM ideas WHERE id = ?", (idea_id,))
            .fetchone()
        )
    return str((row["origin"] if row else None) or work_origin.OPERATOR)


def get_idea(idea_id: str) -> dict[str, Any] | None:
    """Retrieve idea by ID."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            f"""
            SELECT {COLUMNS_STR}
            FROM ideas
            WHERE id = ?
            """,
            (idea_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return dict(row)


def get_ideas_by_status(
    status: str | None = None,
    *,
    q: str | None = None,
    platform: str | None = None,
    batch_id: str | None = None,
    archived: bool = False,
    limit: int | None = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return ideas with optional filters and per-idea draft coverage.

    Archived ideas are left out; ``archived=True`` lists only them.

    Rows are returned using ``COLUMNS_STR`` so the shape matches
    ``get_idea`` and ``get_ready_ideas``, plus ``draft_platforms``,
    ``draft_count`` and ``latest_draft_at``.
    """
    clauses: list[str] = [
        "i.archived_at IS NOT NULL" if archived else "i.archived_at IS NULL"
    ]
    params: list[Any] = []
    if status is not None:
        clauses.append("i.status = ?")
        params.append(status)
    if q:
        needle = _like_needle(q)
        clauses.append(
            "(i.topic LIKE ? ESCAPE '\\' OR i.base_content LIKE ? ESCAPE '\\' "
            "OR i.id LIKE ? ESCAPE '\\')"
        )
        params.extend([needle, needle, needle])
    if platform:
        clauses.append("instr(i.platforms, ?) > 0")
        params.append(f'"{platform}"')
    if batch_id:
        clauses.append("i.batch_id = ?")
        params.append(batch_id)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    limit_sql = _page_clause(limit, offset, params)
    sql = f"""
        SELECT i.*,
               (SELECT COUNT(DISTINCT c.platform) FROM contents c
                WHERE c.idea_id = i.id) AS draft_platforms,
               (SELECT COUNT(*) FROM contents c
                WHERE c.idea_id = i.id) AS draft_count,
               (SELECT MAX(c.created_at) FROM contents c
                WHERE c.idea_id = i.id) AS latest_draft_at
        FROM ideas i
        {where}
        -- Creation order: a row never moves because a draft was written.
        ORDER BY i.created_at DESC, i.id DESC
        {limit_sql}
    """
    with _db_lock:
        rows = get_pool().execute(sql, params).fetchall()
        return [dict(row) for row in rows]


def idea_summary() -> dict[str, int]:
    """Counts the Ideas and Contents headers show.

    ``needs_review`` is the operator review queue, ``drafts`` every stored
    spec row, and ``approved`` every draft that carries an approval.
    """
    with _db_lock:
        row = (
            get_pool()
            .execute(
                """
            SELECT
                (SELECT COUNT(*) FROM ideas
                 WHERE status = ? AND archived_at IS NULL) AS needs_review,
                (SELECT COUNT(*) FROM contents) AS drafts,
                (SELECT COUNT(*) FROM contents
                 WHERE approved_at IS NOT NULL) AS approved
            """,
                (NEEDS_REVIEW,),
            )
            .fetchone()
        )
    return dict(row) if row else {"needs_review": 0, "drafts": 0, "approved": 0}


def update_idea_status(
    idea_id: str, status: str, verification_status: dict[str, Any] | None = None
) -> None:
    """Update idea status and optionally verification_status."""
    with _db_lock:
        conn = get_pool()
        if verification_status is not None:
            conn.execute(
                """
                UPDATE ideas
                SET status = ?, verification_status = ?
                WHERE id = ?
                """,
                (status, json.dumps(verification_status), idea_id),
            )
        else:
            conn.execute(
                """
                UPDATE ideas
                SET status = ?
                WHERE id = ?
                """,
                (status, idea_id),
            )
        conn.commit()


def set_verification(idea_id: str, platform: str, verified: bool) -> None:
    """Set verification status for a platform."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "SELECT verification_status FROM ideas WHERE id = ?", (idea_id,)
        )
        row = cursor.fetchone()
        if not row:
            return

        v_status = json.loads(row["verification_status"] or "{}")
        v_status[platform] = {"verified": verified}

        conn.execute(
            """
            UPDATE ideas
            SET verification_status = ?
            WHERE id = ?
            """,
            (json.dumps(v_status), idea_id),
        )
        conn.commit()


def approve_idea(
    idea_id: str, platform: str, verified: bool = True
) -> dict[str, Any] | None:
    """Approve or revoke a platform and keep the idea status truthful.

    Any verified platform makes the idea schedulable; clearing every verified
    platform returns it to the rewrite queue. Returns the updated row, or
    ``None`` when the idea does not exist. Raises ``ValueError`` when
    ``platform`` is not one of the idea's target platforms.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT platforms, verification_status FROM ideas WHERE id = ?",
            (idea_id,),
        ).fetchone()
        if not row:
            return None

        targeted = json.loads(row["platforms"] or "[]")
        if platform not in targeted:
            raise ValueError(f"platform {platform!r} is not targeted by idea {idea_id}")

        v_status = json.loads(row["verification_status"] or "{}")
        v_status[platform] = {"verified": verified}
        status = (
            READY_TO_POST
            if _verified_platforms(json.dumps(v_status))
            else PENDING_REWRITE
        )
        # ``approved_at`` is the publish gate; revoking the last verified
        # platform clears it so nothing can return to the queue approved.
        if verified:
            # Keep the first approval time: re-approving is idempotent.
            approved_at = (
                conn.execute(
                    "SELECT approved_at FROM ideas WHERE id = ?", (idea_id,)
                ).fetchone()["approved_at"]
                or _sqlite_now()
            )
        elif status == PENDING_REWRITE:
            approved_at = None
        else:
            approved_at = conn.execute(
                "SELECT approved_at FROM ideas WHERE id = ?", (idea_id,)
            ).fetchone()["approved_at"]

        conn.execute(
            "UPDATE ideas SET verification_status = ?, status = ?, approved_at = ? "
            "WHERE id = ?",
            (json.dumps(v_status), status, approved_at, idea_id),
        )
        conn.commit()
        updated = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        return dict(updated) if updated else None


def add_idea_platform(idea_id: str, platform: str) -> dict[str, Any] | None:
    """Add a platform to an idea's targets without approving it.

    Idempotent: adding an existing target is a no-op. Returns the updated row,
    or ``None`` when the idea does not exist. The caller owns draft generation;
    keeping this write separate means a failed rewrite leaves a target with no
    draft, which the publishing control can retry instead of silently approving
    an empty post.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT platforms FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        if not row:
            return None

        targeted = json.loads(row["platforms"] or "[]")
        if platform not in targeted:
            targeted.append(platform)
            conn.execute(
                "UPDATE ideas SET platforms = ? WHERE id = ?",
                (json.dumps(targeted), idea_id),
            )
            conn.commit()
        updated = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        return dict(updated) if updated else None


def remove_idea_platform(idea_id: str, platform: str) -> dict[str, Any] | None:
    """Drop a platform target and revoke its pending publishing permission.

    Idempotent. The draft row stays stored, but its approval and pause are
    cleared so re-adding the target later cannot resurrect publishing without
    a fresh operator approval. The idea status is re-derived in the same
    transaction.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT platforms FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        if not row:
            return None

        targeted = json.loads(row["platforms"] or "[]")
        if platform in targeted:
            targeted.remove(platform)
            conn.execute(
                "UPDATE ideas SET platforms = ? WHERE id = ?",
                (json.dumps(targeted), idea_id),
            )
            conn.execute(
                "UPDATE contents SET approved_at = NULL, paused_at = NULL "
                "WHERE idea_id = ? AND platform = ? AND approved_at IS NOT NULL",
                (idea_id, platform),
            )
            _sync_idea_status(conn, idea_id)
            conn.commit()
        updated = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        return dict(updated) if updated else None


def archive_idea(idea_id: str) -> dict[str, Any] | None:
    """Archive one idea instead of deleting it (plan D9).

    Its drafts and posting history stay whole; it leaves the Ideas list and
    the queue, and every draft of it reads ``archived``. Archiving twice keeps
    the first time. Returns the idea, or ``None`` when it is unknown.
    """
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE ideas SET archived_at = COALESCE(archived_at, CURRENT_TIMESTAMP) "
            "WHERE id = ?",
            (idea_id,),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return None
        _event(conn, "idea.archived", idea_id=idea_id)
        conn.commit()
    return get_idea(idea_id)


def edit_idea(
    idea_id: str,
    *,
    topic: str | None = None,
    base_content: str | None = None,
    category: str | None = None,
    link_url: str | None = None,
    hashtags: list[str] | None = None,
) -> tuple[dict[str, Any], list[str]] | None:
    """Change an idea's own fields; ``None`` leaves one, an empty link clears it.

    An idea that follows its category follows the new one from here on.

    Forward-looking like the policy: stored drafts keep their text and
    approvals until the operator redrafts them, and history is untouched.
    Returns ``(idea, changed field names)``, or ``None`` when it is unknown.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT topic, base_content, type, link_url, hashtags, own_frequency "
            "FROM ideas WHERE id = ?",
            (idea_id,),
        ).fetchone()
        if row is None:
            return None
        wanted = {
            "topic": topic,
            "base_content": base_content,
            "type": category,
            "link_url": link_url,
            "hashtags": None if hashtags is None else json.dumps(hashtags),
        }
        changed = [
            name
            for name, value in wanted.items()
            if value is not None and value != (row[name] or "")
        ]
        if changed:
            assignments = ", ".join(f"{name} = ?" for name in changed)
            conn.execute(
                f"UPDATE ideas SET {assignments} WHERE id = ?",
                (*(wanted[name] or None for name in changed), idea_id),
            )
            if "type" in changed and not row["own_frequency"]:
                follow_category(conn, idea_id)
            _event(conn, "idea.edited", idea_id=idea_id, fields=changed)
            conn.commit()
    idea = get_idea(idea_id)
    assert idea is not None
    return idea, changed


def unarchive_idea(idea_id: str) -> dict[str, Any] | None:
    """Bring an archived idea back; its drafts keep their approvals."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE ideas SET archived_at = NULL WHERE id = ?", (idea_id,)
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return None
        _event(conn, "idea.unarchived", idea_id=idea_id)
        conn.commit()
    return get_idea(idea_id)


def _sync_idea_status(conn: sqlite3.Connection, idea_id: str) -> None:
    """Keep the idea status aligned with its stored drafts and approvals.

    ``pending_rewrite`` means no draft exists yet, ``needs_review`` means
    drafts await an operator, and ``ready_to_post`` means at least one draft
    is approved or a platform still carries legacy verification. Only
    editorial states are rewritten; publish failures and in-flight attempts
    keep their own status.
    """
    row = conn.execute(
        "SELECT status, verification_status, platforms FROM ideas WHERE id = ?",
        (idea_id,),
    ).fetchone()
    if row is None or row["status"] not in (
        PENDING_REWRITE,
        NEEDS_REVIEW,
        READY_TO_POST,
    ):
        return
    targeted = set(json.loads(row["platforms"] or "[]"))
    approved_platforms = {
        item[0]
        for item in conn.execute(
            "SELECT DISTINCT platform FROM contents "
            "WHERE idea_id = ? AND approved_at IS NOT NULL",
            (idea_id,),
        )
    }
    has_approved = bool(approved_platforms & targeted)
    has_verified = bool(_verified_platforms(row["verification_status"]) & targeted)
    has_drafts = (
        conn.execute(
            "SELECT 1 FROM contents WHERE idea_id = ? LIMIT 1", (idea_id,)
        ).fetchone()
        is not None
    )
    if has_approved or has_verified:
        conn.execute(
            "UPDATE ideas SET status = ?, "
            "approved_at = COALESCE(approved_at, CURRENT_TIMESTAMP) "
            "WHERE id = ?",
            (READY_TO_POST, idea_id),
        )
    else:
        conn.execute(
            "UPDATE ideas SET status = ?, approved_at = NULL WHERE id = ?",
            (NEEDS_REVIEW if has_drafts else PENDING_REWRITE, idea_id),
        )


def set_platform_publish_state(
    idea_id: str, platform: str, enabled: bool
) -> dict[str, Any] | None:
    """Enable or disable publishing for one idea and platform.

    The switch acts on the newest stored draft, because approval is
    content-targeted. Enabling approves that draft and clears its pause and
    any rejection, as approving it one by one does (audit v1.0 B5), and
    revokes approval from rows a later row replaced; other live variants keep
    theirs (audit v2.0 D2);
    disabling revokes approval from every draft of the pair so no older,
    hidden version can still be scheduled. The idea's legacy
    ``verification_status`` map is kept in sync, while its status follows the
    stored approvals.

    Returns ``None`` when the idea does not exist, raises ``LookupError`` when
    there is no draft to approve, and ``ValueError`` when the platform is not
    one of the idea's targets.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT platforms, verification_status FROM ideas WHERE id = ?",
            (idea_id,),
        ).fetchone()
        if not row:
            return None

        targeted = json.loads(row["platforms"] or "[]")
        if platform not in targeted:
            raise ValueError(f"platform {platform!r} is not targeted by idea {idea_id}")

        drafts = conn.execute(
            "SELECT id, spec_id FROM contents WHERE idea_id = ? AND platform = ?",
            (idea_id, platform),
        ).fetchall()
        if not drafts:
            raise LookupError(f"no draft for {platform} on idea {idea_id}")
        latest = max(drafts, key=lambda draft: _spec_number(draft["spec_id"]))
        now = _sqlite_now()

        if enabled:
            conn.execute(
                "UPDATE contents SET approved_at = COALESCE(approved_at, ?), "
                "paused_at = NULL, rejected_at = NULL WHERE id = ?",
                (now, latest["id"]),
            )
            # Only superseded rows lose approval: other live variants (reserve
            # lines) keep theirs (audit v2.0 D2).
            conn.execute(
                "UPDATE contents SET approved_at = NULL "
                "WHERE idea_id = ? AND platform = ? AND id != ? "
                "AND EXISTS (SELECT 1 FROM contents x WHERE x.replaces = contents.id)",
                (idea_id, platform, latest["id"]),
            )
        else:
            conn.execute(
                "UPDATE contents SET approved_at = NULL "
                "WHERE idea_id = ? AND platform = ?",
                (idea_id, platform),
            )

        v_status = json.loads(row["verification_status"] or "{}")
        v_status[platform] = {"verified": enabled}
        conn.execute(
            "UPDATE ideas SET verification_status = ? WHERE id = ?",
            (json.dumps(v_status), idea_id),
        )
        _sync_idea_status(conn, idea_id)
        conn.commit()
        idea = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        content = conn.execute(
            f"""
            SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider, c.model,
                   c.body, c.approved_at, c.paused_at, c.created_at,
                   {CONTENT_FACT_COLUMNS}
            FROM contents c WHERE c.id = ?
            """,
            (latest["id"],),
        ).fetchone()
        return {
            "idea": dict(idea) if idea else None,
            "content": dict(content) if content else None,
        }


def get_ready_ideas() -> list[dict[str, Any]]:
    """Get queued ideas that have at least one verified platform."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas "
            "WHERE status IN (?, ?) AND archived_at IS NULL",
            (PENDING_REWRITE, READY_TO_POST),
        )
        results = []
        for row in cursor.fetchall():
            idea = dict(row)
            if not _verified_platforms(idea.get("verification_status")):
                continue
            if idea["status"] == PENDING_REWRITE:
                idea["status"] = READY_TO_POST
            results.append(idea)
        return results
