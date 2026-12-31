"""What happened, in plain words: the Calendar's History page (M40S2).

Reads the event log. ``WORDS`` holds the kinds an operator wants to see and how
to say them; every other kind is technical, except errors, which always show. A
new event kind is therefore technical until it gets words here.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.core import events
from autonomedia.core.config import settings
from autonomedia.core.database import _db_lock, get_pool
from autonomedia.core.timeutil import local_zone

MAX_DAYS = 90
#: Lines shown at most, and events read to make them.
MAX_LINES = 300
MAX_EVENTS = 20_000
#: Ideas named on a line that stands for several events.
NAMES_SHOWN = 3

#: Kind -> its words for one event, and for ``{n}`` of them.
WORDS: dict[str, tuple[str, str]] = {
    "publish.published": ("Posted", "{n} posted"),
    "publish.failed": ("Could not post", "{n} could not post"),
    "publish.needs_auth": ("Could not post: signed out", "{n} signed out"),
    "publish.needs_review": (
        "Posted, or not? No proof was found",
        "{n} posts without proof",
    ),
    "publish.interrupted": ("Posting was cut off", "{n} posts were cut off"),
    "publish.link_recorded": ("Post link recorded", "{n} post links recorded"),
    "scheduler.halted": ("Posting stopped", "Posting stopped {n} times"),
    "scheduler.resumed": ("Posting allowed again", "Posting allowed again {n} times"),
    "platform.confirmed": ("First post confirmed", "{n} first posts confirmed"),
    "platform.unconfirmed": (
        "First post no longer confirmed",
        "{n} first posts no longer confirmed",
    ),
    "content.rejected": ("Draft rejected", "{n} drafts rejected"),
    "content.pinned": ("Time set", "{n} times set"),
    "content.unpinned": ("Set time removed", "{n} set times removed"),
    "content.unapproved": (
        "Needs approval again: its image changed",
        "{n} drafts need approval again: their image changed",
    ),
    "confidence.auto_approved": (
        "Approved automatically",
        "{n} drafts approved automatically",
    ),
    "refresh.written": (
        "Refreshed text written for review",
        "{n} refreshed texts written for review",
    ),
    "idea.edited": ("Idea changed", "{n} idea changes"),
    "idea.archived": ("Idea archived", "{n} ideas archived"),
    "idea.unarchived": ("Idea brought back", "{n} ideas brought back"),
    "campaign.joined": ("Campaign made", "{n} campaigns made"),
    "campaign.left": ("Ideas left a campaign", "Ideas left campaigns {n} times"),
    "audience.saved": ("Audience changed", "{n} audience changes"),
    "category.saved": ("Category changed", "{n} category changes"),
    "article.published": ("Article published", "{n} articles published"),
    "article.stuck": ("An article needs you", "Articles needed you {n} times"),
    "article.not_published": ("Article not published", "{n} articles not published"),
    "research.finished": ("Topics researched", "Topics researched {n} times"),
    "backup.restored": (
        "Database replaced from a backup",
        "Database replaced from a backup {n} times",
    ),
}


def _shown_kinds() -> list[str]:
    errors = [kind.name for kind in events.KINDS.values() if kind.level == events.ERROR]
    return sorted({*WORDS, *errors})


def _words(kind: str, count: int) -> str:
    known = WORDS.get(kind)
    if known:
        return known[0] if count == 1 else known[1].format(n=count)
    spec = events.KINDS.get(kind)  # an old event may be of a kind since removed
    text = spec.summary if spec else kind
    text = text[0].upper() + text[1:]
    return text if count == 1 else f"{text} ({count} times)"


def _topics(idea_ids: Iterable[str]) -> dict[str, str]:
    wanted = sorted(set(idea_ids))
    if not wanted:
        return {}
    marks = ",".join("?" * len(wanted))
    query = f"SELECT id, topic FROM ideas WHERE id IN ({marks})"
    with _db_lock:
        rows = get_pool().execute(query, wanted).fetchall()
    return {row["id"]: row["topic"] for row in rows}


def _detail(event: dict[str, Any]) -> str:
    """Why something went wrong; nothing for an ordinary event."""
    if event["level"] == events.INFO:
        return ""
    data = event["data"]
    return str(data.get("error") or data.get("reason") or "")


def _group_key(event: dict[str, Any]) -> tuple[Any, ...]:
    """Events with one key are one line; a post is always a line of its own."""
    if event["kind"].startswith("publish."):
        return ("event", event["id"])
    day = datetime.fromisoformat(event["ts"]).astimezone(local_zone()).date()
    return (day, event["kind"], _detail(event))


def payload(
    days: int, *, technical: bool = False, now: datetime | None = None
) -> dict[str, Any]:
    """The last ``days`` as lines, newest first.

    Returns:
        ``lines`` (``ts``, ``kind``, ``level``, ``platform``, ``text``, ``ideas``,
        ``more``, ``detail``, ``url``, ``count``), ``cut`` when older lines were
        left out, ``days`` and ``timezone``.
    """
    current = now or datetime.now(UTC)
    found = events.recent(
        MAX_EVENTS,
        kinds=None if technical else _shown_kinds(),
        since=current - timedelta(days=days),
    )
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for event in found:
        groups.setdefault(_group_key(event), []).append(event)
    shown = list(groups.values())[:MAX_LINES]
    topics = _topics(e["idea_id"] for group in shown for e in group if e["idea_id"])
    return {
        "days": days,
        "timezone": settings.timezone,
        "lines": [_line(group, topics) for group in shown],
        "cut": len(groups) > MAX_LINES or len(found) == MAX_EVENTS,
    }


def _line(group: list[dict[str, Any]], topics: dict[str, str]) -> dict[str, Any]:
    newest = group[0]
    names = list(
        dict.fromkeys(topics[e["idea_id"]] for e in group if e["idea_id"] in topics)
    )
    platforms = {event["platform"] for event in group}
    return {
        "ts": newest["ts"],
        "kind": newest["kind"],
        "level": newest["level"],
        "platform": newest["platform"] if len(platforms) == 1 else None,
        "text": _words(newest["kind"], len(group)),
        "ideas": names[:NAMES_SHOWN],
        "more": max(0, len(names) - NAMES_SHOWN),
        "detail": _detail(newest),
        "url": newest["data"].get("url") if len(group) == 1 else None,
        "count": len(group),
    }


__all__ = ["MAX_DAYS", "WORDS", "payload"]
