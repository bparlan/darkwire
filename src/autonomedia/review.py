"""The review queue (plan P4.3): drafts waiting for the operator, with checks.

Every live draft of a live idea is in the queue with its mechanical checks
(``content/checks.py``) and the pair's last published post for comparison.
Recurring ideas come first, then by idea and platform. The operator approves
or rejects one at a time, or approves every draft of one idea whose checks
all pass. Nothing here publishes; approval only makes a draft eligible.
"""

from __future__ import annotations

from typing import Any

from autonomedia.core.content_state import DRAFT
from autonomedia.core.database import (
    _db_lock,
    approve_content,
    get_idea,
    get_pool,
    list_contents,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.lifecycle import with_states
from autonomedia.reserve import draft_checks


def _last_published(idea_id: str, platform: str) -> str | None:
    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT c.body FROM post_history p "
                "JOIN contents c ON c.id = p.content_id "
                "WHERE p.idea_id = ? AND p.platform = ? AND p.status = 'published' "
                "ORDER BY p.last_posted_at DESC, p.id DESC LIMIT 1",
                (idea_id, platform),
            )
            .fetchone()
        )
    return str(row["body"]) if row else None


def queue(idea_id: str | None = None) -> list[dict[str, Any]]:
    """Drafts awaiting review, each with its checks; one idea with ``idea_id``."""
    rows = [
        row
        for row in with_states(list_contents(latest_only=True, limit=None))
        if row["state"] == DRAFT and (idea_id is None or row["idea_id"] == idea_id)
    ]
    ideas: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    for row in rows:
        idea = ideas.setdefault(row["idea_id"], get_idea(row["idea_id"]) or {})
        result = draft_checks(row["id"]) or {"ok": False, "checks": []}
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
                "body": row["body"],
                "created_at": row["created_at"],
                "ok": result["ok"],
                "checks": result["checks"],
                "last_published": _last_published(row["idea_id"], row["platform"]),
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
    return items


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
