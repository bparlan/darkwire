"""Categories: the rhythm, platforms and ``#ad`` rule ideas share (M35).

A category's ``key`` is what ``ideas.type`` holds. An idea with
``own_frequency = 0`` follows its category: its rhythm columns are copies,
written here whenever the category changes, so the scheduler keeps reading
the idea's own row.
"""

import json
import re
import sqlite3
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.events import insert as _event

RHYTHM_COLUMNS = ("kind", "cooldown_hours", "lifetime_days", "max_gap_days")
#: Categories the importer and the New idea form rely on: never deleted.
BUILT_IN = frozenset({"RefLink", "SelfPromotion", "idea"})
LABEL_MAX_CHARS = 40


class CategoryInUse(ValueError):
    """A category that ideas still use, or a built-in one, is not deleted."""


class CategoryExists(ValueError):
    """Another category already has this name."""


def _public(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["platforms"] = json.loads(item["platforms"] or "[]")
    item["hashtags"] = json.loads(item["hashtags"] or "[]")
    item["disclose"] = bool(item["disclose"])
    item["built_in"] = item["key"] in BUILT_IN
    return item


_SELECT = """
    SELECT c.*,
           (SELECT COUNT(*) FROM ideas i
            WHERE i.type = c.key AND i.archived_at IS NULL) AS ideas,
           (SELECT COUNT(*) FROM ideas i WHERE i.type = c.key
            AND i.archived_at IS NULL AND i.own_frequency = 0) AS following
    FROM categories c
"""


def list_categories() -> list[dict[str, Any]]:
    """Every category in its order, with how many ideas use and follow it."""
    with _db_lock:
        rows = get_pool().execute(f"{_SELECT} ORDER BY c.position, c.label").fetchall()
    return [_public(row) for row in rows]


def get_category(key: str) -> dict[str, Any] | None:
    """One category, or ``None`` when the key is unknown."""
    with _db_lock:
        row = get_pool().execute(f"{_SELECT} WHERE c.key = ?", (key,)).fetchone()
    return _public(row) if row else None


def _follow(conn: sqlite3.Connection, where: str, params: tuple[Any, ...]) -> int:
    """Copy each category's rhythm to its followers among ``where``."""
    columns = ", ".join(
        f"{name} = (SELECT c.{name} FROM categories c WHERE c.key = ideas.type)"
        for name in RHYTHM_COLUMNS
    )
    return conn.execute(
        f"UPDATE ideas SET {columns} WHERE own_frequency = 0 "
        f"AND type IN (SELECT key FROM categories) AND {where}",
        params,
    ).rowcount


def follow_category(conn: sqlite3.Connection, idea_id: str) -> None:
    """Give one idea its category's rhythm; the caller commits."""
    conn.execute(
        "UPDATE ideas SET own_frequency = 0, right_away = 0 WHERE id = ?", (idea_id,)
    )
    _follow(conn, "id = ?", (idea_id,))


def _refuse_taken(conn: sqlite3.Connection, label: str, key: str) -> None:
    if conn.execute(
        "SELECT 1 FROM categories WHERE LOWER(label) = LOWER(?) AND key <> ?",
        (label, key),
    ).fetchone():
        raise CategoryExists(f"there is already a category called {label}")


_JSON = ("platforms", "hashtags")
_FIELDS = ("label", *RHYTHM_COLUMNS, *_JSON, "disclose")


def _stored(name: str, value: Any) -> Any:
    if name in _JSON:
        return json.dumps(value)
    return int(value) if name == "disclose" else value


def create_category(label: str, **fields: Any) -> dict[str, Any]:
    """Add a category; its key is made from ``label``."""
    base = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "category"
    with _db_lock:
        conn = get_pool()
        _refuse_taken(conn, label, "")
        taken = {row[0] for row in conn.execute("SELECT key FROM categories")}
        key, n = base, 2
        while key in taken:
            key, n = f"{base}-{n}", n + 1
        values = {"label": label, **{k: fields[k] for k in _FIELDS if k in fields}}
        names = ", ".join(values)
        conn.execute(
            f"INSERT INTO categories (key, position, {names}) VALUES "
            f"(?, (SELECT COALESCE(MAX(position), 0) + 1 FROM categories), "
            f"{', '.join('?' for _ in values)})",
            (key, *(_stored(k, v) for k, v in values.items())),
        )
        _event(conn, "category.saved", category=key, fields=sorted(values))
        conn.commit()
    found = get_category(key)
    assert found is not None
    return found


def update_category(key: str, **fields: Any) -> dict[str, Any] | None:
    """Change the given fields; followers get the new rhythm at once.

    Approvals, drafts and history stay. Returns the category, or ``None`` when
    the key is unknown.
    """
    values = {name: fields[name] for name in _FIELDS if name in fields}
    with _db_lock:
        conn = get_pool()
        if not conn.execute(
            "SELECT 1 FROM categories WHERE key = ?", (key,)
        ).fetchone():
            return None
        if values:
            if "label" in values:
                _refuse_taken(conn, values["label"], key)
            conn.execute(
                f"UPDATE categories SET {', '.join(f'{n} = ?' for n in values)} "
                "WHERE key = ?",
                (*(_stored(n, v) for n, v in values.items()), key),
            )
            _follow(conn, "type = ?", (key,))
            _event(conn, "category.saved", category=key, fields=sorted(values))
            conn.commit()
    return get_category(key)


def delete_category(key: str) -> bool:
    """Delete a category no idea uses (archived ones count); ``False`` if unknown."""
    with _db_lock:
        conn = get_pool()
        if not conn.execute(
            "SELECT 1 FROM categories WHERE key = ?", (key,)
        ).fetchone():
            return False
        used = conn.execute(
            "SELECT COUNT(*) FROM ideas WHERE type = ?", (key,)
        ).fetchone()[0]
        if key in BUILT_IN:
            raise CategoryInUse("a built-in category stays")
        if used:
            raise CategoryInUse(f"{used} idea(s) use this category; move them first")
        conn.execute("DELETE FROM categories WHERE key = ?", (key,))
        conn.commit()
    return True


def category_discloses(key: str) -> bool | None:
    """Whether the category's posts carry ``#ad``; ``None`` when it is unknown."""
    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT disclose FROM categories WHERE key = ?", (key,))
            .fetchone()
        )
    return None if row is None else bool(row["disclose"])
