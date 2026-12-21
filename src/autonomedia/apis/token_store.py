"""Small private JSON files the API clients keep their renewed tokens in.

Threads and Lens renew their access tokens and keep the renewed ones next to
the database (``runtime/api_tokens/<platform>.json``). The file is written
atomically (a unique temp file in the same folder, then rename) and readable
only by the owner. :func:`update_private_json` reads, changes and writes a file
under an exclusive ``flock`` (``<name>.json.lock``), so two writers in any
processes never lose each other's change (audit v3.0 B6).
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

#: Owner read/write only: the file holds live tokens.
PRIVATE_FILE_MODE = 0o600


def read_private_json(path: Path) -> dict[str, Any]:
    """The stored object, or ``{}`` when the file is missing, unreadable or not
    a JSON object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_private_json(path: Path, data: dict[str, Any]) -> None:
    """Replace the file with ``data``, atomically, mode ``0600``.

    Raises:
        OSError: when the directory or file cannot be written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # A unique name per writer, so two writers never share one temp file;
    # mkstemp creates it 0600, so the tokens are never readable by others.
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), PRIVATE_FILE_MODE)
            handle.write(json.dumps(data, indent=2))
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def lock_path(path: Path) -> Path:
    """The lock file that guards ``path``'s read-change-write: ``<name>.lock``."""
    return path.with_name(f"{path.name}.lock")


@contextmanager
def file_lock(target: Path) -> Iterator[None]:
    """Hold an exclusive ``flock`` on ``target`` (created 0600) for the block.

    It blocks until the lock is free: use it for short, local work only, never
    across a network request on the event loop. The kernel releases it when
    the process dies.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_RDWR | os.O_CREAT, PRIVATE_FILE_MODE)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the flock


def update_private_json(
    path: Path, change: Callable[[dict[str, Any]], dict[str, Any] | None]
) -> dict[str, Any]:
    """Read ``path``, apply ``change`` and write its result, under the file lock.

    ``change`` gets the stored object (``{}`` when there is none) and returns
    the new one, or ``None`` to leave the file as it is.

    Returns:
        What the file holds afterwards.
    """
    with file_lock(lock_path(path)):
        current = read_private_json(path)
        updated = change(dict(current))
        if updated is None:
            return current
        write_private_json(path, updated)
        return updated


def delete_private_json(path: Path) -> bool:
    """Remove ``path`` under its file lock; ``True`` when there was one."""
    with file_lock(lock_path(path)):
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True


def chunked[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    """Consecutive slices of ``items`` of at most ``size`` (the API page limit).

    Example:
        >>> [list(c) for c in chunked([1, 2, 3], 2)]
        [[1, 2], [3]]
    """
    for start in range(0, len(items), size):
        yield items[start : start + size]
