"""Ask the day's question, and show the open one (M41S2).

The worker plans the job every cycle; it is queued only when a question is due
and one fits. The operator's page reads :func:`current`.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.core import jobs
from autonomedia.core.config import settings
from autonomedia.core.database import (
    QuestionRefused,
    UnknownNote,
    ask_question,
    expire_question,
    get_note,
    list_notes,
    open_question,
    postpone_question,
    questions_asked,
    quiet_campaigns,
)
from autonomedia.core.timeutil import local_zone, parse_utc
from autonomedia.questions import templates, triggers

JOB_KIND = "question"
#: An open question nobody decides on goes away after this long.
OPEN_FOR = timedelta(days=3)


def _local(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(local_zone())


def _subject(row: dict[str, Any]) -> dict[str, Any] | None:
    """What an open question is about; ``None`` when it no longer fits."""
    kind, key = row["subject_type"], row["subject_id"]
    if kind == triggers.A_NOTE:
        try:
            note = get_note(key)
        except UnknownNote:
            return None
        if note["state"] != "open":
            return None
        return {"note": {"id": key, "text": note["text"]}}
    if kind == triggers.A_CAMPAIGN:
        asked = parse_utc(row["asked_at"]) or datetime.now(UTC)
        quiet = quiet_campaigns(asked - triggers.GAP_AFTER)
        found = next((item for item in quiet if item["id"] == key), None)
        return found and {"campaign": {"id": key, "name": found["name"]}}
    return {}


def _ran_out(row: dict[str, Any], now: datetime) -> bool:
    shown = triggers.shown_at(row)
    return shown is not None and now - shown >= OPEN_FOR


def current(now: datetime | None = None) -> dict[str, Any] | None:
    """The question to show, with what it is about; ``None`` when there is none."""
    local = _local(now)
    row = open_question() if settings.questions_enabled else None
    if row is None or _ran_out(row, local):
        return None
    back = parse_utc(row["later_until"])
    if back is not None and back > local:
        return None
    about = _subject(row)
    if about is None:
        return None
    return {
        "id": row["id"],
        "trigger": row["kind"],
        "text": row["text"],
        "language": row["language"],
        "note": None,
        "campaign": None,
        **about,
    }


def later(question_id: str, now: datetime | None = None) -> dict[str, Any]:
    """Hide the open question until asking starts again."""
    until = triggers.next_time(_local(now), settings.question_hour)
    return postpone_question(question_id, until)


def candidate(now: datetime | None = None) -> triggers.Candidate | None:
    """The question to ask now, or ``None``: too early, one is open, none fits."""
    local = _local(now)
    if not settings.questions_enabled or open_question():
        return None
    rows = questions_asked()
    if not triggers.due(rows, local, settings.question_hour):
        return None
    language = settings.question_language
    asked: dict[triggers.Subject, datetime] = {}
    for row in rows:  # newest first
        if at := parse_utc(row["asked_at"]):
            asked.setdefault((row["subject_type"], row["subject_id"]), at)
    return triggers.pick(
        triggers.Facts(
            now=local,
            language=language,
            notes=list_notes()["notes"],
            campaigns=quiet_campaigns(local - triggers.GAP_AFTER),
            opinions=settings.question_opinions or templates.OPINIONS[language],
            asked=asked,
        )
    )


def ask(now: datetime | None = None) -> dict[str, Any] | None:
    """Ask the question that fits now; ``None`` when there is none to ask."""
    found = candidate(now)
    if found is None:
        return None
    return ask_question(
        found.kind, *found.subject, found.text, found.language, _local(now)
    )


def plan(now: datetime | None = None) -> dict[str, Any]:
    """Close a question that ran out, then queue the day's one when it is due."""
    local = _local(now)
    if not settings.questions_enabled:
        return {"queued": 0}
    row = open_question()
    if row is not None and (_ran_out(row, local) or _subject(row) is None):
        with suppress(QuestionRefused):  # the operator was faster
            expire_question(row["id"])
    key = local.date().isoformat()
    if candidate(local) is None or key in jobs.failed_since(
        JOB_KIND, local - timedelta(days=1)
    ):
        return {"queued": 0}
    return {"queued": int(jobs.enqueue(JOB_KIND, key, {}) is not None)}


def ready() -> bool:
    return True


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Ask the day's question."""
    row = await asyncio.to_thread(ask)
    return {"question_id": row["id"] if row else None}


__all__ = [
    "JOB_KIND",
    "OPEN_FOR",
    "ask",
    "candidate",
    "current",
    "handle",
    "later",
    "plan",
    "ready",
]
