"""The review queue (plan P4.3): drafts waiting for the operator, with checks.

Every live draft of a live idea is in the queue with its mechanical checks
(``content/checks.py``) and the pair's last published post for comparison.
Recurring ideas come first, then by idea and platform; drafts of a
Familiar scope whose checks pass ("likely fine", M31S1) come before all of
those. The operator approves or rejects one at a time, approves every
draft of one idea whose checks all pass, or every passing draft of a
Trusted scope. Nothing here publishes; approval only makes a draft eligible.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from autonomedia.core.content_state import DRAFT
from autonomedia.core.database import (
    _db_lock,
    approve_content,
    get_idea,
    get_media,
    get_pool,
    list_contents,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.lifecycle import with_states
from autonomedia.reserve import checks_for


def _last_published(idea_ids: set[str]) -> dict[tuple[str, str], str]:
    """The newest published body per (idea, platform), in one query (C3)."""
    if not idea_ids:
        return {}
    marks = ", ".join("?" for _ in idea_ids)
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT idea_id, platform, body FROM ("
                "  SELECT p.idea_id, p.platform, c.body, ROW_NUMBER() OVER ("
                "    PARTITION BY p.idea_id, p.platform"
                "    ORDER BY p.last_posted_at DESC, p.id DESC"
                "  ) AS newest"
                "  FROM post_history p JOIN contents c ON c.id = p.content_id"
                f"  WHERE p.status = 'published' AND p.idea_id IN ({marks})"
                ") WHERE newest = 1",
                sorted(idea_ids),
            )
            .fetchall()
        )
    return {(row["idea_id"], row["platform"]): str(row["body"]) for row in rows}


def _media_summary(media_id: str | None) -> dict[str, Any] | None:
    """The draft's image as review shows it (M32S1), or ``None``."""
    if not media_id:
        return None
    media = get_media(media_id)
    if media is None:
        return None
    return {key: media[key] for key in ("id", "alt_text", "width", "height", "mime")}


def queue(idea_id: str | None = None) -> list[dict[str, Any]]:
    """Drafts awaiting review, each with its checks; one idea with ``idea_id``."""
    rows = [
        row
        for row in with_states(list_contents(latest_only=True, limit=None))
        if row["state"] == DRAFT and (idea_id is None or row["idea_id"] == idea_id)
    ]
    ideas: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    published = _last_published({row["idea_id"] for row in rows})
    for row in rows:
        idea = ideas.setdefault(row["idea_id"], get_idea(row["idea_id"]) or {})
        result = checks_for(row, idea)
        items.append(
            {
                "id": row["id"],
                "idea_id": row["idea_id"],
                "idea_topic": row.get("idea_topic") or idea.get("topic"),
                "idea_kind": idea.get("kind"),
                "link_url": idea.get("link_url"),
                "platform": row["platform"],
                "spec_id": row["spec_id"],
                "text_id": row["text_id"],
                "refreshes": row["refreshes"],
                "provider": row["provider"],
                "origin": row.get("origin"),
                "body": row["body"],
                "created_at": row["created_at"],
                "ok": result["ok"],
                "checks": result["checks"],
                "unsaid": result["unsaid"],
                "last_published": published.get((row["idea_id"], row["platform"])),
                "media": _media_summary(row.get("media_id")),
            }
        )
    items.sort(
        key=lambda item: (
            item["idea_kind"] != RECURRING,
            item["idea_id"],
            item["platform"],
            item["created_at"] or "",
        )
    )
    from autonomedia.progress import confidence  # local: it reads this queue

    # M31S1: scope, band and "likely fine" per draft; likely fine first.
    return confidence.annotate(items)


#: Why a bulk approval leaves a passing draft with an image (audit v3.0 A6).
IMAGE_NEEDS_A_LOOK = "has an image: approve it on its own"
#: Why a bulk approval leaves a refresh (M36S3).
REFRESH_NEEDS_A_LOOK = "a refreshed text: compare it with the old one in Review"


def approve_each(items: list[dict[str, Any]]) -> dict[str, list[Any]]:
    """Approve each passing draft, no image or refresh; skip the rest, saying why.

    One bulk click never approves an image or a refresh (nor does auto-approve),
    and one draft's failure does not stop the others (audit v3.0 A6). Each
    skipped entry has ``id``, ``platform``, ``failed`` (check names) and,
    when no check failed, ``reason``.
    """
    approved: list[str] = []
    skipped: list[dict[str, Any]] = []
    for item in items:
        entry = {"id": item["id"], "platform": item["platform"], "failed": []}
        if not item["ok"]:
            entry["failed"] = [c["name"] for c in item["checks"] if not c["ok"]]
            skipped.append(entry)
            continue
        if item.get("media"):
            skipped.append({**entry, "reason": IMAGE_NEEDS_A_LOOK})
            continue
        if item.get("refreshes"):
            skipped.append({**entry, "reason": REFRESH_NEEDS_A_LOOK})
            continue
        try:
            row = approve_content(item["id"])
        except (ValueError, sqlite3.Error) as exc:  # ImageNeedsAltText and kin
            skipped.append({**entry, "reason": str(exc)})
            continue
        if row is None:
            skipped.append({**entry, "reason": "the draft no longer exists"})
            continue
        approved.append(item["id"])
    return {"approved": approved, "skipped": skipped}


def approve_passing(idea_id: str) -> dict[str, Any]:
    """Approve every queued draft of one idea whose checks all pass (no images)."""
    return {"idea_id": idea_id, **approve_each(queue(idea_id))}


__all__ = ["IMAGE_NEEDS_A_LOOK", "approve_each", "approve_passing", "queue"]
