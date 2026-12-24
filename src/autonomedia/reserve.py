"""Rewrite reserve (plan P4.1, D11): fresh variants ready before they are due.

A recurring idea needs a new variant on a platform for every repeat (D3: a
published variant is spent). This module keeps ``variant_reserve`` live,
unpublished variants per recurring idea and targeted platform: :func:`plan`
queues one ``rewrite`` job per pair that is short, and :func:`handle` asks the
model for one variant worded unlike the earlier posts, stored as a draft for
the operator to review once it passes the mechanical checks
(``content/checks.py``, P4.2; a failure is ``rewrite.rejected`` and is written
again later). It writes only while model rewrites are on, and at most
``rewrite_per_hour`` times an hour. It never approves or publishes.
"""

from __future__ import annotations

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.ai.freellmapi import enabled as model_enabled
from autonomedia.content.checks import Check, as_dicts, failed
from autonomedia.content.drafts import VariantRejected, generate_variant
from autonomedia.core import events, jobs
from autonomedia.core.config import settings
from autonomedia.core.database import _db_lock, get_idea, get_pool
from autonomedia.core.idea_kind import RECURRING
from autonomedia.core.targets import idea_targets

JOB_KIND = "rewrite"
AVOID_LIMIT = 6  # earlier posts shown to the model per pair
RATE_KINDS = (
    "rewrite.generated",
    "rewrite.failed",
    "rewrite.rejected",
    "refresh.written",  # refresh.py shares the hourly limit
    "refresh.failed",
)


def _live_unpublished(
    conn: Any, idea_id: str | None = None
) -> dict[tuple[str, str], int]:
    """Live variants with no published post, per idea and platform."""
    only = "AND c.idea_id = ?" if idea_id is not None else ""
    rows = conn.execute(
        f"""
        SELECT c.idea_id, c.platform, COUNT(*) AS n FROM contents c
        WHERE NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
          AND c.rejected_at IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM post_history p
              WHERE p.content_id = c.id AND p.status = 'published'
          )
          {only}
        GROUP BY c.idea_id, c.platform
        """,
        () if idea_id is None else (idea_id,),
    ).fetchall()
    return {(row["idea_id"], row["platform"]): int(row["n"]) for row in rows}


def needs(idea_id: str | None = None) -> list[dict[str, Any]]:
    """Recurring idea × targeted platform pairs below the reserve, most short first.

    A platform that is turned off (not in ``publishable_platforms``) needs
    nothing: its variants could not be posted. With ``idea_id``, only that
    idea's pairs (a job's own check, audit C3).
    """
    reserve = settings.variant_reserve
    if reserve <= 0:
        return []
    only = "AND id = ? " if idea_id is not None else ""
    with _db_lock:
        conn = get_pool()
        have = _live_unpublished(conn, idea_id)
        ideas = conn.execute(
            "SELECT id, topic, platforms FROM ideas WHERE kind = ? "
            f"AND paused_at IS NULL AND archived_at IS NULL {only}ORDER BY id",
            (RECURRING,) if idea_id is None else (RECURRING, idea_id),
        ).fetchall()
    switched_on = settings.publishable_platforms
    short: list[dict[str, Any]] = []
    for idea in ideas:
        for platform in idea_targets(idea["platforms"]):
            if platform not in switched_on:
                continue
            count = have.get((idea["id"], platform), 0)
            if count < reserve:
                short.append(
                    {
                        "idea_id": idea["id"],
                        "topic": idea["topic"],
                        "platform": platform,
                        "have": count,
                        "need": reserve - count,
                    }
                )
    short.sort(key=lambda row: (-row["need"], row["idea_id"], row["platform"]))
    return short


def calls_last_hour(now: datetime | None = None) -> int:
    """Count rewrite events (generated, failed, rejected) in the hour before ``now``.

    Only the newest 1000 events are counted, so the result is capped at 1000.
    """
    since = (now or datetime.now(UTC)) - timedelta(hours=1)
    return len(events.recent(1000, kinds=RATE_KINDS, since=since))


def paused_reason() -> str | None:
    """Why the reserve writes nothing right now, or ``None`` when it may."""
    if settings.variant_reserve <= 0:
        return "the rewrite reserve is 0"
    if not model_enabled():
        return "model rewrites are off or the gateway is not configured"
    return None


def plan() -> dict[str, Any]:
    """Queue one rewrite per short pair; a pair already queued is left alone."""
    reason = paused_reason()
    if reason is not None:
        return {"queued": 0, "short": 0, "reason": reason}
    short = needs()
    queued = sum(
        1
        for row in short
        if jobs.enqueue(
            JOB_KIND,
            f"{row['idea_id']}:{row['platform']}",
            {"idea_id": row["idea_id"], "platform": row["platform"]},
        )
        is not None
    )
    return {"queued": queued, "short": len(short), "reason": None}


def ready(now: datetime | None = None) -> bool:
    """The worker may run a rewrite job now (switched on and under the rate)."""
    return paused_reason() is None and calls_last_hour(now) < settings.rewrite_per_hour


def earlier_posts(
    idea_id: str,
    platform: str,
    *,
    exclude: str | None = None,
    unposted: bool = True,
) -> list[str]:
    """The pair's stored bodies a variant must differ from, newest first.

    ``unposted=False`` leaves out drafts that never went out and never will:
    rejected ones and those an edit replaced. Being close to one of them
    repeats nothing; review uses this. The reserve keeps them, so that it does
    not write again what the operator rejected.

    With ``exclude`` (a stored draft) the draft itself and its own unpublished
    earlier versions are left out: an edit is meant to resemble the text it
    replaces. Anything published, and every other variant, still counts.
    """
    with _db_lock:
        conn = get_pool()
        rows = conn.execute(
            "SELECT c.id, c.body, c.replaces, c.rejected_at, EXISTS ("
            "  SELECT 1 FROM post_history p"
            "  WHERE p.content_id = c.id AND p.status = 'published'"
            ") AS published, EXISTS ("
            "  SELECT 1 FROM contents x WHERE x.replaces = c.id"
            ") AS replaced FROM contents c WHERE c.idea_id = ? AND c.platform = ? "
            "ORDER BY CAST(SUBSTR(c.spec_id, 2) AS INTEGER) DESC",
            (idea_id, platform),
        ).fetchall()
    by_id = {row["id"]: row for row in rows}
    own: set[str] = set()
    cursor = exclude
    while cursor is not None and cursor in by_id and cursor not in own:
        own.add(cursor)
        cursor = by_id[cursor]["replaces"]
    return [
        str(row["body"])
        for row in rows
        if row["id"] != exclude
        and (row["id"] not in own or row["published"])
        and (
            unposted or row["published"] or not (row["rejected_at"] or row["replaced"])
        )
    ]


def _still_short(idea_id: str, platform: str) -> bool:
    return any(row["platform"] == platform for row in needs(idea_id))


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Write one variant for the job's pair, or skip when it is no longer short.

    The variant records ``reserve`` as its origin (M29S2). Raises on failure
    after recording ``rewrite.failed``; the worker retries.
    """
    from autonomedia.core import origin

    with origin.acting_as(origin.RESERVE):
        return await _handle(job)


async def _handle(job: dict[str, Any]) -> dict[str, Any]:
    import asyncio

    idea_id = job["payload"]["idea_id"]
    platform = job["payload"]["platform"]
    if not await asyncio.to_thread(_still_short, idea_id, platform):
        return {"skipped": "no longer short"}
    idea = await asyncio.to_thread(get_idea, idea_id)
    if idea is None:
        return {"skipped": "idea is gone"}
    earlier = await asyncio.to_thread(earlier_posts, idea_id, platform)
    try:
        row = await generate_variant(idea, platform, earlier[:AVOID_LIMIT], earlier)
    except VariantRejected as exc:
        await asyncio.to_thread(
            events.record,
            "rewrite.rejected",
            platform=platform,
            idea_id=idea_id,
            failed=[c.name for c in failed(exc.checks)],
            checks=as_dicts(exc.checks),
        )
        raise
    except Exception as exc:
        await asyncio.to_thread(
            events.record,
            "rewrite.failed",
            platform=platform,
            idea_id=idea_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        raise
    await asyncio.to_thread(
        events.record,
        "rewrite.generated",
        platform=platform,
        idea_id=idea_id,
        content_id=row["id"],
        spec_id=row["spec_id"],
        model=row["model"],
    )
    return {"content_id": row["id"], "spec_id": row["spec_id"]}


def draft_checks(content_id: str) -> dict[str, Any] | None:
    """The P4.2 checks for one stored draft, as review shows them."""
    from autonomedia.core.database import get_content

    row = get_content(content_id)
    if row is None:
        return None
    return checks_for(row, get_idea(row["idea_id"]) or {})


def checks_for(row: dict[str, Any], idea: dict[str, Any]) -> dict[str, Any]:
    """``draft_checks`` for a draft row and its idea that are already loaded."""
    from autonomedia.content.checks import check_variant
    from autonomedia.content.render import idea_envelope

    checks = check_variant(
        row["body"],
        referral=idea_envelope(idea)["referral"],
        platform=row["platform"],
        link=idea.get("link_url"),
        earlier=earlier_posts(
            row["idea_id"], row["platform"], exclude=row["id"], unposted=False
        ),
    )
    if row.get("media_id"):
        checks.append(_image_check(str(row["media_id"])))
    extra = _unsaid(row, idea)
    if extra is not None:
        detail = f"not in your words: {', '.join(extra)}" if extra else "your words"
        checks.append(Check("said", not extra, detail))
    return {
        "content_id": row["id"],
        "unsaid": extra or [],
        "ok": not failed(checks),
        "checks": as_dicts(checks),
    }


def _unsaid(row: dict[str, Any], idea: dict[str, Any]) -> list[str] | None:
    """What the model added to an idea made from a note or a site post (M41S3).

    ``None`` when there is nothing to compare: another idea, or the operator's
    own wording.
    """
    from autonomedia.content.mentions import Ledger
    from autonomedia.content.render import idea_envelope
    from autonomedia.content.said import unsaid
    from autonomedia.core.database import (
        OPERATOR_PROVIDER,
        UnknownNote,
        get_note,
        site_post_at,
    )

    if row.get("provider") == OPERATOR_PROVIDER:
        return None
    said: list[str] = []
    if note_id := idea.get("source_note_id"):
        with suppress(UnknownNote):
            said.append(get_note(note_id)["text"])
    if post := site_post_at(str(idea.get("link_url") or "")):
        said += [post["title"], post["description"]]
    if not said:
        return None
    envelope = idea_envelope(idea)
    said += [str(idea.get(key) or "") for key in ("topic", "base_content")]
    said += [envelope["link"] or "", *envelope["hashtags"]]
    said += [f"@{str(name).lstrip('@')}" for name in envelope["mentions"]]
    return unsaid(row["body"], said, ledger=Ledger())


def _image_check(media_id: str) -> Check:
    """Review check ``image`` (M32S1): the draft's image has alt text."""
    from autonomedia.core.database import get_media

    media = get_media(media_id)
    if media is None:
        return Check("image", False, "the draft's image is missing; redraft it")
    alt = str(media["alt_text"] or "").strip()
    return Check(
        "image",
        bool(alt),
        f"alt text, {len(alt)} characters" if alt else "the image has no alt text",
    )


def status(now: datetime | None = None) -> dict[str, Any]:
    """What the reserve is doing: switch, rate, short pairs and queued jobs."""
    short = needs()
    return {
        "reserve": settings.variant_reserve,
        "per_hour": settings.rewrite_per_hour,
        "used_last_hour": calls_last_hour(now),
        "paused_reason": paused_reason(),
        "short": short,
        "missing": sum(row["need"] for row in short),
        "queued": jobs.active(JOB_KIND),
    }


__all__ = [
    "JOB_KIND",
    "calls_last_hour",
    "checks_for",
    "draft_checks",
    "earlier_posts",
    "handle",
    "needs",
    "paused_reason",
    "plan",
    "ready",
    "status",
]
