"""The scheduler loop, its heartbeat, session checks and entry points."""

import asyncio
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.core import events, sessions, windows
from autonomedia.core.config import settings
from autonomedia.core.database import (
    runtime_flag,
    set_runtime_flag,
)
from autonomedia.core.instance import AlreadyRunning, instance_lock
from autonomedia.core.logging import runtime_logging
from autonomedia.scheduler.modes import effective_mode
from autonomedia.scheduler.tick import Publisher, run_tick

logger = logging.getLogger("autonomedia.scheduler")


Prober = Callable[[list[str]], Awaitable[list[dict[str, Any]]]]


async def _pause(stop: asyncio.Event | None, seconds: float) -> None:
    """Sleep one tick, or less when the process is shutting down."""
    if stop is None:
        await asyncio.sleep(seconds)
        return
    with suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)


async def run_scheduler(
    *,
    mode: str | None = None,
    publisher: Publisher | None = None,
    prober: Prober | None = None,
    stop: asyncio.Event | None = None,
) -> None:
    """Loop until ``stop`` is set: check due sessions, select one content, sleep.

    Sessions are checked only when due (``sessions.probe_due``), not every
    tick: a full probe opens one browser per platform. The publish path checks
    the chosen platform again unless it was verified in the last hour.
    ``stop`` is checked only between ticks, so shutdown never interrupts a
    publish halfway; without it the loop runs until cancelled.
    """
    last_pass: datetime | None = None
    while stop is None or not stop.is_set():
        active_mode = mode or await asyncio.to_thread(effective_mode)
        now = _now()
        woke = await asyncio.to_thread(woke_from_sleep, last_pass, now)
        last_pass = now
        if woke and active_mode != "off":
            # D5 (P5.1): no catch-up. This pass publishes nothing; the next
            # publish re-checks its session, and closed windows stay missed.
            await _beat_async("woke", active_mode)
            await _pause(stop, settings.sched_tick_seconds)
            continue
        if active_mode != "off":
            await _check_sessions(prober)
        halt = await asyncio.to_thread(runtime_flag, "halt")
        if halt:
            logger.error("Scheduler halted: %s", halt)
            await _beat_async("halted", active_mode)
            await _pause(stop, settings.sched_tick_seconds)
            continue
        if active_mode == "off":
            logger.info("Scheduler off; nothing selected")
            await _beat_async("off", active_mode)
            await _pause(stop, settings.sched_tick_seconds)
            continue
        await _beat_async("ticking", active_mode)
        try:
            await run_tick(mode=active_mode, publisher=publisher)
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            logger.exception("Scheduler tick failed")
            await asyncio.to_thread(
                _record_quietly,
                "scheduler.tick_failed",
                mode=active_mode,
                error=f"{type(exc).__name__}: {exc}",
            )
            await _beat_async("tick_failed", active_mode)
        else:
            await _beat_async("ticked", active_mode)
        await _pause(stop, settings.sched_tick_seconds)
    await _beat_async("stopped", mode)
    logger.info("Scheduler stopped")


async def _beat_async(state: str, mode: str | None) -> None:
    """``_beat`` in a worker thread: the event loop never waits on SQLite."""
    await asyncio.to_thread(_beat, state, mode)


def _now() -> datetime:
    """The loop's clock: wall time, which keeps running while the Mac sleeps."""
    return datetime.now(UTC)


def woke_from_sleep(last_pass: datetime | None, now: datetime) -> bool:
    """A pass gap over twice the tick means the machine slept (plan §4).

    Records ``scheduler.woke`` with the gap and the windows missed in it, and
    stamps ``woke_at`` so the next publish re-checks its session first.
    """
    if last_pass is None:
        return False
    gap = now - last_pass
    if gap <= timedelta(seconds=2 * settings.sched_tick_seconds):
        return False
    missed = windows.closed_between(
        last_pass, now, settings.posting_windows, settings.timezone
    )
    with suppress(Exception):
        set_runtime_flag("woke_at", now.isoformat())
    _record_quietly(
        "scheduler.woke", gap_seconds=int(gap.total_seconds()), windows_missed=missed
    )
    logger.info(
        "Woke after %ss; %s posting window(s) missed", int(gap.total_seconds()), missed
    )
    return True


async def _check_sessions(prober: Prober | None) -> None:
    """Run the session check job; a failure is recorded, never fatal."""
    try:
        await sessions.run_probe_job(prober=prober)
    except Exception as exc:  # noqa: BLE001 - the loop must keep running
        logger.exception("Session check failed")
        await asyncio.to_thread(
            _record_quietly, "probe.failed", error=f"{type(exc).__name__}: {exc}"
        )


def _beat(state: str, mode: str | None) -> None:
    """Write the heartbeat the rail reads; a failed write never ends the loop.

    One ``runtime_flags`` row, overwritten each pass, so it works whether the
    loop runs inside the app or as a standalone process.
    """
    beat = {
        "ts": datetime.now(UTC).isoformat(),
        "state": state,
        "mode": mode,
        "pid": os.getpid(),
        "tick_seconds": settings.sched_tick_seconds,
    }
    try:
        set_runtime_flag("heartbeat", json.dumps(beat))
    except Exception:  # noqa: BLE001 - the rail shows stale instead
        logger.exception("Could not write the scheduler heartbeat")


def _record_quietly(kind: str, **data: Any) -> None:
    """Record an event from the loop's error path; never let it end the loop."""
    try:
        events.record(kind, **data)
    except Exception:  # noqa: BLE001 - already handling a failure
        logger.exception("Could not record %s", kind)


def run_standalone(mode: str | None = None, publisher: Publisher | None = None) -> None:
    """Run only the loop, without the web app; refused while the app runs.

    ``publisher`` is ``publish.run_publish`` from the entry point; without it
    the loop selects but never publishes.
    """
    try:
        with instance_lock(role="scheduler"):
            runtime_logging()  # the lock holder is the log file's only writer
            events.record("app.started", role="scheduler")
            clean = False
            try:
                asyncio.run(run_scheduler(mode=mode, publisher=publisher))
                clean = True
            finally:  # Ctrl-C is how a standalone loop usually ends
                _record_quietly("app.stopped", role="scheduler", clean=clean)
    except AlreadyRunning as exc:
        sys.stderr.write(f"{exc}; it already runs the scheduler.\n")
        raise SystemExit(1) from None
