"""Content-paced scheduler and the explicit compose helper.

The scheduler reads approved ``contents`` rows, computes eligibility with
injected time, and publishes at most one content per tick through
``autonomedia.publish``. A dry tick only logs the choice. Compose stays here
as the explicit, no-submit preview used by the rail.

Submodules: ``modes``, ``pacing``, ``ranking``, ``view``, ``tick``, ``loop``
and ``compose``. This package re-exports their names, so
``from autonomedia.scheduler import X`` keeps working. Tests that replace a
function the loop calls patch it where it is looked up (``scheduler.loop``).
"""

from autonomedia.scheduler.compose import (
    HANDLERS,
    HandlerType,
    _target_platforms,
    compose_platform,
    process_idea,
)
from autonomedia.scheduler.loop import (
    Prober,
    _beat,
    _check_sessions,
    _now,
    _pause,
    _record_quietly,
    run_scheduler,
    run_standalone,
    woke_from_sleep,
)
from autonomedia.scheduler.modes import (
    SCHEDULER_MODES,
    effective_mode,
    halt_scheduler,
    reset_halt,
    set_mode,
)
from autonomedia.scheduler.pacing import (
    DEFAULT_COOLDOWN_HOURS,
    JITTER_MAX_SECONDS,
    RECURRING_LEAD_DAYS,
    _in_window,
    _jitter_seconds,
    _json_days,
    _parse_timestamp,
    lifetime_expires_at,
    next_due,
    overdue_days,
    repeat_interval_days,
    slack_days,
)
from autonomedia.scheduler.pins import KEPT_FREE_REASON, PIN_REASON
from autonomedia.scheduler.ranking import (
    _turn_key,
    rank_eligible,
    select_next,
    turn_seed,
)
from autonomedia.scheduler.tick import (
    Publisher,
    run_tick,
)
from autonomedia.scheduler.view import (
    _REASON_ACTIONS,
    _TIMING_REASON_PREFIXES,
    CAMPAIGN_REASONS,
    NEEDS_REVIEW_REASON,
    PASS_OVER_HOLD,
    PASSED_OVER_REASON,
    SPENT_REASON,
    START_REASON,
    WINDOW_REASON,
    _gate_state,
    _next_action,
    _schedule_view,
    _window_view,
    schedule_view,
)

__all__ = [
    "CAMPAIGN_REASONS",
    "DEFAULT_COOLDOWN_HOURS",
    "HANDLERS",
    "HandlerType",
    "JITTER_MAX_SECONDS",
    "KEPT_FREE_REASON",
    "NEEDS_REVIEW_REASON",
    "PASSED_OVER_REASON",
    "PASS_OVER_HOLD",
    "PIN_REASON",
    "Prober",
    "Publisher",
    "RECURRING_LEAD_DAYS",
    "SCHEDULER_MODES",
    "SPENT_REASON",
    "START_REASON",
    "WINDOW_REASON",
    "_REASON_ACTIONS",
    "_TIMING_REASON_PREFIXES",
    "_beat",
    "_check_sessions",
    "_gate_state",
    "_in_window",
    "_jitter_seconds",
    "_json_days",
    "_next_action",
    "_now",
    "_parse_timestamp",
    "_pause",
    "_record_quietly",
    "_schedule_view",
    "_target_platforms",
    "_turn_key",
    "_window_view",
    "compose_platform",
    "effective_mode",
    "halt_scheduler",
    "lifetime_expires_at",
    "next_due",
    "overdue_days",
    "process_idea",
    "rank_eligible",
    "repeat_interval_days",
    "reset_halt",
    "run_scheduler",
    "run_standalone",
    "run_tick",
    "schedule_view",
    "select_next",
    "set_mode",
    "slack_days",
    "turn_seed",
    "woke_from_sleep",
]
