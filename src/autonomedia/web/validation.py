"""Request checks shared by the routers.

Routers answer an unknown platform differently on purpose: a path segment
naming a platform that does not exist is ``404``, a body field or a write that
names one is ``422``. ``require_platform`` keeps each router's existing code
and message; it only removes the copies of the check.
"""

from __future__ import annotations

from collections.abc import Container

from fastapi import HTTPException

UNKNOWN_PLATFORM_STATUS = 404
# Input bounds for free text the API stores (audit v2.0 D5). A reason is a
# short operator note; a draft body is as long as an idea's base text.
REASON_MAX_CHARS = 500
DRAFT_BODY_MAX_CHARS = 100_000


def require_platform(
    platform: str,
    *,
    allowed: Container[str],
    status_code: int = UNKNOWN_PLATFORM_STATUS,
    detail: str | None = None,
) -> None:
    """Refuse a platform outside ``allowed``.

    Args:
        platform: the platform name as the request gave it.
        allowed: the platform names this route accepts (``PLATFORMS`` or
            ``CONNECTABLE_PLATFORMS``).
        status_code: ``404`` for a path segment, ``422`` for a write.
        detail: the error text; defaults to ``unknown platform: <name>``.

    Raises:
        HTTPException: when ``platform`` is not in ``allowed``.
    """
    if platform not in allowed:
        raise HTTPException(
            status_code=status_code,
            detail=detail if detail is not None else f"unknown platform: {platform}",
        )
