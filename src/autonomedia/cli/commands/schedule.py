"""Scheduler commands: run, schedule, halt, clear-halt, stats, forecast, alerts."""

import argparse
import asyncio
import json
import sys

from autonomedia.cli.commands.parsing import Subparsers
from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.core.database import (
    init_db,
)
from autonomedia.scheduler import (
    halt_scheduler,
    reset_halt,
    run_standalone,
    schedule_view,
    select_next,
)
from autonomedia.stats import DEFAULT_DAYS as DEFAULT_STATS_DAYS
from autonomedia.stats import collect as collect_stats


def cmd_scheduler(args: argparse.Namespace) -> None:
    """Run the content scheduler; off unless ``SCHEDULER_MODE`` says otherwise."""
    from autonomedia.publish import run_publish  # the CLI wires publish in

    print("Starting Autonomedia scheduler...")
    run_standalone(mode=args.mode, publisher=run_publish)


def cmd_forecast(args: argparse.Namespace) -> None:
    """Print what the scheduler would post over the next days (reads only)."""
    from autonomedia.forecast import forecast

    init_db()
    result = asyncio.run(forecast(args.days))
    if args.json:
        print(json.dumps(result, indent=2))
        return
    print(
        f"next {result['days']} day(s) from {result['start']} "
        f"(mode {result['scheduler_mode']}, windows {result['windows']}, "
        f"{result['timezone']})"
    )
    print(f"assumes {result['assumes']}")
    for pick in result["picks"]:
        owed = pick["overdue_days"]
        why = (
            ""
            if owed is None
            else (
                "  owes first post" if owed == "never shown" else f"  overdue {owed} d"
            )
        )
        print(
            f"  {pick['at']}  {pick['platform']:<15}{pick['idea_topic']} "
            f"({pick['idea_id']}){why}"
        )
    if not result["picks"]:
        print("  nothing would post")


ALERT_ITEMS_SHOWN = 5


def cmd_alerts(args: argparse.Namespace) -> None:
    """Print the alert rules that hold now; exit 1 when any is an error."""
    from autonomedia import alerts

    init_db()
    if args.rules:
        for rule in alerts.rules():
            print(f"  {rule['key']:<24}{rule['level']:<9}{rule['summary']}")
        return
    found = alerts.active()
    if args.json:
        print(json.dumps(found, indent=2))
    elif not found:
        print("no alerts")
    for alert in [] if args.json else found:
        print(f"  [{alert['level']}] {alert['title']}")
        print(f"      {alert['rule']}: {alert['detail']}")
        for item in alert["items"][:ALERT_ITEMS_SHOWN]:
            print(f"      {item['idea_id']}  {item['topic']}")
        if len(alert["items"]) > ALERT_ITEMS_SHOWN:
            hidden = len(alert["items"]) - ALERT_ITEMS_SHOWN
            print(f"      +{hidden} more (--json for all)")
    if any(alert["level"] == "error" for alert in found):
        sys.exit(1)


def cmd_halt(args: argparse.Namespace) -> None:
    """Halt everything, or one platform with ``--platform``, with a reason."""
    halt_scheduler(args.reason, args.platform)
    scope = args.platform or "all platforms"
    print(f"halted ({scope}): {args.reason}")


def cmd_clear_halt(args: argparse.Namespace) -> None:
    """Clear one platform's halt (``--platform``) or the global halt."""
    reset_halt(args.platform)
    print(f"halt cleared ({args.platform or 'global'})")


def cmd_schedule(args: argparse.Namespace) -> None:
    """Print the queue and the next due content without publishing."""
    view = schedule_view()
    payload = {**view, "selected": select_next(view)}
    if args.json:
        print(json.dumps(payload, indent=2))
        return
    print(
        f"mode={view['mode']} halted={view['halted']!r} "
        f"platform_halts={view['platform_halts']!r} rows={len(view['rows'])}"
    )
    window = view["window"]
    if window["always"]:
        print("posting window: any time")
    elif window["open"]:
        zone = window["timezone"]
        print(f"posting window: open until {window['closes_at']} ({zone})")
    else:
        zone = window["timezone"]
        print(f"posting window: closed; opens {window['opens_at']} ({zone})")
    for row in view["rows"]:
        state = f"#{row['rank']}" if row["rank"] else row["blocked_reason"]
        owed = row["overdue_days"]
        if owed is not None:
            owes = owed == "never shown"
            state += " (owes first post)" if owes else f" (overdue {owed} d)"
        print(
            f"{row['platform']:<14} {row['content_id'][:12]:<12} "
            f"due {row['next_due']}  {state}"
        )


OVERDUE_LINES = 20


def cmd_stats(args: argparse.Namespace) -> None:
    """Print posting and publishing statistics; reads only."""
    payload = collect_stats(days=args.days)
    if args.json:
        print(json.dumps(payload, indent=2))
        return
    totals = payload["totals"]
    print(
        f"last {payload['days']} days ({payload['timezone']}): "
        f"{totals['posts']} posts, {totals['attempts']} attempts, "
        f"{totals['ambiguous']} ambiguous, {totals['probe_refusals']} probe refusals, "
        f"queue {totals['queue']}"
    )
    print(
        f"{'platform':<15}{'posts':>6}{'ok/att':>8}{'proof s':>9}"
        f"{'queue':>7}{'fresh':>7}{'runway d':>10}{'recurring':>11}"
    )
    for row in payload["platforms"]:
        proof = row["proof_seconds"]["median"]
        recurring = row["recurring"]
        print(
            f"{row['platform']:<15}{row['posts']:>6}"
            f"{row['outcomes']['published']:>4}/{row['attempts']:<3}"
            f"{'—' if proof is None else proof:>9}"
            f"{row['queue']:>7}{row['fresh']:>7}"
            f"{'—' if row['runway_days'] is None else row['runway_days']:>10}"
            f"{recurring['within']:>6}/{recurring['targets']:<4}"
        )
    overdue = payload["recurring"]["overdue"]
    if overdue:
        window = payload["recurring"]["window_days"]
        print(f"recurring overdue ({len(overdue)}, default gap {window:g} days):")
        for row in overdue[:OVERDUE_LINES]:
            days = row["days_since"]
            since = "never" if days is None else f"{days}d ago"
            idea = f"{row['topic']} ({row['idea_id']})"
            print(f"  {row['platform']:<15}{since:<11}{idea}")
        if len(overdue) > OVERDUE_LINES:
            print(f"  … and {len(overdue) - OVERDUE_LINES} more (--json lists all)")


def add_run(subparsers: Subparsers) -> None:
    """Register ``run``."""
    run_parser = subparsers.add_parser(
        "run",
        aliases=("scheduler",),
        help="Run the content scheduler",
    )
    run_parser.add_argument(
        "--mode",
        choices=("off", "dry", "live"),
        default=None,
        help="Override SCHEDULER_MODE for this run",
    )
    run_parser.set_defaults(func=cmd_scheduler)


def add_schedule(subparsers: Subparsers) -> None:
    """Register ``schedule``."""
    schedule_parser = subparsers.add_parser(
        "schedule", help="Print the queue and the next due content"
    )
    schedule_parser.add_argument(
        "--json", action="store_true", help="Print the full view as JSON"
    )
    schedule_parser.set_defaults(func=cmd_schedule)


def add_halt(subparsers: Subparsers) -> None:
    """Register ``halt``."""
    halt_parser = subparsers.add_parser("halt", help="Stop the scheduler explicitly")
    halt_parser.add_argument("reason", help="Why the scheduler must stop")
    halt_parser.add_argument(
        "--platform", choices=sorted(CONNECTABLE_PLATFORMS), help="Halt only this one"
    )
    halt_parser.set_defaults(func=cmd_halt)


def add_clear_halt(subparsers: Subparsers) -> None:
    """Register ``clear-halt``."""
    clear_parser = subparsers.add_parser("clear-halt", help="Clear the halt flag")
    clear_parser.add_argument(
        "--platform",
        choices=sorted(CONNECTABLE_PLATFORMS),
        help="Clear only this platform's halt (default: the global halt)",
    )
    clear_parser.set_defaults(func=cmd_clear_halt)


def add_stats(subparsers: Subparsers) -> None:
    """Register ``stats``."""
    stats_parser = subparsers.add_parser(
        "stats", help="Posts per day, outcomes, queue, runway, recurring"
    )
    stats_parser.add_argument(
        "--days", type=int, default=DEFAULT_STATS_DAYS, help="Window in days"
    )
    stats_parser.add_argument("--json", action="store_true", help="Print JSON")
    stats_parser.set_defaults(func=cmd_stats)


def add_forecast(subparsers: Subparsers) -> None:
    """Register ``forecast``."""
    forecast_parser = subparsers.add_parser(
        "forecast", help="What the scheduler would post over the next days"
    )
    forecast_parser.add_argument("--days", type=int, default=7)
    forecast_parser.add_argument("--json", action="store_true", help="Print JSON")
    forecast_parser.set_defaults(func=cmd_forecast)


def add_alerts(subparsers: Subparsers) -> None:
    """Register ``alerts``."""
    alerts_parser = subparsers.add_parser(
        "alerts", help="Alert rules that hold now (exit 1 on an error)"
    )
    alerts_parser.add_argument("--json", action="store_true", help="Print JSON")
    alerts_parser.add_argument("--rules", action="store_true", help="List the rules")
    alerts_parser.set_defaults(func=cmd_alerts)
