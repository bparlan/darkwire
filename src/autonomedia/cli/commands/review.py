"""Review commands: reserve, checks, review, reject, approve-passing."""

import argparse
import asyncio
import json
import sys

from autonomedia.cli.commands.parsing import Subparsers
from autonomedia.cli.commands.schedule import OVERDUE_LINES
from autonomedia.core.database import (
    get_idea,
    init_db,
)


def cmd_reserve(args: argparse.Namespace) -> None:
    """Show the rewrite reserve; --run writes due variants now (calls the model)."""
    from autonomedia import reserve
    from autonomedia.worker import run_cycle

    init_db()
    if args.run:
        ran = asyncio.run(run_cycle())
        print(f"ran {ran} job(s)")
    state = reserve.status()
    if args.json:
        print(json.dumps(state, indent=2, default=str))
        return
    print(
        f"reserve {state['reserve']} per recurring idea and platform; "
        f"{state['used_last_hour']}/{state['per_hour']} rewrites this hour"
    )
    if state["paused_reason"]:
        print(f"paused: {state['paused_reason']}")
    print(f"missing {state['missing']} variant(s) over {len(state['short'])} pair(s)")
    for row in state["short"][:OVERDUE_LINES]:
        print(
            f"  {row['platform']:<15}{row['have']}/{state['reserve']}  "
            f"{row['topic']} ({row['idea_id']})"
        )
    if len(state["short"]) > OVERDUE_LINES:
        print(f"  … and {len(state['short']) - OVERDUE_LINES} more (--json lists all)")
    print(f"queued jobs: {len(state['queued'])}")


def cmd_checks(args: argparse.Namespace) -> None:
    """Print the mechanical checks (P4.2) for one stored draft."""
    from autonomedia.reserve import draft_checks

    init_db()
    result = draft_checks(args.content_id)
    if result is None:
        sys.exit(f"content {args.content_id} not found")
    for check in result["checks"]:
        mark = "ok  " if check["ok"] else "FAIL"
        print(f"{mark} {check['name']:<7}{check['detail']}")
    if not result["ok"]:
        sys.exit(1)


def cmd_review(args: argparse.Namespace) -> None:
    """List drafts awaiting review with their checks (read-only)."""
    from autonomedia.review import queue

    init_db()
    items = queue(args.idea)
    if args.json:
        print(json.dumps(items, indent=2, default=str))
        return
    print(f"{len(items)} draft(s) awaiting review")
    for item in items:
        failed = [c["name"] for c in item["checks"] if not c["ok"]]
        verdict = "pass" if not failed else "FAIL " + ",".join(failed)
        print(
            f"  {item['id']}  {item['platform']:<15}{item['spec_id']:<5}"
            f"{verdict:<20}{item['idea_topic']} ({item['idea_id']})"
        )


def cmd_reject(args: argparse.Namespace) -> None:
    """Reject one draft in review; approving it later undoes this."""
    from autonomedia.core.database import ContentNotRejectable, reject_content

    init_db()
    try:
        row = reject_content(args.content_id)
    except ContentNotRejectable as exc:
        sys.exit(str(exc))
    if row is None:
        sys.exit(f"content {args.content_id} not found")
    print(f"{row['id']}: rejected (kept; the reserve writes a fresh variant)")


def cmd_approve_passing(args: argparse.Namespace) -> None:
    """Approve every queued draft of one idea whose checks all pass."""
    from autonomedia.review import approve_passing

    init_db()
    if get_idea(args.idea_id) is None:
        sys.exit(f"idea {args.idea_id} not found")
    result = approve_passing(args.idea_id)
    print(f"approved {len(result['approved'])}, skipped {len(result['skipped'])}")
    for skip in result["skipped"]:
        print(f"  skipped {skip['id']} {skip['platform']}: {', '.join(skip['failed'])}")


def add_reserve(subparsers: Subparsers) -> None:
    """Register ``reserve``."""
    reserve_parser = subparsers.add_parser(
        "reserve", help="Show the rewrite reserve per recurring idea and platform"
    )
    reserve_parser.add_argument(
        "--run", action="store_true", help="Write due variants now (calls the model)"
    )
    reserve_parser.add_argument("--json", action="store_true", help="Print JSON")
    reserve_parser.set_defaults(func=cmd_reserve)


def add_checks(subparsers: Subparsers) -> None:
    """Register ``checks``."""
    checks_parser = subparsers.add_parser(
        "checks", help="Run the mechanical checks on one stored draft"
    )
    checks_parser.add_argument("content_id")
    checks_parser.set_defaults(func=cmd_checks)


def add_review(subparsers: Subparsers) -> None:
    """Register ``review``."""
    review_parser = subparsers.add_parser(
        "review", help="List drafts awaiting review with their checks"
    )
    review_parser.add_argument("--idea", help="Only this idea's drafts")
    review_parser.add_argument("--json", action="store_true", help="Print JSON")
    review_parser.set_defaults(func=cmd_review)


def add_reject(subparsers: Subparsers) -> None:
    """Register ``reject``."""
    reject_parser = subparsers.add_parser(
        "reject", help="Reject one draft in review (kept; approving undoes it)"
    )
    reject_parser.add_argument("content_id")
    reject_parser.set_defaults(func=cmd_reject)


def add_approve_passing(subparsers: Subparsers) -> None:
    """Register ``approve-passing``."""
    passing_parser = subparsers.add_parser(
        "approve-passing",
        help="Approve every queued draft of an idea whose checks all pass",
    )
    passing_parser.add_argument("idea_id")
    passing_parser.set_defaults(func=cmd_approve_passing)
