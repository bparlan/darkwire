#!/usr/bin/env python3
"""Strict working-tree scope gate.

Verifies that every path changed in the working tree (staged, unstaged,
renamed, or untracked) is inside a declared allowlist.

Usage:
    python3 scripts/checks/scope_gate.py --scope="src/,tests/,justfile"

An entry ending in "/" (or resolving to a directory) is a directory prefix;
anything else must match a file path exactly. A lone "." declares the whole
working tree, which is the honest declaration for a repo-wide archival commit.
Two paths are always allowed:
the graph artifacts (`.omp/graph/`) and nested worktrees (`.omp/worktrees/`),
because they are generated/ignored and never part of a review surface.

Exit codes: 0 = within scope, 1 = drift or bad invocation.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

IGNORED_PREFIXES = (".omp/graph/", ".omp/worktrees/")
MAX_REPORTED = 40


def repo_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    return Path(__file__).resolve().parents[2]


def changed_paths(root: Path) -> list[tuple[str, str]]:
    """Return (path, reason) for every changed path, including rename sources."""
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "-uall"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"git status failed: {result.stderr.decode(errors='replace')}")

    fields = result.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    changes: list[tuple[str, str]] = []
    index = 0
    while index < len(fields):
        entry = fields[index]
        index += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        changes.append((path, status))
        # Rename/copy entries carry the original path as the next NUL field.
        if ("R" in status or "C" in status) and index < len(fields) and fields[index]:
            changes.append((fields[index], status))
            index += 1
    return changes


def is_allowed(path: str, root: Path, declared: list[str]) -> bool:
    if path.startswith(IGNORED_PREFIXES):
        return True
    for entry in declared:
        if entry in (".", "/"):
            return True
        if entry.endswith("/"):
            if path.startswith(entry):
                return True
            continue
        if (root / entry).is_dir():
            if path.startswith(entry.rstrip("/") + "/"):
                return True
            continue
        if path == entry:
            return True
    return False


def say(message: str = "") -> None:
    sys.stdout.write(message + "\n")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", required=True, help="comma-separated allowlist")
    parser.add_argument("--root", default=None, help="repository root (tests)")
    args = parser.parse_args(argv)

    root = repo_root(args.root)
    declared = [item.strip() for item in args.scope.split(",") if item.strip()]
    if not declared:
        sys.stderr.write("FAILURE: --scope is empty; refusing a vacuous pass\n")
        return 1

    changes = changed_paths(root)
    drift = [
        (path, status)
        for path, status in changes
        if not is_allowed(path, root, declared)
    ]

    say(f"Declared scope: {declared}")
    if not changes:
        say("Modified files: (none)")
        say("SUCCESS: working tree clean, nothing outside scope")
        return 0

    say(f"Modified files: {len(changes)}")
    if not drift:
        say(f"SUCCESS: all {len(changes)} changed paths are inside the declared scope")
        return 0

    say(f"\nFAILURE: {len(drift)} changed path(s) outside the declared scope:")
    for path, status in drift[:MAX_REPORTED]:
        say(f"  - [{status}] {path}")
    if len(drift) > MAX_REPORTED:
        say(f"  ... and {len(drift) - MAX_REPORTED} more")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
