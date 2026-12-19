"""Small private JSON files the API clients keep their renewed tokens in.

Threads and Lens renew their access tokens and keep the renewed ones next to
the database (``runtime/api_tokens/<platform>.json``). The file is written
atomically (temp file, then rename) and readable only by the owner.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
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
    tmp = path.with_suffix(".tmp")
    # Created 0600 from the start, so the tokens are never readable by others,
    # not even for a moment; fchmod covers a leftover temp file.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, PRIVATE_FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), PRIVATE_FILE_MODE)
        handle.write(json.dumps(data, indent=2))
    tmp.replace(path)


def chunked[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    """Consecutive slices of ``items`` of at most ``size`` (the API page limit).

    Example:
        >>> [list(c) for c in chunked([1, 2, 3], 2)]
        [[1, 2], [3]]
    """
    for start in range(0, len(items), size):
        yield items[start : start + size]
