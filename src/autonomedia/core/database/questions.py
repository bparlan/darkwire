"""Questions Darkwire asked the operator, and what became of them (M41S2).

At most one question is open. An answer is a note with ``question_id``, stored
in one step with closing the question. Nothing here logs a question's or an
answer's words or puts them in an event.
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.notes import DROPPED, USED, find_note, insert_note
from autonomedia.core.database.schema import SQLITE_TIMESTAMP_FORMAT, _sqlite_now
from autonomedia.core.events import insert as _event

ASKED, ANSWERED, SKIPPED, EXPIRED = "open", "answered", "skipped", "expired"


class QuestionRefused(ValueError):
    """The question's state does not allow this."""


class UnknownQuestion(LookupError):
    """There is no such question."""


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime(SQLITE_TIMESTAMP_FORMAT)


def _find(conn: sqlite3.Connection, question_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM questions WHERE id = ?", (question_id,)
    ).fetchone()
    if row is None:
        raise UnknownQuestion(f"no question {question_id}")
    return dict(row)


def _open(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM questions WHERE status = ?", (ASKED,)).fetchone()
    return dict(row) if row else None


def _require(row: dict[str, Any], *states: str) -> None:
    if row["status"] not in states:
        raise QuestionRefused(f"this question is already {row['status']}")


def _close(conn: sqlite3.Connection, row: dict[str, Any], status: str) -> None:
    conn.execute(
        "UPDATE questions SET status = ?, closed_at = ? WHERE id = ?",
        (status, _sqlite_now(), row["id"]),
    )
    _event(conn, f"question.{status}", question_id=row["id"], trigger=row["kind"])


def ask_question(
    kind: str,
    subject_type: str,
    subject_id: str,
    text: str,
    language: str,
    now: datetime,
) -> dict[str, Any] | None:
    """Ask one question; ``None`` when another is still open."""
    question_id = str(uuid.uuid4())
    with _db_lock:
        conn = get_pool()
        if _open(conn):
            return None
        conn.execute(
            "INSERT INTO questions (id, kind, subject_type, subject_id, text, "
            "language, status, asked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                question_id,
                kind,
                subject_type,
                subject_id,
                text,
                language,
                ASKED,
                _stamp(now),
            ),
        )
        _event(conn, "question.asked", question_id=question_id, trigger=kind)
        conn.commit()
        return _find(conn, question_id)


def open_question() -> dict[str, Any] | None:
    """The open question, also while it is put off."""
    with _db_lock:
        return _open(get_pool())


def get_question(question_id: str) -> dict[str, Any]:
    """One question; raises ``UnknownQuestion``."""
    with _db_lock:
        return _find(get_pool(), question_id)


def questions_asked() -> list[dict[str, Any]]:
    """Every question without its words, newest first."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT subject_type, subject_id, status, asked_at, later_until, "
                "closed_at FROM questions ORDER BY asked_at DESC, rowid DESC"
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def quiet_campaigns(before: datetime) -> list[dict[str, Any]]:
    """Campaigns of several ideas with none added since ``before``, longest first.

    One whose ideas are all paused rests on purpose and is left out.
    """
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT c.id, c.name, MAX(datetime(i.created_at)) AS last_idea_at "
                "FROM ideas i JOIN campaigns c ON c.id = i.campaign_id "
                "WHERE i.archived_at IS NULL GROUP BY c.id "
                "HAVING COUNT(*) > 1 AND SUM(i.paused_at IS NULL) > 0 "
                "AND last_idea_at <= ? ORDER BY last_idea_at, c.id",
                (_stamp(before),),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def campaign_of_note(note_id: str) -> str | None:
    """The campaign a note answers a question about, if any."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT q.subject_id FROM notes n JOIN questions q "
                "ON q.id = n.question_id "
                "WHERE n.id = ? AND q.subject_type = 'campaign'",
                (note_id,),
            )
            .fetchone()
        )
    return str(row[0]) if row else None


def answer_question(
    question_id: str, text: str, source: str = "dashboard"
) -> dict[str, Any]:
    """Keep the answer as a note and close the question; returns the note.

    An expired question can still be answered: the operator may have been typing.

    Raises:
        BadNote: the answer is empty or too long.
        QuestionRefused: it is answered or skipped.
        UnknownQuestion: there is no such question.
    """
    with _db_lock:
        conn = get_pool()
        row = _find(conn, question_id)
        _require(row, ASKED, EXPIRED)
        note_id = insert_note(conn, text, source, question_id)
        _close(conn, row, ANSWERED)
        conn.commit()
        return find_note(conn, note_id)


def skip_question(question_id: str) -> dict[str, Any]:
    """Close the open question without an answer."""
    return _end(question_id, SKIPPED)


def expire_question(question_id: str) -> dict[str, Any]:
    """Close an open question nobody decided on."""
    return _end(question_id, EXPIRED)


def _end(question_id: str, status: str) -> dict[str, Any]:
    with _db_lock:
        conn = get_pool()
        row = _find(conn, question_id)
        _require(row, ASKED)
        _close(conn, row, status)
        conn.commit()
        return _find(conn, question_id)


def postpone_question(question_id: str, until: datetime) -> dict[str, Any]:
    """Keep the open question out of sight until ``until``."""
    with _db_lock:
        conn = get_pool()
        row = _find(conn, question_id)
        _require(row, ASKED)
        conn.execute(
            "UPDATE questions SET later_until = ? WHERE id = ?",
            (_stamp(until), question_id),
        )
        _event(conn, "question.postponed", question_id=question_id, trigger=row["kind"])
        conn.commit()
        return _find(conn, question_id)


def reopen_question(question_id: str) -> dict[str, Any]:
    """Undo an answer, a skip or a *later*; the answer's note is dropped.

    Raises:
        QuestionRefused: it expired, its answer is already an idea, or another
            question is open.
        UnknownQuestion: there is no such question.
    """
    with _db_lock:
        conn = get_pool()
        row = _find(conn, question_id)
        _require(row, ASKED, ANSWERED, SKIPPED)
        if row["status"] != ASKED and _open(conn):
            raise QuestionRefused("another question is open")
        answers = conn.execute(
            "SELECT id FROM notes WHERE question_id = ? AND dropped_at IS NULL",
            (question_id,),
        ).fetchall()
        for (note_id,) in answers:
            if find_note(conn, note_id)["state"] == USED:
                raise QuestionRefused("the answer is already an idea")
        for (note_id,) in answers:
            conn.execute(
                "UPDATE notes SET dropped_at = ? WHERE id = ?", (_sqlite_now(), note_id)
            )
            _event(conn, f"note.{DROPPED}", note_id=note_id)
        conn.execute(
            "UPDATE questions SET status = ?, closed_at = NULL, later_until = NULL "
            "WHERE id = ?",
            (ASKED, question_id),
        )
        _event(conn, "question.reopened", question_id=question_id, trigger=row["kind"])
        conn.commit()
        return _find(conn, question_id)


__all__ = [
    "ANSWERED",
    "ASKED",
    "EXPIRED",
    "SKIPPED",
    "QuestionRefused",
    "UnknownQuestion",
    "answer_question",
    "ask_question",
    "campaign_of_note",
    "expire_question",
    "get_question",
    "open_question",
    "postpone_question",
    "questions_asked",
    "quiet_campaigns",
    "reopen_question",
    "skip_question",
]
