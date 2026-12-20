"""Who asked for the work in progress: ``operator``, ``agent``, ``reserve``, ``chat``.

A context variable, so it follows the call into ``asyncio.to_thread`` and
``asyncio.run`` without being passed down. ``actions.registry.run`` sets it for
an action's duration and the reserve job for its rewrites; ``save_content``
stores it on each draft (M29S2), which is what the scorecard reads.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

OPERATOR, AGENT, RESERVE, CHAT = "operator", "agent", "reserve", "chat"
ORIGINS = (OPERATOR, AGENT, RESERVE, CHAT)

_current: ContextVar[str] = ContextVar("autonomedia_origin", default=OPERATOR)


def current() -> str:
    """The origin of the work in progress (``operator`` when none was set)."""
    return _current.get()


@contextmanager
def acting_as(origin: str) -> Iterator[None]:
    """Run the block as ``origin``; the previous origin returns afterwards."""
    if origin not in ORIGINS:
        raise ValueError(f"unknown origin {origin!r}")
    token = _current.set(origin)
    try:
        yield
    finally:
        _current.reset(token)


__all__ = ["AGENT", "CHAT", "OPERATOR", "ORIGINS", "RESERVE", "acting_as", "current"]
