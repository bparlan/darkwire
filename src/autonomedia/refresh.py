"""One refreshed text shortly before an idea returns (M36S3).

A published text is spent on its platform, so a recurring idea needs new words
for every return. A few days before that (``refresh_lead_days``) this job asks
the model for one text, shared by the platforms of a size that return within
the idea's interval (``content/texts.py``), and leaves it in review next to the text
that went out. Never earlier, and never a second one: ``contents.refreshes``
names the posted draft a refresh follows, and a posted draft is refreshed once.

Nothing here approves or publishes, and no bulk or automatic approval takes a
refresh: unread, it stays where it is.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia import reserve
from autonomedia.ai.freellmapi import enabled as model_enabled
from autonomedia.content import audiences, texts
from autonomedia.core import events, jobs, origin
from autonomedia.core.config import settings
from autonomedia.core.database import (
    get_idea,
    posted_pairs,
    published_texts,
    schedule_snapshot,
)
from autonomedia.core.targets import idea_targets
from autonomedia.scheduler.pacing import (
    lifetime_expires_at,
    next_due,
    platforms_with_room,
    pool_sizes,
    repeat_interval_days,
)

JOB_KIND = "refresh"
#: Platforms of a size returning this soon after the first one share its text;
#: with a longer interval, all that return within that interval do (M47).
GROUP_DAYS = 14
#: After a job gave up, how long before the same text is tried again.
RETRY_AFTER = timedelta(days=1)


def _returns(now: datetime, idea_id: str | None = None) -> list[dict[str, Any]]:
    """Every pair that needs a refresh for its next return, with that date."""
    contents = schedule_snapshot(now)["contents"]
    pools = pool_sizes(contents)
    room = platforms_with_room(contents, settings.sched_platform_caps)
    found = []
    for row in posted_pairs(idea_id):
        platform = row["platform"]
        if (
            platform not in settings.publishable_platforms
            or platform not in idea_targets(row["platforms"])
        ):
            continue
        facts = {
            **row,
            "id": row["content_id"],
            "pool_size": pools.get(platform, 0),
            "has_room": platform in room,
        }
        at = next_due(facts, now)
        ends = lifetime_expires_at(facts)
        if ends is None or at < ends:
            every = repeat_interval_days(facts, facts["pool_size"])
            found.append({**row, "at": at, "every_days": every})
    return found


def due(
    now: datetime | None = None, idea_id: str | None = None
) -> list[dict[str, Any]]:
    """The refreshes to write now, one per shared text, soonest return first.

    That is one per idea and size, and one for each platform with an audience
    (``own``, else ``None``).

    ``posted`` maps each platform to the posted draft the refresh follows.
    """
    lead = settings.refresh_lead_days
    if lead <= 0:
        return []
    current = now or datetime.now(UTC)
    trigger = current + timedelta(days=lead)
    groups: dict[tuple[str, str, str | None], list[dict[str, Any]]] = {}
    audience = audiences.active()
    for row in _returns(current, idea_id):
        size = texts.size_of(row["platform"])
        own = row["platform"] if row["platform"] in audience else None
        groups.setdefault((row["idea_id"], size, own), []).append(row)
    found = []
    for (owner, size, own), rows in groups.items():
        first = min(row["at"] for row in rows)
        if first > trigger:
            continue
        every = max(row["every_days"] for row in rows)
        together = trigger + timedelta(days=max(GROUP_DAYS, every))
        found.append(
            {
                "idea_id": owner,
                "topic": rows[0]["topic"],
                "size": size,
                "own": own,
                "returns_at": first.isoformat(),
                "posted": {
                    row["platform"]: row["content_id"]
                    for row in rows
                    if row["at"] <= together
                },
            }
        )
    return sorted(found, key=lambda row: (row["returns_at"], row["idea_id"]))


def paused_reason() -> str | None:
    """Why no refresh is written right now, or ``None`` when one may be."""
    if settings.refresh_lead_days <= 0:
        return "refreshing is off (0 days)"
    if not model_enabled():
        return "model rewrites are off or the gateway is not configured"
    return None


def _key(row: dict[str, Any]) -> str:
    return ":".join(filter(None, (row["idea_id"], row["size"], row["own"])))


def plan() -> dict[str, Any]:
    """Queue one job per refresh that is due; one that just gave up waits a day."""
    reason = paused_reason()
    if reason is not None:
        return {"queued": 0, "due": 0, "reason": reason}
    rows = due()
    gave_up = jobs.failed_since(JOB_KIND, datetime.now(UTC) - RETRY_AFTER)
    queued = sum(
        1
        for row in rows
        if _key(row) not in gave_up
        and jobs.enqueue(
            JOB_KIND,
            _key(row),
            {"idea_id": row["idea_id"], "size": row["size"], "own": row["own"]},
        )
        is not None
    )
    return {"queued": queued, "due": len(rows), "reason": None}


def ready(now: datetime | None = None) -> bool:
    """The worker may write a refresh now (on, and under the hourly rate)."""
    return (
        paused_reason() is None
        and reserve.calls_last_hour(now) < settings.rewrite_per_hour
    )


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Write the job's refresh, or skip it when it is no longer due.

    Raises on failure after recording ``refresh.failed``; the worker retries.
    """
    with origin.acting_as(origin.RESERVE):
        return await _handle(job)


async def _handle(job: dict[str, Any]) -> dict[str, Any]:
    idea_id, size = job["payload"]["idea_id"], job["payload"]["size"]
    rows = await asyncio.to_thread(due, None, idea_id)
    own = job["payload"].get("own")
    row = next((r for r in rows if (r["size"], r["own"]) == (size, own)), None)
    idea = await asyncio.to_thread(get_idea, idea_id)
    if row is None or idea is None:
        return {"skipped": "no longer due"}
    posted: dict[str, str] = row["posted"]
    earlier = {
        platform: await asyncio.to_thread(reserve.earlier_posts, idea_id, platform)
        for platform in posted
    }
    went_out = await asyncio.to_thread(published_texts, idea_id, list(posted))
    try:
        made = await texts.write_refresh(
            idea,
            size,
            posted,
            avoid=went_out[: texts.AVOID_LIMIT],
            earlier=earlier,
            own=own is not None,
        )
    except Exception as exc:
        await asyncio.to_thread(
            events.record,
            "refresh.failed",
            idea_id=idea_id,
            size=size,
            platforms=list(posted),
            error=f"{type(exc).__name__}: {exc}",
        )
        raise
    await asyncio.to_thread(
        events.record,
        "refresh.written",
        idea_id=idea_id,
        size=size,
        platforms=[draft["platform"] for draft in made],
        returns_at=row["returns_at"],
        model=made[0]["model"],
    )
    return {"idea_id": idea_id, "size": size, "drafts": len(made)}


def status() -> dict[str, Any]:
    """What the refresh is doing: lead time, pause reason, due texts, jobs."""
    return {
        "lead_days": settings.refresh_lead_days,
        "paused_reason": paused_reason(),
        "due": due(),
        "queued": jobs.active(JOB_KIND),
    }


__all__ = ["JOB_KIND", "due", "handle", "paused_reason", "plan", "ready", "status"]
