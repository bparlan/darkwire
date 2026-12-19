"""One scheduling tick: pick the first-ranked draft and publish it."""

import asyncio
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
from autonomedia.scheduler.view import PASS_OVER_HOLD, schedule_view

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
    # Everything but the publish itself reads SQLite (and settings, which read
    # SQLite): it runs in a worker thread, so a backup holding the database
    # lock never stalls the event loop (audit v2.0 E1).
    selected, verdict = await asyncio.to_thread(
        _choose, mode, current, health, publisher is not None
    )
    if verdict == _WOULD_PUBLISH:
        return selected
    if verdict != _PUBLISH or selected is None or publisher is None:
        return None
    try:
        result = await publisher(selected["content_id"], "scheduler")
    except Exception as exc:
        # A publisher that raises (a locked read in the preflight, a probe
        # that crashed) clicked nothing the tick can see. Pass the row over
        # so the next tick tries another one, then let the loop record
        # ``scheduler.tick_failed`` (audit B5).
        await asyncio.to_thread(
            _pass_over,
            selected,
            ERROR_OUTCOME,
            f"{type(exc).__name__}: {exc}",
            current,
        )
        raise
    await asyncio.to_thread(_after_publish, selected, result, current)
    return selected


_PUBLISH = "publish"
_WOULD_PUBLISH = "would_publish"


def _choose(
    mode: str | None,
    current: datetime,
    health: dict[str, bool] | None,
    has_publisher: bool,
) -> tuple[dict[str, Any] | None, str | None]:
    """Pick the tick's row and decide what to do with it (sync, in a thread).

    Returns the row and ``"publish"``, ``"would_publish"`` or ``None``.
    """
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
    selected = select_next(view)
    if selected is None:
        return None, None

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
        return selected, _WOULD_PUBLISH
    if active_mode != "live":
        return selected, None
    if not settings.publish_enabled:
        decide("publish_disabled")
        logger.info(
            "Publish disabled; selected %s without acting", selected["content_id"]
        )
        return selected, None
    if selected["platform"] not in settings.publishable_platforms:
        decide("compose_only")
        logger.info(
            "Platform %s is compose-only; selected content stays queued",
            selected["platform"],
        )
        return selected, None
    if not has_publisher:
        # The entry points (web app, CLI, ``python -m autonomedia.scheduler``)
        # pass ``publish.run_publish``; the scheduler never imports ``publish``
        # itself, so the dependency runs one way (audit item B4).
        decide("no_publisher")
        logger.error("No publisher given; selected content stays queued")
        return selected, None
    decide("publish")
    return selected, _PUBLISH


def _after_publish(
    selected: dict[str, Any], result: dict[str, Any], current: datetime
) -> None:
    outcome = result.get("outcome")
    if outcome in PASSED_OVER_OUTCOMES:
        _pass_over(selected, outcome, result.get("error"), current)
    _apply_failure_policy(selected, outcome, current)


#: Publish outcomes that click nothing: the preflight refused the row, or
#: another attempt holds its claim (``publish.run.run_publish``).
PASSED_OVER_OUTCOMES = frozenset({"rejected", "skipped"})

#: The outcome a pass-over records when the publisher raised (audit B5).
ERROR_OUTCOME = "error"


def _pass_over(
    selected: dict[str, Any], outcome: str, error: Any, current: datetime
) -> None:
    """Record that the tick's row was refused; it steps aside for a while.

    Without this the same row would win every tick and block the queue. The
    view reads these events back (``view._stepping_aside``) and shows the row
    waiting until the hold ends, so rail, API and forecast agree (audit D4).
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
