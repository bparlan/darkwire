"""The one shared SQLite connection, its lock, and schema bring-up."""

import logging
import sqlite3
import threading
from contextlib import suppress
from pathlib import Path
from types import TracebackType

# The instance, imported from its module: mypy otherwise resolves the
# ``config.settings`` submodule while checking the config <-> database cycle.
from autonomedia.core.config.settings import settings
from autonomedia.core.wording import same_words_key

logger = logging.getLogger("autonomedia.database")


class _TxLock:
    """A re-entrant lock that rolls back a failed block's open transaction.

    Every function that touches the shared connection runs inside
    ``with _db_lock:``. When the outermost block exits with a transaction
    still open, its uncommitted writes are rolled back here, so the next
    caller's ``commit()`` cannot persist them:

    - after an exception, the partial writes of a failed function (audit
      v1.0 B1);
    - after a normal exit, writes a function forgot to commit, for example an
      early ``return`` after an UPDATE that matched nothing (audit v2.0 B3).
      That case is logged as a warning: it is a bug in the function.

    Nested blocks (one public function calling another) act only when the
    outermost block exits, so an inner failure that an outer function catches
    does not undo the outer function's work.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._depth = 0  # only read or written while self._lock is held

    def __enter__(self) -> "_TxLock":
        self._lock.acquire()
        self._depth += 1
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            self._depth -= 1
            if self._depth == 0:
                _rollback_open_transaction(failed=exc_type is not None)
        finally:
            self._lock.release()


def _rollback_open_transaction(*, failed: bool) -> None:
    conn = _conn
    if conn is not None and conn.in_transaction:
        if not failed:
            logger.warning("rolled back writes a function left uncommitted")
        # On failure the original exception is the one worth raising.
        with suppress(sqlite3.Error):
            conn.rollback()


# Guards every public function's execute+commit pair so concurrent worker
# threads cannot interleave on the shared SQLite connection, and rolls back
# a failed function's partial writes.
_db_lock = _TxLock()


# Module-level connection: tests point AUTONOMEDIA_DB_PATH at a throwaway file
# and call close_connection() between cases.
_conn: sqlite3.Connection | None = None


def _db_path() -> str:
    return str(settings.db_path)


def get_pool() -> sqlite3.Connection:
    """Return the shared connection, opening and migrating it on first use.

    The first call creates the parent directory (unless ``:memory:``), enables
    foreign keys, a 5 s busy timeout and, for a file, WAL, then runs
    ``migrate``. Later calls return the same connection.

    Raises:
        Exception: Whatever ``migrate`` raises; the connection is closed and
            not kept, so the next call tries again.
    """
    global _conn
    if _conn is not None:
        return _conn
    # Checked again under the lock: ``async_*`` calls run in worker threads,
    # and two first calls must not each open (and migrate) a connection.
    with _db_lock:
        if _conn is not None:
            return _conn
        path = _db_path()
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.create_function("same_words_key", 1, same_words_key, deterministic=True)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        if path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        from autonomedia.core.migrations import migrate  # imports this module

        _conn = conn  # set first: a migration's backup reads it back
        try:
            # Every opening brings the file to the latest schema, so a CLI
            # command that writes before ``init_db`` never meets a missing
            # table. A no-op (one pragma read) when already current.
            migrate(conn)
        except Exception:
            _conn = None
            conn.close()
            raise
        conn.commit()
        from autonomedia.core.database import settings_store  # imports this module

        settings_store.load_cache(conn)
        return conn


def close_connection() -> None:
    """Close the shared connection, if open, so the next use reopens it."""
    global _conn
    from autonomedia.core.database import settings_store  # imports this module

    settings_store.forget_cache()
    if _conn is not None:
        _conn.close()
        _conn = None


def init_db() -> sqlite3.Connection:
    """Bring the schema to the latest numbered migration (cheap when current)."""
    from autonomedia.core.database import settings_store  # imports this module
    from autonomedia.core.migrations import migrate  # local: it imports this module

    with _db_lock:
        conn = get_pool()
        if migrate(conn):
            settings_store.load_cache(conn)  # a migration may move settings
        conn.commit()
        return conn
