"""Which question to ask, and whether one is due now: pure rules (M41S2)."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from autonomedia.content.brand_usage import MENTION
from autonomedia.content.language import language_of
from autonomedia.core.config import PLATFORM_META
from autonomedia.core.database import ANSWERED, SKIPPED
from autonomedia.core.timeutil import parse_utc
from autonomedia.questions import templates

NOTE, GAP, OPINION = "note", "gap", "opinion"
REPLY, REACTION, FOLLOW_UP = "reply", "reaction", "follow_up"
#: What a question is about; ``questions.subject_type``.
A_NOTE, A_CAMPAIGN, A_QUESTION, A_POST = "note", "campaign", "question", "post"

NOTE_MIN_AGE = timedelta(days=1)
NOTE_MAX_AGE = timedelta(days=7)
#: A campaign without a new idea for this long is asked about.
GAP_AFTER = timedelta(days=30)
#: The same subject is not asked about again for this long.
REST = timedelta(days=30)
#: This many decided questions skipped in a row make it one a week.
SKIPS_TO_SLOW = 3
SLOW_DAYS = 7

#: A post this old or younger is asked about, and what it is compared with.
REACTION_DAYS = 7
USUAL_DAYS = 90
#: "Far better than usual": this many reactions, this many times the median of
#: the platform's other posts, and at least this many of those measured.
REACTIONS_MIN = 5
TIMES_USUAL = 3
USUAL_MIN_POSTS = 5
#: A reply of this many words is worth an answer to everyone.
THOUGHTFUL_WORDS = 20
#: An answer of fewer words gets one more question.
SHORT_ANSWER_WORDS = 25

_LINKS = re.compile(r"https?://\S+")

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
    #: ``engagement.store.posts_with_metrics``, plus ``reactions`` (None: unread).
    posts: Sequence[Mapping[str, Any]] = ()
    #: Replies to those posts, oldest first.
    replies: Sequence[Mapping[str, Any]] = ()
    #: When each subject was last asked about.
    asked: Mapping[Subject, datetime] = field(default_factory=dict)


def subject_of_opinion(text: str) -> Subject:
    """The same question in other spacing or case is the same subject."""
    return A_QUESTION, " ".join(text.casefold().split())


def shown_at(row: Mapping[str, Any]) -> datetime | None:
    """When a question came up last: asked, or back after *later*."""
    return parse_utc(row["later_until"]) or parse_utc(row["asked_at"])


def thoughtful(text: str) -> bool:
    """A reply with something to say: long without its links and handles."""
    return len(MENTION.sub(" ", _LINKS.sub(" ", text)).split()) >= THOUGHTFUL_WORDS


def follow_up_fits(row: Mapping[str, Any], answer: str) -> bool:
    """One more question after a short answer, never after a follow-up's own."""
    return row["parent_id"] is None and len(answer.split()) < SHORT_ANSWER_WORDS


def _stands_out(post: Mapping[str, Any], posts: Sequence[Mapping[str, Any]]) -> bool:
    usual = [
        other["reactions"]
        for other in posts
        if other["platform"] == post["platform"]
        and other["history_id"] != post["history_id"]
        and other["reactions"] is not None
    ]
    return (
        post["reactions"] is not None
        and len(usual) >= USUAL_MIN_POSTS
        and post["reactions"] >= max(REACTIONS_MIN, TIMES_USUAL * median(usual))
    )


def _about_a_post(facts: Facts, rested: Callable[[Subject], bool]) -> Candidate | None:
    """A post someone answered at length, else one that did far better than usual."""
    recent = [
        post
        for post in facts.posts
        if post["text"]
        and (at := parse_utc(post["posted_at"])) is not None
        and facts.now - at < timedelta(days=REACTION_DAYS)
        and rested((A_POST, str(post["history_id"])))
    ]
    answered = {row["history_id"] for row in facts.replies if thoughtful(row["text"])}
    replied = [post for post in recent if post["history_id"] in answered]
    loud = [post for post in recent if _stands_out(post, facts.posts)]
    if not replied and not loud:
        return None
    post = replied[0] if replied else max(loud, key=lambda row: row["reactions"])
    language = language_of(post["text"], facts.language)
    subject = (A_POST, str(post["history_id"]))
    if replied:
        return Candidate(REPLY, subject, templates.about_reply(language), language)
    name = PLATFORM_META[post["platform"]].label
    text = templates.about_reaction(name, language)
    return Candidate(REACTION, subject, text, language)


def pick(facts: Facts) -> Candidate | None:
    """The first question that fits: a post, a note, a quiet campaign, an opinion."""

    def rested(subject: Subject) -> bool:
        last = facts.asked.get(subject)
        return last is None or facts.now - last >= REST

    if found := _about_a_post(facts, rested):
        return found
    aged = []
    for note in facts.notes:
        written = parse_utc(note["created_at"])
        if written is None or note["question_id"] is not None:
            continue
        if not note["text"].strip():  # someone else's words: nothing to ask about
            continue
        if NOTE_MIN_AGE <= facts.now - written < NOTE_MAX_AGE and rested(
            (A_NOTE, note["id"])
        ):
            aged.append((written, note))
    if aged:
        written, note = min(aged, key=lambda pair: pair[0])
        language = language_of(note["text"], facts.language)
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
    language = language_of(text, facts.language)
    return Candidate(OPINION, subject_of_opinion(text), text, language)


def due(rows: Sequence[Mapping[str, Any]], now: datetime, hour: int) -> bool:
    """Whether a new question may be asked at the local time ``now``.

    Args:
        rows: every question so far; follow-ups do not count.
        now: the time in the operator's timezone.
        hour: the hour of the day asking starts.
    """
    if now.hour < hour:
        return False
    shown = [at for row in rows if not row["parent_id"] and (at := shown_at(row))]
    if not shown:
        return True
    days = (now.date() - max(shown).astimezone(now.tzinfo).date()).days
    return days >= (SLOW_DAYS if slowed(rows) else 1)


def slowed(rows: Sequence[Mapping[str, Any]]) -> bool:
    """The last decided questions were all skipped; expired ones do not count."""
    decided = sorted(
        (
            row
            for row in rows
            if row["status"] in (ANSWERED, SKIPPED) and not row["parent_id"]
        ),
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
    "A_POST",
    "A_QUESTION",
    "FOLLOW_UP",
    "GAP",
    "GAP_AFTER",
    "NOTE",
    "OPINION",
    "REACTION",
    "REPLY",
    "USUAL_DAYS",
    "Candidate",
    "Facts",
    "Subject",
    "due",
    "follow_up_fits",
    "next_time",
    "pick",
    "shown_at",
    "slowed",
    "subject_of_opinion",
    "thoughtful",
]
