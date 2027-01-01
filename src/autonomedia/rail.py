"""One payload for the left panel: ``GET /api/rail``.

The panel polls this every 20 s, so it reads only local state: the database,
the session files and the heartbeat. It never launches a browser; a platform's
session state comes from ``core/sessions.py``, the one session truth.

``window`` is the posting-window state the scheduler uses (P5.1): open or
not, when it closes, when the next opens.
``recurring_overdue`` and ``runway_days`` come from
``stats.rail_counts`` so the panel and the Results page never disagree.

``alerts`` are the rules in ``alerts.py`` that hold right now (P5.5);
``incidents`` are the warning and error events of the last 24 h. ``needs`` are
the cards made from both and from the counts (``today.needs``, M37S1): what the
operator should do now.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia import (
    __version__,
    alerts,
    campaigns,
    frequency,
    reserve,
    review_steps,
    stats,
    timeline,
    today,
    writing,
)
from autonomedia.core import events, first_post, jobs, sessions
from autonomedia.core.config import CONNECTABLE_PLATFORMS, PLATFORM_META, registry
from autonomedia.core.config import settings as runtime_settings
from autonomedia.core.content_state import (
    DRAFT,
    FAILED,
    NEEDS_REVIEW,
    PAUSED,
    content_state,
)
from autonomedia.core.database import (
    count_stuck_articles,
    list_contents,
    runtime_flag,
    schedule_snapshot,
)
from autonomedia.core.status import EXPIRED, GREEN, UNINITIALIZED
from autonomedia.core.timeutil import heartbeat_is_stale, in_rolling_day, parse_utc
from autonomedia.engagement import store as engagement_store
from autonomedia.observe import store as observe_store
from autonomedia.progress import delegation
from autonomedia.scheduler import schedule_view

# A live tick probes every platform and may hold a composer open before it
# beats again; this much beyond two ticks is still "running".
INCIDENT_WINDOW = timedelta(hours=24)
INCIDENT_LIMIT = 10
#: Newest events of the window looked through for incidents.
INCIDENT_SCAN = 200
REWRITE_PROBLEMS = frozenset({"rewrite.failed", "rewrite.rejected"})
ACTIVITY_LIMIT = 5
#: Posts and replies the panel shows.
NEXT_POSTS_SHOWN = 2
REPLIES_SHOWN = 2
#: The reason of a platform that is switched off; rail.js compares it.
TURNED_OFF = "turned off"
#: The panel shows forecast times only while the forecast is this young.
NEXT_POSTS_MAX_AGE = timedelta(minutes=30)


def scheduler_state(raw: str | None, now: datetime) -> dict[str, Any]:
    """``never`` / ``running`` / ``stale`` / ``stopped`` from the heartbeat."""
    tick = runtime_settings.sched_tick_seconds
    try:
        beat = json.loads(raw) if raw else None
    except ValueError:
        beat = None
    at = parse_utc(beat.get("ts")) if isinstance(beat, dict) else None
    if not isinstance(beat, dict) or at is None:
        return {"state": "never", "loop": None, "last_beat": None, "age_seconds": None}
    age = max(0.0, (now - at).total_seconds())
    if beat.get("state") == "stopped":
        state = "stopped"
    elif heartbeat_is_stale(age, tick):
        state = "stale"
    else:
        state = "running"
    return {
        "state": state,
        "loop": beat.get("state"),
        "last_beat": at.isoformat(),
        "age_seconds": round(age),
        "pid": beat.get("pid"),
    }


def _today(publishes: list[dict[str, Any]], platform: str, now: datetime) -> int:
    """Posts in the rolling 24 h the daily cap counts, as the scheduler does."""
    return sum(
        1
        for publish in publishes
        if publish["platform"] == platform
        and in_rolling_day(publish.get("last_posted_at"), now)
    )


def _platform_signal(
    platform: str,
    *,
    halt: str | None,
    platform_halt: str | None,
    publishable: set[str],
    paused: bool,
    state: dict[str, Any],
    confirmed: bool = True,
) -> tuple[str, str]:
    """``(signal, reason)``; the first rule that matches wins."""
    if platform not in publishable:
        return "grey", TURNED_OFF
    if not runtime_settings.publish_enabled:
        connected = state["status"] not in (UNINITIALIZED, EXPIRED)
        return "grey", (
            f"{'connected' if connected else 'not connected'}, publishing is locked"
        )
    if paused:
        return "grey", "paused"
    if halt:
        return "red", f"halted: {halt}"
    if platform_halt:
        return "red", f"halted: {platform_halt}"
    status = state["status"]
    if status == UNINITIALIZED:
        return "red", "not connected"
    if status == EXPIRED:
        return "red", state["reason"]
    if status == GREEN:
        if not confirmed:  # P2.4: ready, but no supervised first post yet
            return "amber", today.FIRST_POST_REASON
        return "green", state["reason"]
    return "amber", state["reason"]  # stale: checked again before a publish


def _incidents(now: datetime, publishable: set[str]) -> list[dict[str, Any]]:
    """Warnings and errors of the last day that still ask for attention.

    Left out: a platform that is turned off, and a failed rewrite or refresh
    the job has since written (it retries by itself).
    """
    since = now - INCIDENT_WINDOW
    kinds = [
        name
        for name, kind in events.KINDS.items()
        if kind.level in (events.WARNING, events.ERROR)
    ]
    written: dict[tuple[Any, Any], int] = {}
    for event in events.recent(INCIDENT_SCAN, kinds=["rewrite.generated"], since=since):
        written.setdefault((event["idea_id"], event["platform"]), event["id"])
    for event in events.recent(INCIDENT_SCAN, kinds=["refresh.written"], since=since):
        written.setdefault((event["idea_id"], event["data"].get("size")), event["id"])
    found = []
    for event in events.recent(INCIDENT_SCAN, kinds=kinds, since=since):
        if event["platform"] in CONNECTABLE_PLATFORMS and (
            event["platform"] not in publishable
        ):
            continue
        refresh = event["kind"] == "refresh.failed"
        about = event["data"].get("size") if refresh else event["platform"]
        pair = (event["idea_id"], about)
        if (refresh or event["kind"] in REWRITE_PROBLEMS) and written.get(
            pair, 0
        ) > event["id"]:
            continue
        found.append(_event_view(event))
    return found[:INCIDENT_LIMIT]


def _event_view(event: dict[str, Any]) -> dict[str, Any]:
    kind = events.KINDS.get(event["kind"])
    return {**event, "summary": kind.summary if kind else event["kind"]}


# What a background job is doing, in the activity bar's words.
JOB_LABELS = {
    "write": "writing a new idea's drafts",
    "refresh": "writing a refreshed text",
    "rewrite": "writing a fresh variant",
    "research": "researching hot topics",
    "engagement": "reading engagement",
}


def background() -> dict[str, Any]:
    """Queued and running jobs for the activity bar (one cheap query)."""
    active = jobs.active()
    running = [
        {
            "kind": job["kind"],
            "label": JOB_LABELS.get(job["kind"], job["kind"]),
            "platform": job["payload"].get("platform"),
            "idea_id": job["payload"].get("idea_id"),
        }
        for job in active
        if job["status"] == jobs.RUNNING
    ]
    return {
        "running": running,
        "queued": len(active) - len(running),
        # Ideas whose first drafts are on their way (M39S1).
        "writing": [job["key"] for job in active if job["kind"] == writing.JOB_KIND],
    }


def _next_posts(first: dict[str, Any] | None, now: datetime) -> list[dict[str, Any]]:
    """The next posts: from a recent forecast, else the scheduler's first row.

    A row that something other than time holds back is no next post.
    """
    picks = timeline.recent_picks(NEXT_POSTS_MAX_AGE.total_seconds(), now)
    if picks is None:
        waits = first is not None and first["state"] != "blocked"
        picks = [{**first, "at": first["next_due"]}] if first and waits else []
    return [
        {key: row[key] for key in ("at", "platform", "idea_id", "idea_topic")}
        for row in picks[:NEXT_POSTS_SHOWN]
    ]


def _replies() -> list[dict[str, Any]]:
    """The newest unread replies, short enough for one line each."""
    return [
        {key: row[key] for key in ("id", "platform", "author", "text")}
        for row in engagement_store.inbox(unread_only=True, limit=REPLIES_SHOWN)
    ]


def rail_payload(now: datetime | None = None) -> dict[str, Any]:
    """Build the rail's status payload in one read.

    It covers the scheduler mode, heartbeat and halts, the next due post, one
    signal per connectable platform, queue and inbox counts, active alerts,
    recent warning/error incidents and the latest activity events.

    Args:
        now: the instant to evaluate at; defaults to the current UTC time.

    Returns:
        A JSON-ready dict for the rail.
    """
    current = now or datetime.now(UTC)
    view = schedule_view(current)
    halt = runtime_flag("halt")
    halted_platforms = view["platform_halts"]
    publishable = set(runtime_settings.publishable_platforms)
    caps = runtime_settings.sched_platform_caps
    publishes = schedule_snapshot(current)["publishes"]  # covers at least 72 h
    paused_platforms = {
        row["platform"] for row in view["rows"] if row["platform_paused"]
    }

    states = sessions.all_states(current)
    trusted = first_post.confirmed_platforms()
    platforms = []
    for platform in CONNECTABLE_PLATFORMS:
        signal, reason = _platform_signal(
            platform,
            halt=halt,
            platform_halt=halted_platforms.get(platform),
            publishable=publishable,
            paused=platform in paused_platforms,
            state=states[platform],
            confirmed=platform in trusted,
        )
        meta = PLATFORM_META.get(platform)
        platforms.append(
            {
                "platform": platform,
                "label": meta.label if meta else platform,
                "signal": signal,
                "reason": reason,
                "session": states[platform]["status"],
                "today": _today(publishes, platform, current),
                "cap": caps.get(platform),
            }
        )

    running = [row for row in view["rows"] if not row["paused"] and row["next_due"]]
    first = running[0] if running else None
    next_up = (
        {
            "content_id": first["content_id"],
            "idea_id": first["idea_id"],
            "idea_topic": first["idea_topic"],
            "platform": first["platform"],
            "at": first["next_due"],
            "eligible": first["eligible"],
            "blocked_reason": first["blocked_reason"],
        }
        if first
        else None
    )

    drafts = [
        {**row, "state": content_state(row)}
        for row in list_contents(latest_only=True, limit=None)
    ]
    payload = stats.collect(days=1, now=current, view=view)
    facts = alerts.gather(current, view=view, stats_payload=payload, states=states)
    active = alerts.evaluate(facts)
    incidents = _incidents(current, publishable)
    review_ideas = review_steps.ideas_waiting(drafts)
    suggestions_open = observe_store.open_count()
    veto_waiting = len(delegation.waiting())
    ready = {platform for _, platform in facts.ready_pairs}
    states_found = [row["state"] for row in drafts if row["platform"] in publishable]
    cards = today.needs(
        today.Needs(
            alerts=active,
            review_ideas=review_ideas,
            empty_platforms=[name for name in facts.watched if name not in ready],
            unproven=states_found.count(NEEDS_REVIEW),
            failed=states_found.count(FAILED),
            veto_waiting=veto_waiting,
            first_posts=[
                row["platform"]
                for row in platforms
                if row["reason"] == today.FIRST_POST_REASON
            ],
            crowded=[row for row in frequency.fit() if row["over"]],
            unwritten=len(writing.stuck(current)),
            stuck_articles=count_stuck_articles(),
            no_platform=not publishable,
            timezone_unset=registry.resolve("timezone")[1] == "default",
            offers=campaigns.offers(),
            suggestions=suggestions_open,
            incidents=incidents,
        )
    )
    mode_value, mode_source = registry.resolve("scheduler_mode")

    return {
        "now": current.isoformat(),
        "version": __version__,
        "theme": registry.get("theme"),
        "safe_mode": registry.safe_mode(),
        "moved": registry.moved(),
        "place": registry.place(),
        "launched_by": runtime_settings.launched_by,
        "timezone": runtime_settings.timezone,
        "mode": {
            "value": mode_value,
            "source": "operator" if mode_source == "db" else mode_source,
        },
        "publish_enabled": runtime_settings.publish_enabled,
        "scheduler": {
            **scheduler_state(runtime_flag("heartbeat"), current),
            "tick_seconds": runtime_settings.sched_tick_seconds,
            "halted": halt,
            "platform_halts": halted_platforms,
        },
        "window": view["window"],
        "next_up": next_up,
        "next_posts": _next_posts(first, current),
        "needs": cards,
        "quiet_until": None if cards else today.quiet_until(facts),
        "replies": _replies(),
        "platforms": platforms,
        "counts": {
            "needs_approval": sum(1 for row in drafts if row["state"] == DRAFT),
            "review_ideas": review_ideas,
            "approved_queue": sum(
                1 for row in view["rows"] if row["content_state"] != PAUSED
            ),
            "reserve_missing": sum(row["need"] for row in reserve.needs()),
            "inbox_unread": engagement_store.unread_count(),
            "suggestions_open": suggestions_open,
            "veto_waiting": veto_waiting,
            **stats.rail_counts(payload),
        },
        "alerts": active,
        "incidents": incidents,
        "background": background(),
        "activity": [_event_view(event) for event in events.recent(ACTIVITY_LIMIT)],
    }
