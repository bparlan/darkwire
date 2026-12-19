"""Generate one draft per idea/platform that does not have one yet (M20).

Imported ideas carry a platform matrix but no text of their own beyond the
original post. This loop asks the same rewrite path the preview uses, applies
the platform formatter where one exists, and stores the result. Re-running it
is a no-op: an idea/platform with a stored draft is skipped, so editorial text
is never overwritten.

The model is opt-in through ``AUTONOMEDIA_LLM``; when it is off the original
text is stored verbatim (through the formatter when the platform has one).
"""

import asyncio
import json
import logging
from typing import Any

from autonomedia.ai.freellmapi import RewriteError
from autonomedia.content.drafts import ensure_draft
from autonomedia.core import events
from autonomedia.core.database import (
    get_ideas_by_status,
    init_db,
    latest_content,
    update_idea_status,
)
from autonomedia.core.status import NEEDS_REVIEW

__all__ = ["generate_drafts"]

logger = logging.getLogger("autonomedia.generate")


def _record_failure(
    idea_id: str, platform: str, outcome: str, exc: BaseException
) -> None:
    """Record one failed draft (``draft.failed``); never masks the failure itself."""
    try:
        events.record(
            "draft.failed",
            idea_id=idea_id,
            platform=platform,
            outcome=outcome,
            error=f"{type(exc).__name__}: {exc}",
        )
    except Exception:  # noqa: BLE001 - already handling a failure
        logger.exception("Could not record draft.failed for %s", idea_id)


def _platforms(idea: dict[str, Any]) -> list[str]:
    raw = idea.get("platforms") or "[]"
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return [p for p in parsed if isinstance(p, str)]


async def generate_drafts(
    *, idea_ids: list[str] | None = None, dry_run: bool = False
) -> dict[str, int]:
    """Write missing drafts across the whole backlog, or a chosen subset.

    A failure on one platform marks the idea ``needs_review``, records
    ``draft.failed`` and moves on; the earlier successes stay stored. An
    unexpected error is recorded too, then raised: it is a bug, not a draft
    to review. Nothing is approved and nothing is posted.
    """
    # SQLite reads and writes run in worker threads (audit v2.0 E1).
    if not dry_run:
        await asyncio.to_thread(init_db)

    ideas = await asyncio.to_thread(get_ideas_by_status, None)
    if idea_ids is not None:
        wanted = set(idea_ids)
        ideas = [idea for idea in ideas if idea["id"] in wanted]

    report = {
        "ideas": 0,
        "created": 0,
        "skipped": 0,
        "needs_review": 0,
        "failed": 0,
    }

    for idea in ideas:
        platforms = _platforms(idea)
        if not platforms:
            continue
        report["ideas"] += 1

        for platform in platforms:
            if await asyncio.to_thread(latest_content, idea["id"], platform):
                report["skipped"] += 1
                continue
            if dry_run:
                report["created"] += 1
                continue

            try:
                await ensure_draft(idea, platform)
            except RewriteError as exc:
                await asyncio.to_thread(_review, idea["id"], platform, "failed", exc)
                report["failed"] += 1
                continue
            except ValueError as exc:
                # An empty or oversize body is rejected before compose; leave
                # the idea for editorial review instead of storing text the
                # platform would cut.
                await asyncio.to_thread(
                    _review, idea["id"], platform, NEEDS_REVIEW, exc
                )
                report["needs_review"] += 1
                continue
            except Exception as exc:
                await asyncio.to_thread(
                    _record_failure, idea["id"], platform, "error", exc
                )
                raise
            report["created"] += 1

    return report


def _review(idea_id: str, platform: str, outcome: str, exc: Exception) -> None:
    """Record a draft failure and leave the idea for editorial review."""
    _record_failure(idea_id, platform, outcome, exc)
    update_idea_status(idea_id, NEEDS_REVIEW)
