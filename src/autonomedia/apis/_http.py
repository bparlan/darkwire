"""Plumbing the API clients share: auth headers, ``.env`` checks, GraphQL
answers, poll loops, bounded concurrent reads, and the guards before and
after the post request.

Each helper keeps one rule in one place; the clients keep what differs (their
endpoints and how each platform's error codes map onto :class:`ApiError`).
"""

from __future__ import annotations

import asyncio
import fcntl
import logging
import os
import time
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

import httpx

from autonomedia.apis import ApiError, AuthError, NotSent, check
from autonomedia.apis.token_store import PRIVATE_FILE_MODE
from autonomedia.core.config import settings

logger = logging.getLogger("autonomedia.apis")

#: Requests one metrics or inbox read keeps in flight at once, per platform.
READ_CONCURRENCY = 4

# Token-renewal locks, one per name and event loop (a lock is bound to the loop
# it first waits on; the CLI and tests run several loops in one process).
_renewal_locks: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
] = weakref.WeakKeyDictionary()


#: How often a renewal waiting on another process tries the file lock again.
RENEWAL_LOCK_POLL_SECONDS = 0.05
#: How long a renewal waits for another process's renewal before giving up.
RENEWAL_LOCK_TIMEOUT_SECONDS = 60.0


def renewal_lock_path(name: str) -> Path:
    """The file every process locks while renewing ``name``'s token."""
    return settings.db_path.parent / "api_tokens" / f"{name}.renew.lock"


async def _acquire_file_lock(path: Path, what: str) -> int:
    """An exclusive ``flock`` on ``path``, waited for without blocking the loop."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, PRIVATE_FILE_MODE)
    deadline = time.monotonic() + RENEWAL_LOCK_TIMEOUT_SECONDS
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ApiError(
                        f"{what}: another process is still renewing the token", None
                    ) from None
                await asyncio.sleep(RENEWAL_LOCK_POLL_SECONDS)
    except BaseException:
        os.close(fd)
        raise


@asynccontextmanager
async def renewal_lock(name: str) -> AsyncIterator[None]:
    """Serialise ``name``'s token renewal across tasks *and* processes.

    Hold it while renewing, and re-read the stored token inside: a caller that
    waited finds the token another caller just renewed, instead of renewing
    again with a refresh token that renewal used up. Bluesky and Lens refresh
    tokens are single-use, and the app, the CLI, ``autonomedia-mcp`` and
    actions run in a fresh loop all renew, so an ``asyncio.Lock`` per loop
    is not enough: the lock also holds an ``flock`` on
    ``api_tokens/<name>.renew.lock``, polled without blocking the event loop
    (audit v3.0 B2).

    Raises:
        ApiError: another process held the file lock for
            ``RENEWAL_LOCK_TIMEOUT_SECONDS``.
    """
    locks = _renewal_locks.setdefault(asyncio.get_running_loop(), {})
    lock = locks.setdefault(name, asyncio.Lock())
    async with lock:
        fd = await _acquire_file_lock(renewal_lock_path(name), name)
        try:
            yield
        finally:
            os.close(fd)  # closing the descriptor releases the flock


def bearer(token: str) -> dict[str, str]:
    """The ``Authorization`` header for a bearer token."""
    return {"Authorization": f"Bearer {token}"}


def missing_env(*settings: tuple[str, str]) -> str | None:
    """Which of the ``(NAME, value)`` pairs are empty, as one sentence, or ``None``.

    Example:
        >>> missing_env(("A_KEY", ""), ("B_KEY", "x"))
        'A_KEY is not set in .env'
    """
    gaps = [name for name, value in settings if not value]
    if not gaps:
        return None
    verb = "is" if len(gaps) == 1 else "are"
    return f"{' and '.join(gaps)} {verb} not set in .env"


def graphql_data(
    response: httpx.Response,
    what: str,
    refusal: Callable[[str, str], ApiError],
    mutation: str | None = None,
) -> dict[str, Any]:
    """The ``data`` object of a GraphQL answer, or the matching error.

    Args:
        response: the HTTP answer.
        what: names the request in error messages.
        refusal: maps the first GraphQL error's ``(code, message)`` (the code
            from ``extensions.code``, empty when absent) to the error to raise.
        mutation: the result field of a mutation. When the answer carries
            errors *and* a non-null result there, the mutation ran: the errors
            are logged and the data returned, never reported as a refusal.

    Raises:
        AuthError: the HTTP status refused the credentials, or ``refusal`` said so.
        ApiError: an HTTP error status, a GraphQL error, or no ``data`` object.
    """
    body = check(response, what)
    errors = body.get("errors") or []
    data = body.get("data")
    if errors:
        first = errors[0] if isinstance(errors[0], dict) else {}
        code = str((first.get("extensions") or {}).get("code") or "")
        message = str(first.get("message") or "error")[:200]
        if mutation and isinstance(data, dict) and data.get(mutation) is not None:
            logger.warning(
                "graphql mutation answered with errors",
                extra={"what": what, "code": code, "error": message},
            )
            return data
        raise refusal(code, message)
    if not isinstance(data, dict):
        raise ApiError(f"{what}: the answer has no data", None)
    return data


async def poll[T](
    probe: Callable[[], Awaitable[T | None]],
    tries: int,
    interval: float,
    *,
    wait_first: bool = False,
) -> T | None:
    """Call ``probe`` up to ``tries`` times, ``interval`` seconds apart.

    ``probe`` returns a value when done, ``None`` to keep waiting, or raises to
    stop. With ``wait_first`` the first call also waits ``interval``.

    Returns:
        The first value ``probe`` returned, or ``None`` when it never finished.
    """
    for attempt in range(tries):
        if attempt or wait_first:
            await asyncio.sleep(interval)
        result = await probe()
        if result is not None:
            return result
    return None


async def gather_limited[T, R](
    items: Iterable[T],
    read: Callable[[T], Awaitable[R]],
    limit: int | None = None,
) -> list[R]:
    """``read`` every item concurrently, at most ``limit`` at once, in order.

    ``limit`` defaults to ``READ_CONCURRENCY``. The first error cancels the
    reads still running or waiting, so none outlives the call.

    Raises:
        Exception: the first error any ``read`` raised.
    """
    gate = asyncio.Semaphore(limit or READ_CONCURRENCY)

    async def one(item: T) -> R:
        async with gate:
            return await read(item)

    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(one(item)) for item in items]
    except ExceptionGroup as failed:
        raise failed.exceptions[0]  # noqa: B904 - the read's own error, unwrapped
    return [task.result() for task in tasks]


@contextmanager
def before_send(what: str) -> Iterator[None]:
    """Mark the requests that run before a post is sent: they post nothing.

    An unclear failure inside (a lost connection, a server error, an unknown
    answer, an unreadable body) becomes :class:`NotSent`, which the publish
    path reports as a definite failure. An auth refusal or a definite refusal
    passes through.
    """
    try:
        yield
    except AuthError:
        raise
    except ApiError as exc:
        if exc.status is not None and exc.status < 500:
            raise
        raise NotSent(f"{exc}", exc.status) from exc
    except httpx.HTTPError as exc:
        raise NotSent(f"{what}: {type(exc).__name__}: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - nothing was sent, whatever failed
        raise NotSent(f"{what}: {type(exc).__name__}: {exc}") from exc


@contextmanager
def after_send(what: str) -> Iterator[None]:
    """Mark the requests that run after the post request: it may have posted.

    Every failure inside (a refusal, a refused token, a lost connection, an
    unreadable answer) becomes an unclear :class:`ApiError` (status ``None``),
    which the publish path reports as ``needs_review``: the post may exist, so
    it is never retried as if nothing was sent. Raise a definite refusal (the
    platform said the post failed) outside this block.
    """
    try:
        yield
    except ApiError as exc:
        if type(exc) is ApiError and exc.status is None:
            raise
        raise ApiError(f"{what} (after sending): {exc}", None) from exc
    except Exception as exc:  # noqa: BLE001 - the post may exist, whatever failed
        raise ApiError(
            f"{what} (after sending): {type(exc).__name__}: {exc}", None
        ) from exc
