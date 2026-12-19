"""One scheduling tick: pick the first-ranked draft and publish it."""

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.core import events
from autonomedia.core.config import settings
from autonomedia.core.database import (
    halt_platform,
    mark_stale_attempts,
    pause_content,
    recent_failed_attempts,
)
from autonomedia.core.status import (
    FAILED,
    NEEDS_AUTH,
    NEEDS_REVIEW,
)
from autonomedia.scheduler.modes import effective_mode
from autonomedia.scheduler.ranking import select_next
from autonomedia.scheduler.view import schedule_view

logger = logging.getLogger("autonomedia.scheduler")


Publisher = Callable[[str, str], Awaitable[dict[str, Any]]]


async def run_tick(
    *,
    mode: str | None = None,
    now: datetime | None = None,
    health: dict[str, bool] | None = None,
    publisher: Publisher | None = None,
) -> dict[str, Any] | None:
    """Run one scheduling tick and return the chosen row or ``None``.

    ``dry`` never claims or publishes. ``live`` requires ``PUBLISH_ENABLED``,
    a handler enabled in ``PUBLISH_PLATFORMS`` and a ``publisher`` (the caller
    passes ``publish.run_publish``; without one nothing is published).
    """
    current = now or datetime.now(UTC)
    active_mode = mode or effective_mode()
    stale = mark_stale_attempts() if active_mode == "live" else 0
    if stale:
        logger.error("Halted: %s interrupted publish attempt(s) need review", stale)

    view = schedule_view(
        current,
        health=health,
        check_session=active_mode != "dry",
        mode=active_mode,
    )
    selected = select_next(view, skip=_stepping_aside(current))
    if selected is None:
        return None

    def decide(action: str) -> None:
        events.record_decision(
            selected["content_id"],
            selected["platform"],
            mode=active_mode,
            action=action,
            next_due=selected.get("next_due"),
            rank=selected.get("rank"),
            overdue_days=selected.get("overdue_days"),
            turn_seed=selected.get("turn_seed"),
        )

    if active_mode == "dry":
        decide("would_publish")
        logger.info(
            "Dry run: would publish %s on %s (next due %s)",
            selected["content_id"],
            selected["platform"],
            selected["next_due"],
        )
        return selected
    if active_mode != "live":
        return None
    if not settings.publish_enabled:
        decide("publish_disabled")
        logger.info(
            "Publish disabled; selected %s without acting", selected["content_id"]
        )
        return None
    if selected["platform"] not in settings.publishable_platforms:
        decide("compose_only")
        logger.info(
            "Platform %s is compose-only; selected content stays queued",
            selected["platform"],
        )
        return None

    if publisher is None:
        # The entry points (web app, CLI, ``python -m autonomedia.scheduler``)
        # pass ``publish.run_publish``; the scheduler never imports ``publish``
        # itself, so the dependency runs one way (audit item B4).
        decide("no_publisher")
        logger.error("No publisher given; selected content stays queued")
        return None
    decide("publish")
    result = await publisher(selected["content_id"], "scheduler")
    outcome = result.get("outcome")
    if outcome in PASSED_OVER_OUTCOMES:
        _pass_over(selected, outcome, result.get("error"), current)
    _apply_failure_policy(selected, outcome, current)
    return selected


#: Publish outcomes that click nothing: the preflight refused the row, or
#: another attempt holds its claim (``publish.run.run_publish``).
PASSED_OVER_OUTCOMES = frozenset({"rejected", "skipped"})

#: How long a passed-over row steps aside so the rows behind it can post (A3).
#: Afterwards it is tried again; if it is still refused it steps aside again.
PASS_OVER_HOLD = timedelta(hours=1)

#: Newest ``scheduler.passed_over`` events read per tick. One event per tick
#: at most, so this covers every hold still running at any sane tick length.
PASS_OVER_LOOKBACK = 500


def _pass_over(
    selected: dict[str, Any], outcome: str, error: Any, current: datetime
) -> None:
    """Record that the tick's row was refused; it steps aside for a while.

    Without this the same row would win every tick and block the queue.
    """
    until = current + PASS_OVER_HOLD
    events.record(
        "scheduler.passed_over",
        platform=selected["platform"],
        idea_id=selected.get("idea_id"),
        content_id=selected["content_id"],
        outcome=outcome,
        error=error,
        at=current.isoformat(),
        until=until.isoformat(),
    )
    logger.warning(
        "Publish %s for %s on %s (%s); it steps aside until %s",
        outcome,
        selected["content_id"],
        selected["platform"],
        error,
        until.isoformat(),
    )


def _stepping_aside(current: datetime) -> set[str]:
    """Content ids passed over by a recent tick whose hold covers ``current``.

    The hold is read on the tick's own clock (``at``/``until`` in the event
    data), so a simulated clock steps rows aside the same way as wall time.
    """
    held: set[str] = set()
    for event in events.recent(PASS_OVER_LOOKBACK, kinds=["scheduler.passed_over"]):
        data = event["data"]
        try:
            at = datetime.fromisoformat(str(data.get("at")))
            until = datetime.fromisoformat(str(data.get("until")))
        except ValueError:
            continue
        if at <= current < until and event.get("content_id"):
            held.add(str(event["content_id"]))
    return held


#: Failed publishes of one draft within 24 h that pause it and halt its platform.
FAILURES_BEFORE_HALT = 3


def _apply_failure_policy(
    selected: dict[str, Any], outcome: Any, current: datetime
) -> None:
    """Pause and halt after repeated failures; log blocking outcomes.

    ``finish_publish_attempt`` already halts the platform on ``needs_auth`` and
    ``needs_review``; this only says why in the log.
    """
    if outcome == FAILED:
        failures = recent_failed_attempts(
            selected["content_id"], since=current - timedelta(hours=24)
        )
        if failures >= FAILURES_BEFORE_HALT:
            pause_content(selected["content_id"])
            halt_platform(selected["platform"], "content failed three times today")
            logger.error(
                "Halted after %s failed attempts on %s",
                failures,
                selected["content_id"],
            )
    if outcome in (NEEDS_AUTH, NEEDS_REVIEW):
        logger.error("Halted after %s on %s", outcome, selected["content_id"])
