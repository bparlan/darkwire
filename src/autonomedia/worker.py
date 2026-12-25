"""The one background worker that drains the ``jobs`` table (plan §4).

Each job kind registers a planner (queues work), a gate (may it run now:
switches and rate limits) and a handler. One cycle plans every kind, then runs
due jobs one at a time, per kind, until a gate closes or ``PER_CYCLE`` jobs
ran. The model never runs on a request path: the UI only reads the results.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from autonomedia import refresh, reserve, writing
from autonomedia.articles import publish as article
from autonomedia.core import jobs
from autonomedia.engagement import collect as engagement
from autonomedia.observe import job as observe
from autonomedia.progress import confidence
from autonomedia.questions import job as question
from autonomedia.research import pipeline as research
from autonomedia.site import job as site

logger = logging.getLogger("autonomedia.worker")

PER_CYCLE = 3


@dataclass(frozen=True)
class JobKind:
    """The three hooks of one background job kind.

    ``plan`` queues the jobs that are due, ``ready`` says whether one may run now,
    and ``handle`` runs one claimed job and returns its result.
    """

    plan: Callable[[], dict[str, Any]]
    ready: Callable[[], bool]
    handle: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


KINDS: dict[str, JobKind] = {
    # First: the operator is waiting for these drafts.
    writing.JOB_KIND: JobKind(writing.plan, writing.ready, writing.handle),
    article.JOB_KIND: JobKind(article.plan, article.ready, article.handle),
    refresh.JOB_KIND: JobKind(refresh.plan, refresh.ready, refresh.handle),
    reserve.JOB_KIND: JobKind(reserve.plan, reserve.ready, reserve.handle),
    research.JOB_KIND: JobKind(research.plan, research.ready, research.handle),
    engagement.JOB_KIND: JobKind(engagement.plan, engagement.ready, engagement.handle),
    observe.JOB_KIND: JobKind(observe.plan, observe.ready, observe.handle),
    question.JOB_KIND: JobKind(question.plan, question.ready, question.handle),
    site.JOB_KIND: JobKind(site.plan, site.ready, site.handle),
    confidence.JOB_KIND: JobKind(confidence.plan, confidence.ready, confidence.handle),
}

# Set by a request that queued work the operator is waiting for (a research
# click), so the worker runs it now instead of at the next interval.
_wake: asyncio.Event | None = None
_wake_loop: asyncio.AbstractEventLoop | None = None


def wake() -> None:
    """Run the next cycle now; a no-op when no worker runs in this process.

    Safe from any thread: sync routes run on a threadpool, and an
    ``asyncio.Event`` must be set on its own loop (audit v2.0 B16).
    """
    event, loop = _wake, _wake_loop
    if event is None or loop is None:
        return
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None
    if running_loop is loop:
        event.set()
    else:
        loop.call_soon_threadsafe(event.set)


def running() -> bool:
    """True when this process runs the worker (``autonomedia``, not bare uvicorn)."""
    return _wake is not None


async def _run(name: str, kind: JobKind, job: dict[str, Any]) -> None:
    """Run one claimed job and record how it ended."""
    try:
        result = await kind.handle(job)
    except Exception as exc:  # noqa: BLE001 - recorded and retried
        try:
            status = await asyncio.to_thread(
                jobs.fail, job["id"], f"{type(exc).__name__}: {exc}"
            )
        except Exception:  # noqa: BLE001 - the next cycle re-queues it
            logger.exception("could not record a job failure")
            return
        logger.warning(
            "job failed", extra={"job": name, "key": job["key"], "now": status}
        )
        return
    try:
        await asyncio.to_thread(jobs.finish, job["id"])
    except Exception:  # noqa: BLE001 - the next cycle re-queues it
        logger.exception("could not record a finished job")
        return
    logger.info("job done", extra={"job": name, "key": job["key"], **result})


async def run_one(name: str) -> bool:
    """Run one due job of a kind here: for a process without the worker."""
    job = await asyncio.to_thread(jobs.claim_next, name)
    if job is None:
        return False
    await _run(name, KINDS[name], job)
    return True


async def run_cycle() -> int:
    """Plan every kind, then run due jobs; return how many ran.

    Jobs run one at a time, so a job still ``running`` when a cycle starts was
    left there by a failed finish; it is queued again (audit v2.0 B13).
    """
    ran = 0
    await asyncio.to_thread(jobs.recover)
    for name, kind in KINDS.items():
        try:
            await asyncio.to_thread(kind.plan)
        except Exception:  # noqa: BLE001 - a planner bug must not stop the worker
            logger.exception("job planning failed", extra={"job": name})
        while ran < PER_CYCLE and await asyncio.to_thread(kind.ready):
            job = await asyncio.to_thread(jobs.claim_next, name)
            if job is None:
                break
            ran += 1
            await _run(name, kind, job)
    return ran


async def run_worker(stop: asyncio.Event, *, interval: float = 60) -> None:
    """Recover interrupted jobs, then run a cycle every ``interval`` seconds.

    :func:`wake` starts the next cycle early.
    """
    global _wake, _wake_loop
    _wake = asyncio.Event()
    _wake_loop = asyncio.get_running_loop()
    recovered = await asyncio.to_thread(jobs.recover)
    await asyncio.to_thread(research.recover_interrupted)
    if recovered:
        logger.info("jobs recovered", extra={"count": recovered})
    try:
        while not stop.is_set():
            try:
                await run_cycle()
            except Exception:  # noqa: BLE001 - never end the worker loop
                logger.exception("job cycle failed")
            stopper = asyncio.ensure_future(stop.wait())
            waker = asyncio.ensure_future(_wake.wait())
            try:
                await asyncio.wait(
                    {stopper, waker},
                    timeout=interval,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                for waiter in (stopper, waker):
                    waiter.cancel()
                    with suppress(asyncio.CancelledError):
                        await waiter
            _wake.clear()
    finally:
        _wake = None
        _wake_loop = None


__all__ = [
    "KINDS",
    "PER_CYCLE",
    "JobKind",
    "run_cycle",
    "run_one",
    "run_worker",
    "running",
    "wake",
]
