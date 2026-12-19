"""Plumbing the API clients share: auth headers, ``.env`` checks, GraphQL
answers, poll loops, bounded concurrent reads, and the pre-send guard.

Each helper keeps one rule in one place; the clients keep what differs (their
endpoints and how each platform's error codes map onto :class:`ApiError`).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from autonomedia.apis import ApiError, AuthError, NotSent, check

#: Requests one metrics or inbox read keeps in flight at once, per platform.
READ_CONCURRENCY = 4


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
) -> dict[str, Any]:
    """The ``data`` object of a GraphQL answer, or the matching error.

    Args:
        response: the HTTP answer.
        what: names the request in error messages.
        refusal: maps the first GraphQL error's ``(code, message)`` (the code
            from ``extensions.code``, empty when absent) to the error to raise.

    Raises:
        AuthError: the HTTP status refused the credentials, or ``refusal`` said so.
        ApiError: an HTTP error status, a GraphQL error, or no ``data`` object.
    """
    body = check(response, what)
    errors = body.get("errors") or []
    if errors:
        first = errors[0] if isinstance(errors[0], dict) else {}
        code = str((first.get("extensions") or {}).get("code") or "")
        raise refusal(code, str(first.get("message") or "error")[:200])
    data = body.get("data")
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

    ``limit`` defaults to ``READ_CONCURRENCY``.

    Raises:
        Exception: the first error any ``read`` raised.
    """
    gate = asyncio.Semaphore(limit or READ_CONCURRENCY)

    async def one(item: T) -> R:
        async with gate:
            return await read(item)

    return list(await asyncio.gather(*(one(item) for item in items)))


@contextmanager
def before_send(what: str) -> Iterator[None]:
    """Mark the requests that run before a post is sent: they post nothing.

    An unclear failure inside (a lost connection, a server error, an unknown
    answer) becomes :class:`NotSent`, which the publish path reports as a
    definite failure. An auth refusal or a definite refusal passes through.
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
