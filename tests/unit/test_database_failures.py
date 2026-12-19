"""Database failures: a failed write rolls back (B1); a locked read raises (A8)."""

import sqlite3
from collections.abc import Iterator

import pytest

from autonomedia.core import database
from autonomedia.core.database import (
    _db_lock,
    close_connection,
    get_pool,
    runtime_flag,
    set_runtime_flag,
)


@pytest.fixture
def db(tmp_path, monkeypatch) -> Iterator[sqlite3.Connection]:
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "test.db"))
    try:
        yield get_pool()
    finally:
        close_connection()


def _insert_flag(conn: sqlite3.Connection, name: str) -> None:
    conn.execute(
        "INSERT INTO runtime_flags (name, value) VALUES (?, ?)",
        (name, "partial"),
    )


def test_a_failed_block_does_not_leak_into_the_next_commit(db):
    with pytest.raises(RuntimeError), _db_lock:
        _insert_flag(db, "half_written")
        raise RuntimeError("fails after the first statement")

    assert not db.in_transaction
    set_runtime_flag("other", "1")  # commits

    assert runtime_flag("half_written") is None
    assert runtime_flag("other") == "1"


def test_an_inner_failure_caught_by_the_outer_block_keeps_outer_writes(db):
    with _db_lock:
        _insert_flag(db, "outer")
        try:
            with _db_lock:
                raise RuntimeError("inner")
        except RuntimeError:
            pass
        db.commit()

    assert runtime_flag("outer") == "partial"


def test_a_real_function_failing_half_way_rolls_back(db, monkeypatch):
    idea_id = database.store_idea("t", "c", ["mastodon"])
    database.save_content(idea_id, "mastodon", "draft body")
    before = (database.get_idea(idea_id), database.get_contents(idea_id))

    def boom(conn: sqlite3.Connection, idea_id: str) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr("autonomedia.core.database.ideas._sync_idea_status", boom)
    with pytest.raises(sqlite3.OperationalError):
        database.set_platform_publish_state(idea_id, "mastodon", True)

    set_runtime_flag("later", "1")  # the next caller's commit
    assert (database.get_idea(idea_id), database.get_contents(idea_id)) == before


def test_the_lock_is_still_released_after_a_failure(db):
    with pytest.raises(RuntimeError), _db_lock:
        raise RuntimeError("x")
    assert _db_lock._depth == 0
    assert _db_lock._lock.acquire(blocking=False)
    _db_lock._lock.release()


# --- A8: settings reads report a locked database instead of reading defaults --
class _Failing:
    def __init__(self, message: str) -> None:
        self.message = message

    def execute(self, *args: object) -> None:
        raise sqlite3.OperationalError(self.message)


def test_a_locked_database_is_not_read_as_no_settings(db, monkeypatch):
    from autonomedia.core.database import settings_store

    monkeypatch.setattr(
        settings_store, "get_pool", lambda: _Failing("database is locked")
    )
    with pytest.raises(sqlite3.OperationalError):
        settings_store.read_settings()
    with pytest.raises(sqlite3.OperationalError):
        settings_store.read_setting("anything")


def test_a_missing_settings_table_still_reads_as_no_settings(db, monkeypatch):
    from autonomedia.core.database import settings_store

    monkeypatch.setattr(
        settings_store, "get_pool", lambda: _Failing("no such table: settings")
    )
    assert settings_store.read_settings() == {}
    assert settings_store.read_setting("anything") is None


# --- A16: paging is bound and clamped; search wildcards are literal -----------
def test_search_takes_percent_and_underscore_literally(db):
    hit = database.store_idea("Save 50% now", "body", ["mastodon"])
    database.store_idea("Save 500 now", "body", ["mastodon"])
    database.store_idea("snake_case", "body", ["mastodon"])
    database.store_idea("snakeXcase", "body", ["mastodon"])

    assert [i["id"] for i in database.get_ideas_by_status(q="50%")] == [hit]
    assert [i["topic"] for i in database.get_ideas_by_status(q="e_c")] == ["snake_case"]

    plain = database.store_idea("plain", "body", ["mastodon", "bluesky"])
    database.save_content(plain, "mastodon", "Half off: 50% today")
    database.save_content(plain, "bluesky", "Half off: 500 today")
    found = database.list_contents(q="50%")
    assert [row["body"] for row in found] == ["Half off: 50% today"]


def test_paging_is_clamped_and_offset_coerced(db):
    for n in range(3):
        database.store_idea(f"idea {n}", "body", ["mastodon"])

    assert len(database.get_ideas_by_status(limit=10_000)) == 3
    assert database.get_ideas_by_status(limit=-5) == []
    assert len(database.get_ideas_by_status(limit=2, offset=-7)) == 2
    assert len(database.get_ideas_by_status(limit=2, offset="1")) == 2  # type: ignore[arg-type]
    assert len(database.list_contents(limit=1, offset=0)) == 0
