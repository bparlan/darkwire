"""Manual one-shot compose for a single idea."""

import argparse
import asyncio
import logging
from collections.abc import Sequence

from autonomedia.core.config import load_settings
from autonomedia.core.database import (
    async_approve_idea,
    async_get_idea,
    async_init_db,
)
from autonomedia.core.logging import configure_logging

logger = logging.getLogger("autonomedia.manual")


async def compose_one_shot(idea_id: str, platforms: list[str]) -> None:
    """Type the idea's draft into each platform composer; never submit."""
    idea = await async_get_idea(idea_id)
    if not idea:
        logger.error(f"Idea {idea_id} not found")
        return

    from autonomedia import scheduler

    await scheduler.process_idea(idea, platforms=platforms)
    logger.info(
        f"Idea {idea_id} composed on the requested platform(s); "
        "nothing was submitted and the idea status is unchanged"
    )


async def main(args: argparse.Namespace) -> None:
    """Main entry point with async DB."""
    # Initialize DB (ensure tables exist)
    await async_init_db()

    if args.command == "approve":
        verified = not args.unverify
        try:
            idea = await async_approve_idea(args.idea_id, args.platform, verified)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if idea is None:
            raise SystemExit(f"Idea {args.idea_id} not found")
        logger.info(
            f"Set {args.platform} verification to {verified} for idea "
            f"{args.idea_id}; status {idea['status']}"
        )
        return

    if args.command == "create":
        # Create a new idea
        from autonomedia.core.database import store_idea

        idea_id = store_idea(
            args.topic,
            args.content or "",
            args.platforms or ["mastodon"],
        )
        logger.info(f"Created idea {idea_id}")
        return

    await compose_one_shot(args.idea_id, args.platforms)


def build_parser() -> argparse.ArgumentParser:
    """Build the parser for the ``approve``, ``create`` and compose commands."""
    parser = argparse.ArgumentParser(
        prog="autonomedia.run_manual",
        description="Approve ideas and compose them once, bypassing the scheduler.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    approve_p = subparsers.add_parser(
        "approve", help="Set per-platform verification for an idea"
    )
    approve_p.add_argument("idea_id")
    approve_p.add_argument("platform")
    approve_p.add_argument(
        "--unverify",
        action="store_true",
        help="Revoke the platform instead of approving it",
    )

    create_p = subparsers.add_parser("create", help="Create an idea")
    create_p.add_argument("topic")
    create_p.add_argument("content", nargs="?", default="")
    create_p.add_argument("platforms", nargs="*", default=[])

    for name in ("compose", "compose-one-shot", "post", "post-one-shot"):
        compose_p = subparsers.add_parser(
            name, help="Type the idea's draft into each composer; never submits"
        )
        compose_p.add_argument("idea_id")
        compose_p.add_argument("platforms", nargs="*", default=[])

    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse ``argv`` (default: ``sys.argv[1:]``); a command is required."""
    return build_parser().parse_args(argv)


if __name__ == "__main__":
    load_settings()
    configure_logging()
    asyncio.run(main(parse_args()))
