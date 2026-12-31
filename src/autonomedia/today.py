"""What needs the operator, what posts next, what went out (M37S1).

:func:`needs` turns facts that are already read into a short list of cards, in
order of effect. Alerts say every condition that holds; a card says what to do,
and one cause makes one card: twenty overdue pairs on eight platforms are
"16 ideas to review", because approving texts is what clears them all.

:func:`payload` is the Today page's read. Nothing here changes anything.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia import alerts, timeline
from autonomedia.core.config import PLATFORM_META, registry, settings
from autonomedia.core.timeutil import parse_utc

logger = logging.getLogger("autonomedia.today")

#: Posts listed under "Next posts" on the Today page.
NEXT_LIMIT = 10
#: Alerts whose cause is a missing approved text: they become the review card.
_TEXT_RULES = frozenset({"recurring_overdue", "recurring_due_unready", "runway_low"})
FIRST_POST_REASON = "first post not confirmed"
FORECAST_FAILED = "The forecast failed; see the runtime log."

#: One card: key, level, title, detail, view (the page that fixes it), action.
Card = dict[str, Any]


@dataclass(frozen=True)
class Needs:
    """The facts behind the cards; the left panel has read them all already."""

    alerts: list[dict[str, Any]] = field(default_factory=list)
    review_ideas: int = 0
    #: Platforms that post by themselves but have no approved text waiting.
    empty_platforms: list[str] = field(default_factory=list)
    unproven: int = 0
    failed: int = 0
    veto_waiting: int = 0
    first_posts: list[str] = field(default_factory=list)
    #: ``frequency.fit`` rows of platforms asked for more than they can post.
    crowded: list[dict[str, Any]] = field(default_factory=list)
    #: New ideas whose drafts could not be written (``writing.stuck``).
    unwritten: int = 0
    #: Articles whose way to the website stopped (``articles.publish``).
    stuck_articles: int = 0
    #: Nobody chose a timezone yet, so every time is UTC.
    timezone_unset: bool = False
    #: No platform is turned on, so posts can go nowhere.
    no_platform: bool = False
    suggestions: int = 0
    #: Topics whose ideas could become one campaign (``campaigns.offers``).
    offers: list[dict[str, Any]] = field(default_factory=list)
    incidents: list[dict[str, Any]] = field(default_factory=list)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _names(platforms: Iterable[str]) -> str:
    return ", ".join(
        PLATFORM_META[name].label if name in PLATFORM_META else name
        for name in platforms
    )


def _card(
    key: str, level: str, title: str, detail: str, view: str | None, action: str
) -> Card:
    return {
        "key": key,
        "level": level,
        "title": title,
        "detail": detail,
        "view": view,
        "action": action,
    }


def _stops(active: list[dict[str, Any]]) -> list[Card]:
    """Alerts that are not about missing texts; signed-out platforms are one card."""
    found: list[Card] = []
    signed_out = [row for row in active if row["rule"] == "session_expired"]
    for row in active:
        if row["rule"] in _TEXT_RULES:
            continue
        if row["rule"] != "session_expired" or len(signed_out) == 1:
            found.append(
                _card(
                    row["rule"],
                    row["level"],
                    row["title"],
                    row["detail"],
                    row["view"],
                    "Connect" if row["rule"] == "session_expired" else "Open",
                )
            )
        elif row is signed_out[0]:
            found.append(
                _card(
                    "session_expired",
                    row["level"],
                    f"{len(signed_out)} platforms are signed out",
                    _names(str(item["platform"]) for item in signed_out),
                    "platforms",
                    "Connect",
                )
            )
    return found


def _texts(facts: Needs) -> list[Card]:
    """Ideas to review; with none, the ideas that wait for a text."""
    empty = _names(facts.empty_platforms)
    if facts.review_ideas:
        return [
            _card(
                "review",
                alerts.WARNING,
                f"{_plural(facts.review_ideas, 'idea')} to review",
                f"Nothing approved for {empty}" if empty else "New texts are waiting",
                "review",
                "Review",
            )
        ]
    short = [row for row in facts.alerts if row["rule"] in _TEXT_RULES]
    ideas = {item["idea_id"] for row in short for item in row["items"]}
    if not ideas or not empty:
        return []
    needs = "needs" if len(ideas) == 1 else "need"
    return [
        _card(
            "texts",
            alerts.WARNING,
            f"{_plural(len(ideas), 'idea')} {needs} a text",
            f"Nothing approved or waiting for {empty}",
            "ideas",
            "Open",
        )
    ]


def _crowded(rows: list[dict[str, Any]]) -> Card:
    detail = "; ".join(
        f"{_names([row['platform']])}: {row['asked']:g} posts a week asked, "
        f"{row['allowed']:g} possible"
        for row in rows
    )
    who = _names([rows[0]["platform"]]) if len(rows) == 1 else f"{len(rows)} platforms"
    verb = "is" if len(rows) == 1 else "are"
    return _card(
        "fit",
        alerts.WARNING,
        f"{who} {verb} asked for more than fits",
        detail,
        "categories",
        "Make it fit",
    )


def needs(facts: Needs) -> list[Card]:
    """What the operator should do now, most effective first; pure."""
    found = _stops(facts.alerts)
    if facts.unproven:
        found.append(
            _card(
                "unproven",
                alerts.ERROR,
                f"{_plural(facts.unproven, 'post')} may already be live",
                "Look on the platform, then record the link or retry",
                "contents",
                "Check",
            )
        )
    if facts.failed:
        found.append(
            _card(
                "failed",
                alerts.ERROR,
                f"{_plural(facts.failed, 'post')} failed",
                "Retry, or edit the text",
                "contents",
                "Open",
            )
        )
    if facts.stuck_articles:
        found.append(
            _card(
                "stuck_articles",
                alerts.ERROR,
                f"{_plural(facts.stuck_articles, 'article')} stopped on the way",
                "Open it to see why, then look again or stop it",
                "articles",
                "Open",
            )
        )
    if facts.timezone_unset:
        found.append(
            _card(
                "timezone",
                alerts.WARNING,
                "Which timezone are you in?",
                "All times are UTC until you say so",
                "today",
                "Set",
            )
        )
    if facts.no_platform:
        found.append(
            _card(
                "no_platform",
                alerts.WARNING,
                "No platform is turned on",
                "Connect an account, then press Post here",
                "platforms",
                "Connect",
            )
        )
    if facts.unwritten:
        found.append(
            _card(
                "unwritten",
                alerts.WARNING,
                f"{_plural(facts.unwritten, 'new idea')} without drafts",
                "Writing them failed; press Generate drafts to try again",
                "ideas",
                "Open",
            )
        )
    found += _texts(facts)
    if facts.veto_waiting:
        found.append(
            _card(
                "veto",
                alerts.WARNING,
                f"{_plural(facts.veto_waiting, 'text')} approved automatically",
                "They post after the veto window unless you stop them",
                "review",
                "Look",
            )
        )
    if facts.first_posts:
        found.append(
            _card(
                "first_post",
                "info",
                f"First post to confirm on "
                f"{_plural(len(facts.first_posts), 'platform')}",
                _names(facts.first_posts),
                "platforms",
                "Open",
            )
        )
    if facts.crowded:
        found.append(_crowded(facts.crowded))
    if facts.offers:
        one = len(facts.offers) == 1
        found.append(
            _card(
                "campaigns",
                "info",
                f"{_plural(len(facts.offers), 'topic')} "
                f"{'has' if one else 'have'} several texts",
                "Join them and they take turns: "
                + ", ".join(str(offer["topic"]) for offer in facts.offers),
                "ideas",
                "Look",
            )
        )
    if facts.suggestions:
        found.append(
            _card(
                "suggestions",
                "info",
                f"{_plural(facts.suggestions, 'suggestion')} from your own posts",
                "Accept or dismiss",
                "suggestions",
                "Open",
            )
        )
    if facts.incidents:
        latest = facts.incidents[0]
        where = f"{_names([latest['platform']])}: " if latest.get("platform") else ""
        found.append(
            _card(
                "problems",
                "info",
                f"{_plural(len(facts.incidents), 'problem')} in 24 hours",
                f"Latest: {where}{latest['summary']}",
                "history",
                "Open",
            )
        )
    return found


def quiet_until(facts: alerts.Facts) -> str | None:
    """When the next text is wanted, for "All set until …"; ``None`` if unknown."""
    dates = [
        due - timedelta(days=alerts.DUE_SOON_DAYS)
        for pair in facts.pairs
        if pair["platform"] in facts.watched
        and (pair["idea_id"], pair["platform"]) not in facts.ready_pairs
        and (due := parse_utc(pair["due_at"])) is not None
    ]
    later = [at for at in dates if at > facts.now]
    return min(later).isoformat() if later else None


async def payload(
    now: datetime | None = None, *, fresh: bool = False
) -> dict[str, Any]:
    """The Today page: the next posts and the last day's, newest first.

    ``next`` is ``None`` with ``next_error`` when the forecast failed; what went
    out is shown all the same. ``fresh`` works the forecast out again, after a
    change the operator just made.
    """
    from autonomedia.engagement import store

    current = now or datetime.now(UTC)
    error: str | None = None
    picks: list[dict[str, Any]] | None = None
    try:
        picks = (await timeline.future(fresh=fresh))["picks"][:NEXT_LIMIT]
    except (RuntimeError, TimeoutError):
        logger.exception("forecast failed")
        error = FORECAST_FAILED
    posted = await asyncio.to_thread(store.posts_with_metrics, 1)
    return {
        "now": current.isoformat(),
        "timezone": settings.timezone,
        "mode": registry.get("scheduler_mode"),
        "publish_enabled": settings.publish_enabled,
        "next": picks,
        "next_error": error,
        "posted": [
            {key: row[key] for key in ("platform", "posted_at", "text", "url")}
            for row in posted
        ],
    }


__all__ = ["NEXT_LIMIT", "Needs", "needs", "payload", "quiet_until"]
