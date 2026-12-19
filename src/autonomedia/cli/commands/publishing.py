"""Publish commands: publish one draft now, record a post's real link."""

import argparse
import asyncio
import json
import sys

from autonomedia.cli.commands.parsing import Subparsers
from autonomedia.publish import PublishError, record_link, run_publish


def cmd_publish(args: argparse.Namespace) -> None:
    """Publish one approved content explicitly; this clicks Publish."""
    if not args.yes:
        again = " AGAIN (same text, already published)" if args.repost else ""
        answer = input(f"Publish content {args.content_id}{again} now? [y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            print("cancelled")
            return
    result = asyncio.run(run_publish(args.content_id, "cli", repost=args.repost))
    print(json.dumps(result, indent=2))


def cmd_record_link(args: argparse.Namespace) -> None:
    """Give a needs_review or published attempt its real post link."""
    try:
        result = record_link(args.content_id, args.attempt_id, args.url)
    except PublishError as exc:
        sys.exit(str(exc))
    was = result["was_url"] or result["was_status"]
    print(f"{result['platform']} attempt {result['attempt_id']}: {result['url']}")
    print(f"  was: {was}")
    if result["was_status"] != "published":
        print("  if the platform is still halted, clear it when you are ready")


def add_publish(subparsers: Subparsers) -> None:
    """Register ``publish``."""
    publish_parser = subparsers.add_parser(
        "publish", help="Publish one approved content (explicit, clicks Publish)"
    )
    publish_parser.add_argument("content_id")
    publish_parser.add_argument(
        "--yes", action="store_true", help="Skip the confirmation prompt"
    )
    publish_parser.add_argument(
        "--repost",
        action="store_true",
        help="Post this same text again although it is already published",
    )
    publish_parser.set_defaults(func=cmd_publish)


def add_record_link(subparsers: Subparsers) -> None:
    """Register ``record-link``."""
    link_parser = subparsers.add_parser(
        "record-link",
        help="Record the real link of a posted attempt (needs review or wrong link)",
    )
    link_parser.add_argument("content_id")
    link_parser.add_argument("attempt_id", type=int)
    link_parser.add_argument("url", help="The post's own address, from the platform")
    link_parser.set_defaults(func=cmd_record_link)
