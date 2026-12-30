"""One change to several ideas, and its undo (M38S2).

The change goes through the same functions a single idea uses. What it replaced
is kept in one runtime flag, never sent to the page: an undo can give an
approval back, so what comes back must be what was really there.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Sequence
from typing import Any

from autonomedia.core.database.campaigns import UnknownIdea
from autonomedia.core.database.categories import follow_category
from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.ideas import (
    _sync_idea_status,
    add_idea_platform,
    archive_idea,
    edit_idea,
    remove_idea_platform,
    set_idea_kind,
    set_idea_policy,
    unarchive_idea,
)
from autonomedia.core.database.runtime_flags import (
    pause_idea,
    resume_idea,
    runtime_json,
    update_runtime_json,
)
from autonomedia.core.events import insert as _event

UNDO_FLAG = "bulk_undo"

#: The idea fields a bulk change can touch. ``approved_at`` goes when the last
#: approval is withdrawn; the status itself is worked out again.
_FIELDS = (
    "type",
    "kind",
    "cooldown_hours",
    "lifetime_days",
    "max_gap_days",
    "own_frequency",
    "right_away",
    "platforms",
    "paused_at",
    "archived_at",
    "approved_at",
)

_Rows = dict[str, dict[str, Any]]


class UndoGone(LookupError):
    """The change is not the last one any more, or was already undone."""


def _snapshot(conn: sqlite3.Connection, idea_ids: Sequence[str]) -> tuple[_Rows, _Rows]:
    """The ideas' fields and their approved drafts, both keyed by id."""
    marks = ", ".join("?" for _ in idea_ids)
    ideas = conn.execute(
        f"SELECT id, {', '.join(_FIELDS)} FROM ideas WHERE id IN ({marks})",
        list(idea_ids),
    ).fetchall()
    approved = conn.execute(
        "SELECT id, idea_id, approved_at, paused_at FROM contents "
        f"WHERE approved_at IS NOT NULL AND idea_id IN ({marks})",
        list(idea_ids),
    ).fetchall()
    found = {row["id"]: {name: row[name] for name in _FIELDS} for row in ideas}
    return (
        {idea_id: found[idea_id] for idea_id in idea_ids if idea_id in found},
        {row["id"]: dict(row) for row in approved},
    )


def _apply(
    idea_id: str,
    *,
    category: str | None,
    rhythm: dict[str, Any] | None,
    follow: bool,
    add_platforms: Sequence[str],
    remove_platforms: Sequence[str],
    paused: bool | None,
    archived: bool | None,
) -> None:
    if category is not None:
        edit_idea(idea_id, category=category)
    if follow:
        follow_category(get_pool(), idea_id)
        get_pool().commit()
    elif rhythm is not None:
        set_idea_policy(idea_id, rhythm["cooldown_hours"], rhythm["lifetime_days"])
        set_idea_kind(
            idea_id,
            rhythm["kind"],
            rhythm["max_gap_days"],
            right_away=rhythm["right_away"],
        )
    for platform in add_platforms:
        add_idea_platform(idea_id, platform)
    for platform in remove_platforms:
        remove_idea_platform(idea_id, platform)
    if paused is not None:
        (pause_idea if paused else resume_idea)(idea_id)
    if archived is not None:
        (archive_idea if archived else unarchive_idea)(idea_id)


def _keep(
    conn: sqlite3.Connection, before: tuple[_Rows, _Rows], last_row: int
) -> tuple[str, list[str]]:
    """Store what differs from ``before``; the undo's id and the changed ideas."""
    ideas, approved = _snapshot(conn, list(before[0]))
    fields = {
        idea_id: {
            name: [old[name], ideas[idea_id][name]]
            for name in _FIELDS
            if old[name] != ideas[idea_id][name]
        }
        for idea_id, old in before[0].items()
    }
    fields = {idea_id: change for idea_id, change in fields.items() if change}
    withdrawn = [row for key, row in before[1].items() if key not in approved]
    undo = {
        "id": str(uuid.uuid4()),
        "fields": fields,
        "withdrawn": withdrawn,
        "last_row": last_row,
    }
    update_runtime_json(UNDO_FLAG, lambda _stored: undo)
    return str(undo["id"]), list(fields)


def change_ideas(
    idea_ids: Sequence[str],
    *,
    category: str | None = None,
    rhythm: dict[str, Any] | None = None,
    follow: bool = False,
    add_platforms: Sequence[str] = (),
    remove_platforms: Sequence[str] = (),
    paused: bool | None = None,
    archived: bool | None = None,
) -> dict[str, Any]:
    """Apply one change to every idea; answers ``undo`` and ``changed`` ids.

    ``rhythm`` holds the table's columns; ``follow`` gives each idea its
    category's rhythm instead. Removing a platform withdraws its approvals.

    Raises:
        UnknownIdea: one of the ideas does not exist; nothing was changed.
    """
    wanted = list(dict.fromkeys(idea_ids))
    with _db_lock:
        conn = get_pool()
        before = _snapshot(conn, wanted)
        if missing := [idea_id for idea_id in wanted if idea_id not in before[0]]:
            raise UnknownIdea(f"unknown idea: {', '.join(missing)}")
        last_row = conn.execute("SELECT MAX(rowid) FROM contents").fetchone()[0] or 0
        try:
            for idea_id in wanted:
                _apply(
                    idea_id,
                    category=category,
                    rhythm=rhythm,
                    follow=follow,
                    add_platforms=add_platforms,
                    remove_platforms=remove_platforms,
                    paused=paused,
                    archived=archived,
                )
        except Exception:
            conn.rollback()
            undo_change(_keep(conn, before, last_row)[0])
            raise
        undo, changed = _keep(conn, before, last_row)
    return {"undo": undo, "changed": changed}


def _put_back(conn: sqlite3.Connection, stored: dict[str, Any]) -> None:
    for idea_id, change in stored["fields"].items():
        for name in _FIELDS:
            if name in change:
                old, new = change[name]
                conn.execute(
                    f"UPDATE ideas SET {name} = ? WHERE id = ? AND {name} IS ?",
                    (old, idea_id, new),
                )
    for draft in stored["withdrawn"]:
        # Only while its platform is a target again, the operator has not
        # rejected it and nothing newer was written for the pair.
        conn.execute(
            "UPDATE contents SET approved_at = ?, paused_at = ? "
            "WHERE id = ? AND approved_at IS NULL AND rejected_at IS NULL "
            "AND EXISTS (SELECT 1 FROM ideas i WHERE i.id = contents.idea_id "
            "AND instr(i.platforms, '\"' || contents.platform || '\"') > 0) "
            "AND NOT EXISTS (SELECT 1 FROM contents n WHERE n.rowid > ? "
            "AND n.idea_id = contents.idea_id AND n.platform = contents.platform)",
            (draft["approved_at"], draft["paused_at"], draft["id"], stored["last_row"]),
        )
    for idea_id in stored["fields"]:
        _sync_idea_status(conn, idea_id)


def undo_change(undo_id: str) -> list[str]:
    """Take back the last bulk change, once; the ideas it had changed.

    Raises:
        UndoGone: ``undo_id`` is not the last change, or was already undone.
    """
    with _db_lock:
        conn = get_pool()
        stored = runtime_json(UNDO_FLAG)
        if not stored or stored.get("id") != undo_id:
            raise UndoGone("only the last change can be undone, once")
        _put_back(conn, stored)
        conn.execute(
            "UPDATE runtime_flags SET value = ? WHERE name = ?",
            (json.dumps({}), UNDO_FLAG),
        )
        ideas = list(stored["fields"])
        _event(conn, "idea.change_undone", ideas=ideas)
        conn.commit()
    return ideas


__all__ = ["UndoGone", "change_ideas", "undo_change"]
