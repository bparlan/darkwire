"""Campaigns: ideas on one topic whose texts take turns (M38).

``ideas.campaign_id`` names the campaign; an idea without one is a campaign of
its own. Joining and leaving change that column only: drafts, approvals and
history stay. Rows are never deleted, so an undo can always put an idea back.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.events import insert as _event

NAME_MAX_CHARS = 200

#: Which campaign each idea is in (``None``: none).
Membership = dict[str, str | None]


class UnknownIdea(ValueError):
    """An idea id that does not exist."""


def _members(conn: Any, idea_ids: list[str]) -> Membership:
    marks = ", ".join("?" for _ in idea_ids)
    rows = conn.execute(
        f"SELECT id, campaign_id FROM ideas WHERE id IN ({marks})", idea_ids
    ).fetchall()
    found = {str(row["id"]): row["campaign_id"] for row in rows}
    if missing := [idea_id for idea_id in idea_ids if idea_id not in found]:
        raise UnknownIdea(f"unknown idea: {', '.join(missing)}")
    return {idea_id: found[idea_id] for idea_id in idea_ids}


def _place(conn: Any, wanted: Mapping[str, str | None]) -> None:
    for idea_id, campaign_id in wanted.items():
        conn.execute(
            "UPDATE ideas SET campaign_id = ? WHERE id = ?", (campaign_id, idea_id)
        )


def join_campaign(idea_ids: list[str], name: str | None = None) -> dict[str, Any]:
    """Put ideas into one campaign; returns its ``id`` and ``before``.

    They join the campaign the first member already has, else a new one named
    ``name`` or after the first idea's topic.

    Raises:
        UnknownIdea: one of the ideas does not exist.
        ValueError: fewer than two ideas.
    """
    wanted = list(dict.fromkeys(idea_ids))
    if len(wanted) < 2:
        raise ValueError("a campaign needs at least two ideas")
    with _db_lock:
        conn = get_pool()
        before = _members(conn, wanted)
        campaign_id = next((key for key in before.values() if key), None)
        if campaign_id is None:
            campaign_id = str(uuid.uuid4())
            topic = conn.execute(
                "SELECT topic FROM ideas WHERE id = ?", (wanted[0],)
            ).fetchone()["topic"]
            conn.execute(
                "INSERT INTO campaigns (id, name) VALUES (?, ?)",
                (campaign_id, (name or "").strip() or topic),
            )
        _place(conn, dict.fromkeys(wanted, campaign_id))
        _event(conn, "campaign.joined", campaign=campaign_id, ideas=wanted)
        conn.commit()
    return {"id": campaign_id, "before": before}


def leave_campaign(idea_ids: list[str]) -> dict[str, Any]:
    """Take ideas out of their campaigns; returns ``before``.

    Raises:
        UnknownIdea: one of the ideas does not exist.
    """
    wanted = list(dict.fromkeys(idea_ids))
    with _db_lock:
        conn = get_pool()
        before = _members(conn, wanted)
        _place(conn, dict.fromkeys(wanted, None))
        _event(conn, "campaign.left", ideas=wanted)
        conn.commit()
    return {"before": before}


def restore_campaigns(before: Membership) -> None:
    """Undo a join or a leave: put each idea back where it was.

    Raises:
        UnknownIdea: one of the ideas does not exist.
        ValueError: a campaign does not exist.
    """
    with _db_lock:
        conn = get_pool()
        _members(conn, list(before))
        for campaign_id in {key for key in before.values() if key}:
            if not conn.execute(
                "SELECT 1 FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone():
                raise ValueError(f"unknown campaign: {campaign_id}")
        _place(conn, before)
        _event(conn, "campaign.restored", ideas=list(before))
        conn.commit()


def campaign_ideas() -> list[dict[str, Any]]:
    """Every idea that is not archived, with its campaign's id and name."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT i.id, i.topic, i.base_content, i.kind, i.paused_at, "
                "i.campaign_id, c.name AS campaign_name FROM ideas i "
                "LEFT JOIN campaigns c ON c.id = i.campaign_id "
                "WHERE i.archived_at IS NULL ORDER BY i.created_at, i.rowid"
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


__all__ = [
    "NAME_MAX_CHARS",
    "UnknownIdea",
    "campaign_ideas",
    "join_campaign",
    "leave_campaign",
    "restore_campaigns",
]
