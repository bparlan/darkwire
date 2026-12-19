"""One health read for the rail and ``/api/health``.

Every section is probed in-process: no browser, no network. A probe that
raises degrades that section to ``unknown`` instead of failing the request.
"""

import asyncio
import json
import re

from autonomedia import __version__
from autonomedia.core.config import PROJECT_ROOT
from autonomedia.core.database import _db_lock, get_pool
from autonomedia.core.status import FAILED, MISSING, OK, UNKNOWN

LEDGER_PATH = PROJECT_ROOT / ".omp" / "work_ledger.json"
_INC_PATTERN = re.compile(r"INC-(\d+)")


def _quick_check() -> str:
    """SQLite's fast structural check: ``ok`` or the first problem found.

    Holds the database lock: health runs in worker threads, and two checks on
    the one shared connection would otherwise read each other's cursor.
    """
    with _db_lock:
        return str(get_pool().execute("PRAGMA quick_check").fetchone()[0])


def _db() -> str:
    try:
        return OK if _quick_check() == "ok" else FAILED
    except Exception:
        return UNKNOWN


def _dir(path: str) -> str:
    try:
        return OK if (PROJECT_ROOT / path).is_dir() else MISSING
    except Exception:
        return UNKNOWN


def current_increment() -> str:
    """Highest verified increment id in the ledger, or ``unknown``."""
    try:
        payload = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
        numbers = [
            int(match.group(1))
            for item in payload.get("increments", [])
            if item.get("status") == "VERIFIED"
            for match in [_INC_PATTERN.search(str(item.get("id", "")))]
            if match
        ]
        return f"INC-{max(numbers):02d}" if numbers else UNKNOWN
    except Exception:
        return UNKNOWN


def get_status_data() -> dict[str, str]:
    """Status of db, runtime, tests and src as ok/missing/unknown."""
    return {
        "db": _db(),
        "runtime": _dir("runtime"),
        "tests": _dir("tests"),
        "src": _dir("src/autonomedia"),
    }


def _health_status() -> dict[str, str]:
    payload = {"version": __version__, "increment": current_increment()}
    return {**payload, **get_status_data()}


async def get_health_status() -> dict[str, str]:
    """The health payload, computed in a worker thread for the API route.

    ``PRAGMA quick_check`` reads the whole database and the ledger is a file
    read; the dashboard polls this every 60 s, so neither may run on the
    event loop the scheduler shares.
    """
    return await asyncio.to_thread(_health_status)


__all__ = ["current_increment", "get_health_status", "get_status_data"]
