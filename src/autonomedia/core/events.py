"""The event log: one append-only row per thing the runtime did or decided.

Every observable step (a publish attempt and its outcome, a scheduler
decision, a halt, a probe verdict that changed, a setting change, a backup)
writes one ``events`` row. The timeline, the left panel, alerts and stats read
this table; nothing else needs to parse log files.

Kinds are a closed registry (``KINDS``): recording an unknown kind raises, and
a unit test fails when source code names a kind that is not registered. Add a
kind here, with its level and one line saying what it means, before emitting
it.

This module never imports ``database`` at import time, because ``database``
calls :func:`insert` inside its own transactions (so a publish outcome and its
event commit together or not at all).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

INFO = "info"
WARNING = "warning"
ERROR = "error"
LEVELS = (INFO, WARNING, ERROR)


@dataclass(frozen=True)
class EventKind:
    """One known event name with its log level and a one-line summary."""

    name: str
    level: str
    summary: str


_KINDS: tuple[EventKind, ...] = (
    EventKind("app.started", INFO, "the runtime process started"),
    EventKind("app.stopped", INFO, "the runtime process stopped; data.clean says how"),
    EventKind(
        "scheduler.decision",
        INFO,
        "a tick selected a content row and said what it did with it",
    ),
    EventKind("scheduler.halted", ERROR, "publishing stopped until reviewed"),
    EventKind(
        "scheduler.passed_over",
        WARNING,
        "a tick's publish was rejected, skipped or raised; the row steps aside for "
        "a while so the next eligible row can post",
    ),
    EventKind(
        "scheduler.tick_failed",
        ERROR,
        "a scheduler tick crashed; the loop keeps running",
    ),
    EventKind("scheduler.resumed", INFO, "the operator cleared the halt"),
    EventKind("publish.claimed", INFO, "a publish attempt reserved a content row"),
    EventKind("publish.published", INFO, "a post went out and was verified"),
    EventKind("publish.failed", WARNING, "a publish attempt failed and may retry"),
    EventKind(
        "publish.needs_auth", ERROR, "a publish attempt found the session signed out"
    ),
    EventKind(
        "publish.needs_review",
        ERROR,
        "a publish outcome is ambiguous; someone must look before the next post",
    ),
    EventKind(
        "publish.interrupted",
        ERROR,
        "an attempt was cut off before its outcome was recorded",
    ),
    EventKind(
        "publish.unparked",
        WARNING,
        "an attempt parked as interrupted finished after all; its real outcome "
        "replaced the park",
    ),
    EventKind(
        "publish.finish_refused",
        ERROR,
        "an attempt's outcome arrived after the row was already closed; it was not "
        "written over",
    ),
    EventKind(
        "publish.link_recorded",
        INFO,
        "the operator gave an attempt its real post link after looking at the post",
    ),
    EventKind("probe.changed", INFO, "a platform's session verdict changed"),
    EventKind("probe.failed", ERROR, "the session probe itself crashed"),
    EventKind("compose.prepared", INFO, "a draft was typed into a composer"),
    EventKind("compose.failed", WARNING, "typing a draft into a composer failed"),
    EventKind("settings.changed", INFO, "an operator setting was saved"),
    EventKind(
        "action.run", INFO, "an action that changes something ran (with its origin)"
    ),
    EventKind(
        "action.refused",
        WARNING,
        "an action was refused for its origin (who tried, which action)",
    ),
    EventKind("settings.reset", INFO, "an operator setting returned to its default"),
    EventKind("observe.read", INFO, "the operator's own posts were read (M29)"),
    EventKind("confidence.promoted", INFO, "a scope's confidence band went up (M31)"),
    EventKind(
        "confidence.demoted", WARNING, "a scope's confidence band went down (M31)"
    ),
    EventKind(
        "confidence.delegated",
        WARNING,
        "the operator turned on auto-approve for a scope",
    ),
    EventKind(
        "confidence.undelegated",
        INFO,
        "the operator turned off auto-approve for a scope",
    ),
    EventKind(
        "confidence.auto_approved",
        WARNING,
        "a draft was auto-approved; veto window open",
    ),
    EventKind("media.attached", INFO, "an image was attached to an idea"),
    EventKind("media.detached", INFO, "an idea's image was removed"),
    EventKind("media.alt_set", INFO, "an image's alt text was saved"),
    EventKind(
        "content.unapproved",
        WARNING,
        "an approved draft lost its approval after its idea's image changed",
    ),
    EventKind("suggestion.accepted", INFO, "the operator accepted a suggestion card"),
    EventKind("suggestion.dismissed", INFO, "the operator dismissed a suggestion card"),
    EventKind("backup.created", INFO, "a verified database backup was written"),
    EventKind("backup.failed", ERROR, "a scheduled backup could not be written"),
    EventKind("backup.restored", WARNING, "the database was replaced from a backup"),
    EventKind("schema.migrated", INFO, "the database schema moved to a new version"),
    EventKind(
        "scheduler.woke",
        INFO,
        "the scheduler slept past its tick (laptop asleep); missed windows are "
        "skipped and sessions are checked before the next publish",
    ),
    EventKind(
        "idea.archived", INFO, "an idea was archived: hidden, never posted, kept whole"
    ),
    EventKind(
        "idea.edited",
        INFO,
        "the operator changed an idea; drafts keep their text",
    ),
    EventKind("campaign.joined", INFO, "the operator made one campaign of ideas"),
    EventKind("campaign.left", INFO, "the operator took ideas out of a campaign"),
    EventKind("campaign.restored", INFO, "a campaign change was undone"),
    EventKind("idea.change_undone", INFO, "a change to several ideas was undone"),
    EventKind("audience.saved", INFO, "the operator saved a platform's audience"),
    EventKind("category.saved", INFO, "the operator saved a category's rhythm"),
    EventKind("idea.unarchived", INFO, "an archived idea was brought back"),
    EventKind(
        "content.rejected", INFO, "the operator rejected a draft in review; it is kept"
    ),
    EventKind("content.pinned", INFO, "the operator set the time of a post"),
    EventKind("content.unpinned", INFO, "a post goes by its rhythm again"),
    EventKind("note.added", INFO, "the operator kept a note; data holds no text"),
    EventKind("note.dropped", INFO, "the operator put a note away"),
    EventKind("note.restored", INFO, "a dropped note is open again"),
    EventKind("note.deleted", INFO, "the operator deleted a dropped note for good"),
    EventKind("telegram.connected", INFO, "the operator connected a Telegram account"),
    EventKind("telegram.disconnected", INFO, "the Telegram account was let go"),
    EventKind("question.asked", INFO, "a question waits on Today; no words in data"),
    EventKind("question.answered", INFO, "the operator answered; it is a note"),
    EventKind("question.skipped", INFO, "the operator skipped a question"),
    EventKind("question.postponed", INFO, "the operator put a question off"),
    EventKind("question.reopened", INFO, "an answer, skip or later was undone"),
    EventKind("question.expired", INFO, "a question ran out or no longer fits"),
    EventKind("site.read", INFO, "the website's list was read; data holds counts"),
    EventKind("article.created", INFO, "an article was started; data holds no text"),
    EventKind("article.saved", INFO, "a new version of an article was saved"),
    EventKind("article.archived", INFO, "the operator put an article away"),
    EventKind("article.restored", INFO, "an archived article is back"),
    EventKind("article.deleted", INFO, "the operator deleted an article for good"),
    EventKind("article.approved", INFO, "the operator approved one version"),
    EventKind("article.unapproved", INFO, "the operator took the approval back"),
    EventKind("article.rehearsed", INFO, "its file was written on this machine only"),
    EventKind("article.publishing", INFO, "the operator pressed Publish"),
    EventKind("article.published", INFO, "its page is live with the approved text"),
    EventKind("article.stuck", ERROR, "publishing it needs the operator"),
    EventKind("article.not_published", WARNING, "given up before anything was live"),
    EventKind("article.agents", INFO, "the operator said whether agents may read it"),
    EventKind("site.shared", INFO, "ideas were made from a post of the website"),
    EventKind("site.failed", INFO, "the website's list was not read; posts stay"),
    EventKind("inbox.sender_hidden", INFO, "the operator hid a sender in the inbox"),
    EventKind("inbox.sender_shown", INFO, "a hidden sender is shown again"),
    EventKind(
        "content.returned", INFO, "a review decision was undone; the draft waits again"
    ),
    EventKind(
        "rewrite.generated", INFO, "the reserve job stored a fresh rewrite for review"
    ),
    EventKind("rewrite.failed", WARNING, "a reserve rewrite could not be written"),
    EventKind(
        "draft.failed",
        WARNING,
        "writing a missing draft failed; the idea is left for review",
    ),
    EventKind(
        "rewrite.rejected",
        WARNING,
        "a reserve rewrite failed a mechanical check and was not stored",
    ),
    EventKind(
        "refresh.written", INFO, "a refreshed text waits in review before it returns"
    ),
    EventKind("refresh.failed", WARNING, "a refreshed text could not be written"),
    EventKind("job.failed", ERROR, "a background job gave up after its retries"),
    EventKind(
        "research.finished",
        INFO,
        "a hot-topic research run stored its topics (data.status: done or partial)",
    ),
    EventKind(
        "research.source_failed",
        WARNING,
        "a research source could not be read; the run went on without it",
    ),
    EventKind("research.failed", ERROR, "a research run produced nothing"),
    EventKind(
        "platform.confirmed",
        INFO,
        "the operator confirmed a platform's first post; it may publish by itself",
    ),
    EventKind(
        "platform.unconfirmed",
        WARNING,
        "the operator withdrew a platform's confirmation; manual posts only",
    ),
    EventKind(
        "retention.pruned", INFO, "old events were archived or screenshots removed"
    ),
    EventKind("retention.failed", ERROR, "the daily retention run failed"),
)
KINDS: dict[str, EventKind] = {kind.name: kind for kind in _KINDS}

# One kind per publish outcome written by ``finish_publish_attempt``.
PUBLISH_OUTCOME_KINDS = {
    "published": "publish.published",
    "failed": "publish.failed",
    "needs_auth": "publish.needs_auth",
    "needs_review": "publish.needs_review",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    level TEXT NOT NULL,
    platform TEXT,
    idea_id TEXT,
    content_id TEXT,
    attempt_id INTEGER,
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);
CREATE INDEX IF NOT EXISTS events_kind_ts ON events (kind, ts);
CREATE INDEX IF NOT EXISTS events_platform_ts ON events (platform, ts);
"""


class UnknownEventKind(ValueError):
    """Raised for a kind missing from ``KINDS``; register it first."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def insert(
    conn: sqlite3.Connection,
    kind: str,
    *,
    platform: str | None = None,
    idea_id: str | None = None,
    content_id: str | None = None,
    attempt_id: int | None = None,
    **data: Any,
) -> int:
    """Append one event on ``conn`` without committing; the caller commits."""
    spec = KINDS.get(kind)
    if spec is None:
        raise UnknownEventKind(f"unregistered event kind {kind!r}")
    cursor = conn.execute(
        "INSERT INTO events "
        "(ts, kind, level, platform, idea_id, content_id, attempt_id, data) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            _now(),
            kind,
            spec.level,
            platform,
            idea_id,
            content_id,
            attempt_id,
            json.dumps(data, default=str, sort_keys=True),
        ),
    )
    return int(cursor.lastrowid or 0)


def record(
    kind: str,
    *,
    platform: str | None = None,
    idea_id: str | None = None,
    content_id: str | None = None,
    attempt_id: int | None = None,
    **data: Any,
) -> int:
    """Append one event in its own transaction and return its id."""
    from autonomedia.core import database

    with database._db_lock:
        conn = database.get_pool()  # opens and migrates once
        event_id = insert(
            conn,
            kind,
            platform=platform,
            idea_id=idea_id,
            content_id=content_id,
            attempt_id=attempt_id,
            **data,
        )
        conn.commit()
        return event_id


def _row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["data"] = json.loads(item["data"] or "{}")
    return item


def recent(
    limit: int = 50,
    *,
    kinds: Iterable[str] | None = None,
    platform: str | None = None,
    since: datetime | None = None,
    idea_id: str | None = None,
) -> list[dict[str, Any]]:
    """Newest events first, optionally filtered by kind, platform, idea and time."""
    from autonomedia.core import database

    clauses: list[str] = []
    params: list[Any] = []
    if kinds is not None:
        wanted = list(kinds)
        clauses.append(f"kind IN ({', '.join('?' for _ in wanted)})")
        params.extend(wanted)
    if platform is not None:
        clauses.append("platform = ?")
        params.append(platform)
    if idea_id is not None:
        clauses.append("idea_id = ?")
        params.append(idea_id)
    if since is not None:
        clauses.append("ts >= ?")
        params.append(since.astimezone(UTC).isoformat(timespec="milliseconds"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with database._db_lock:
        conn = database.get_pool()  # opens and migrates once
        rows = conn.execute(
            f"SELECT * FROM events {where} ORDER BY id DESC LIMIT ?",
            (*params, max(1, limit)),
        ).fetchall()
    return [_row(row) for row in rows]


def latest(kind: str, *, platform: str | None = None) -> dict[str, Any] | None:
    """The newest event of ``kind`` (for ``platform`` when given)."""
    found = recent(1, kinds=[kind], platform=platform)
    return found[0] if found else None


def record_decision(
    content_id: str, platform: str, *, mode: str, action: str, **data: Any
) -> int | None:
    """Record a tick's decision unless it repeats the previous one.

    A dry or blocked scheduler selects the same row every tick; one event per
    change keeps the timeline readable instead of one row a minute. A
    ``publish`` decision acts, so every one is recorded, retries included.
    """
    previous = latest("scheduler.decision")
    if (
        action != "publish"
        and previous is not None
        and previous["content_id"] == content_id
        and previous["data"].get("mode") == mode
        and previous["data"].get("action") == action
    ):
        return None
    return record(
        "scheduler.decision",
        platform=platform,
        content_id=content_id,
        mode=mode,
        action=action,
        **data,
    )


def record_probe_results(results: Iterable[dict[str, Any]]) -> list[int]:
    """Record one ``probe.changed`` per platform whose verdict differs from last."""
    written: list[int] = []
    for result in results:
        platform = str(result["platform"])
        live = result.get("live")
        previous = latest("probe.changed", platform=platform)
        if previous is not None and previous["data"].get("live") == live:
            continue
        written.append(
            record(
                "probe.changed",
                platform=platform,
                live=live,
                was=None if previous is None else previous["data"].get("live"),
                reason=result.get("reason", ""),
            )
        )
    return written
