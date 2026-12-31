"""Alert rules: conditions that are true *now* and need the operator.

An alert is not an event. Events say what happened; an alert says what is
wrong at this moment, and it disappears by itself once the condition clears
(reconnect a platform, approve a variant, clear the halt). Nothing is stored.

Rules are a closed registry (``RULES``), like event kinds: each has a key, a
level, one line saying what it watches, and a pure ``check(facts)`` that
returns zero or more alerts. :func:`gather` reads everything once (the
schedule view, stats, session states, the heartbeat, the last backup events)
into :class:`Facts`; :func:`evaluate` runs every rule over them. A rule that
raises becomes an ``alerts.rule_failed`` alert instead of hiding the others.

To add a rule: write ``_check_<name>(facts) -> list[Alert]``, add an
``AlertRule`` to ``RULES``, and a unit test that makes it fire and clear.

Rules about many ideas (overdue, due soon) report one alert per platform with
the pairs in ``items``, so a new database with 28 recurring ideas shows a few
lines, not fifty.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia import stats
from autonomedia.core import backup, events, sessions
from autonomedia.core.config import CONNECTABLE_PLATFORMS, registry
from autonomedia.core.config import settings as runtime_settings
from autonomedia.core.content_state import APPROVED, ELIGIBLE
from autonomedia.core.database import runtime_flag, runtime_json
from autonomedia.core.status import EXPIRED, UNINITIALIZED
from autonomedia.core.timeutil import heartbeat_is_stale, parse_utc
from autonomedia.scheduler import RECURRING_LEAD_DAYS, schedule_view

WARNING = events.WARNING
ERROR = events.ERROR

RUNWAY_MIN_DAYS = 7.0
DUE_SOON_DAYS = RECURRING_LEAD_DAYS  # the scheduler starts pushing it this early

Alert = dict[str, Any]


@dataclass(frozen=True)
class Facts:
    """Everything the rules read, gathered once per evaluation."""

    now: datetime
    publishable: frozenset[str]
    paused_platforms: frozenset[str]
    sessions: dict[str, dict[str, Any]]
    halt: str | None
    platform_halts: dict[str, str]
    heartbeat: dict[str, Any] | None
    tick_seconds: float
    runway: dict[str, float | None]
    overdue: list[dict[str, Any]]
    pairs: list[dict[str, Any]]
    ready_pairs: frozenset[tuple[str, str]]
    last_backup_failed: dict[str, Any] | None
    last_backup_created: dict[str, Any] | None
    safe_mode: bool
    labels: dict[str, str] = field(default_factory=dict)
    last_backup_at: datetime | None = None
    #: Since when reading the Telegram inbox fails, and why; empty when it works.
    telegram: dict[str, Any] = field(default_factory=dict)

    @property
    def watched(self) -> list[str]:
        """Platforms that post by themselves and are not paused."""
        return [
            platform
            for platform in CONNECTABLE_PLATFORMS
            if platform in self.publishable and platform not in self.paused_platforms
        ]


@dataclass(frozen=True)
class AlertRule:
    """One alert rule: its key, level, summary, the page that fixes it, and its check.

    ``check`` turns the gathered ``Facts`` into zero or more alerts.
    """

    key: str
    level: str
    summary: str
    view: str  # the page that fixes it
    check: Callable[[Facts], list[Alert]]


def _alert(
    rule: str, title: str, *, platform: str | None = None, **extra: Any
) -> Alert:
    spec = RULES_BY_KEY[rule]
    return {
        "rule": rule,
        "level": spec.level,
        "view": spec.view,
        "platform": platform,
        "title": title,
        "detail": extra.pop("detail", spec.summary),
        "items": extra.pop("items", []),
        **extra,
    }


def _check_safe_mode(facts: Facts) -> list[Alert]:
    if not facts.safe_mode:
        return []
    return [_alert("safe_mode", "SAFE MODE is on: nothing publishes")]


def _check_halted(facts: Facts) -> list[Alert]:
    found = []
    if facts.halt:
        found.append(_alert("halted", f"Publishing halted: {facts.halt}"))
    for platform, reason in sorted(facts.platform_halts.items()):
        if platform not in facts.publishable:  # turned off: nothing to resume
            continue
        found.append(
            _alert("halted", f"{platform} halted: {reason}", platform=platform)
        )
    return found


def _check_session(facts: Facts) -> list[Alert]:
    found = []
    for platform in facts.watched:
        state = facts.sessions.get(platform) or {}
        status = state.get("status")
        if status == EXPIRED:
            title = f"{platform} session expired"
        elif status == UNINITIALIZED:
            title = f"{platform} is not connected"
        else:
            continue
        found.append(
            _alert(
                "session_expired",
                title,
                platform=platform,
                detail=state.get("reason") or RULES_BY_KEY["session_expired"].summary,
            )
        )
    return found


def _check_scheduler(facts: Facts) -> list[Alert]:
    beat = facts.heartbeat
    at = parse_utc(beat.get("ts")) if beat else None
    if beat is None or at is None or beat.get("state") == "stopped":
        return []  # never started or stopped on purpose: the rail says so
    age = max(0.0, (facts.now - at).total_seconds())
    if not heartbeat_is_stale(age, facts.tick_seconds):
        return []
    minutes = round(age / 60)
    return [
        _alert(
            "scheduler_stale",
            f"Scheduler silent for {minutes} min",
            last_beat=at.isoformat(),
        )
    ]


def _check_overdue(facts: Facts) -> list[Alert]:
    by_platform: dict[str, list[dict[str, Any]]] = {}
    for row in facts.overdue:
        if row["platform"] in facts.watched:
            by_platform.setdefault(row["platform"], []).append(row)
    found = []
    for platform in facts.watched:
        rows = by_platform.get(platform)
        if not rows:
            continue
        never = sum(1 for row in rows if row["days_since"] is None)
        note = f", {never} never posted" if never else ""
        found.append(
            _alert(
                "recurring_overdue",
                f"{platform}: {len(rows)} recurring overdue{note}",
                platform=platform,
                items=[
                    {
                        "idea_id": row["idea_id"],
                        "topic": row["topic"],
                        "days_since": row["days_since"],
                    }
                    for row in rows
                ],
            )
        )
    return found


def _check_due_soon(facts: Facts) -> list[Alert]:
    horizon = facts.now + timedelta(days=DUE_SOON_DAYS)
    by_platform: dict[str, list[dict[str, Any]]] = {}
    for pair in facts.pairs:
        due = parse_utc(pair["due_at"])
        if (
            not pair["within"]  # overdue already: the overdue rule says so
            or due is None
            or due > horizon
            or pair["platform"] not in facts.watched
            or (pair["idea_id"], pair["platform"]) in facts.ready_pairs
        ):
            continue
        by_platform.setdefault(pair["platform"], []).append(pair)
    found = []
    for platform in facts.watched:
        rows = by_platform.get(platform)
        if not rows:
            continue
        found.append(
            _alert(
                "recurring_due_unready",
                f"{platform}: {len(rows)} recurring due in {DUE_SOON_DAYS:g} d, "
                "none approved",
                platform=platform,
                items=[
                    {
                        "idea_id": row["idea_id"],
                        "topic": row["topic"],
                        "due_at": row["due_at"],
                    }
                    for row in sorted(rows, key=lambda row: row["due_at"])
                ],
            )
        )
    return found


def _check_runway(facts: Facts) -> list[Alert]:
    found = []
    for platform in facts.watched:
        days = facts.runway.get(platform)
        if days is None or days >= RUNWAY_MIN_DAYS:
            continue
        found.append(
            _alert(
                "runway_low",
                f"{platform}: {days:g} d of fresh posts left",
                platform=platform,
                runway_days=days,
            )
        )
    return found


def _check_backup(facts: Facts) -> list[Alert]:
    failed = facts.last_backup_failed
    if failed is None:
        return []
    created = facts.last_backup_created
    failed_at = parse_utc(failed["ts"])
    created_at = parse_utc(created and created["ts"])
    if created_at is not None and failed_at is not None and created_at > failed_at:
        return []  # a later backup succeeded
    reason = (failed.get("data") or {}).get("error")
    return [
        _alert(
            "backup_failed",
            "Last backup failed",
            detail=reason or RULES_BY_KEY["backup_failed"].summary,
            failed_at=failed["ts"],
        )
    ]


#: Telegram keeps a message for 24 hours: this leaves time to look.
TELEGRAM_SILENT = timedelta(hours=6)


def _check_telegram(facts: Facts) -> list[Alert]:
    since = parse_utc(facts.telegram.get("since"))
    if since is None or facts.now - since < TELEGRAM_SILENT:
        return []
    return [
        _alert(
            "telegram_silent",
            "Telegram messages do not arrive",
            detail=f"{facts.telegram.get('text')}. Telegram keeps them for 24 hours",
            since=since.isoformat(),
        )
    ]


#: A daily backup is due 20 h after the last one; past this, the loop that
#: takes it has stopped or keeps failing (audit v2.0 B1).
BACKUP_OVERDUE = timedelta(hours=26)


def _check_backup_overdue(facts: Facts) -> list[Alert]:
    taken = facts.last_backup_at
    if taken is None or facts.now - taken <= BACKUP_OVERDUE:
        return []
    return [
        _alert(
            "backup_overdue",
            "No recent backup",
            detail=f"the newest backup is from {taken.isoformat(timespec='minutes')}",
            taken_at=taken.isoformat(),
        )
    ]


RULES: tuple[AlertRule, ...] = (
    AlertRule(
        "safe_mode",
        WARNING,
        "set AUTONOMEDIA_SAFE_MODE=0, then restart, or redeploy on a server",
        "settings",
        _check_safe_mode,
    ),
    AlertRule(
        "halted",
        ERROR,
        "publishing stopped until the halt is cleared",
        "scheduler",
        _check_halted,
    ),
    AlertRule(
        "session_expired",
        ERROR,
        "a publishing platform is signed out; reconnect it",
        "platforms",
        _check_session,
    ),
    AlertRule(
        "scheduler_stale",
        ERROR,
        "the scheduler loop stopped beating while the app runs",
        "scheduler",
        _check_scheduler,
    ),
    AlertRule(
        "recurring_overdue",
        WARNING,
        "recurring ideas past their maximum gap on this platform",
        "results",
        _check_overdue,
    ),
    AlertRule(
        "recurring_due_unready",
        WARNING,
        "recurring ideas due soon with no approved fresh variant",
        "review",
        _check_due_soon,
    ),
    AlertRule(
        "runway_low",
        WARNING,
        f"fewer than {RUNWAY_MIN_DAYS:g} days of fresh approved posts",
        "contents",
        _check_runway,
    ),
    AlertRule(
        "backup_failed",
        ERROR,
        "the newest backup attempt failed and none succeeded since",
        "settings",
        _check_backup,
    ),
    AlertRule(
        "backup_overdue",
        ERROR,
        "the newest backup is more than 26 hours old",
        "settings",
        _check_backup_overdue,
    ),
    AlertRule(
        "telegram_silent",
        ERROR,
        "the Telegram inbox could not be read for 6 hours",
        "notes",
        _check_telegram,
    ),
)
RULES_BY_KEY: dict[str, AlertRule] = {rule.key: rule for rule in RULES}
RULE_FAILED = "alerts.rule_failed"


def gather(
    now: datetime | None = None,
    *,
    view: dict[str, Any] | None = None,
    stats_payload: dict[str, Any] | None = None,
    states: dict[str, dict[str, Any]] | None = None,
) -> Facts:
    """Read once what every rule needs; callers may pass what they already have."""
    current = now or datetime.now(UTC)
    view = view if view is not None else schedule_view(current)
    payload = (
        stats_payload
        if stats_payload is not None
        else stats.collect(days=1, now=current)
    )
    try:
        heartbeat = json.loads(runtime_flag("heartbeat") or "null")
    except ValueError:
        heartbeat = None
    ready = frozenset(
        (row["idea_id"], row["platform"])
        for row in view["rows"]
        if not row["paused"]
        and not row["published_count"]
        and row["content_state"] in (APPROVED, ELIGIBLE)
    )
    failed = events.recent(1, kinds=["backup.failed"])
    created = events.recent(1, kinds=["backup.created"])
    return Facts(
        now=current,
        publishable=frozenset(runtime_settings.publishable_platforms),
        paused_platforms=frozenset(
            row["platform"] for row in view["rows"] if row["platform_paused"]
        ),
        sessions=states if states is not None else sessions.all_states(current),
        halt=runtime_flag("halt"),
        platform_halts=dict(view["platform_halts"]),
        heartbeat=heartbeat if isinstance(heartbeat, dict) else None,
        tick_seconds=runtime_settings.sched_tick_seconds,
        runway={row["platform"]: row["runway_days"] for row in payload["platforms"]},
        overdue=list(payload["recurring"]["overdue"]),
        pairs=stats.recurring_due(current),
        ready_pairs=ready,
        last_backup_failed=failed[0] if failed else None,
        last_backup_created=created[0] if created else None,
        safe_mode=registry.safe_mode(),
        last_backup_at=backup.latest_backup_at(),
        telegram=runtime_json("telegram_trouble"),
    )


def evaluate(facts: Facts) -> list[Alert]:
    """Every active alert, errors first, in registry order within a level."""
    found: list[Alert] = []
    for rule in RULES:
        try:
            found.extend(rule.check(facts))
        except Exception as exc:  # one broken rule must not hide the rest
            found.append(
                {
                    "rule": RULE_FAILED,
                    "level": ERROR,
                    "view": None,
                    "platform": None,
                    "title": f"Alert rule {rule.key} failed",
                    "detail": f"{type(exc).__name__}: {exc}",
                    "items": [],
                }
            )
    return sorted(found, key=lambda alert: alert["level"] != ERROR)


def active(now: datetime | None = None) -> list[Alert]:
    """Gather and evaluate in one call (CLI, ``GET /api/alerts``)."""
    return evaluate(gather(now))


def rules() -> list[dict[str, str]]:
    """The registry as data, for docs and ``--rules``."""
    return [
        {
            "key": rule.key,
            "level": rule.level,
            "summary": rule.summary,
            "view": rule.view,
        }
        for rule in RULES
    ]


__all__ = [
    "RULES",
    "RULES_BY_KEY",
    "AlertRule",
    "Facts",
    "active",
    "evaluate",
    "gather",
    "rules",
]
