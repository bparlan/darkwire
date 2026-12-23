"""Write a new idea's drafts in the background (M39S1).

The job makes the same unapproved drafts as *Generate drafts*, one platform
after the other. The operator asked for them, so no hourly rate holds it.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.content.drafts import ensure_draft
from autonomedia.core import jobs
from autonomedia.core.database import async_get_idea, latest_contents_for_ideas
from autonomedia.core.targets import idea_targets

logger = logging.getLogger("autonomedia.writing")

JOB_KIND = "write"
#: How long *Needs you* names an idea whose drafts could not be written.
STUCK_DAYS = 7


class DraftsMissing(RuntimeError):
    """Some platforms got no draft; the job is tried again."""


def plan() -> dict[str, Any]:
    """Nothing to plan: only a request queues this job."""
    return {}


def ready() -> bool:
    return True


def queue(idea_id: str) -> bool:
    """Queue the idea's drafts; ``False`` when they are already on their way."""
    return jobs.enqueue(JOB_KIND, idea_id, {"idea_id": idea_id}) is not None


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Write what the idea's platforms still lack.

    Raises:
        DraftsMissing: a platform failed; what was written stays.
    """
    idea = await async_get_idea(job["payload"]["idea_id"])
    if idea is None or idea["archived_at"]:
        return {"skipped": "the idea is gone"}
    failed = []
    platforms = idea_targets(idea["platforms"])
    for platform in platforms:
        try:
            await ensure_draft(idea, platform)
        except Exception as exc:  # noqa: BLE001 - the other platforms still get one
            logger.warning("no draft for %s: %s", platform, exc)
            failed.append(platform)
    if failed:
        raise DraftsMissing(f"no draft for {', '.join(failed)}")
    return {"idea_id": idea["id"], "drafts": len(platforms)}


def writing_now() -> list[str]:
    """Ideas whose drafts are queued or being written."""
    return [job["key"] for job in jobs.active(JOB_KIND)]


def stuck(now: datetime | None = None) -> list[str]:
    """Ideas the job gave up on that still have no draft at all."""
    since = (now or datetime.now(UTC)) - timedelta(days=STUCK_DAYS)
    given_up = jobs.failed_since(JOB_KIND, since)
    if not given_up:
        return []
    drafted = latest_contents_for_ideas(sorted(given_up))
    return [key for key in sorted(given_up) if not drafted.get(key)]


__all__ = ["JOB_KIND", "handle", "plan", "queue", "ready", "stuck", "writing_now"]
