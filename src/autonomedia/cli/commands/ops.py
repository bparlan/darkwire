"""Operations commands: init-db, retention, settings, backup, move-out."""

import argparse
import json
import logging
import sys
from pathlib import Path

from autonomedia.cli.commands.parsing import Subparsers
from autonomedia.core import backup, retention
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    init_db,
)
from autonomedia.core.instance import AlreadyRunning, instance_lock
from autonomedia.core.logging import configure_logging


def cmd_init_db(args: argparse.Namespace) -> None:
    """Initialize the database schema."""
    configure_logging(stream_level=logging.WARNING)  # not a line per migration
    init_db().close()
    print(f"The database is ready: {settings.db_path}")


def cmd_retention(args: argparse.Namespace) -> None:
    """Archive old events and delete old screenshots now (or only count)."""
    result = retention.run(dry_run=args.dry_run)
    prefix = "dry run: would archive" if args.dry_run else "archived"
    shots = result["screenshots_deleted"]
    print(
        f"{prefix} {result['events_archived']} events older than "
        f"{result['events_days']} days; "
        f"{'would delete' if args.dry_run else 'deleted'} {shots} "
        f"screenshot{'s' if shots != 1 else ''} older than "
        f"{result['screenshots_days']} days "
        f"({result['bytes_freed'] // 1024} KiB); "
        f"kept {result['screenshots_kept_as_proof']} as proof of a published post"
    )
    for path in result["archive_files"]:
        print(f"  archive: {path}")


def _cli_value(text: str) -> object:
    """JSON when it parses (numbers, true, {...}); otherwise the raw text."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def cmd_settings(args: argparse.Namespace) -> None:
    """List, read, change or reset operator settings (same rules as the UI)."""
    try:
        if args.action == "set":
            registry.save({args.key: _cli_value(args.value)})
        elif args.action == "reset":
            registry.reset(args.key)
    except registry.SettingsError as exc:
        for key, reason in exc.errors.items():
            print(f"{key}: {reason}", file=sys.stderr)
        sys.exit(2)
    except KeyError:
        print(f"{args.key}: unknown setting", file=sys.stderr)
        sys.exit(2)
    rows = registry.describe()["settings"]
    if args.key:
        rows = [row for row in rows if row["key"] == args.key]
        if not rows:
            print(f"{args.key}: unknown setting", file=sys.stderr)
            sys.exit(2)
    for row in rows:
        value = json.dumps(row["value"])
        print(f"{row['key']:<30} {value:<40} {row['source']}")


def cmd_backup(args: argparse.Namespace) -> None:
    """Create, list or restore verified database backups."""
    if args.action == "list":
        for path in backup.list_backups():
            print(f"{path.stat().st_size:>10}  {path}")
        return
    if args.action == "create":
        print(backup.create("manual"))
        return
    if not args.path:
        print("restore needs the backup file path (see: backup list)", file=sys.stderr)
        sys.exit(2)
    try:
        # Swapping the file under a running app would corrupt its view.
        with instance_lock(role="restore"):
            safety = backup.restore(Path(args.path))
    except AlreadyRunning as exc:
        print(f"{exc}; stop it before restoring.", file=sys.stderr)
        sys.exit(1)
    except backup.BackupError as exc:
        print(f"restore refused: {exc}", file=sys.stderr)
        sys.exit(2)
    print(f"restored {args.path}; the previous database is saved as {safety}")


def cmd_move_out(args: argparse.Namespace) -> None:
    """Hand this database over to another machine, or take that back."""
    try:
        with instance_lock(role="move-out"):
            if args.undo:
                registry.set_moved(False)
                print("this copy may publish again; its mode is as you left it")
                return
            # First the copy, then the mark: what moves does not carry it.
            path = backup.create("move-out")
            registry.set_moved(True)
    except AlreadyRunning as exc:
        print(f"{exc}; stop it first.", file=sys.stderr)
        sys.exit(1)
    print(path)
    print("Take this file to the other machine. This copy publishes nothing now.")


def add_move_out(subparsers: Subparsers) -> None:
    """Register ``move-out``."""
    parser = subparsers.add_parser(
        "move-out", help="Back up for another machine; this copy stops publishing"
    )
    parser.add_argument("--undo", action="store_true", help="publish from here again")
    parser.set_defaults(func=cmd_move_out)


def add_init_db(subparsers: Subparsers) -> None:
    """Register ``init-db``."""
    init_parser = subparsers.add_parser(
        "init-db", help="Initialize the database schema"
    )
    init_parser.set_defaults(func=cmd_init_db)


def add_retention(subparsers: Subparsers) -> None:
    """Register ``retention``."""
    retention_parser = subparsers.add_parser(
        "retention", help="Archive old events, delete old screenshots"
    )
    retention_parser.add_argument(
        "--dry-run", action="store_true", help="Only count what would go"
    )
    retention_parser.set_defaults(func=cmd_retention)


def add_backup(subparsers: Subparsers) -> None:
    """Register ``backup``."""
    backup_parser = subparsers.add_parser(
        "backup", help="Create, list or restore verified database backups"
    )
    backup_parser.add_argument(
        "action", nargs="?", default="list", choices=("list", "create", "restore")
    )
    backup_parser.add_argument("path", nargs="?", help="backup file to restore")
    backup_parser.set_defaults(func=cmd_backup)


def add_settings(subparsers: Subparsers) -> None:
    """Register ``settings``."""
    settings_parser = subparsers.add_parser(
        "settings", help="List, get, set or reset operator settings"
    )
    settings_parser.add_argument(
        "action", nargs="?", default="list", choices=("list", "get", "set", "reset")
    )
    settings_parser.add_argument("key", nargs="?")
    settings_parser.add_argument("value", nargs="?")
    settings_parser.set_defaults(func=cmd_settings)
