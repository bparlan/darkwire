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
                "provider": row["provider"],
                "origin": row.get("origin"),
                "body": row["body"],
                "created_at": row["created_at"],
                "ok": result["ok"],
                "checks": result["checks"],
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


def approve_passing(idea_id: str) -> dict[str, Any]:
    """Approve every queued draft of one idea whose checks all pass."""
    approved: list[str] = []
    skipped: list[dict[str, Any]] = []
    for item in queue(idea_id):
        if item["ok"]:
            approve_content(item["id"])
            approved.append(item["id"])
        else:
            skipped.append(
                {
                    "id": item["id"],
                    "platform": item["platform"],
                    "failed": [c["name"] for c in item["checks"] if not c["ok"]],
                }
            )
    return {"idea_id": idea_id, "approved": approved, "skipped": skipped}


__all__ = ["approve_passing", "queue"]
