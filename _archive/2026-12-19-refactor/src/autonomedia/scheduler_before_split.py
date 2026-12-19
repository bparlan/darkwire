"""Content-paced scheduler and the explicit compose helper.

The scheduler is no longer a compose loop. It reads approved ``contents`` rows,
computes eligibility with injected time, and publishes at most one content per
tick through ``autonomedia.publish``. A dry tick only logs the choice.

Compose stays here as the explicit, no-submit preview used by the rail.
"""

import asyncio
import hashlib
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.content.drafts import ensure_draft
from autonomedia.core import events, first_post, sessions, windows
from autonomedia.core.config import load_settings, registry, settings
from autonomedia.core.content_state import content_state
from autonomedia.core.database import (
    async_has_compose_attempt,
    async_record_compose,
    clear_halt,
    halt_platform,
    mark_stale_attempts,
    pause_content,
    platform_halts,
    recent_failed_attempts,
    runtime_flag,
    schedule_snapshot,
    set_runtime_flag,
)
from autonomedia.core.idea_kind import effective_max_gap_days
from autonomedia.core.instance import AlreadyRunning, instance_lock
from autonomedia.core.logging import configure_logging, runtime_logging
from autonomedia.core.platform.base import ProfileMissing
from autonomedia.core.status import (
    EXPIRED,
    FAILED,
    NEEDS_AUTH,
    NEEDS_REVIEW,
    UNINITIALIZED,
)
from autonomedia.core.timeutil import local_zone
from autonomedia.platforms.bluesky.task_handler import BlueskyHandler
from autonomedia.platforms.facebook_pages.task_handler import FacebookPagesHandler
from autonomedia.platforms.farcaster.task_handler import FarcasterHandler
from autonomedia.platforms.lens.task_handler import LensHandler
from autonomedia.platforms.linkedin.task_handler import LinkedInHandler
from autonomedia.platforms.mastodon.task_handler import MastodonHandler
from autonomedia.platforms.nostr.task_handler import NostrHandler
from autonomedia.platforms.threads.task_handler import ThreadsHandler
from autonomedia.platforms.x.task_handler import XHandler

logger = logging.getLogger("autonomedia.scheduler")

HandlerType = (
    type[BlueskyHandler]
    | type[FacebookPagesHandler]
    | type[FarcasterHandler]
    | type[LinkedInHandler]
    | type[MastodonHandler]
    | type[NostrHandler]
    | type[LensHandler]
    | type[ThreadsHandler]
    | type[XHandler]
)
HANDLERS: dict[str, HandlerType] = {
    "mastodon": MastodonHandler,
    "linkedin": LinkedInHandler,
    "x": XHandler,
    "bluesky": BlueskyHandler,
    "threads": ThreadsHandler,
    "facebook_pages": FacebookPagesHandler,
    "farcaster": FarcasterHandler,
    "nostr": NostrHandler,
    "lens": LensHandler,
}

Publisher = Callable[[str, str], Awaitable[dict[str, Any]]]
Prober = Callable[[list[str]], Awaitable[list[dict[str, Any]]]]

# Stable jitter keeps a large queue from firing at the same midnight instant.
JITTER_MAX_SECONDS = 900
DEFAULT_COOLDOWN_HOURS = 168.0

SCHEDULER_MODES = ("off", "dry", "live")


def effective_mode() -> str:
    """The saved operator mode, otherwise the environment or default."""
    return settings.scheduler_mode


def set_mode(mode: str) -> str:
    """Persist an operator mode so the running loop picks it up next tick."""
    if mode not in SCHEDULER_MODES:
        raise ValueError(f"Unknown scheduler mode: {mode}")
    registry.save({"scheduler_mode": mode})
    return mode


def halt_scheduler(reason: str | None = None, platform: str | None = None) -> str:
    """Halt everything, or one ``platform``, with an operator-readable reason."""
    text = (reason or "").strip() or "operator halted from the rail"
    if platform is None:
        set_runtime_flag("halt", text)
    else:
        halt_platform(platform, text)
    return text


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse the two timestamp shapes SQLite writes, as aware UTC."""
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _jitter_seconds(content_id: str) -> int:
    digest = hashlib.sha256(content_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:2], "big") % (2 * JITTER_MAX_SECONDS + 1) - (
        JITTER_MAX_SECONDS
    )


RECURRING_LEAD_DAYS = 3.0


def repeat_interval_days(content: dict[str, Any], pool_size: int) -> float:
    """Return the repeat interval for one content at its current cycle count."""
    # ``or`` would turn an explicit 0 into a week; 0 means due next tick.
    cooldown_hours = content.get("cooldown_hours")
    base = (
        DEFAULT_COOLDOWN_HOURS if cooldown_hours is None else float(cooldown_hours)
    ) / 24
    soft_pool = float(settings.sched_soft_pool)
    stretch = max(1.0, pool_size / soft_pool)
    cycles = max(1, int(content.get("published_count") or 0))
    interval = base * stretch * (2 ** min(cycles - 1, 4))
    interval = min(interval, settings.sched_max_interval_days)
    gap = effective_max_gap_days(
        {"kind": content.get("idea_kind"), "max_gap_days": content.get("max_gap_days")}
    )
    if gap is not None:
        # D2: a recurring idea's cadence never outruns its promise; it comes
        # due RECURRING_LEAD_DAYS before the longest gap closes.
        interval = min(interval, max(gap - RECURRING_LEAD_DAYS, gap / 2))
    return float(interval)


def next_due(content: dict[str, Any], now: datetime) -> datetime:
    """Return the next eligible instant; a never-published content is due now."""
    count = int(content.get("published_count") or 0)
    if count == 0:
        return now
    last = _parse_timestamp(content.get("last_published_at"))
    if last is None:
        return now
    jitter = timedelta(seconds=_jitter_seconds(str(content["id"])))
    interval = timedelta(days=repeat_interval_days(content, int(content["pool_size"])))
    return last + interval + jitter


def lifetime_expires_at(content: dict[str, Any]) -> datetime | None:
    """When an idea's repeat window closes; ``None`` is evergreen.

    The clock starts at the idea's first published appearance, not at
    approval, so a draft waiting for review cannot burn its window.
    """
    days = content.get("lifetime_days")
    first = _parse_timestamp(content.get("idea_first_published_at"))
    if days is None or first is None:
        return None
    return first + timedelta(days=float(days))


def _in_window(publish: dict[str, Any], now: datetime, hours: float) -> bool:
    at = _parse_timestamp(publish.get("last_posted_at"))
    return at is not None and at >= now - timedelta(hours=hours)


# D3: a published variant is spent on its platform; it never posts again.
SPENT_REASON = "variant spent; a repeat needs a fresh rewrite"
# D5 (P5.1): outside every posting window nothing is due; it is not made up.
WINDOW_REASON = "outside the posting windows"

_REASON_ACTIONS: tuple[tuple[str, str], ...] = (
    ("halted:", "Clear the halt in Scheduler."),
    ("publishing is disabled", "Set PUBLISH_ENABLED=true to allow live posting."),
    ("compose-only", "This platform never posts automatically; compose it by hand."),
    ("platform health is not live", "Reconnect the platform session."),
    ("session is not connected", "Connect the platform session in Platforms."),
    ("session refused", "Reconnect the platform session in Platforms."),
    (
        "first post not confirmed",
        "Publish one post by hand, look at it, then confirm it in Platforms.",
    ),
    ("content paused", "Resume the draft in Contents."),
    ("idea paused", "Resume the idea in Ideas."),
    ("platform paused", "Resume the platform in Platforms."),
    ("daily cap reached", "Wait for the next day's cap."),
    ("minimum gap", "Wait for the pacing gap."),
    ("lifetime reached", "Raise the lifetime window or retire the idea."),
    ("repeat not due", "Wait for the next due time."),
    ("variant spent", "Write and approve a fresh rewrite for the next repeat."),
    (WINDOW_REASON, "Wait for the next posting window."),
    ("link used within the window", "Wait for the link window or change the link."),
)


def _next_action(reasons: list[str]) -> str | None:
    """Name the one operator action that clears the first blocker."""
    for reason in reasons:
        for prefix, action in _REASON_ACTIONS:
            if prefix in reason:
                return action
    return None


_TIMING_REASON_PREFIXES: tuple[str, ...] = (
    WINDOW_REASON,
    "platform minimum gap",
    "global minimum gap",
    "daily cap reached",
    "repeat not due",
    "link used within the window",
)


def _gate_state(
    reasons: list[str],
    *,
    paused: bool,
    mode: str,
    publish_enabled: bool,
) -> tuple[str, str | None]:
    """Classify one row for the UI: ready, waiting, blocked or paused.

    A paused row is never actionable. Timing reasons mean waiting; anything
    else is blocked. With no blocker, a mode other than live still publishes
    nothing, so the row is waiting on the scheduler mode.
    """
    if paused:
        return "paused", None
    if reasons:
        timing_only = all(
            any(prefix in reason for prefix in _TIMING_REASON_PREFIXES)
            for reason in reasons
        )
        return ("waiting" if timing_only else "blocked"), None
    if mode != "live":
        return "waiting", f"scheduler mode is {mode}"
    if not publish_enabled:
        return "waiting", "publishing is disabled (PUBLISH_ENABLED=false)"
    return "ready", None


def schedule_view(
    now: datetime | None = None,
    *,
    health: dict[str, bool] | None = None,
    check_session: bool = True,
    mode: str | None = None,
) -> dict[str, Any]:
    """Compute the queue; see ``_schedule_view``. Settings are read once."""
    with registry.snapshot():
        return _schedule_view(
            now, health=health, check_session=check_session, mode=mode
        )


def _schedule_view(
    now: datetime | None = None,
    *,
    health: dict[str, bool] | None = None,
    check_session: bool = True,
    mode: str | None = None,
) -> dict[str, Any]:
    """Compute the queue, next due instants and blocking reasons.

    ``health`` maps platform to the live probe verdict. When it is ``None`` the
    view can check the derived session status; ``check_session=False`` is for
    dry runs, which must work against an imported library with no profiles.
    ``mode`` overrides the persisted/env mode for a tick's own view.
    """
    current = now or datetime.now(UTC)
    snapshot = schedule_snapshot(current)
    contents = snapshot["contents"]
    publishes = snapshot["publishes"]
    halt = runtime_flag("halt")
    halted_platforms = platform_halts()
    trusted = first_post.confirmed_platforms()
    saved_mode, mode_source = registry.resolve("scheduler_mode")
    active_mode = mode or saved_mode
    window = windows.state(current, settings.posting_windows, settings.timezone)

    # The pool is the ideas in rotation on a platform, not its draft rows:
    # reserve variants and spent drafts of one idea must not stretch every
    # idea's cadence (the P5.3 simulation found a 59-day repeat this way).
    pool_ideas: dict[str, set[str]] = {}
    for content in contents:
        if content["paused_at"] is None and content["idea_paused_at"] is None:
            pool_ideas.setdefault(content["platform"], set()).add(content["idea_id"])
    pools = {platform: len(ideas) for platform, ideas in pool_ideas.items()}

    platform_last: dict[str, datetime] = {}
    global_last: datetime | None = None
    for publish in publishes:
        at = _parse_timestamp(publish.get("last_posted_at"))
        if at is None:
            continue
        if global_last is None or at > global_last:
            global_last = at
        previous = platform_last.get(publish["platform"])
        if previous is None or at > previous:
            platform_last[publish["platform"]] = at

    caps = settings.sched_platform_caps
    link_scope = settings.sched_link_window_scope
    states = sessions.all_states(current) if health is None and check_session else {}
    publishable = settings.publishable_platforms
    link_hours = settings.sched_link_window_hours

    # What every row of a platform or link shares, computed once per view.
    today_by_platform: dict[str, list[datetime]] = {}
    recent_by_link: dict[str, list[dict[str, Any]]] = {}
    for publish in publishes:
        at = _parse_timestamp(publish.get("last_posted_at"))
        if at is None:
            continue
        if _in_window(publish, current, 24):
            today_by_platform.setdefault(publish["platform"], []).append(at)
        link_used = (publish.get("link_url") or "").strip()
        if link_used and _in_window(publish, current, link_hours):
            recent_by_link.setdefault(link_used, []).append({**publish, "_at": at})
    for times in today_by_platform.values():
        times.sort()

    def claims_link(publish: dict[str, Any], content: dict[str, Any]) -> bool:
        """Whether a past publish counts against this content's link window."""
        if link_scope == "idea":
            return bool(publish.get("idea_id") == content["idea_id"])
        if link_scope == "platform":
            return bool(publish.get("platform") == content["platform"])
        return True

    # Link hold (P5.3 follow-up): a recurring pair close to breaking its
    # longest gap keeps its link to itself. Without it the idea's other
    # platforms reuse the link every few days, the shared link window keeps
    # the late pair blocked, and it misses its promise.
    holders: dict[str, list[dict[str, Any]]] = {}
    for content in contents:
        link = (content.get("link_url") or "").strip()
        slack = slack_days(content, current)
        if (
            link
            and slack is not None
            and slack <= RECURRING_LEAD_DAYS
            and int(content["published_count"] or 0) == 0
            and content["paused_at"] is None
            and content["idea_paused_at"] is None
            and content["platform_paused_at"] is None
            and content["platform"] in publishable
            and content["platform"] not in halted_platforms
        ):
            holders.setdefault(link, []).append(content)

    def held_for(content: dict[str, Any]) -> str | None:
        """The platform this row yields its link to, if any."""
        link = (content.get("link_url") or "").strip()
        for holder in holders.get(link, []):
            if holder["platform"] == content["platform"]:
                return None  # this platform is (or shares) the late pair
        for holder in holders.get(link, []):
            if claims_link({**holder, "link_url": link}, content):
                return str(holder["platform"])
        return None

    rows: list[dict[str, Any]] = []
    for content in contents:
        platform = content["platform"]
        pool_size = pools.get(platform, 0)
        # Repeats are paced per idea and platform, not per variant: a fresh
        # rewrite waits out the cadence its spent predecessor started (D3).
        enriched = {
            **content,
            "pool_size": pool_size,
            "published_count": content["pair_published_count"],
            "last_published_at": content["pair_last_published_at"],
        }
        due = next_due(enriched, current)
        next_eligible = due
        expires = lifetime_expires_at(content)
        retired = expires is not None and current >= expires
        reasons: list[str] = []

        if int(content["published_count"] or 0) > 0:
            reasons.append(SPENT_REASON)
        if not window["open"]:
            reasons.append(WINDOW_REASON)
            next_eligible = max(next_eligible, window["opens_at"])
        if halt:
            reasons.append(f"halted: {halt}")
        if platform in halted_platforms:
            reasons.append(f"platform halted: {halted_platforms[platform]}")
        if content["paused_at"] is not None:
            reasons.append("content paused")
        if content["idea_paused_at"] is not None:
            reasons.append("idea paused")
        if content["platform_paused_at"] is not None:
            reasons.append("platform paused")
        if platform not in settings.publishable_platforms:
            reasons.append(f"platform {platform} is compose-only (PUBLISH_PLATFORMS)")
        elif platform not in trusted:
            # P2.4: no automatic post before a supervised, confirmed first one.
            reasons.append("first post not confirmed")
        if active_mode == "live" and not settings.publish_enabled:
            reasons.append("publishing is disabled (PUBLISH_ENABLED=false)")
        if health is not None and health.get(platform) is not True:
            reasons.append("platform health is not live")
        if health is None and check_session:
            # One session truth (core/sessions.py). A stale session does not
            # block: the publish path checks it before anything is clicked.
            session = states.get(platform, {}).get("status", UNINITIALIZED)
            if session == UNINITIALIZED:
                reasons.append("session is not connected")
            elif session == EXPIRED:
                reasons.append("session refused; reconnect the platform")

        expiring = today_by_platform.get(platform, [])
        cap = caps.get(platform)
        if cap is not None and len(expiring) >= cap:
            reasons.append(f"daily cap reached ({len(expiring)}/{cap})")
            if cap > 0 and len(expiring) >= cap:
                cap_until = expiring[len(expiring) - cap] + timedelta(hours=24)
                next_eligible = max(next_eligible, cap_until)
        last_platform = platform_last.get(platform)
        if last_platform:
            gap_until = last_platform + timedelta(
                minutes=settings.sched_min_gap_minutes
            )
            if current < gap_until:
                reasons.append("platform minimum gap")
                next_eligible = max(next_eligible, gap_until)
        if global_last:
            global_until = global_last + timedelta(
                minutes=settings.sched_global_gap_minutes
            )
            if current < global_until:
                reasons.append("global minimum gap")
                next_eligible = max(next_eligible, global_until)
        if retired:
            reasons.append("lifetime reached")
        holder = held_for(content)
        if holder:
            reasons.append(
                f"link held for {holder}: its longest gap closes within "
                f"{RECURRING_LEAD_DAYS:g} d"
            )
        if current < due:
            reasons.append("repeat not due")
        link = (content.get("link_url") or "").strip()
        if link:
            link_times = [
                publish["_at"]
                for publish in recent_by_link.get(link, [])
                if claims_link(publish, content)
            ]
            if link_times:
                reasons.append("link used within the window")
                link_until = max(link_times) + timedelta(hours=link_hours)
                next_eligible = max(next_eligible, link_until)

        paused = (
            content["paused_at"] is not None
            or content["idea_paused_at"] is not None
            or content["platform_paused_at"] is not None
        )
        state, state_reason = _gate_state(
            reasons,
            paused=paused,
            mode=active_mode,
            publish_enabled=settings.publish_enabled,
        )
        rows.append(
            {
                "content_id": content["id"],
                "idea_id": content["idea_id"],
                "idea_topic": content["idea_topic"],
                "platform": platform,
                "spec_id": content["spec_id"],
                "body": content["body"],
                "approved_at": content["approved_at"],
                "content_paused": content["paused_at"] is not None,
                "idea_paused": content["idea_paused_at"] is not None,
                "platform_paused": content["platform_paused_at"] is not None,
                "paused": paused,
                "next_due": None if paused else next_eligible.isoformat(),
                "cooldown_hours": content.get("cooldown_hours"),
                "lifetime_days": content.get("lifetime_days"),
                "expires_at": expires.isoformat() if expires else None,
                "retired": retired,
                "published_count": int(content["published_count"] or 0),
                "last_published_at": content["last_published_at"],
                "last_published_url": content["last_published_url"],
                "idea_kind": content.get("idea_kind"),
                "overdue_days": _json_days(overdue_days(content, current)),
                "slack_days": slack_days(content, current),
                "rank": None,
                "turn_seed": None,
                "eligible": not reasons,
                "content_state": content_state(content, eligible=not reasons),
                "state": state,
                "state_reason": state_reason,
                "actionable": state == "ready",
                "blocked_reason": reasons[0] if reasons else None,
                "blocks": reasons,
                "next_action": (
                    f"Clear the {platform} halt in Scheduler."
                    if reasons and reasons[0].startswith("platform halted:")
                    else _next_action(reasons)
                ),
            }
        )

    # The ranked eligible rows lead, in the order they will go (P5.2); the
    # rest follow by when they become due.
    rank_eligible(rows, platform_last, current)
    rows.sort(
        key=lambda row: (
            row["rank"] is None,
            row["rank"] or 0,
            _parse_timestamp(row["next_due"]) or current,
            _parse_timestamp(row["approved_at"]) or current,
            row["content_id"],
        )
    )
    row_counts: dict[str, int] = {
        "rows": len(rows),
        "actionable": sum(1 for row in rows if row["actionable"]),
    }
    for state in ("paused", "ready", "waiting", "blocked"):
        row_counts[state] = sum(1 for row in rows if row["state"] == state)
    return {
        "now": current.isoformat(),
        "mode": active_mode,
        "configured_mode": registry.fallback("scheduler_mode")[0],
        "mode_source": "operator" if mode_source == "db" else mode_source,
        "publish_enabled": settings.publish_enabled,
        "publishable_platforms": sorted(publishable),
        "halted": halt,
        "platform_halts": halted_platforms,
        "window": _window_view(window),
        "rows": rows,
        "counts": {**snapshot["counts"], **row_counts},
    }


def _json_days(days: float | None) -> float | str | None:
    """Overdue days as JSON: ``inf`` (never shown) becomes ``"never shown"``."""
    if days is None:
        return None
    return "never shown" if days == float("inf") else round(days, 2)


def turn_seed(day: str, platform: str) -> str:
    """D4: the day's seed for one platform's turn order (logged with a decision)."""
    return f"{day}:{platform}"


def _turn_key(seed: str, content_id: str) -> str:
    """A content's place in the seeded shuffle: stable all day, new each day."""
    return hashlib.sha256(f"{seed}:{content_id}".encode()).hexdigest()


def overdue_days(content: dict[str, Any], now: datetime) -> float | None:
    """Days a recurring pair is past its longest gap; ``None`` when not overdue.

    A recurring idea never shown on the platform is overdue (``inf``): it owes
    its first appearance. One-shot ideas are never overdue.
    """
    gap = effective_max_gap_days(
        {"kind": content.get("idea_kind"), "max_gap_days": content.get("max_gap_days")}
    )
    if gap is None:
        return None
    last = _parse_timestamp(content.get("pair_last_published_at"))
    if last is None:
        return float("inf")
    since = (now - last).total_seconds() / 86400
    return since - gap if since >= gap else None


def slack_days(content: dict[str, Any], now: datetime) -> float | None:
    """Days left before a recurring pair breaks its longest gap.

    ``None`` for a one-shot idea or a pair never shown (that one is already
    overdue); negative once overdue.
    """
    gap = effective_max_gap_days(
        {"kind": content.get("idea_kind"), "max_gap_days": content.get("max_gap_days")}
    )
    last = _parse_timestamp(content.get("pair_last_published_at"))
    if gap is None or last is None:
        return None
    return round(gap - (now - last).total_seconds() / 86400, 3)


def rank_eligible(
    rows: list[dict[str, Any]],
    platform_last: dict[str, datetime],
    now: datetime,
) -> None:
    """Rank the eligible rows in place (plan P5.2): who posts next.

    1. Overdue recurring pairs, most overdue first (never shown first).
    2. Recurring pairs at risk: within ``RECURRING_LEAD_DAYS`` of their
       longest gap, least time left first. Without this tier a busy
       platform (more due pairs than its daily cap) leaves the pick to the
       shuffle, and an unlucky pair can lose every draw until it is late.
    3. Then turn-taking: the platform that posted longest ago (or never) goes
       first, and within it ideas follow the day's seeded shuffle
       (``turn_seed``: local date and platform), so the order varies daily
       but is reproducible.
    Caps, gaps and windows already decided eligibility; ranking never
    overrides them.
    """
    day = now.astimezone(local_zone()).date().isoformat()
    epoch = datetime.min.replace(tzinfo=UTC)
    eligible = [row for row in rows if row["eligible"]]
    for row in eligible:
        row["turn_seed"] = turn_seed(day, row["platform"])

    def urgency(row: dict[str, Any]) -> tuple[int, float]:
        days = row["overdue_days"]
        if days is not None:
            return 0, -(float("inf") if days == "never shown" else float(days))
        slack = row.get("slack_days")
        if slack is not None and slack <= RECURRING_LEAD_DAYS:
            return 1, float(slack)
        return 2, 0.0

    eligible.sort(
        key=lambda row: (
            urgency(row),
            platform_last.get(row["platform"], epoch),
            _turn_key(row["turn_seed"], row["content_id"]),
        )
    )
    for position, row in enumerate(eligible, start=1):
        row["rank"] = position


def _window_view(window: dict[str, Any]) -> dict[str, Any]:
    """The window state with ISO instants, as the API and rail show it."""
    return {
        "always": window["always"],
        "open": window["open"],
        "closes_at": window["closes_at"].isoformat() if window["closes_at"] else None,
        "opens_at": window["opens_at"].isoformat() if window["opens_at"] else None,
        "windows": settings.posting_windows,
        "timezone": settings.timezone,
    }


def select_next(view: dict[str, Any]) -> dict[str, Any] | None:
    """Pick the first-ranked eligible row (P5.2); ``None`` when nothing is due."""
    return next((row for row in view["rows"] if row["eligible"]), None)


async def run_tick(
    *,
    mode: str | None = None,
    now: datetime | None = None,
    health: dict[str, bool] | None = None,
    publisher: Publisher | None = None,
) -> dict[str, Any] | None:
    """Run one scheduling tick and return the chosen row or ``None``.

    ``dry`` never claims or publishes. ``live`` requires ``PUBLISH_ENABLED``
    and a handler enabled in ``PUBLISH_PLATFORMS``.
    """
    current = now or datetime.now(UTC)
    active_mode = mode or effective_mode()
    stale = mark_stale_attempts() if active_mode == "live" else 0
    if stale:
        logger.error("Halted: %s interrupted publish attempt(s) need review", stale)

    view = schedule_view(
        current,
        health=health,
        check_session=active_mode != "dry",
        mode=active_mode,
    )
    selected = select_next(view)
    if selected is None:
        return None

    def decide(action: str) -> None:
        events.record_decision(
            selected["content_id"],
            selected["platform"],
            mode=active_mode,
            action=action,
            next_due=selected.get("next_due"),
            rank=selected.get("rank"),
            overdue_days=selected.get("overdue_days"),
            turn_seed=selected.get("turn_seed"),
        )

    if active_mode == "dry":
        decide("would_publish")
        logger.info(
            "Dry run: would publish %s on %s (next due %s)",
            selected["content_id"],
            selected["platform"],
            selected["next_due"],
        )
        return selected
    if active_mode != "live":
        return None
    if not settings.publish_enabled:
        decide("publish_disabled")
        logger.info(
            "Publish disabled; selected %s without acting", selected["content_id"]
        )
        return None
    if selected["platform"] not in settings.publishable_platforms:
        decide("compose_only")
        logger.info(
            "Platform %s is compose-only; selected content stays queued",
            selected["platform"],
        )
        return None

    if publisher is None:
        from autonomedia.publish import run_publish

        publisher = run_publish
    decide("publish")
    result = await publisher(selected["content_id"], "scheduler")
    outcome = result.get("outcome")
    if outcome == FAILED:
        failures = recent_failed_attempts(
            selected["content_id"], since=current - timedelta(hours=24)
        )
        if failures >= 3:
            pause_content(selected["content_id"])
            halt_platform(selected["platform"], "content failed three times today")
            logger.error(
                "Halted after %s failed attempts on %s",
                failures,
                selected["content_id"],
            )
    if outcome in (NEEDS_AUTH, NEEDS_REVIEW):
        # finish_publish_attempt already halted the platform; say why here too.
        logger.error("Halted after %s on %s", outcome, selected["content_id"])
    return selected


async def _pause(stop: asyncio.Event | None, seconds: float) -> None:
    """Sleep one tick, or less when the process is shutting down."""
    if stop is None:
        await asyncio.sleep(seconds)
        return
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


async def run_scheduler(
    *,
    mode: str | None = None,
    publisher: Publisher | None = None,
    prober: Prober | None = None,
    stop: asyncio.Event | None = None,
) -> None:
    """Loop until ``stop`` is set: check due sessions, select one content, sleep.

    Sessions are checked only when due (``sessions.probe_due``), not every
    tick: a full probe opens one browser per platform. The publish path checks
    the chosen platform again unless it was verified in the last hour.
    ``stop`` is checked only between ticks, so shutdown never interrupts a
    publish halfway; without it the loop runs until cancelled.
    """
    last_pass: datetime | None = None
    while stop is None or not stop.is_set():
        active_mode = mode or effective_mode()
        now = _now()
        woke = woke_from_sleep(last_pass, now)
        last_pass = now
        if woke and active_mode != "off":
            # D5 (P5.1): no catch-up. This pass publishes nothing; the next
            # publish re-checks its session, and closed windows stay missed.
            _beat("woke", active_mode)
            await _pause(stop, settings.sched_tick_seconds)
            continue
        if active_mode != "off":
            await _check_sessions(prober)
        if runtime_flag("halt"):
            logger.error("Scheduler halted: %s", runtime_flag("halt"))
            _beat("halted", active_mode)
            await _pause(stop, settings.sched_tick_seconds)
            continue
        if active_mode == "off":
            logger.info("Scheduler off; nothing selected")
            _beat("off", active_mode)
            await _pause(stop, settings.sched_tick_seconds)
            continue
        _beat("ticking", active_mode)
        try:
            await run_tick(mode=active_mode, publisher=publisher)
        except Exception:  # noqa: BLE001 - keep the loop alive
            logger.exception("Scheduler tick failed")
            _beat("tick_failed", active_mode)
        else:
            _beat("ticked", active_mode)
        await _pause(stop, settings.sched_tick_seconds)
    _beat("stopped", mode)
    logger.info("Scheduler stopped")


def _now() -> datetime:
    """The loop's clock: wall time, which keeps running while the Mac sleeps."""
    return datetime.now(UTC)


def woke_from_sleep(last_pass: datetime | None, now: datetime) -> bool:
    """A pass gap over twice the tick means the machine slept (plan §4).

    Records ``scheduler.woke`` with the gap and the windows missed in it, and
    stamps ``woke_at`` so the next publish re-checks its session first.
    """
    if last_pass is None:
        return False
    gap = now - last_pass
    if gap <= timedelta(seconds=2 * settings.sched_tick_seconds):
        return False
    missed = windows.closed_between(
        last_pass, now, settings.posting_windows, settings.timezone
    )
    with suppress(Exception):
        set_runtime_flag("woke_at", now.isoformat())
    _record_quietly(
        "scheduler.woke", gap_seconds=int(gap.total_seconds()), windows_missed=missed
    )
    logger.info(
        "Woke after %ss; %s posting window(s) missed", int(gap.total_seconds()), missed
    )
    return True


async def _check_sessions(prober: Prober | None) -> None:
    """Run the session check job; a failure is recorded, never fatal."""
    try:
        await sessions.run_probe_job(prober=prober)
    except Exception as exc:  # noqa: BLE001 - the loop must keep running
        logger.exception("Session check failed")
        _record_quietly("probe.failed", error=f"{type(exc).__name__}: {exc}")


def _beat(state: str, mode: str | None) -> None:
    """Write the heartbeat the rail reads; a failed write never ends the loop.

    One ``runtime_flags`` row, overwritten each pass, so it works whether the
    loop runs inside the app or as a standalone process.
    """
    beat = {
        "ts": datetime.now(UTC).isoformat(),
        "state": state,
        "mode": mode,
        "pid": os.getpid(),
        "tick_seconds": settings.sched_tick_seconds,
    }
    try:
        set_runtime_flag("heartbeat", json.dumps(beat))
    except Exception:  # noqa: BLE001 - the rail shows stale instead
        logger.exception("Could not write the scheduler heartbeat")


def _record_quietly(kind: str, **data: Any) -> None:
    """Record an event from the loop's error path; never let it end the loop."""
    try:
        events.record(kind, **data)
    except Exception:  # noqa: BLE001 - already handling a failure
        logger.exception("Could not record %s", kind)


def reset_halt(platform: str | None = None) -> None:
    """Clear one platform's halt, or the global one; for the API and CLI."""
    clear_halt(platform)


# --- Explicit compose (no submit path) --------------------------------------
def _target_platforms(idea: dict[str, Any]) -> list[str]:
    raw = idea["platforms"]
    return json.loads(raw) if isinstance(raw, str) else list(raw or [])


async def compose_platform(
    idea: dict[str, Any], platform: str, *, require_verified: bool = True
) -> bool:
    """Compose one platform; return True when the composer accepted the draft."""
    idea_id = idea["id"]
    if require_verified:
        verifications = json.loads(idea.get("verification_status") or "{}")
        if not verifications.get(platform, {}).get("verified", False):
            return False
    handler_class = HANDLERS.get(platform)
    if not handler_class:
        logger.error(f"No handler for platform {platform}")
        return False
    state = sessions.session_state(platform)
    if not sessions.usable(state):
        logger.warning(
            f"Idea {idea_id} skipped {platform}: session is {state['status']} "
            f"({state['reason']}); run `autonomedia connect {platform}`"
        )
        return False
    draft = await ensure_draft(idea, platform)
    if await async_has_compose_attempt(idea_id, platform, draft["id"]):
        logger.info(
            f"Idea {idea_id} {platform}: draft {draft['spec_id']} already "
            "composed; nothing submitted"
        )
        return True
    handler = handler_class(str(settings.profile_dir(platform)), task_id=idea_id)
    try:
        result = await handler.compose(draft["body"], options={})
    except ProfileMissing as e:
        logger.warning(f"Idea {idea_id} skipped {platform}: {e}")
        return False
    except Exception as e:
        logger.exception(f"Failed to compose idea {idea_id} for {platform}: {e}")
        await async_record_compose(
            idea_id, platform, success=False, error=str(e), content_id=draft["id"]
        )
        return False
    await async_record_compose(
        idea_id,
        platform,
        success=True,
        content_id=draft["id"],
        observed_text=result.get("observed_text"),
        evidence_path=result.get("evidence_path"),
    )
    if not result.get("text_matches", True):
        logger.warning(
            f"Idea {idea_id} {platform}: composer text differs from the stored "
            f"draft; evidence at {result.get('evidence_path')}"
        )
    logger.info(
        f"Composed idea {idea_id} for {platform} from {draft['spec_id']}; "
        f"evidence {result.get('evidence_path')}"
    )
    return True


async def process_idea(
    idea: dict[str, Any], platforms: list[str] | None = None
) -> None:
    """Compose one idea on each verified platform with a green connection."""
    composed = 0
    for platform in platforms or _target_platforms(idea):
        if await compose_platform(idea, platform, require_verified=platforms is None):
            composed += 1
        await asyncio.sleep(1)

    if composed:
        logger.info(
            f"Idea {idea['id']} composed on {composed} platform(s); nothing submitted"
        )


def run_standalone(mode: str | None = None) -> None:
    """Run only the loop, without the web app; refused while the app runs."""
    try:
        with instance_lock(role="scheduler"):
            runtime_logging()  # the lock holder is the log file's only writer
            events.record("app.started", role="scheduler")
            clean = False
            try:
                asyncio.run(run_scheduler(mode=mode))
                clean = True
            finally:  # Ctrl-C is how a standalone loop usually ends
                _record_quietly("app.stopped", role="scheduler", clean=clean)
    except AlreadyRunning as exc:
        sys.stderr.write(f"{exc}; it already runs the scheduler.\n")
        raise SystemExit(1) from None


def main() -> None:
    """Run the scheduler loop until interrupted."""
    load_settings()
    configure_logging()
    run_standalone()


if __name__ == "__main__":
    main()
