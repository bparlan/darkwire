"""The messages a note came from: kept once, added to, corrected (M45S1).

A message has a ``ref`` that names it for good, such as ``telegram:12:345``. Its
words are stored beside the note, so a corrected message changes exactly its own
part. No event or log holds any words.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.notes import (
    NOTE_MAX_CHARS,
    BadNote,
    NoteRefused,
    UnknownNote,
    find_note,
    insert_note,
    require_open,
)

#: How a message goes on: the operator's answer to a note, the rest of a text that
#: was cut in two, or the next message of the same author.
ANSWER, CUT, NEXT = "answer", "cut", "next"
_SENTENCE_ENDS = (".", "!", "?", "…", ":", '"', "”", "»", ")", "\n")


@dataclass(frozen=True)
class Message:
    """One message as it came: its words, and whose they are."""

    ref: str
    words: str
    source: str
    theirs: bool = False
    by: str | None = None
    link: str | None = None
    #: Nobody said yet whose words these are.
    ask: bool = False


def _note_of(conn: sqlite3.Connection, ref: str) -> str | None:
    row = conn.execute(
        "SELECT note_id FROM note_messages WHERE ref = ?", (ref,)
    ).fetchone()
    return None if row is None else str(row[0])


def _remember(
    conn: sqlite3.Connection, ref: str, note_id: str, words: str | None
) -> None:
    conn.execute(
        "INSERT INTO note_messages (ref, note_id, words) VALUES (?, ?, ?)",
        (ref, note_id, words),
    )


def note_of_message(ref: str) -> str | None:
    """The id of the note a message belongs to, or ``None``."""
    with _db_lock:
        return _note_of(get_pool(), ref)


def link_message(ref: str, note_id: str) -> None:
    """Remember a message *about* a note, so that an answer to it finds the note."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "INSERT INTO note_messages (ref, note_id) VALUES (?, ?) ON CONFLICT (ref) "
            "DO UPDATE SET note_id = excluded.note_id WHERE words IS NULL",
            (ref, note_id),
        )
        conn.commit()


def remember_message(ref: str, note_id: str, words: str) -> None:
    """Remember a message whose words went into a note another way (an answer).

    It is then kept once, and a correction of it reaches the note.
    """
    with _db_lock:
        conn = get_pool()
        _remember(conn, ref, note_id, words)
        conn.commit()


def keep_message(message: Message) -> dict[str, Any] | None:
    """Make a note of a message; ``None`` when it was kept before.

    Raises:
        BadNote: it is empty or too long.
    """
    with _db_lock:
        conn = get_pool()
        if _note_of(conn, message.ref) is not None:
            return None
        # ``insert_note`` checks the words; other people's then move apart.
        note_id = insert_note(conn, message.words, message.source)
        if message.theirs or message.ask:
            conn.execute(
                "UPDATE notes SET text = '', theirs = ?, theirs_by = ?, "
                "theirs_link = ?, whose_open = ? WHERE id = ?",
                (message.words, message.by, message.link, message.ask, note_id),
            )
        _remember(conn, message.ref, note_id, message.words)
        conn.commit()
        return find_note(conn, note_id)


def _joined(before: str, words: str, how: str) -> str:
    """Two pieces as one text; a cut inside a sentence leaves no gap."""
    if not before:
        return words
    inside = how == CUT and not before.endswith(_SENTENCE_ENDS)
    return f"{before}{' ' if inside else chr(10) * 2}{words}"


def add_message(note_id: str, message: Message, how: str) -> dict[str, Any] | None:
    """Add a message to an open note; ``None`` when it was kept before.

    An ``ANSWER`` is the operator's own words about the note; ``CUT`` and ``NEXT``
    are more of what the note already holds.

    Raises:
        NoteRefused: the note is used or dropped.
        BadNote: the note would grow too long.
    """
    with _db_lock:
        conn = get_pool()
        if _note_of(conn, message.ref) is not None:
            return None
        require_open(conn, note_id)
        note = find_note(conn, note_id)
        own = how == ANSWER or note["theirs"] is None
        before = str(note["text"] if own else note["theirs"])
        after = _joined(before, message.words, how)
        if len(after) > NOTE_MAX_CHARS:
            raise BadNote(f"a note has at most {NOTE_MAX_CHARS:,} characters")
        column = "text" if own else "theirs"
        conn.execute(f"UPDATE notes SET {column} = ? WHERE id = ?", (after, note_id))
        _remember(conn, message.ref, note_id, message.words)
        conn.commit()
        return find_note(conn, note_id)


def part_message(ref: str) -> dict[str, Any]:
    """Take a message's own words out of its note and make them a note of their own.

    A message that is all its note holds stays as it is.

    Raises:
        UnknownNote: the message belongs to no note.
        NoteRefused: the note is used or dropped, or its words were changed since.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT m.note_id, m.words, n.source FROM note_messages m "
            "JOIN notes n ON n.id = m.note_id WHERE m.ref = ? AND m.words IS NOT NULL",
            (ref,),
        ).fetchone()
        if row is None:
            raise UnknownNote("no note has this message")
        note_id, words = str(row["note_id"]), str(row["words"])
        require_open(conn, note_id)
        note = find_note(conn, note_id)
        if note["text"] == words and note["theirs"] is None:
            return note
        if str(note["text"]).count(words) != 1:
            raise NoteRefused("the note was changed in ownwire since")
        head, tail = str(note["text"]).split(words)
        left = [part for part in (head.rstrip("\n"), tail.lstrip("\n")) if part]
        new_id = insert_note(conn, words, str(row["source"]))
        conn.execute(
            "UPDATE notes SET text = ? WHERE id = ?", ("\n\n".join(left), note_id)
        )
        conn.execute(
            "UPDATE note_messages SET note_id = ? WHERE ref = ?", (new_id, ref)
        )
        conn.commit()
        return find_note(conn, new_id)


def correct_message(ref: str, words: str) -> dict[str, Any] | None:
    """Put a corrected message in place of the old one; ``None`` if unknown.

    Raises:
        NoteRefused: the note is used or dropped, or its words were changed since.
        BadNote: the note would be empty or too long.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT note_id, words FROM note_messages WHERE ref = ?", (ref,)
        ).fetchone()
        if row is None or row["words"] is None:
            return None
        note_id, old = str(row["note_id"]), str(row["words"])
        if not words.strip():
            raise BadNote("the message is empty now")
        require_open(conn, note_id)
        note = find_note(conn, note_id)
        for column in ("text", "theirs"):
            before = str(note[column] or "")
            if before.count(old) != 1:
                continue
            after = before.replace(old, words)
            if len(after) > NOTE_MAX_CHARS:
                raise BadNote(f"a note has at most {NOTE_MAX_CHARS:,} characters")
            conn.execute(
                f"UPDATE notes SET {column} = ? WHERE id = ?", (after, note_id)
            )
            conn.execute(
                "UPDATE note_messages SET words = ? WHERE ref = ?", (words, ref)
            )
            conn.commit()
            return find_note(conn, note_id)
        raise NoteRefused("the note was changed in ownwire since")


__all__ = [
    "ANSWER",
    "CUT",
    "NEXT",
    "Message",
    "add_message",
    "correct_message",
    "keep_message",
    "link_message",
    "note_of_message",
    "part_message",
    "remember_message",
]
