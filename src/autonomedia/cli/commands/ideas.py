"""Idea commands: pause/resume, kind, archive, import, generate, redraft-strays."""

import argparse
import asyncio
import json
import sys

from autonomedia.cli.commands.parsing import Subparsers
from autonomedia.core.database import (
    archive_idea,
    get_idea,
    init_db,
    pause_content,
    pause_idea,
    pause_platform,
    resume_content,
    resume_idea,
    resume_platform,
    set_idea_kind,
    unarchive_idea,
)
from autonomedia.core.idea_kind import KINDS, effective_max_gap_days


def cmd_import_csv(args: argparse.Namespace) -> None:
    """Load the exported idea CSV once, leaving published state untouched."""
    from autonomedia.ingestion.csv_import import import_csv

    report = import_csv(args.csv, batch_id=args.batch, dry_run=args.dry_run)
    print(json.dumps(report, indent=2))


def cmd_generate_drafts(args: argparse.Namespace) -> None:
    """Write every missing idea/platform draft; stored drafts are never replaced."""
    from autonomedia.content.generate import generate_drafts

    report = asyncio.run(generate_drafts(dry_run=args.dry_run))
    print(json.dumps(report, indent=2))


def _pause_target(args: argparse.Namespace, resume: bool) -> str:
    """Pause or resume exactly one content, idea or platform scope."""
    if args.platform:
        if resume:
            resume_platform(args.platform)
        else:
            pause_platform(args.platform)
        return f"platform {args.platform}"
    if args.idea:
        if resume:
            resume_idea(args.idea)
        else:
            pause_idea(args.idea)
        return f"idea {args.idea}"
    if resume:
        resume_content(args.target)
    else:
        pause_content(args.target)
    return f"content {args.target}"


def cmd_pause(args: argparse.Namespace) -> None:
    """Pause one content, idea or platform scope."""
    print(f"paused {_pause_target(args, resume=False)}")


def cmd_resume(args: argparse.Namespace) -> None:
    """Resume one content, idea or platform scope."""
    print(f"resumed {_pause_target(args, resume=True)}")


def cmd_kind(args: argparse.Namespace) -> None:
    """Show or set an idea's kind (one_shot or recurring) and longest gap."""
    init_db()
    if args.kind is None:
        idea = get_idea(args.idea_id)
    else:
        if args.max_gap is not None and args.default_gap:
            sys.exit("give --max-gap or --default-gap, not both")
        if args.max_gap is not None and args.max_gap <= 0:
            sys.exit("--max-gap must be more than 0 days")
        if args.max_gap is not None or args.default_gap:
            idea = set_idea_kind(args.idea_id, args.kind, args.max_gap)
        else:
            idea = set_idea_kind(args.idea_id, args.kind)
    if idea is None:
        sys.exit(f"idea {args.idea_id} not found")
    gap = effective_max_gap_days(idea)
    own = "" if idea["max_gap_days"] is None else " (its own)"
    line = f"{idea['id']}: {idea['kind']}"
    if gap is not None:
        line += f", at least every {gap:g} days on each platform{own}"
    print(line)


def cmd_archive(args: argparse.Namespace) -> None:
    """Archive an idea (or bring it back with --undo); nothing is deleted."""
    init_db()
    idea = (unarchive_idea if args.undo else archive_idea)(args.idea_id)
    if idea is None:
        sys.exit(f"idea {args.idea_id} not found")
    if idea["archived_at"]:
        when = idea["archived_at"]
        print(f"{idea['id']}: archived at {when} (drafts and history kept)")
    else:
        print(f"{idea['id']}: back from the archive")


def cmd_redraft_strays(args: argparse.Namespace) -> None:
    """Redraft every live draft that tags an account not in the Brand Ledger.

    Each exact variant is redrafted (an approved one goes back to review);
    nothing is posted. ``--dry-run`` only lists them.
    """
    from autonomedia.content.drafts import rerender_draft
    from autonomedia.content.mentions import stray_drafts, stray_mentions

    init_db()
    found = stray_drafts()
    print(f"{len(found)} draft(s) tag accounts that are not in the Brand Ledger")
    if args.dry_run or not found:
        for row in found:
            print(
                f"  {row['idea_id']:<22}{row['platform']:<16}{' '.join(row['strays'])}"
            )
        return

    async def run() -> tuple[int, list[str]]:
        done, failed = 0, []
        for row in found:
            idea = get_idea(row["idea_id"])
            label = f"{row['idea_id']} {row['platform']}"
            if idea is None:
                failed.append(f"{label}: idea not found")
                continue
            try:
                draft = await rerender_draft(idea, row["platform"], replaces=row["id"])
            except Exception as exc:  # noqa: BLE001 - report and carry on
                failed.append(f"{label}: {exc}")
                print(f"  ✗ {label}: {exc}")
                continue
            left = stray_mentions(draft["body"], row["platform"])
            done += 1
            print(
                f"  ✓ {label} -> {draft['spec_id']} ({draft['provider']})"
                + (f"  still: {' '.join(left)}" if left else "")
            )
        return done, failed

    done, failed = asyncio.run(run())
    print(f"redrafted {done}, failed {len(failed)}; nothing was posted")
    if failed:
        sys.exit(1)


def add_pause_resume(subparsers: Subparsers) -> None:
    """Register ``pause-resume``."""
    for name, handler in (("pause", cmd_pause), ("resume", cmd_resume)):
        action = subparsers.add_parser(name, help=f"{name.title()} one scope")
        action.add_argument("target", nargs="?", default="")
        action.add_argument("--idea", default=None, help="Idea id instead of content")
        action.add_argument(
            "--platform", default=None, help="Platform instead of content"
        )
        action.set_defaults(func=handler)


def add_kind(subparsers: Subparsers) -> None:
    """Register ``kind``."""
    kind_parser = subparsers.add_parser(
        "kind", help="Show or set an idea's kind: one_shot or recurring"
    )
    kind_parser.add_argument("idea_id")
    kind_parser.add_argument("kind", nargs="?", choices=KINDS)
    kind_parser.add_argument(
        "--max-gap",
        type=float,
        metavar="DAYS",
        help="Recurring: the idea's own longest gap between appearances",
    )
    kind_parser.add_argument(
        "--default-gap",
        action="store_true",
        help="Recurring: drop the idea's own gap and follow the setting",
    )
    kind_parser.set_defaults(func=cmd_kind)


def add_archive(subparsers: Subparsers) -> None:
    """Register ``archive``."""
    archive_parser = subparsers.add_parser(
        "archive", help="Archive an idea instead of deleting it (--undo brings it back)"
    )
    archive_parser.add_argument("idea_id")
    archive_parser.add_argument(
        "--undo", action="store_true", help="Bring the archived idea back"
    )
    archive_parser.set_defaults(func=cmd_archive)


def add_redraft_strays(subparsers: Subparsers) -> None:
    """Register ``redraft-strays``."""
    strays_parser = subparsers.add_parser(
        "redraft-strays",
        help="Redraft drafts that tag accounts not in the Brand Ledger",
    )
    strays_parser.add_argument("--dry-run", action="store_true", help="Only list them")
    strays_parser.set_defaults(func=cmd_redraft_strays)


def add_import(subparsers: Subparsers) -> None:
    """Register ``import``."""
    import_parser = subparsers.add_parser(
        "import", help="Import an exported idea CSV as local draft ideas"
    )
    import_parser.add_argument("csv", help="Path to the exported CSV")
    import_parser.add_argument(
        "--batch",
        default=None,
        help="Batch id recorded on new rows (default: import-<today>)",
    )
    import_parser.add_argument(
        "--dry-run", action="store_true", help="Report counts without writing"
    )
    import_parser.set_defaults(func=cmd_import_csv)


def add_generate(subparsers: Subparsers) -> None:
    """Register ``generate``."""
    generate_parser = subparsers.add_parser(
        "generate", help="Generate missing drafts for every idea/platform"
    )
    generate_parser.add_argument(
        "--dry-run", action="store_true", help="Report counts without writing"
    )
    generate_parser.set_defaults(func=cmd_generate_drafts)
