"""Notes: thoughts kept as typed until they become an idea (M41S1).

A note is private: nothing here logs its text or puts it in an event. Its
state is worked out from its ideas and articles, never stored, so undoing a new
one (which archives it) opens its note again by itself.

``text`` holds the operator's own words, ``theirs`` other people's (M45S1): only
own words can become an idea or an article.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from collections import Counter
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.schema import MAX_PAGE_SIZE, _sqlite_now
from autonomedia.core.events import insert as _event
from autonomedia.core.status import ATTEMPTING, NEEDS_REVIEW, POSTED, PUBLISHED

NOTE_MAX_CHARS = 10_000
TAG_MAX_CHARS = 30
TAGS_MAX = 10
#: Where a note was written.
NOTE_SOURCES = ("dashboard", "cli", "telegram")
MINE, THEIRS = "mine", "theirs"
OPEN, USED, DROPPED = "open", "used", "dropped"
NOTE_STATES = (OPEN, USED, DROPPED)

#: Attempts whose text went out, or may have: that note's words are public.
_OUT = f"'{POSTED}', '{PUBLISHED}', '{ATTEMPTING}', '{NEEDS_REVIEW}'"
#: The newest idea that uses the note ``n``: a live one, or one that went out.
_IDEA = f"""
    (SELECT i.id FROM ideas i WHERE i.source_note_id = n.id
     AND (i.archived_at IS NULL OR EXISTS (
         SELECT 1 FROM post_history p
         WHERE p.idea_id = i.id AND p.status IN ({_OUT})))
     ORDER BY i.archived_at IS NULL DESC, i.created_at DESC, i.rowid DESC LIMIT 1)
"""
#: The newest live article made from the note ``n`` (M43S1).
_ARTICLE = """
    (SELECT a.id FROM articles a WHERE a.source_note_id = n.id
     AND a.archived_at IS NULL ORDER BY a.created_at DESC, a.rowid DESC LIMIT 1)
"""
_NOTES = f"""
    SELECT x.*, (SELECT topic FROM ideas WHERE id = x.idea_id) AS idea_topic,
           (SELECT title FROM article_versions WHERE article_id = x.article_id
            ORDER BY number DESC LIMIT 1) AS article_title,
           CASE WHEN COALESCE(x.idea_id, x.article_id) IS NOT NULL THEN '{USED}'
                WHEN x.dropped_at IS NOT NULL THEN '{DROPPED}'
                ELSE '{OPEN}' END AS state,
           (SELECT text FROM questions WHERE id = x.question_id) AS question,
           (SELECT json_group_array(tag) FROM note_tags WHERE note_id = x.id) AS tags
    FROM (SELECT n.rowid AS position, n.*, {_IDEA} AS idea_id,
          {_ARTICLE} AS article_id FROM notes n) x
"""


class BadNote(ValueError):
    """The text is empty or too long."""


class NoteRefused(ValueError):
    """The note's state does not allow this."""


class UnknownNote(LookupError):
    """There is no such note."""


def _checked(text: str, *, may_be_empty: bool = False) -> str:
    if not text.strip():
        if may_be_empty:
            return ""
        raise BadNote("the note is empty")
    if len(text) > NOTE_MAX_CHARS:
        raise BadNote(f"a note has at most {NOTE_MAX_CHARS:,} characters")
    return text


def _public(row: sqlite3.Row) -> dict[str, Any]:
    note = {key: row[key] for key in row.keys() if key != "position"}  # noqa: SIM118
    return {**note, "tags": sorted(json.loads(note["tags"]), key=folded)}


def folded(text: str) -> str:
    """The text for comparing: no case, no accents, the Turkish i's alike."""
    plain = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    return "".join(char for char in plain if not unicodedata.combining(char))


def clean_tags(tags: list[str]) -> list[str]:
    """Tags as stored: no ``#``, single spaces, each once whatever its case.

    Raises:
        BadNote: a tag is too long, or there are too many.
    """
    kept: dict[str, str] = {}
    for raw in tags:
        tag = " ".join(re.sub(r"[#,]", " ", raw).split())
        if len(tag) > TAG_MAX_CHARS:
            raise BadNote(f"a tag has at most {TAG_MAX_CHARS} characters")
        if tag:
            kept.setdefault(folded(tag), tag)
    if len(kept) > TAGS_MAX:
        raise BadNote(f"a note has at most {TAGS_MAX} tags")
    return list(kept.values())


def _has_words(note: dict[str, Any], words: list[str]) -> bool:
    """Whether every word is somewhere in the note, its author or its tags."""
    parts = (note["text"], note["theirs"], note["theirs_by"], *note["tags"])
    text = folded("\n".join(part for part in parts if part))
    return all(word in text for word in words)


def find_note(conn: sqlite3.Connection, note_id: str) -> dict[str, Any]:
    """One note with its state; the caller holds the lock."""
    row = conn.execute(f"SELECT * FROM ({_NOTES}) WHERE id = ?", (note_id,)).fetchone()
    if row is None:
        raise UnknownNote(f"no note {note_id}")
    return _public(row)


def require_open(conn: sqlite3.Connection, note_id: str) -> None:
    """Refuse a note that is used, dropped or missing; the caller holds the lock.

    Raises:
        UnknownNote: there is no such note.
        NoteRefused: it is used or dropped.
    """
    note = find_note(conn, note_id)
    if note["state"] == USED and note["idea_id"] is None:
        raise NoteRefused(f"this note is already the article {note['article_title']!r}")
    if note["state"] == USED:
        raise NoteRefused(f"this note is already the idea {note['idea_topic']!r}")
    if note["state"] == DROPPED:
        raise NoteRefused("this note was dropped; restore it first")


def require_own_words(conn: sqlite3.Connection, note_id: str) -> None:
    """:func:`require_open`, and the operator said something of their own in it.

    Raises:
        UnknownNote: there is no such note.
        NoteRefused: it is used or dropped, or holds only someone else's words.
    """
    require_open(conn, note_id)
    if not str(find_note(conn, note_id)["text"]).strip():
        raise NoteRefused(
            "this note holds only someone else's words; add your own first"
        )


def insert_note(
    conn: sqlite3.Connection, text: str, source: str, question_id: str | None = None
) -> str:
    """Store a note, or the answer to a question; the caller commits.

    Returns:
        The new note's id.
    """
    if source not in NOTE_SOURCES:
        raise ValueError(f"unknown note source {source!r}")
    note_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO notes (id, text, source, created_at, question_id) "
        "VALUES (?, ?, ?, ?, ?)",
        (note_id, _checked(text), source, _sqlite_now(), question_id),
    )
    _event(conn, "note.added", note_id=note_id, source=source)
    return note_id


def extend_note(conn: sqlite3.Connection, note_id: str, text: str) -> int:
    """Add a paragraph to an open note; the caller commits.

    Returns:
        How long the note was before, for :func:`shorten_note`.
    """
    require_open(conn, note_id)
    before = str(find_note(conn, note_id)["text"])
    conn.execute(
        "UPDATE notes SET text = ? WHERE id = ?",
        (_checked(f"{before}\n\n{_checked(text)}"), note_id),
    )
    return len(before)


def shorten_note(conn: sqlite3.Connection, note_id: str, chars: int, at: str) -> None:
    """Take off what was added at ``at``; the caller commits.

    Raises:
        NoteRefused: the note is used or dropped, or was edited since.
    """
    require_open(conn, note_id)
    note = find_note(conn, note_id)
    if note["edited_at"] is not None and str(note["edited_at"]) >= at:
        raise NoteRefused("the note has been changed since")
    conn.execute(
        "UPDATE notes SET text = ? WHERE id = ?", (note["text"][:chars], note_id)
    )


def add_note(text: str, source: str = "dashboard") -> dict[str, Any]:
    """Keep a note exactly as typed."""
    with _db_lock:
        conn = get_pool()
        note_id = insert_note(conn, text, source)
        conn.commit()
        return find_note(conn, note_id)


def get_note(note_id: str) -> dict[str, Any]:
    """One note with its state and the idea that uses it; raises ``UnknownNote``."""
    with _db_lock:
        return find_note(get_pool(), note_id)


def list_notes(
    state: str = OPEN, limit: int = MAX_PAGE_SIZE, *, q: str = "", tag: str = ""
) -> dict[str, Any]:
    """The notes in one state, newest first, and how many each state has.

    ``q`` keeps the notes that hold every one of its words and ``tag`` those with
    that tag; the counts follow both. ``tags`` names every tag in use with its
    number of notes, whatever is searched for.
    """
    if state not in NOTE_STATES:
        raise ValueError(f"unknown note state {state!r}")
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                f"SELECT * FROM ({_NOTES}) ORDER BY created_at DESC, position DESC"
            )
            .fetchall()
        )
    notes = [_public(row) for row in rows]
    used = Counter(name for note in notes for name in note["tags"])
    words, wanted = folded(q).split(), folded(tag.strip())
    found = [
        note
        for note in notes
        if _has_words(note, words)
        and (not wanted or wanted in map(folded, note["tags"]))
    ]
    counts = Counter(note["state"] for note in found)
    return {
        "notes": [note for note in found if note["state"] == state][:limit],
        "counts": {name: counts[name] for name in NOTE_STATES},
        "tags": [
            {"tag": name, "notes": used[name]} for name in sorted(used, key=folded)
        ],
    }


def set_tags(note_id: str, tags: list[str]) -> dict[str, Any]:
    """Give a note exactly these tags, whatever its state.

    A tag already in use elsewhere keeps its spelling: *Dune* and *dune* are one.
    """
    wanted = clean_tags(tags)
    with _db_lock:
        conn = get_pool()
        find_note(conn, note_id)
        conn.execute("DELETE FROM note_tags WHERE note_id = ?", (note_id,))
        known = {
            folded(row[0]): row[0]
            for row in conn.execute("SELECT DISTINCT tag FROM note_tags")
        }
        conn.executemany(
            "INSERT INTO note_tags (note_id, tag) VALUES (?, ?)",
            [(note_id, known.get(folded(tag), tag)) for tag in wanted],
        )
        conn.commit()
        return find_note(conn, note_id)


def edit_note(note_id: str, text: str) -> dict[str, Any]:
    """Change an open note; the words of a used one stay as they were."""
    with _db_lock:
        conn = get_pool()
        require_open(conn, note_id)
        conn.execute(
            "UPDATE notes SET text = ?, edited_at = ? WHERE id = ?",
            (
                _checked(text, may_be_empty=bool(find_note(conn, note_id)["theirs"])),
                _sqlite_now(),
                note_id,
            ),
        )
        conn.commit()
        return find_note(conn, note_id)


def set_whose(note_id: str, whose: str) -> dict[str, Any]:
    """Say whose words an open note holds: ``mine`` or ``theirs``.

    ``theirs`` puts the text apart; ``mine`` puts it before what the operator
    added since.
    """
    if whose not in (MINE, THEIRS):
        raise ValueError(f"unknown {whose!r}")
    with _db_lock:
        conn = get_pool()
        require_open(conn, note_id)
        note = find_note(conn, note_id)
        text, theirs = str(note["text"]), note["theirs"]
        by, link = note["theirs_by"], note["theirs_link"]
        if whose == MINE and theirs is not None:
            text = _checked("\n\n".join(part for part in (theirs, text) if part))
            theirs = by = link = None
        elif whose == THEIRS and theirs is None:
            text, theirs = "", text
        conn.execute(
            "UPDATE notes SET text = ?, theirs = ?, theirs_by = ?, theirs_link = ?, "
            "whose_open = 0 WHERE id = ?",
            (text, theirs, by, link, note_id),
        )
        conn.commit()
        return find_note(conn, note_id)


def drop_note(note_id: str) -> dict[str, Any]:
    """Put an open note away; :func:`restore_note` takes that back."""
    with _db_lock:
        conn = get_pool()
        require_open(conn, note_id)
        conn.execute(
            "UPDATE notes SET dropped_at = ? WHERE id = ?", (_sqlite_now(), note_id)
        )
        _event(conn, "note.dropped", note_id=note_id)
        conn.commit()
        return find_note(conn, note_id)


def restore_note(note_id: str) -> dict[str, Any]:
    """Open a dropped note again; any other note stays as it is."""
    with _db_lock:
        conn = get_pool()
        if find_note(conn, note_id)["dropped_at"] is not None:
            conn.execute("UPDATE notes SET dropped_at = NULL WHERE id = ?", (note_id,))
            _event(conn, "note.restored", note_id=note_id)
            conn.commit()
        return find_note(conn, note_id)


def delete_note(note_id: str) -> None:
    """Delete a dropped note for good; older backups keep it until they expire."""
    with _db_lock:
        conn = get_pool()
        if find_note(conn, note_id)["state"] != DROPPED:
            raise NoteRefused("only a dropped note can be deleted")
        for table in ("ideas", "articles"):
            conn.execute(
                f"UPDATE {table} SET source_note_id = NULL WHERE source_note_id = ?",
                (note_id,),
            )
        for table in ("note_messages", "note_tags"):
            conn.execute(f"DELETE FROM {table} WHERE note_id = ?", (note_id,))
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        _event(conn, "note.deleted", note_id=note_id)
        conn.commit()


__all__ = [
    "MINE",
    "NOTE_MAX_CHARS",
    "NOTE_STATES",
    "TAGS_MAX",
    "TAG_MAX_CHARS",
    "THEIRS",
    "BadNote",
    "NoteRefused",
    "UnknownNote",
    "add_note",
    "clean_tags",
    "delete_note",
    "drop_note",
    "edit_note",
    "extend_note",
    "find_note",
    "get_note",
    "insert_note",
    "list_notes",
    "require_open",
    "require_own_words",
    "restore_note",
    "set_tags",
    "set_whose",
    "shorten_note",
]
