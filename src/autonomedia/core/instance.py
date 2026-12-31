"""Single-instance lock: one scheduler-owning process per database.

Two schedulers on one database would race for the same approved content.
The atomic claim already stops a double post, but two loops still double the
probes, browser launches and logs. ``instance_lock`` takes an exclusive
``flock`` on ``autonomedia.lock`` next to the database:

* the kernel releases it when the process dies, so a crash never leaves a
  stale lock behind and a login agent can restart at once;
* the file records who holds it (pid, role, start time) so the refusal
  message names the running owner.
"""

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from autonomedia.core.config import settings


class AlreadyRunning(RuntimeError):
    """Another process holds the lock for this database."""


def lock_path() -> Path:
    """The instance lock file: ``autonomedia.lock`` beside the database."""
    return settings.db_path.parent / "autonomedia.lock"


def _owner(path: Path) -> str:
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        owner = f"pid {info['pid']}, {info['role']}, since {info['started_at']}"
        return f"{owner}, at {info['url']}" if info.get("url") else owner
    except (OSError, ValueError, KeyError):
        return "owner unknown"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def holder(path: Path | None = None) -> dict[str, Any] | None:
    """Who holds the lock now, as the lock file says; ``None`` when nobody does.

    A number alone proves nothing: the kernel may have given it to another program.
    So the lock itself is tried, and only by who finds the recorded process alive:
    trying it would refuse an app that starts at the same moment.
    """
    target = path or lock_path()
    try:
        info = json.loads(target.read_text(encoding="utf-8"))
        pid = int(info["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not _alive(pid):
        return None
    with target.open("a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {**info, "pid": pid}
    return None


@contextmanager
def instance_lock(
    path: Path | None = None, *, role: str, url: str | None = None
) -> Iterator[Path]:
    """Hold the lock for the ``with`` block or raise ``AlreadyRunning``."""
    target = path or lock_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # "a+" never truncates: a refused second opener must not wipe the owner.
    handle = target.open("a+", encoding="utf-8")
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning(
                f"Autonomedia is already running for {settings.db_path} "
                f"({_owner(target)})"
            ) from None
        handle.seek(0)
        handle.truncate()
        handle.write(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "role": role,
                    "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "url": url,
                    "launched_by": settings.launched_by,
                }
            )
        )
        handle.flush()
        yield target
    finally:
        handle.close()  # closing the descriptor releases the flock
