"""The weekly recap: last week against the operator's own 90 days (M29S3).

Personal bests, never a leaderboard: each number is compared with the
operator's weekly average over the 90 days before that week, and at most one
suggestion card is named. Nothing is sent anywhere; the dashboard shows it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from autonomedia.core.config import settings

#: Days of history the baseline averages over.
BASELINE_DAYS = 90
#: Auto-approved drafts of the week shown again in the recap (M31S2).
AUTO_SAMPLE = 3
METRICS = ("posts", "engagement", "replies_read")


def _zone() -> ZoneInfo:
    try:
        return ZoneInfo(settings.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _sums(
    rows: list[dict[str, Any]], start: datetime, end: datetime
) -> tuple[int, int]:
    posts = engagement = 0
    for row in rows:
        at = datetime.fromisoformat(str(row["posted_at"]))
        if start <= at < end:
            posts += 1
            engagement += sum(
                int(row.get(k) or 0) for k in ("likes", "reposts", "replies")
            )
    return posts, engagement


def recap(now: datetime | None = None) -> dict[str, Any]:
    """Last complete week's numbers, the 90-day weekly baseline, and deltas.

    Returns:
        ``{"week_start", "week_end", "baseline_days", "numbers": {name:
        {"week", "baseline", "delta_pct"}}, "suggestion", "auto_approved_sample"}``.
    """
    from autonomedia.engagement import store
    from autonomedia.observe import store as observe_store

    zone = _zone()
    current_time = now or datetime.now(UTC)
    today = current_time.astimezone(zone).date()
    week_start_day = today - timedelta(days=today.weekday() + 7)
    week_start = datetime.combine(week_start_day, datetime.min.time(), zone)
    week_end = week_start + timedelta(weeks=1)
    base_start = week_start - timedelta(days=BASELINE_DAYS)
    # ``posts_with_metrics`` counts days back from the real clock.
    days_back = (datetime.now(UTC) - base_start).days + 1
    rows = store.posts_with_metrics(days_back)
    week_posts, week_engagement = _sums(rows, week_start, week_end)
    base_posts, base_engagement = _sums(rows, base_start, week_start)
    weeks = BASELINE_DAYS / 7
    values = {
        "posts": (week_posts, base_posts / weeks),
        "engagement": (week_engagement, base_engagement / weeks),
        "replies_read": (
            store.read_between(week_start, week_end),
            store.read_between(base_start, week_start) / weeks,
        ),
    }
    numbers = {
        name: {
            "week": week,
            "baseline": round(base, 1),
            "delta_pct": round(100 * (week - base) / base) if base else None,
        }
        for name, (week, base) in values.items()
    }
    best = observe_store.list_cards(limit=1)
    from autonomedia.core.database import auto_approved_since

    sample = [
        {
            "id": row["id"],
            "platform": row["platform"],
            "topic": row["idea_topic"],
            "body": row["body"],
            "rejected": bool(row["rejected_at"]),
        }
        for row in auto_approved_since(week_start.astimezone(UTC).isoformat())
        if (datetime.fromisoformat(str(row["auto_approved_at"])) < week_end)
    ][:AUTO_SAMPLE]
    return {
        "week_start": week_start_day.isoformat(),
        "week_end": (week_start_day + timedelta(days=6)).isoformat(),
        "baseline_days": BASELINE_DAYS,
        "numbers": numbers,
        "suggestion": {"id": best[0]["id"], "title": best[0]["title"]}
        if best
        else None,
        "auto_approved_sample": sample,
    }


__all__ = ["BASELINE_DAYS", "METRICS", "recap"]
