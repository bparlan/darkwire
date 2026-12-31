#!/usr/bin/env python3
"""CLI entry point for Autonomedia operations (``autonomedia-ideas``).

Each command lives in ``autonomedia.cli.commands.<area>`` with its handler and
an ``add_<command>`` that registers its arguments; ``COMMANDS`` lists them in
``--help`` order. Areas: ideas, review, schedule, publishing, platforms, apis,
research, service (setup, start, stop), ops and actions (the agent surface).
"""

import argparse
import sys
from collections.abc import Sequence

from autonomedia.cli.commands.actions import add_actions, add_do
from autonomedia.cli.commands.apis import add_farcaster_signer, add_lens_login
from autonomedia.cli.commands.ideas import (
    add_archive,
    add_generate,
    add_import,
    add_kind,
    add_pause_resume,
    add_redraft_strays,
)
from autonomedia.cli.commands.ops import (
    add_backup,
    add_init_db,
    add_move_out,
    add_retention,
    add_settings,
)
from autonomedia.cli.commands.platforms import (
    add_connect,
    add_first_post,
    add_health,
    add_revoke,
)
from autonomedia.cli.commands.publishing import add_publish, add_record_link
from autonomedia.cli.commands.research import add_research
from autonomedia.cli.commands.review import (
    add_approve_passing,
    add_checks,
    add_reject,
    add_reserve,
    add_review,
)
from autonomedia.cli.commands.schedule import (
    add_alerts,
    add_clear_halt,
    add_forecast,
    add_halt,
    add_run,
    add_schedule,
    add_stats,
)
from autonomedia.cli.commands.service import (
    add_setup,
    add_start,
    add_status,
    add_stop,
)
from autonomedia.core.config import load_settings
from autonomedia.core.logging import configure_logging

# Registration order is the order ``--help`` lists the commands in.
COMMANDS = [
    add_setup,
    add_start,
    add_stop,
    add_status,
    add_init_db,
    add_run,
    add_schedule,
    add_pause_resume,
    add_halt,
    add_clear_halt,
    add_first_post,
    add_retention,
    add_stats,
    add_publish,
    add_kind,
    add_archive,
    add_reserve,
    add_checks,
    add_review,
    add_reject,
    add_approve_passing,
    add_forecast,
    add_redraft_strays,
    add_alerts,
    add_research,
    add_farcaster_signer,
    add_lens_login,
    add_record_link,
    add_connect,
    add_revoke,
    add_health,
    add_import,
    add_generate,
    add_backup,
    add_move_out,
    add_settings,
    add_actions,
    add_do,
]


def build_parser() -> argparse.ArgumentParser:
    """Build the ``autonomedia-ideas`` parser with every command in ``COMMANDS``."""
    parser = argparse.ArgumentParser(prog="autonomedia", description="Autonomedia CLI")
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    for add in COMMANDS:
        add(subparsers)
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse ``argv`` (default: ``sys.argv[1:]``) with the CLI parser."""
    return build_parser().parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """Run one CLI command: load settings, set up logging, dispatch to its handler.

    Args:
        argv: arguments without the program name; ``None`` reads ``sys.argv``.

    Raises:
        SystemExit: exit code 1 (after printing help) when no command is given;
            argparse also exits on invalid arguments.
    """
    given = list(sys.argv[1:] if argv is None else argv)
    if given[:1] != ["setup"]:  # it writes .env first, then reads it
        load_settings()
    configure_logging()
    parser = build_parser()
    args = parser.parse_args(given)

    if not args.command:
        parser.print_help()
        sys.exit(1)

    args.func(args)


if __name__ == "__main__":
    main()
