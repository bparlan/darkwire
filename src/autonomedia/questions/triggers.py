"""Which question to ask, and whether one is due now: pure rules (M41S2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from autonomedia.core.database import ANSWERED, SKIPPED
from autonomedia.core.timeutil import parse_utc
from autonomedia.questions import templates

NOTE, GAP, OPINION = "note", "gap", "opinion"
#: What a question is about; ``questions.subject_type``.
A_NOTE, A_CAMPAIGN, A_QUESTION = "note", "campaign", "question"

NOTE_MIN_AGE = timedelta(days=1)
NOTE_MAX_AGE = timedelta(days=7)
#: A campaign without a new idea for this long is asked about.
GAP_AFTER = timedelta(days=30)
#: The same subject is not asked about again for this long.
REST = timedelta(days=30)
#: This many decided questions skipped in a row make it one a week.
SKIPS_TO_SLOW = 3
SLOW_DAYS = 7

Subject = tuple[str, str]


@dataclass(frozen=True)
class Candidate:
    """A question that could be asked."""

    kind: str
    subject: Subject
    text: str
    language: str


@dataclass(frozen=True)
class Facts:
    """What the choice depends on, already read."""

    now: datetime  # in the operator's timezone
    language: str
    notes: Sequence[Mapping[str, Any]] = ()  # the open ones
    campaigns: Sequence[Mapping[str, Any]] = ()  # the quiet ones, longest first
    opinions: Sequence[str] = ()
    #: When each subject was last asked about.
    asked: Mapping[Subject, datetime] = field(default_factory=dict)


def subject_of_opinion(text: str) -> Subject:
    """The same question in other spacing or case is the same subject."""
    return A_QUESTION, " ".join(text.casefold().split())


def shown_at(row: Mapping[str, Any]) -> datetime | None:
    """When a question came up last: asked, or back after *later*."""
    return parse_utc(row["later_until"]) or parse_utc(row["asked_at"])


def pick(facts: Facts) -> Candidate | None:
    """The first question that fits: a note, a quiet campaign, an opinion."""

    def rested(subject: Subject) -> bool:
        last = facts.asked.get(subject)
        return last is None or facts.now - last >= REST

    aged = []
    for note in facts.notes:
        written = parse_utc(note["created_at"])
        if written is None or note["question_id"] is not None:
            continue
        if NOTE_MIN_AGE <= facts.now - written < NOTE_MAX_AGE and rested(
            (A_NOTE, note["id"])
        ):
            aged.append((written, note))
    if aged:
        written, note = min(aged, key=lambda pair: pair[0])
        language = templates.language_of(note["text"], facts.language)
        day = written.astimezone(facts.now.tzinfo).date()
        return Candidate(
            NOTE, (A_NOTE, note["id"]), templates.about_note(day, language), language
        )
    for campaign in facts.campaigns:
        if rested((A_CAMPAIGN, campaign["id"])):
            return Candidate(
                GAP,
                (A_CAMPAIGN, campaign["id"]),
                templates.about_campaign(campaign["name"], facts.language),
                facts.language,
            )
    waiting = [text for text in facts.opinions if rested(subject_of_opinion(text))]
    if not waiting:
        return None
    # Never asked first, in list order; then the one asked longest ago.
    text = min(
        waiting,
        key=lambda item: (
            last.timestamp()
            if (last := facts.asked.get(subject_of_opinion(item)))
            else 0.0
        ),
    )
    language = templates.language_of(text, facts.language)
    return Candidate(OPINION, subject_of_opinion(text), text, language)


def due(rows: Sequence[Mapping[str, Any]], now: datetime, hour: int) -> bool:
    """Whether a new question may be asked at the local time ``now``.

    Args:
        rows: every question so far.
        now: the time in the operator's timezone.
        hour: the hour of the day asking starts.
    """
    if now.hour < hour:
        return False
    shown = [at for row in rows if (at := shown_at(row))]
    if not shown:
        return True
    days = (now.date() - max(shown).astimezone(now.tzinfo).date()).days
    return days >= (SLOW_DAYS if slowed(rows) else 1)


def slowed(rows: Sequence[Mapping[str, Any]]) -> bool:
    """The last decided questions were all skipped; expired ones do not count."""
    decided = sorted(
        (row for row in rows if row["status"] in (ANSWERED, SKIPPED)),
        key=lambda row: str(row["closed_at"]),
        reverse=True,
    )[:SKIPS_TO_SLOW]
    return len(decided) == SKIPS_TO_SLOW and all(
        row["status"] == SKIPPED for row in decided
    )


def next_time(now: datetime, hour: int) -> datetime:
    """The next time the clock shows ``hour``, after the local time ``now``."""
    at = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return at if at > now else at + timedelta(days=1)


__all__ = [
    "A_CAMPAIGN",
    "A_NOTE",
    "A_QUESTION",
    "GAP",
    "GAP_AFTER",
    "NOTE",
    "OPINION",
    "Candidate",
    "Facts",
    "Subject",
    "due",
    "next_time",
    "pick",
    "shown_at",
    "slowed",
    "subject_of_opinion",
]
