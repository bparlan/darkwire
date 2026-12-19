"""One health read for the rail and ``/api/health``.

Every section is probed in-process: no browser, no network. A probe that
raises degrades that section to ``unknown`` instead of failing the request.
The payload reads only the installed copy (version, database, folders); it
no longer reports the dev tooling's ``.omp`` ledger (audit A17).
"""

import asyncio

from autonomedia import __version__
from autonomedia.core.config import PROJECT_ROOT
from autonomedia.core.database import _db_lock, get_pool
from autonomedia.core.status import FAILED, MISSING, OK, UNKNOWN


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


def get_status_data() -> dict[str, str]:
    """Status of db, runtime, tests and src as ok/missing/unknown."""
    return {
        "db": _db(),
        "runtime": _dir("runtime"),
        "tests": _dir("tests"),
        "src": _dir("src/autonomedia"),
    }


def _health_status() -> dict[str, str]:
    return {"version": __version__, **get_status_data()}


async def get_health_status() -> dict[str, str]:
    """The health payload, computed in a worker thread for the API route.

    ``PRAGMA quick_check`` reads the whole database and the folder checks
    touch the disk; the dashboard polls this every 60 s, so neither may run
    on the event loop the scheduler shares.
    """
    return await asyncio.to_thread(_health_status)


__all__ = ["get_health_status", "get_status_data"]
