"""Platform commands: connect, revoke, health, first-post."""

import argparse
import asyncio
import json
import sys

from autonomedia.browser.connect import connect, revoke
from autonomedia.browser.health import check_all
from autonomedia.cli.commands.parsing import Subparsers
from autonomedia.core import first_post, sessions
from autonomedia.core.config import CONNECTABLE_PLATFORMS


def cmd_connect(args: argparse.Namespace) -> None:
    """Log in once, record the session and mark the platform connected."""
    window = {} if args.wait_seconds is None else {"wait_seconds": args.wait_seconds}
    record = asyncio.run(connect(args.platform, handle=args.handle, **window))
    print(
        f"{record['platform']}: {record['status']} as {record['handle']} "
        f"(verified {record['verified_at']})"
    )


def cmd_revoke(args: argparse.Namespace) -> None:
    """Wipe a platform profile and return it to uninitialized."""
    if not args.yes:
        answer = input(f"Revoke {args.platform} and wipe its local profile? [y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            print("cancelled")
            return
    record = revoke(args.platform)
    print(f"{record['platform']}: {record['status']} (profile deleted)")


def cmd_health(args: argparse.Namespace) -> None:
    """Probe each connected profile against its platform, changing nothing."""
    results = asyncio.run(check_all(platforms=args.platforms or None))
    sessions.record_probes(results)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for result in results:
            verdict = {True: "live", False: "needs refresh"}.get(
                result["live"], "unknown"
            )
            print(f"{result['platform']:<14} {verdict:<14} {result['reason']}")
    if any(result["live"] is False for result in results):
        sys.exit(1)


def cmd_first_post(args: argparse.Namespace) -> None:
    """Show the supervised first-post checklist; confirm or withdraw it."""
    if args.confirm or args.undo is not None:
        if not args.platform:
            sys.exit("name the platform to confirm or withdraw")
        if args.confirm:
            try:
                record = first_post.confirm(args.platform)
            except first_post.NotReady as exc:
                sys.exit(str(exc))
            print(f"{args.platform}: confirmed ({record['url']})")
            print("it may now publish by itself when the scheduler is live")
        else:
            first_post.unconfirm(args.platform, reason=args.undo)
            print(f"{args.platform}: confirmation withdrawn; manual posts only")
    checklists = (
        [first_post.checklist(args.platform)]
        if args.platform
        else first_post.all_checklists()
    )
    for item in checklists:
        state = "confirmed" if item["confirmed"] else f"next: {item['next']}"
        print(f"{item['platform']} ({state})")
        for step in item["steps"]:
            mark = "x" if step["done"] else " "
            extra = f"  {step['evidence']}" if step["evidence"] else ""
            print(f"  [{mark}] {step['label']:<22}{step['detail']}{extra}")
        if item["next"] and item["next"] != "confirmed":
            nxt = next(s for s in item["steps"] if s["key"] == item["next"])
            print(f"      -> {nxt['help']}")


def add_first_post(subparsers: Subparsers) -> None:
    """Register ``first-post``."""
    first_post_parser = subparsers.add_parser(
        "first-post", help="Supervised first post per platform (checklist)"
    )
    first_post_parser.add_argument(
        "platform", nargs="?", choices=sorted(CONNECTABLE_PLATFORMS)
    )
    first_post_parser.add_argument(
        "--confirm",
        action="store_true",
        help="You looked at the published post: allow automatic publishing",
    )
    first_post_parser.add_argument(
        "--undo", metavar="REASON", help="Withdraw the confirmation (manual only)"
    )
    first_post_parser.set_defaults(func=cmd_first_post)


def add_connect(subparsers: Subparsers) -> None:
    """Register ``connect``."""
    connect_parser = subparsers.add_parser(
        "connect", help="Log in to a platform once and record its session"
    )
    connect_parser.add_argument("platform", choices=CONNECTABLE_PLATFORMS)
    connect_parser.add_argument(
        "--handle", default=None, help="Account handle; prompted when omitted"
    )
    connect_parser.add_argument(
        "--wait-seconds",
        type=float,
        default=None,
        help="How long to wait for the operator's sign-in (default 900)",
    )
    connect_parser.set_defaults(func=cmd_connect)


def add_revoke(subparsers: Subparsers) -> None:
    """Register ``revoke``."""
    revoke_parser = subparsers.add_parser(
        "revoke", help="Wipe a platform profile and forget its session"
    )
    revoke_parser.add_argument("platform", choices=CONNECTABLE_PLATFORMS)
    revoke_parser.add_argument(
        "--yes", action="store_true", help="Skip the confirmation prompt"
    )
    revoke_parser.set_defaults(func=cmd_revoke)


def add_health(subparsers: Subparsers) -> None:
    """Register ``health``."""
    health_parser = subparsers.add_parser(
        "health", help="Probe the connected profiles against their platforms"
    )
    health_parser.add_argument(
        "platforms",
        nargs="*",
        choices=CONNECTABLE_PLATFORMS,
        help="Platforms to check (default: all connectable)",
    )
    health_parser.add_argument(
        "--json", action="store_true", help="Print the verdicts as JSON"
    )
    health_parser.set_defaults(func=cmd_health)
