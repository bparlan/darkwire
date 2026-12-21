"""P0.4: numbered migrations, verified backups, a restore that works.

* ``PRAGMA user_version`` records which migrations ran; ``init_db`` applies
  only the missing ones, and refuses a database newer than the code.
* A database holding data is backed up (and the backup verified) before any
  migration touches it.
* Backups are pruned to ``backups_keep``; a daily one is taken while the app
  runs; restore swaps a verified backup in after backing up the current file.
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from autonomedia.checks import healthcheck
from autonomedia.core import backup, migrations
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    close_connection,
    get_idea,
    get_pool,
    init_db,
    store_idea,
)
from autonomedia.core.status import FAILED, OK

SNAPSHOT_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "schema"


def _version(path: Path) -> int:
    with sqlite3.connect(path) as conn:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _schema(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        "SELECT type, name, sql FROM sqlite_master "
        "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    return "\n".join(" ".join(str(row[2]).split()) + ";" for row in rows) + "\n"


def _legacy_database_with_one_idea() -> str:
    """A database as every install had it before versioning: user_version 0."""
    init_db()
    idea_id = store_idea("Legacy", "kept across the migration", ["mastodon"])
    get_pool().execute("PRAGMA user_version = 0")
    get_pool().commit()
    close_connection()
    return idea_id


# --- migrations ----------------------------------------------------------------
def test_fresh_database_reaches_the_latest_version_without_a_backup():
    init_db()
    assert _version(settings.db_path) == migrations.LATEST
    assert backup.list_backups() == []


def test_legacy_database_is_backed_up_then_migrated():
    idea_id = _legacy_database_with_one_idea()

    init_db()

    assert _version(settings.db_path) == migrations.LATEST
    [taken] = backup.list_backups()
    assert "pre-migrate-v0-v" in taken.name
    assert _version(taken) == 0  # the copy is the state before migrating
    with sqlite3.connect(taken) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ideas").fetchone()[0] == 1
    assert get_idea(idea_id) is not None


def test_migrating_twice_changes_nothing():
    _legacy_database_with_one_idea()
    init_db()
    before = _schema(get_pool())

    init_db()

    assert _schema(get_pool()) == before
    assert len(backup.list_backups()) == 1


def test_v11_rewrites_iso_approval_times_in_sqlite_format():
    init_db()
    idea_id = store_idea("Mixed", "body", ["mastodon"])
    conn = get_pool()
    conn.execute(
        "UPDATE ideas SET approved_at = '2026-12-19T12:30:00.5+02:00' WHERE id = ?",
        (idea_id,),
    )
    conn.execute("PRAGMA user_version = 10")
    conn.commit()
    close_connection()

    init_db()

    assert get_idea(idea_id)["approved_at"] == "2026-12-19 10:30:00"


def test_v13_rewrites_sqlite_posted_times_as_iso():
    init_db()
    conn = get_pool()
    conn.execute(
        "INSERT INTO post_history (idea_id, platform, status, last_posted_at) "
        "VALUES ('i', 'mastodon', 'published', '2026-12-20 09:00:00')"
    )
    conn.execute(
        "INSERT INTO post_history (idea_id, platform, status, last_posted_at) "
        "VALUES ('i', 'bluesky', 'published', '2026-12-20T08:00:00+00:00')"
    )
    conn.execute("PRAGMA user_version = 12")
    conn.commit()
    close_connection()

    init_db()

    rows = dict(
        get_pool()
        .execute("SELECT platform, last_posted_at FROM post_history")
        .fetchall()
    )
    assert rows == {
        "mastodon": "2026-12-20T09:00:00+00:00",
        "bluesky": "2026-12-20T08:00:00+00:00",
    }
    newest = get_pool().execute("SELECT MAX(last_posted_at) FROM post_history")
    assert newest.fetchone()[0] == "2026-12-20T09:00:00+00:00"


def test_a_database_newer_than_the_code_is_refused():
    init_db()
    get_pool().execute(f"PRAGMA user_version = {migrations.LATEST + 1}")
    get_pool().commit()

    with pytest.raises(migrations.SchemaTooNew):
        init_db()


def test_fresh_schema_matches_the_snapshot_of_the_latest_version():
    """Change the schema only through a new migration and a new snapshot.

    If this fails after a schema edit: add ``Migration(LATEST + 1, ...)`` and
    write ``tests/fixtures/schema/v{LATEST+1}.sql`` from a fresh database.
    Never edit an existing snapshot.
    """
    init_db()
    snapshot = SNAPSHOT_DIR / f"v{migrations.LATEST}.sql"
    assert snapshot.exists(), f"missing {snapshot}"
    assert _schema(get_pool()) == snapshot.read_text(encoding="utf-8")


def test_migration_versions_are_contiguous_from_one():
    assert [m.version for m in migrations.MIGRATIONS] == list(
        range(1, migrations.LATEST + 1)
    )


# --- backups --------------------------------------------------------------------
def test_backup_is_a_verified_copy():
    init_db()
    store_idea("Backed up", "body", ["mastodon"])

    path = backup.create("manual")

    assert path.parent == settings.db_path.parent / "backups"
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM ideas").fetchone()[0] == 1


def test_backups_are_pruned_to_the_configured_count():
    init_db()
    registry.save({"backups_keep": 2})
    made = [backup.create("manual") for _ in range(4)]

    assert backup.list_backups() == [made[3], made[2]]  # newest first


def test_restore_brings_the_old_state_back_and_keeps_the_current_one():
    init_db()
    idea_id = store_idea("Restore me", "body", ["mastodon"])
    saved = backup.create("manual")
    get_pool().execute("DELETE FROM ideas")
    get_pool().commit()

    backup.restore(saved)

    assert get_idea(idea_id) is not None
    assert any("pre-restore" in p.name for p in backup.list_backups())


def test_restore_refuses_a_damaged_file_and_leaves_the_database(tmp_path):
    init_db()
    idea_id = store_idea("Untouched", "body", ["mastodon"])
    damaged = tmp_path / "damaged.db"
    damaged.write_bytes(b"not a database at all")

    with pytest.raises(backup.BackupError):
        backup.restore(damaged)

    assert get_idea(idea_id) is not None


def test_daily_backup_is_due_after_twenty_hours():
    now = datetime(2026, 12, 16, 12, tzinfo=UTC)
    assert backup.backup_due(None, now)
    assert backup.backup_due(now - timedelta(hours=21), now)
    assert not backup.backup_due(now - timedelta(hours=2), now)


async def test_maintenance_loop_takes_a_due_backup_and_stops_promptly():
    init_db()
    stop = asyncio.Event()
    task = asyncio.create_task(backup.run_maintenance(stop, interval=3600))
    for _ in range(100):
        if backup.list_backups():
            break
        await asyncio.sleep(0.02)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    [daily] = backup.list_backups()
    assert "daily" in daily.name


# --- health -----------------------------------------------------------------------
def test_health_reports_a_failed_integrity_check(monkeypatch):
    init_db()
    assert healthcheck.get_status_data()["db"] == OK

    monkeypatch.setattr(healthcheck, "_quick_check", lambda: "row 3 missing")
    assert healthcheck.get_status_data()["db"] == FAILED


async def test_overlapping_health_checks_all_read_ok():
    """Health runs in worker threads; two at once share one connection, so the
    quick check must hold the database lock or one reads the other's cursor."""
    init_db()
    for n in range(200):
        store_idea(f"topic {n}", "Body.", ["mastodon"])

    results = await asyncio.gather(
        *(asyncio.to_thread(healthcheck.get_status_data) for _ in range(200))
    )

    assert {result["db"] for result in results} == {OK}


# --- CLI ---------------------------------------------------------------------------
def test_cli_restore_is_refused_while_the_app_runs(monkeypatch, capsys):
    from autonomedia.cli import main as cli
    from autonomedia.core.instance import instance_lock, lock_path

    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    init_db()
    saved = backup.create("manual")

    with instance_lock(lock_path(), role="app"), pytest.raises(SystemExit) as stop:
        cli.main(["backup", "restore", str(saved)])

    assert stop.value.code == 1
    assert "stop it before restoring" in capsys.readouterr().err


def test_cli_restore_swaps_the_database_when_nothing_runs(monkeypatch, capsys):
    from autonomedia.cli import main as cli

    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    init_db()
    idea_id = store_idea("Via CLI", "body", ["mastodon"])
    saved = backup.create("manual")
    get_pool().execute("DELETE FROM ideas")
    get_pool().commit()

    cli.main(["backup", "restore", str(saved)])

    assert get_idea(idea_id) is not None
    assert "previous database is saved as" in capsys.readouterr().out


def test_the_maintenance_loop_survives_a_locked_database(monkeypatch):
    """Audit v2.0 B1: any error ends one pass, never the loop."""
    init_db()
    calls: list[str] = []

    def locked(_reason: str) -> None:
        calls.append("create")
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(backup, "create", locked)
    monkeypatch.setattr(backup, "backup_due", lambda *_: True)

    async def run() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(backup.run_maintenance(stop, interval=0.01))
        await asyncio.sleep(0.1)
        stop.set()
        await task  # ends cleanly when asked, not with the error

    asyncio.run(run())
    assert len(calls) >= 2  # it kept trying after the first failure


def test_a_failing_migration_leaves_the_previous_version_whole(monkeypatch):
    """Audit v2.0 B11: each migration commits as a whole or not at all."""
    init_db()
    conn = get_pool()
    conn.execute("PRAGMA user_version = 12")
    conn.commit()

    def half_then_fail(c: sqlite3.Connection) -> None:
        c.execute("CREATE TABLE half_done (x INTEGER)")
        raise RuntimeError("crash mid-migration")

    patched = tuple(
        migrations.Migration(m.version, m.summary, half_then_fail)
        if m.version == 13
        else m
        for m in migrations.MIGRATIONS
    )
    monkeypatch.setattr(migrations, "MIGRATIONS", patched)
    with pytest.raises(RuntimeError):
        migrations.migrate(conn)

    assert migrations.current_version(conn) == 12
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "half_done" not in tables


# --- upgrades from shipped schemas (audit v3.0 F1, F2, E2) -------------------------
def _snapshot_versions() -> list[int]:
    return sorted(int(path.stem[1:]) for path in SNAPSHOT_DIR.glob("v*.sql"))


@pytest.mark.parametrize(
    "version", [v for v in _snapshot_versions() if v < migrations.LATEST]
)
def test_a_populated_database_from_each_shipped_schema_migrates_to_the_latest(
    version,
):
    """Build a database from ``v<N>.sql`` with rows in it, then migrate it."""
    close_connection()
    lines = (SNAPSHOT_DIR / f"v{version}.sql").read_text(encoding="utf-8")
    # The snapshot is sorted by type (indexes first): create the tables first.
    statements = sorted(
        (line for line in lines.splitlines() if line.strip()),
        key=lambda line: not line.startswith("CREATE TABLE"),
    )
    with sqlite3.connect(settings.db_path) as conn:
        for statement in statements:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO ideas (id, topic, base_content, platforms) "
            "VALUES ('idea-1', 'Kept', 'body', '[\"mastodon\"]')"
        )
        conn.execute(
            "INSERT INTO contents (id, idea_id, platform, spec_id, provider, model, "
            "body) VALUES ('c-1', 'idea-1', 'mastodon', 'v1', 'template', 'v1', 'b')"
        )
        conn.execute(
            "INSERT INTO post_history (idea_id, platform, status, content_id) "
            "VALUES ('idea-1', 'mastodon', 'published', 'c-1')"
        )
        conn.execute(f"PRAGMA user_version = {version}")
    conn.close()

    init_db()

    assert _version(settings.db_path) == migrations.LATEST
    latest = SNAPSHOT_DIR / f"v{migrations.LATEST}.sql"
    assert _schema(get_pool()) == latest.read_text(encoding="utf-8")
    assert get_idea("idea-1")["topic"] == "Kept"
    counts = [
        get_pool().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("contents", "post_history")
    ]
    assert counts == [1, 1]
    [taken] = backup.list_backups()
    assert f"pre-migrate-v{version}-v{migrations.LATEST}" in taken.name


def test_released_migrations_do_not_read_live_schema_constants():
    """F2: v14 and v17 run frozen SQL, so editing a live SCHEMA cannot change them."""
    import inspect

    for apply in (migrations._v14_observe, migrations._v17_media):
        source = inspect.getsource(apply)
        assert ".SCHEMA" not in source and "import" not in source


def test_auto_approval_reads_use_an_index():
    """E2: the rail polls ``auto_approved_since``; it must not scan contents."""
    init_db()
    plan = " ".join(
        str(row[-1])
        for row in get_pool().execute(
            "EXPLAIN QUERY PLAN SELECT id FROM contents "
            "WHERE auto_approved_at IS NOT NULL AND auto_approved_at >= ?",
            ("2026-12-20",),
        )
    )
    assert "ix_contents_auto_approved" in plan
