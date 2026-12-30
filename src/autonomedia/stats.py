"""Operating statistics: what was posted, how publishing went, what is left.

One read-only function, :func:`collect`, feeds ``autonomedia stats``,
``GET /api/stats``, the Results page (Details) and two of the rail's counts, so every
surface shows the same numbers.

Sources:

* ``post_history`` for posts per day and recurring compliance: it holds every
  publish since the first install, before the event log existed.
* ``events`` for outcomes, click-to-proof time and probe refusals: only the
  event log separates an ambiguous outcome from a failure and pairs a claim
  with its proof.
* the schedule view for queue depth and fresh runway.

Recurring ideas are those of kind ``recurring`` (plan D2): each must reach
every platform it targets at least once per its longest gap, which is its own
``max_gap_days`` or the ``recurring_max_gap_days`` setting.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from autonomedia.core import events
from autonomedia.core.config import CONNECTABLE_PLATFORMS, PLATFORM_META
from autonomedia.core.config import settings as runtime_settings
from autonomedia.core.database import _db_lock, get_pool
from autonomedia.core.idea_kind import RECURRING, effective_max_gap_days
from autonomedia.core.targets import idea_targets
from autonomedia.core.timeutil import local_zone
from autonomedia.scheduler import schedule_view

DEFAULT_DAYS = 30
MAX_DAYS = 365
OUTCOMES = ("published", "failed", "needs_auth", "needs_review", "interrupted")


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text if "T" in text else text.replace(" ", "T"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _published_rows(since: datetime) -> list[dict[str, Any]]:
    """Published rows posted at or after ``since``: the window's own posts.

    Bounded by the window (audit E2): older history is read only as one row
    per recurring pair, by :func:`_last_recurring_publishes`.
    """
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT idea_id, platform, last_posted_at FROM post_history "
                "WHERE status = 'published' AND last_posted_at IS NOT NULL "
                "AND julianday(last_posted_at) >= julianday(?)",
                (since.isoformat(),),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def published_rows(since: datetime) -> list[dict[str, Any]]:
    """Published rows posted at or after ``since`` (``idea_id``, ``platform``,
    ``last_posted_at``); the streak and recap read these (M29S3)."""
    return _published_rows(since)


def _last_recurring_publishes() -> list[dict[str, Any]]:
    """The newest publish of every recurring idea × platform pair.

    One row per pair however long the history: compliance only needs when
    each pair last went out.
    """
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT p.idea_id, p.platform, "
                "MAX(julianday(p.last_posted_at)) AS newest, "
                "p.last_posted_at "
                "FROM post_history p JOIN ideas i ON i.id = p.idea_id "
                "WHERE p.status = 'published' AND p.last_posted_at IS NOT NULL "
                "AND i.kind = ? GROUP BY p.idea_id, p.platform",
                (RECURRING,),
            )
            .fetchall()
        )
    return [
        {
            "idea_id": row["idea_id"],
            "platform": row["platform"],
            "last_posted_at": row["last_posted_at"],
        }
        for row in rows
    ]


def _first_approvals() -> dict[tuple[str, str], datetime]:
    """When each idea x platform pair got its first approved draft."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT idea_id, platform, MIN(approved_at) AS approved_at "
                "FROM contents WHERE approved_at IS NOT NULL "
                "AND rejected_at IS NULL GROUP BY idea_id, platform"
            )
            .fetchall()
        )
    return {
        (row["idea_id"], row["platform"]): at
        for row in rows
        if (at := _parse(row["approved_at"])) is not None
    }


def _recurring_ideas() -> list[dict[str, Any]]:
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT id, topic, type, kind, max_gap_days, platforms FROM ideas "
                "WHERE kind = ? AND paused_at IS NULL AND archived_at IS NULL "
                "ORDER BY topic COLLATE NOCASE",
                (RECURRING,),
            )
            .fetchall()
        )
    ideas = []
    for row in rows:
        ideas.append(
            {
                **dict(row),
                "targets": idea_targets(row["platforms"]),
                "gap_days": effective_max_gap_days(dict(row)),
            }
        )
    return ideas


def _daily(published: list[dict[str, Any]], days: int, now: datetime) -> dict[str, Any]:
    zone = local_zone()
    today = now.astimezone(zone).date()
    dates = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
    index = {day: position for position, day in enumerate(dates)}
    rows = {platform: [0] * days for platform in CONNECTABLE_PLATFORMS}
    for publish in published:
        at = _parse(publish["last_posted_at"])
        if at is None:
            continue
        day: date = at.astimezone(zone).date()
        if day in index and publish["platform"] in rows:
            rows[publish["platform"]][index[day]] += 1
    return {"dates": [day.isoformat() for day in dates], "rows": rows}


def _outcomes(
    since: datetime,
) -> tuple[dict[str, Counter[str]], dict[str, list[float]]]:
    kinds = ["publish.claimed", *(f"publish.{name}" for name in OUTCOMES)]
    found = events.recent(100_000, kinds=kinds, since=since)
    outcomes: dict[str, Counter[str]] = defaultdict(Counter)
    claimed: dict[int, datetime] = {}
    proofs: dict[str, list[float]] = defaultdict(list)
    for event in reversed(found):  # oldest first, so a claim precedes its proof
        platform = event["platform"] or "unknown"
        at = _parse(event["ts"])
        name = event["kind"].split(".", 1)[1]
        if name == "claimed":
            outcomes[platform]["attempts"] += 1
            if event["attempt_id"] is not None and at is not None:
                claimed[int(event["attempt_id"])] = at
            continue
        outcomes[platform][name] += 1
        start = claimed.get(int(event["attempt_id"] or 0))
        if name == "published" and start is not None and at is not None:
            proofs[platform].append((at - start).total_seconds())
    return outcomes, proofs


def recurring_pairs(
    published: list[dict[str, Any]], now: datetime
) -> list[dict[str, Any]]:
    """Every recurring idea × targeted platform: when it last went out, when due.

    ``due_at`` is when the gap closes. A pair that never went out has its gap
    from its first approval on (M47: a first round is spread over weeks), and
    without an approved draft it is overdue at once (``None``). ``within`` says
    the gap is still open.
    """
    last: dict[tuple[str, str], datetime] = {}
    for publish in published:
        at = _parse(publish["last_posted_at"])
        key = (publish["idea_id"], publish["platform"])
        if at is not None and (key not in last or at > last[key]):
            last[key] = at
    approved = _first_approvals()
    pairs: list[dict[str, Any]] = []
    for idea in _recurring_ideas():
        window = timedelta(days=idea["gap_days"])
        for platform in idea["targets"]:
            seen = last.get((idea["id"], platform))
            start = seen or approved.get((idea["id"], platform))
            pairs.append(
                {
                    "idea_id": idea["id"],
                    "topic": idea["topic"],
                    "type": idea["type"],
                    "platform": platform,
                    "gap_days": idea["gap_days"],
                    "last_posted_at": seen.isoformat() if seen else None,
                    "due_at": (start + window).isoformat() if start else None,
                    "days_since": (now - seen).days if seen else None,
                    "within": start is not None and now - start <= window,
                }
            )
    return pairs


def recurring_due(now: datetime | None = None) -> list[dict[str, Any]]:
    """:func:`recurring_pairs` over everything published so far."""
    current = now or datetime.now(UTC)
    return recurring_pairs(_last_recurring_publishes(), current)


def _recurring(
    published: list[dict[str, Any]], now: datetime
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    overdue: list[dict[str, Any]] = []
    per_platform: dict[str, dict[str, Any]] = {}
    for pair in recurring_pairs(published, now):
        bucket = per_platform.setdefault(pair["platform"], {"targets": 0, "within": 0})
        bucket["targets"] += 1
        if pair["within"]:
            bucket["within"] += 1
            continue
        overdue.append(
            {
                key: pair[key]
                for key in (
                    "idea_id",
                    "topic",
                    "type",
                    "platform",
                    "gap_days",
                    "last_posted_at",
                    "days_since",
                )
            }
        )
    for bucket in per_platform.values():
        bucket["compliance_pct"] = round(100 * bucket["within"] / bucket["targets"])
    overdue.sort(
        key=lambda row: (row["days_since"] is not None, -(row["days_since"] or 0))
    )
    return overdue, per_platform


def runway_days(
    fresh: int, fresh_recurring: int, need: float, cap: int | None
) -> float | None:
    """How many days the fresh texts of a platform last; ``None`` without a cap.

    Recurring ideas go out at their own pace (M47), so their texts last
    ``need`` posts a day, never more than the cap. One-shot texts only add to
    that: together, all of them cannot go out faster than the cap allows.
    """
    if not cap:
        return None
    days = fresh / cap
    if need > 0:
        days = max(days, fresh_recurring / min(need, cap))
    return round(days, 1)


def collect(
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
    *,
    view: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Every statistic over the last ``days`` local days (recurring: 30 days).

    ``view`` is a schedule view the caller already built for ``now`` (the
    rail): it is reused instead of building a second one (audit E2).
    """
    days = max(1, min(int(days), MAX_DAYS))
    current = now or datetime.now(UTC)
    since = current - timedelta(days=days)
    in_window = [
        row
        for row in _published_rows(since)
        if (at := _parse(row["last_posted_at"])) is not None and at >= since
    ]
    posts = Counter(row["platform"] for row in in_window)
    outcomes, proofs = _outcomes(since)
    refusals = Counter(
        event["platform"]
        for event in events.recent(100_000, kinds=["probe.changed"], since=since)
        if event["data"].get("live") is False
    )
    crashes = len(events.recent(100_000, kinds=["probe.failed"], since=since))
    view = view if view is not None else schedule_view(current)
    queue: Counter[str] = Counter()
    fresh: Counter[str] = Counter()
    fresh_recurring: Counter[str] = Counter()
    for row in view["rows"]:
        if row["paused"]:
            continue
        queue[row["platform"]] += 1
        if not row["published_count"]:
            fresh[row["platform"]] += 1
            fresh_recurring[row["platform"]] += row["idea_kind"] == RECURRING
    caps = runtime_settings.sched_platform_caps
    publishable = set(runtime_settings.publishable_platforms)
    overdue, recurring = _recurring(_last_recurring_publishes(), current)

    platforms = []
    for platform in CONNECTABLE_PLATFORMS:
        counts = outcomes.get(platform, Counter())
        attempts = counts["attempts"]
        proof = proofs.get(platform, [])
        cap = caps.get(platform)
        meta = PLATFORM_META.get(platform)
        platforms.append(
            {
                "platform": platform,
                "label": meta.label if meta else platform,
                "publishable": platform in publishable,
                "posts": posts[platform],
                "attempts": attempts,
                "outcomes": {name: counts[name] for name in OUTCOMES},
                "ambiguous": counts["needs_review"] + counts["interrupted"],
                "success_rate": round(counts["published"] / attempts, 3)
                if attempts
                else None,
                "proof_seconds": {
                    "count": len(proof),
                    "median": round(statistics.median(proof), 1) if proof else None,
                    "max": round(max(proof), 1) if proof else None,
                },
                "probe_refusals": refusals[platform],
                "queue": queue[platform],
                "fresh": fresh[platform],
                "cap": cap,
                "runway_days": runway_days(
                    fresh[platform],
                    fresh_recurring[platform],
                    view["daily_need"].get(platform, 0.0),
                    cap,
                ),
                "recurring": recurring.get(
                    platform, {"targets": 0, "within": 0, "compliance_pct": None}
                ),
            }
        )

    targets = sum(bucket["targets"] for bucket in recurring.values())
    within = sum(bucket["within"] for bucket in recurring.values())
    return {
        "now": current.isoformat(),
        "days": days,
        "timezone": runtime_settings.timezone,
        "platforms": platforms,
        "daily": _daily(in_window, days, current),
        "recurring": {
            "window_days": runtime_settings.recurring_max_gap_days,
            "overdue": overdue,
            "compliance_pct": round(100 * within / targets) if targets else None,
        },
        "totals": {
            "posts": len(in_window),
            "attempts": sum(row["attempts"] for row in platforms),
            "ambiguous": sum(row["ambiguous"] for row in platforms),
            "probe_refusals": sum(refusals.values()),
            "probe_crashes": crashes,
            "queue": sum(queue.values()),
        },
    }


def rail_counts(payload: dict[str, Any]) -> dict[str, Any]:
    """The two rail counts, limited to platforms that publish.

    A compose-only platform never posts by itself, so its overdue targets and
    runway are not something the operator can act on from the queue.
    """
    publishable = {
        row["platform"] for row in payload["platforms"] if row["publishable"]
    }
    runways = [
        row["runway_days"]
        for row in payload["platforms"]
        if row["publishable"] and row["runway_days"] is not None
    ]
    return {
        "recurring_overdue": sum(
            1
            for row in payload["recurring"]["overdue"]
            if row["platform"] in publishable
        ),
        "runway_days": min(runways) if runways else None,
    }
