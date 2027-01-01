"""The schedule view: every approved draft with its gates, state and rank."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Any

from autonomedia.content.checks import publish_blocker
from autonomedia.content.mentions import Ledger
from autonomedia.core import events, first_post, sessions, windows
from autonomedia.core.config import registry, settings
from autonomedia.core.content_state import content_state
from autonomedia.core.database import (
    platform_halts,
    runtime_flag,
    schedule_snapshot,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.core.status import (
    EXPIRED,
    NEEDS_REVIEW,
    UNINITIALIZED,
)
from autonomedia.core.timeutil import local_zone
from autonomedia.media.gate import media_blocker
from autonomedia.scheduler.pacing import (
    CATCH_UP_DAYS,
    RECURRING_LEAD_DAYS,
    REUSE_AFTER_DAYS,
    _in_window,
    _json_days,
    _parse_timestamp,
    campaign_waits,
    day_is_full,
    lifetime_expires_at,
    next_due,
    overdue_days,
    platforms_with_room,
    pool_sizes,
    posts_needed,
    repeat_interval_days,
    reuse_from,
    slack_days,
)
from autonomedia.scheduler.pins import (
    AHEAD,
    KEPT_FREE_REASON,
    NOW,
    PIN_REASON,
    in_the_way,
    pin_phase,
    pin_time,
)
from autonomedia.scheduler.ranking import rank_eligible
from autonomedia.scheduler.timing import calm_day, pause_after, starts_at
from autonomedia.site.feed import on_site

# D3: a published variant is spent on its platform; it never posts again.
SPENT_REASON = "variant spent; a repeat needs a fresh rewrite"


#: M36S3: the same words went out on this platform before.
REUSE_REASON = f"same text posted within {REUSE_AFTER_DAYS} days"
NO_REUSE_REASON = "platform does not allow the same text twice"


#: M38: a campaign's texts take turns, and one topic spreads over the days.
CAMPAIGN_REASONS = {
    "turn": "another text of this campaign has its turn",
    "spread": "this topic posted elsewhere recently",
    "share": "today already has its share of posts",
}


# D5 (P5.1): outside every posting window nothing is due; it is not made up.
WINDOW_REASON = "outside the posting windows"
#: The window is open, but this platform starts a little later in it.
START_REASON = "starts a little later in this window"


# Audit A1: the latest attempt clicked Publish but proved nothing (or was
# interrupted). The post may be live, so the loop never posts it again; the
# operator records the link or retries by hand.
NEEDS_REVIEW_REASON = "last attempt needs review"
#: M42S2: the draft links to a post that left the operator's site.
GONE_REASON = "the linked post is no longer on your site"
#: M31S2: an auto-approved draft waits out the operator's veto window.
VETO_REASON = "auto-approved: veto window"


# Audit D4: a tick's publish was refused (or raised); the row steps aside for
# ``PASS_OVER_HOLD`` so the rows behind it can post. A timing reason, so the
# rail, ``/api/schedule`` and the forecast show what the tick will do.
PASSED_OVER_REASON = "stepping aside after a refused publish"

#: How long a passed-over row steps aside (A3 of v1.0). Afterwards it is tried
#: again; if it is still refused it steps aside again.
PASS_OVER_HOLD = timedelta(hours=1)

#: Newest ``scheduler.passed_over`` events read per view. One event per tick
#: at most, so this covers every hold still running at any sane tick length.
PASS_OVER_LOOKBACK = 500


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
    (GONE_REASON, "Archive the idea, or put the post back on the site."),
    ("content paused", "Resume the draft in All drafts."),
    ("idea paused", "Resume the idea in Ideas."),
    ("platform paused", "Resume the platform in Platforms."),
    ("daily cap reached", "Wait for the next day's cap."),
    ("minimum gap", "Wait for the pacing gap."),
    ("lifetime reached", "Raise the lifetime window or retire the idea."),
    ("repeat not due", "Wait for the next due time."),
    (NO_REUSE_REASON, "Approve a text with new words for this platform."),
    (REUSE_REASON, "Wait, or approve a text with new words."),
    (CAMPAIGN_REASONS["turn"], "Wait; the texts of a campaign alternate."),
    (CAMPAIGN_REASONS["spread"], "Wait; an idea spreads over its whole interval."),
    (CAMPAIGN_REASONS["share"], "Wait; the ideas share the days."),
    (PIN_REASON, "Wait for its time, or change it in Calendar."),
    (KEPT_FREE_REASON, "Wait; the post with a set time goes first."),
    ("variant spent", "Write and approve a fresh rewrite for the next repeat."),
    (
        NEEDS_REVIEW_REASON,
        "Find the post on the platform and record its link, or retry it by hand.",
    ),
    (PASSED_OVER_REASON, "Wait; it is tried again when the hold ends."),
    (WINDOW_REASON, "Wait for the next posting window."),
    (START_REASON, "Wait a few minutes; posts do not go out on the dot."),
    ("link used within the window", "Wait for the link window or change the link."),
    ("stored draft is empty", "Redraft it in All drafts."),
    ("unresolved brand token", "Fix the handle in Brands, then re-render the draft."),
    ("not in the Brand Ledger", "Redraft it without the stray mentions."),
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
    START_REASON,
    "platform minimum gap",
    "global minimum gap",
    "daily cap reached",
    "repeat not due",
    "link used within the window",
    PASSED_OVER_REASON,
    REUSE_REASON,
    PIN_REASON,
    KEPT_FREE_REASON,
    *CAMPAIGN_REASONS.values(),
)


def _only_time(reasons: list[str]) -> bool:
    """Whether waiting is all it takes (also true with no reason at all)."""
    return all(
        any(prefix in reason for prefix in _TIMING_REASON_PREFIXES)
        for reason in reasons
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
        return ("waiting" if _only_time(reasons) else "blocked"), None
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
    open_only: bool = False,
) -> dict[str, Any]:
    """Compute the queue; see ``_schedule_view``. Settings are read once."""
    with registry.snapshot():
        return _schedule_view(
            now,
            health=health,
            check_session=check_session,
            mode=mode,
            open_only=open_only,
        )


def _still_open(content: dict[str, Any]) -> bool:
    """Whether the draft could post at all: not posted, and nothing is paused."""
    return not (
        content["published_count"]
        or content["paused_at"]
        or content["idea_paused_at"]
        or content["platform_paused_at"]
    )


@dataclass
class ViewFacts:
    """Everything one schedule view reads, gathered once before any row.

    ``_gather_facts`` does all the I/O (database, settings, sessions); the
    row rules below only read these facts, so they are pure per row.
    """

    current: datetime
    contents: list[dict[str, Any]]
    publishes: list[dict[str, Any]]
    snapshot_counts: dict[str, Any]
    halt: str | None
    halted_platforms: dict[str, str]
    trusted: set[str]
    active_mode: str
    mode_source: str
    window: dict[str, Any]
    health: dict[str, bool] | None
    check_session: bool
    states: dict[str, Any]
    caps: dict[str, int]
    link_scope: str
    link_hours: float
    publishable: Any
    ledger: Ledger | None = None
    pools: dict[str, int] = field(default_factory=dict)
    platform_last: dict[str, datetime] = field(default_factory=dict)
    global_last: datetime | None = None
    today_by_platform: dict[str, list[datetime]] = field(default_factory=dict)
    recent_by_link: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    holders: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    stepping_aside: dict[str, datetime] = field(default_factory=dict)
    #: M47: until when recurring posts wait because today has its share.
    full_until: datetime | None = None
    #: Recurring posts a day each platform needs to keep its ideas in rhythm.
    daily_need: dict[str, float] = field(default_factory=dict)


@dataclass
class RowVerdict:
    """What the rules decided for one content row."""

    reasons: list[str]
    due: datetime
    next_eligible: datetime
    expires: datetime | None
    retired: bool


def _gather_facts(
    current: datetime,
    *,
    health: dict[str, bool] | None,
    check_session: bool,
    mode: str | None,
) -> ViewFacts:
    """Read the snapshot, flags and settings, and precompute shared indexes."""
    snapshot = schedule_snapshot(current)
    halt = runtime_flag("halt")
    halted_platforms = platform_halts()
    trusted = first_post.confirmed_platforms()
    saved_mode, mode_source = registry.resolve("scheduler_mode")
    facts = ViewFacts(
        current=current,
        contents=snapshot["contents"],
        publishes=snapshot["publishes"],
        snapshot_counts=snapshot["counts"],
        halt=halt,
        halted_platforms=halted_platforms,
        trusted=trusted,
        active_mode=mode or saved_mode,
        mode_source=mode_source,
        window=windows.state(current, settings.posting_windows, settings.timezone),
        health=health,
        check_session=check_session,
        states={},
        caps=settings.sched_platform_caps,
        link_scope=settings.sched_link_window_scope,
        link_hours=0.0,
        publishable=None,
        stepping_aside=_stepping_aside(current),
    )

    facts.pools = pool_sizes(facts.contents)

    for publish in facts.publishes:
        at = _parse_timestamp(publish.get("last_posted_at"))
        if at is None:
            continue
        if facts.global_last is None or at > facts.global_last:
            facts.global_last = at
        previous = facts.platform_last.get(publish["platform"])
        if previous is None or at > previous:
            facts.platform_last[publish["platform"]] = at

    facts.states = (
        sessions.all_states(current) if health is None and check_session else {}
    )
    facts.publishable = settings.publishable_platforms
    _plan_days(facts)
    # One read of the Brand Ledger for every row's body check (A3).
    facts.ledger = Ledger() if facts.contents else None
    facts.link_hours = settings.sched_link_window_hours

    # What every row of a platform or link shares, computed once per view.
    for publish in facts.publishes:
        at = _parse_timestamp(publish.get("last_posted_at"))
        if at is None:
            continue
        if _in_window(publish, current, 24):
            facts.today_by_platform.setdefault(publish["platform"], []).append(at)
        link_used = (publish.get("link_url") or "").strip()
        if link_used and _in_window(publish, current, facts.link_hours):
            facts.recent_by_link.setdefault(link_used, []).append(
                {**publish, "_at": at}
            )
    for times in facts.today_by_platform.values():
        times.sort()

    # Link hold (P5.3 follow-up): a recurring pair close to breaking its
    # longest gap keeps its link to itself. Without it the idea's other
    # platforms reuse the link every few days, the shared link window keeps
    # the late pair blocked, and it misses its promise.
    for content in facts.contents:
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
            and content["platform"] in facts.publishable
            and content["platform"] not in facts.halted_platforms
            and _reuse_hold(content, current) is None
        ):
            facts.holders.setdefault(link, []).append(content)
    return facts


def _can_post(facts: ViewFacts, platform: str, paused_at: str | None) -> bool:
    """Whether the platform takes automatic posts at all right now."""
    if (
        paused_at is not None
        or platform not in facts.publishable
        or platform not in facts.trusted
        or platform in facts.halted_platforms
    ):
        return False
    if facts.health is not None:
        return facts.health.get(platform) is True
    if not facts.check_session:
        return True
    status = facts.states.get(platform, {}).get("status", UNINITIALIZED)
    return status not in (UNINITIALIZED, EXPIRED)


def _plan_days(facts: ViewFacts) -> None:
    """How the recurring ideas share the days (M47): steps, rhythm, today's share.

    Only platforms that can post count: one that is switched off or signed out
    must neither slow an idea's steps nor ask for posts it cannot take.
    """
    posting = [
        content
        for content in facts.contents
        if _can_post(facts, content["platform"], content["platform_paused_at"])
    ]
    room = platforms_with_room(posting, facts.caps)
    reached: dict[str, set[str]] = {}
    for content in posting:
        if content["paused_at"] is None and content["idea_paused_at"] is None:
            topic = content["campaign_id"] or content["idea_id"]
            reached.setdefault(topic, set()).add(content["platform"])
    for content in facts.contents:
        content["has_room"] = content["platform"] in room
        platforms = reached.get(content["campaign_id"] or content["idea_id"])
        if platforms:
            content["campaign_platforms"] = len(platforms)

    zone = local_zone()
    today = facts.current.astimezone(zone).date()
    ages = [
        (today - at.astimezone(zone).date()).days
        for publish in facts.publishes
        if publish["idea_kind"] == RECURRING
        and (at := _parse_timestamp(publish["last_posted_at"])) is not None
    ]
    started = min(
        (
            at
            for content in facts.contents
            if (at := _parse_timestamp(content["idea_first_published_at"])) is not None
        ),
        default=facts.current,
    )
    settled = facts.current - started >= timedelta(days=CATCH_UP_DAYS)
    facts.daily_need = posts_needed(facts.contents, facts.pools)
    need = sum(posts_needed(posting, facts.pools).values())
    last_days = sum(1 <= age <= CATCH_UP_DAYS for age in ages) if settled else None
    if day_is_full(need, ages.count(0), last_days):
        midnight = datetime.combine(today + timedelta(days=1), time.min, zone)
        facts.full_until = midnight.astimezone(UTC)


def _stepping_aside(current: datetime) -> dict[str, datetime]:
    """Content ids passed over by a recent tick, with when their hold ends.

    The hold is read on the tick's own clock (``at``/``until`` in the event
    data), so a simulated clock steps rows aside the same way as wall time.
    """
    held: dict[str, datetime] = {}
    for event in events.recent(PASS_OVER_LOOKBACK, kinds=["scheduler.passed_over"]):
        data = event["data"]
        content_id = event.get("content_id")
        try:
            at = datetime.fromisoformat(str(data.get("at")))
            until = datetime.fromisoformat(str(data.get("until")))
        except ValueError:
            continue
        if content_id and at <= current < until:
            held[str(content_id)] = max(until, held.get(str(content_id), until))
    return held


def _reuse_hold(
    content: dict[str, Any], current: datetime
) -> tuple[str, datetime | None] | None:
    """Why a text that already went out on its platform must wait, and until when."""
    posted_at = content.get("same_text_posted_at")
    if not posted_at:
        return None
    until = reuse_from(content["platform"], posted_at)
    if until is None:
        return NO_REUSE_REASON, None
    return (REUSE_REASON, until) if current < until else None


def _claims_link(
    facts: ViewFacts, publish: dict[str, Any], content: dict[str, Any]
) -> bool:
    """Whether a past publish counts against this content's link window."""
    if facts.link_scope == "idea":
        return bool(publish.get("idea_id") == content["idea_id"])
    if facts.link_scope == "platform":
        return bool(publish.get("platform") == content["platform"])
    return True


def _held_for(facts: ViewFacts, content: dict[str, Any]) -> str | None:
    """The platform this row yields its link to, if any."""
    link = (content.get("link_url") or "").strip()
    for holder in facts.holders.get(link, []):
        if holder["platform"] == content["platform"]:
            return None  # this platform is (or shares) the late pair
    for holder in facts.holders.get(link, []):
        if _claims_link(facts, {**holder, "link_url": link}, content):
            return str(holder["platform"])
    return None


def _parse_time(value: Any) -> datetime | None:
    """An ISO time as an aware datetime (UTC when naive); ``None`` if unreadable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _evaluate_row(facts: ViewFacts, content: dict[str, Any]) -> RowVerdict:
    """Apply every gate to one content row; reasons keep their fixed order."""
    current = facts.current
    platform = content["platform"]
    # Repeats are paced per idea and platform, not per variant: a fresh
    # rewrite waits out the cadence its spent predecessor started (D3).
    enriched = {
        **content,
        "pool_size": facts.pools.get(platform, 0),
        "published_count": content["pair_published_count"],
        "last_published_at": content["pair_last_published_at"],
    }
    phase = pin_phase(content, current)
    # M40S1: a set time stands above the rhythm (due, turns, link, windows);
    # caps, gaps, halts and every safety rule below still hold it.
    timed = phase in (AHEAD, NOW)
    # Irregular times are for a platform with a calm day: a late start costs
    # room in the window, and the daily cap counts 24 hours back. A pair close
    # to its longest gap does without them too.
    slack = slack_days(content, current)
    hurried = (slack is not None and slack <= RECURRING_LEAD_DAYS) or not calm_day(
        facts.daily_need.get(platform, 0.0),
        facts.caps.get(platform),
        facts.window["per_day"],
    )
    spread = timedelta(minutes=0 if hurried else settings.sched_spread_minutes)
    # The minutes a post went out late do not count for the next one: without
    # this every late start would push the rhythm later, until it skips a day.
    due = current if timed else next_due(enriched, current)
    if due > current:
        due = max(current, due - spread)
    next_eligible = due
    expires = lifetime_expires_at(content)
    retired = expires is not None and current >= expires
    reasons: list[str] = []

    if int(content["published_count"] or 0) > 0:
        reasons.append(SPENT_REASON)
    if content.get("last_attempt_status") == NEEDS_REVIEW:
        reasons.append(f"{NEEDS_REVIEW_REASON}: record the link or retry by hand")
    if phase == AHEAD:
        reasons.append(PIN_REASON)
        next_eligible = max(next_eligible, pin_time(content) or next_eligible)
    if facts.window["span"] is not None and not timed:
        opens, closes = facts.window["span"]
        start = starts_at(platform, opens, closes, spread)
        if not facts.window["open"]:
            reasons.append(WINDOW_REASON)
        elif current < start:
            reasons.append(START_REASON)
        next_eligible = max(next_eligible, start)
    if facts.halt:
        reasons.append(f"halted: {facts.halt}")
    if platform in facts.halted_platforms:
        reasons.append(f"platform halted: {facts.halted_platforms[platform]}")
    veto_until = _parse_time(content.get("veto_until"))
    if veto_until is not None and current < veto_until:
        reasons.append(f"{VETO_REASON} until {veto_until.isoformat()}")
        next_eligible = max(next_eligible, veto_until)
    if content["paused_at"] is not None:
        reasons.append("content paused")
    if content["idea_paused_at"] is not None:
        reasons.append("idea paused")
    if content.get("link_gone") and on_site(content["link_url"]):
        reasons.append(GONE_REASON)
    if content["platform_paused_at"] is not None:
        reasons.append("platform paused")
    # A3: the preflight's own body rules, so a draft it would refuse is never
    # picked (and never blocks the rows ranked behind it).
    blocker = publish_blocker(content.get("body"), platform, ledger=facts.ledger)
    if blocker:
        reasons.append(blocker)
    # M32S1: a draft never posts without its image (or its approved alt text).
    image_hold = media_blocker(content)
    if image_hold:
        reasons.append(image_hold)
    if platform not in settings.publishable_platforms:
        reasons.append(f"platform {platform} is compose-only (PUBLISH_PLATFORMS)")
    elif platform not in facts.trusted:
        # P2.4: no automatic post before a supervised, confirmed first one.
        reasons.append("first post not confirmed")
    if facts.active_mode == "live" and not settings.publish_enabled:
        reasons.append("publishing is disabled (PUBLISH_ENABLED=false)")
    if facts.health is not None and facts.health.get(platform) is not True:
        reasons.append("platform health is not live")
    if facts.health is None and facts.check_session:
        # One session truth (core/sessions.py). A stale session does not
        # block: the publish path checks it before anything is clicked.
        session = facts.states.get(platform, {}).get("status", UNINITIALIZED)
        if session == UNINITIALIZED:
            reasons.append("session is not connected")
        elif session == EXPIRED:
            reasons.append("session refused; reconnect the platform")

    expiring = facts.today_by_platform.get(platform, [])
    cap = facts.caps.get(platform)
    if cap is not None and len(expiring) >= cap:
        reasons.append(f"daily cap reached ({len(expiring)}/{cap})")
        if cap > 0 and len(expiring) >= cap:
            cap_until = expiring[len(expiring) - cap] + timedelta(hours=24)
            next_eligible = max(next_eligible, cap_until)
    last_platform = facts.platform_last.get(platform)
    if last_platform:
        # A gap of 0 is no gap, also when the clock was set back a little.
        gap = timedelta(minutes=settings.sched_min_gap_minutes)
        gap_until = last_platform + gap
        if gap and current < gap_until:
            reasons.append("platform minimum gap")
            next_eligible = max(next_eligible, gap_until)
    if facts.global_last:
        gap = timedelta(minutes=settings.sched_global_gap_minutes)
        if not timed and not facts.window["always"]:
            gap = pause_after(facts.global_last, gap, spread)
        global_until = facts.global_last + gap
        if gap and current < global_until:
            reasons.append("global minimum gap")
            next_eligible = max(next_eligible, global_until)
    if retired:
        reasons.append("lifetime reached")
    holder = None if timed else _held_for(facts, content)
    if holder:
        reasons.append(
            f"link held for {holder}: its longest gap closes within "
            f"{RECURRING_LEAD_DAYS:g} d"
        )
    if current < due:
        reasons.append("repeat not due")
    reuse = _reuse_hold(content, current)
    if reuse is not None:
        reasons.append(reuse[0])
        next_eligible = max(next_eligible, reuse[1] or next_eligible)
    interval = repeat_interval_days(enriched, int(enriched["pool_size"]))
    waits = {} if timed else campaign_waits(content, interval, current + spread)
    waits = {name: until - spread for name, until in waits.items()}
    if (
        facts.full_until is not None
        and not timed
        and content.get("idea_kind") == RECURRING
        and (slack is None or slack > RECURRING_LEAD_DAYS)
    ):
        waits["share"] = facts.full_until
    for name, until in waits.items():
        reasons.append(CAMPAIGN_REASONS[name])
        next_eligible = max(next_eligible, until)
    held_until = facts.stepping_aside.get(content["id"])
    if held_until is not None:
        reasons.append(f"{PASSED_OVER_REASON} until {held_until.isoformat()}")
        next_eligible = max(next_eligible, held_until)
    link = (content.get("link_url") or "").strip()
    if link and not timed:
        link_times = [
            publish["_at"]
            for publish in facts.recent_by_link.get(link, [])
            if _claims_link(facts, publish, content)
        ]
        if link_times:
            reasons.append("link used within the window")
            link_until = max(link_times) + timedelta(hours=facts.link_hours)
            next_eligible = max(next_eligible, link_until)
    return RowVerdict(reasons, due, next_eligible, expires, retired)


def _yield_turns(
    judged: list[tuple[dict[str, Any], RowVerdict]], now: datetime
) -> None:
    """Hold a campaign's text back while another one, longer unseen, has its turn.

    Without this a text whose sibling is held for a few hours (its link, a gap)
    would post twice in a row (M38). Only a sibling that time alone holds back
    counts, and a pair close to its longest gap never waits.
    """
    groups: dict[tuple[str, str], list[tuple[dict[str, Any], RowVerdict]]] = {}
    for content, verdict in judged:
        if pin_phase(content, now) in (AHEAD, NOW):
            continue  # a set time neither waits for a turn nor holds one up
        if content.get("campaign_id") and content.get("idea_kind") == RECURRING:
            key = (content["campaign_id"], content["platform"])
            groups.setdefault(key, []).append((content, verdict))
    never = datetime.min.replace(tzinfo=UTC)

    def seen(content: dict[str, Any]) -> datetime:
        return _parse_timestamp(content["pair_last_published_at"]) or never

    for group in groups.values():
        ready = [
            (seen(content), verdict.next_eligible)
            for content, verdict in group
            if _only_time(verdict.reasons) and content["paused_at"] is None
        ]
        for content, verdict in group:
            slack = slack_days(content, now)
            earlier = [until for at, until in ready if at < seen(content)]
            if not earlier or (slack is not None and slack <= RECURRING_LEAD_DAYS):
                continue
            if CAMPAIGN_REASONS["turn"] not in verdict.reasons:
                verdict.reasons.append(CAMPAIGN_REASONS["turn"])
            verdict.next_eligible = max(verdict.next_eligible, min(earlier))


def _keep_free(
    facts: ViewFacts, judged: list[tuple[dict[str, Any], RowVerdict]]
) -> None:
    """Hold back whatever would keep a post with a set time from it (M40S1).

    Only a post that time alone holds back counts: a paused or signed-out one
    must not reserve room it cannot use.
    """
    pins = [
        content
        for content, verdict in judged
        if pin_phase(content, facts.current) == AHEAD and _only_time(verdict.reasons)
    ]
    for content, verdict in judged:
        if pin_phase(content, facts.current) in (AHEAD, NOW):
            continue
        times = [
            at
            for pin in pins
            if (at := pin_time(pin)) is not None
            and in_the_way(
                content,
                pin,
                facts.current,
                gap=timedelta(minutes=settings.sched_min_gap_minutes),
                global_gap=timedelta(minutes=settings.sched_global_gap_minutes),
                cap=facts.caps.get(pin["platform"]),
                posted=facts.today_by_platform.get(pin["platform"], []),
            )
        ]
        if times:
            verdict.reasons.append(KEPT_FREE_REASON)
            verdict.next_eligible = max(verdict.next_eligible, max(times))


def _present_row(
    facts: ViewFacts, content: dict[str, Any], verdict: RowVerdict
) -> dict[str, Any]:
    """The row as the API, rail and scheduler read it."""
    platform = content["platform"]
    reasons = verdict.reasons
    paused = (
        content["paused_at"] is not None
        or content["idea_paused_at"] is not None
        or content["platform_paused_at"] is not None
    )
    state, state_reason = _gate_state(
        reasons,
        paused=paused,
        mode=facts.active_mode,
        publish_enabled=settings.publish_enabled,
    )
    expires = verdict.expires
    return {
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
        "next_due": None if paused else verdict.next_eligible.isoformat(),
        "cooldown_hours": content.get("cooldown_hours"),
        "lifetime_days": content.get("lifetime_days"),
        "expires_at": expires.isoformat() if expires else None,
        "retired": verdict.retired,
        "published_count": int(content["published_count"] or 0),
        "last_published_at": content["last_published_at"],
        "last_published_url": content["last_published_url"],
        "idea_kind": content.get("idea_kind"),
        "campaign_id": content.get("campaign_id"),
        "pinned_at": content.get("pinned_at"),
        "pin": pin_phase(content, facts.current),
        "overdue_days": _json_days(overdue_days(content, facts.current)),
        "slack_days": slack_days(content, facts.current),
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


def _summarize(facts: ViewFacts, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Rank and order the rows, count them, and wrap the view payload."""
    current = facts.current
    # The ranked eligible rows lead, in the order they will go (P5.2); the
    # rest follow by when they become due.
    rank_eligible(rows, facts.platform_last, current)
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
        "mode": facts.active_mode,
        "configured_mode": registry.fallback("scheduler_mode")[0],
        "mode_source": "operator" if facts.mode_source == "db" else facts.mode_source,
        "publish_enabled": settings.publish_enabled,
        "publishable_platforms": sorted(facts.publishable),
        "halted": facts.halt,
        "platform_halts": facts.halted_platforms,
        "window": _window_view(facts.window),
        "daily_need": {
            platform: round(posts, 3)
            for platform, posts in sorted(facts.daily_need.items())
        },
        "rows": rows,
        "counts": {**facts.snapshot_counts, **row_counts},
    }


def _schedule_view(
    now: datetime | None = None,
    *,
    health: dict[str, bool] | None = None,
    check_session: bool = True,
    mode: str | None = None,
    open_only: bool = False,
) -> dict[str, Any]:
    """Compute the queue, next due instants and blocking reasons.

    ``health`` maps platform to the live probe verdict. When it is ``None`` the
    view can check the derived session status; ``check_session=False`` is for
    dry runs, which must work against an imported library with no profiles.
    ``mode`` overrides the persisted/env mode for a tick's own view.
    ``open_only`` leaves out the rows of drafts that cannot post any more or are
    paused (the forecast looks at no others); they still count in the facts.
    """
    current = now or datetime.now(UTC)
    facts = _gather_facts(
        current, health=health, check_session=check_session, mode=mode
    )
    judged = [
        (content, _evaluate_row(facts, content))
        for content in facts.contents
        if not open_only or _still_open(content)
    ]
    _yield_turns(judged, current)
    _keep_free(facts, judged)
    rows = [_present_row(facts, content, verdict) for content, verdict in judged]
    return _summarize(facts, rows)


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
