"""Contract tests for the per-idea interval policy (M25).

An idea carries two pacing knobs: ``cooldown_hours`` is the base repeat
cadence and ``lifetime_days`` bounds the repeat window from the idea's first
published appearance. These tests pin the storage contract, the legacy
upgrade, the API surface and the scheduler's retirement decision.
"""

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import scheduler
from autonomedia.core.database import (
    approve_content,
    close_connection,
    get_content,
    get_idea,
    get_pool,
    get_post_history,
    init_db,
    record_post,
    save_content,
    set_idea_policy,
    store_idea,
)
from autonomedia.web.main import app
from scripts.db.migration_001 import migrate

PACING_COLUMNS = {"cooldown_hours", "lifetime_days"}
DEAD_IDEA_COLUMNS = {
    "last_posted_at",
    "duration_days",
    "post_count",
    "execution_duration",
}

# The pre-M25 shape: repeat pacing lived nowhere, and four columns written by
# no runtime path lingered on every idea row.
LEGACY_IDEAS_DDL = """
CREATE TABLE ideas (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'idea',
    status TEXT NOT NULL DEFAULT 'pending_rewrite',
    base_content TEXT,
    platforms TEXT DEFAULT '[]',
    verification_status TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    scheduled_at TIMESTAMP,
    last_posted_at TIMESTAMP,
    duration_days INTEGER DEFAULT NULL,
    post_count INTEGER DEFAULT 0,
    execution_duration REAL
)
"""


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Point every query at a throwaway database and profile root."""
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "interval-policy.db"))
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("MASTODON_BROWSER_DATA_DIR", str(tmp_path / "mastodon"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    init_db()
    try:
        yield get_pool()
    finally:
        close_connection()


@pytest.fixture
def client(db) -> TestClient:
    """HTTP client bound to the throwaway database from ``db``."""
    return TestClient(app)


def _legacy_ideas_db(path) -> sqlite3.Connection:
    """Create the pre-M25 ``ideas`` table with one row to preserve."""
    conn = sqlite3.connect(str(path))
    conn.execute(LEGACY_IDEAS_DDL)
    conn.execute("INSERT INTO ideas (id, topic) VALUES ('legacy-1', 'Legacy topic')")
    conn.commit()
    return conn


def test_fresh_db_has_pacing_columns_and_no_dead_idea_columns(db):
    """A new database stores the two knobs and none of the dead counters."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(ideas)")}
    assert columns >= PACING_COLUMNS
    assert DEAD_IDEA_COLUMNS.isdisjoint(columns)
    history = {row[1] for row in db.execute("PRAGMA table_info(post_history)")}
    assert "execution_duration" in history


def test_migration_001_adds_pacing_columns_and_repeats_cleanly(tmp_path):
    """The one-shot migration adds both knobs and is safe to run twice."""
    conn = _legacy_ideas_db(tmp_path / "legacy-001.db")
    try:
        migrate(conn)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
        assert columns >= PACING_COLUMNS

        migrate(conn)
        rerun = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
        assert rerun == columns
        topic = conn.execute(
            "SELECT topic FROM ideas WHERE id = 'legacy-1'"
        ).fetchone()[0]
        assert topic == "Legacy topic"
    finally:
        conn.close()


def test_legacy_schema_upgrade_drops_dead_columns_and_keeps_pacing(
    tmp_path, monkeypatch
):
    """App start removes the dead idea columns and keeps the pacing knobs."""
    db_file = tmp_path / "legacy-upgrade.db"
    conn = _legacy_ideas_db(db_file)
    migrate(conn)
    conn.close()

    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(db_file))
    close_connection()
    try:
        conn = init_db()
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
        assert columns >= PACING_COLUMNS
        assert DEAD_IDEA_COLUMNS.isdisjoint(columns)
        topic = conn.execute(
            "SELECT topic FROM ideas WHERE id = 'legacy-1'"
        ).fetchone()[0]
        assert topic == "Legacy topic"
    finally:
        close_connection()


def test_set_idea_policy_persists_the_new_cadence(db):
    """Both knobs are written together and read back from the idea row."""
    idea_id = store_idea(
        "cadence", "Base.", ["mastodon"], cooldown_hours=168, lifetime_days=30
    )

    updated = set_idea_policy(idea_id, 0, None)

    assert (updated["cooldown_hours"], updated["lifetime_days"]) == (0.0, None)
    stored = get_idea(idea_id)
    assert (stored["cooldown_hours"], stored["lifetime_days"]) == (0.0, None)


def test_set_idea_policy_returns_none_for_an_unknown_idea(db):
    """A missing idea is reported, not fabricated as an update."""
    assert set_idea_policy("missing-idea", 24, 30) is None


def test_create_idea_echoes_and_persists_an_explicit_policy(client):
    """A supplied cadence and window land in the row, not just the response."""
    response = client.post(
        "/api/ideas",
        json={
            "topic": "paced idea",
            "content": "Base content.",
            "cooldown_hours": 24,
            "lifetime_days": 30,
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert (data["cooldown_hours"], data["lifetime_days"]) == (24, 30)
    stored = get_idea(data["idea_id"])
    assert (stored["cooldown_hours"], stored["lifetime_days"]) == (24, 30)


def test_create_idea_without_a_policy_uses_the_scheduler_cadence(client):
    """An omitted policy keeps the scheduler default and an evergreen window."""
    response = client.post(
        "/api/ideas", json={"topic": "defaulted idea", "content": "Base."}
    )

    assert response.status_code == 201
    data = response.json()
    assert data["cooldown_hours"] == scheduler.DEFAULT_COOLDOWN_HOURS
    assert data["lifetime_days"] is None


@pytest.mark.parametrize(
    ("cooldown_hours", "lifetime_days"),
    [(12.0, 30.0), (24.0, None)],
    ids=["finite-window", "evergreen"],
)
def test_policy_endpoint_returns_and_persists_the_new_values(
    client, cooldown_hours, lifetime_days
):
    """The policy endpoint is the mutation path the Interval Policy card uses."""
    idea_id = client.post(
        "/api/ideas", json={"topic": "policy idea", "content": "Base."}
    ).json()["idea_id"]

    response = client.post(
        f"/api/ideas/{idea_id}/policy",
        json={"cooldown_hours": cooldown_hours, "lifetime_days": lifetime_days},
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["cooldown_hours"], body["lifetime_days"]) == (
        cooldown_hours,
        lifetime_days,
    )
    stored = get_idea(idea_id)
    assert (stored["cooldown_hours"], stored["lifetime_days"]) == (
        cooldown_hours,
        lifetime_days,
    )


def test_policy_endpoint_returns_404_for_an_unknown_idea(client):
    """Setting a policy on a missing idea must not create one."""
    response = client.post(
        "/api/ideas/does-not-exist/policy",
        json={"cooldown_hours": 24, "lifetime_days": None},
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"cooldown_hours": 9000, "lifetime_days": None},
        {"cooldown_hours": -1, "lifetime_days": None},
        {"cooldown_hours": 24, "lifetime_days": 0},
    ],
    ids=["cooldown-above-ceiling", "negative-cooldown", "zero-lifetime"],
)
def test_policy_endpoint_rejects_out_of_range_values(client, payload):
    """A rejected policy leaves the stored cadence untouched."""
    idea_id = client.post(
        "/api/ideas",
        json={
            "topic": "bounded idea",
            "content": "Base.",
            "cooldown_hours": 24,
            "lifetime_days": 30,
        },
    ).json()["idea_id"]

    response = client.post(f"/api/ideas/{idea_id}/policy", json=payload)

    assert response.status_code == 422
    stored = get_idea(idea_id)
    assert (stored["cooldown_hours"], stored["lifetime_days"]) == (24, 30)


def test_policy_change_keeps_the_platform_approval_and_stored_draft(client):
    """Pacing is forward-looking: approvals and draft text survive the edit."""
    idea_id = client.post(
        "/api/ideas", json={"topic": "keeps approvals", "content": "Base."}
    ).json()["idea_id"]
    approval = client.post(
        f"/api/ideas/{idea_id}/approve",
        json={"platform": "mastodon", "verified": True},
    )
    assert approval.status_code == 200
    content_id = save_content(idea_id, "mastodon", "Frozen draft body.")["id"]
    approve_content(content_id)
    before_idea = get_idea(idea_id)
    before_content = get_content(content_id)

    response = client.post(
        f"/api/ideas/{idea_id}/policy",
        json={"cooldown_hours": 12, "lifetime_days": 7},
    )

    assert response.status_code == 200
    after_idea = get_idea(idea_id)
    after_content = get_content(content_id)
    assert after_idea["status"] == before_idea["status"]
    assert after_idea["verification_status"] == before_idea["verification_status"]
    assert (after_content["body"], after_content["approved_at"]) == (
        before_content["body"],
        before_content["approved_at"],
    )


def test_zero_cooldown_repeats_immediately():
    """The API allows 0 h; it means due now, not the weekly default."""
    content = {
        "id": "content-1",
        "cooldown_hours": 0,
        "published_count": 3,
        "pool_size": 28,
    }

    assert scheduler.repeat_interval_days(content, 28) == 0.0


def test_lifetime_expires_at_waits_for_the_first_publish():
    """A draft waiting for review cannot burn the idea's repeat window."""
    first = "2026-01-01T00:00:00+00:00"

    assert scheduler.lifetime_expires_at({"lifetime_days": 30}) is None
    assert scheduler.lifetime_expires_at(
        {"lifetime_days": 30, "idea_first_published_at": first}
    ) == datetime(2026, 1, 31, tzinfo=UTC)


def _approved_content(
    *, cooldown_hours: float = 168.0, lifetime_days: float | None = 30
) -> tuple[str, str]:
    """Store an approved mastodon draft under one idea with a policy."""
    idea_id = store_idea(
        "Retiring idea",
        "Base content.",
        ["mastodon"],
        cooldown_hours=cooldown_hours,
        lifetime_days=lifetime_days,
    )
    content_id = save_content(idea_id, "mastodon", "Draft body.")["id"]
    approve_content(content_id)
    return idea_id, content_id


def _published(content_id: str, idea_id: str, *, days_ago: int) -> None:
    """Record a publish ``days_ago``, anchoring the idea's first appearance."""
    published_at = datetime.now(UTC) - timedelta(days=days_ago)
    conn = get_pool()
    conn.execute(
        "INSERT INTO post_history "
        "(idea_id, content_id, platform, status, published_url, last_posted_at) "
        "VALUES (?, ?, 'mastodon', 'published', ?, ?)",
        (
            idea_id,
            content_id,
            "https://example.test/@operator/1",
            published_at.isoformat(),
        ),
    )
    conn.commit()


def _row(view: dict, content_id: str) -> dict:
    return next(row for row in view["rows"] if row["content_id"] == content_id)


def _fresh_rewrite(idea_id: str) -> str:
    """The next variant after a spent one (D3): a new, approved spec."""
    content_id = save_content(idea_id, "mastodon", "A fresh rewrite.")["id"]
    approve_content(content_id)
    return content_id


def test_a_closed_lifetime_retires_the_row_until_the_policy_is_cleared(db):
    """A window closed long ago blocks selection; clearing it revives the row."""
    idea_id, spent_id = _approved_content(lifetime_days=30)
    _published(spent_id, idea_id, days_ago=400)
    content_id = _fresh_rewrite(idea_id)

    view = scheduler.schedule_view(health={"mastodon": True})
    retired = _row(view, content_id)
    assert retired["retired"] is True
    assert retired["eligible"] is False
    assert "lifetime reached" in retired["blocked_reason"]
    assert scheduler.select_next(view) is None

    set_idea_policy(idea_id, 168.0, None)
    revived_view = scheduler.schedule_view(health={"mastodon": True})
    revived = _row(revived_view, content_id)
    assert revived["retired"] is False
    assert revived["eligible"] is True
    assert scheduler.select_next(revived_view)["content_id"] == content_id


def test_a_finite_lifetime_inside_the_window_stays_eligible(db):
    """Only a closed window retires a row; an open finite one still publishes."""
    idea_id, spent_id = _approved_content(lifetime_days=30)
    _published(spent_id, idea_id, days_ago=10)
    content_id = _fresh_rewrite(idea_id)

    view = scheduler.schedule_view(health={"mastodon": True})
    row = _row(view, content_id)

    assert row["retired"] is False
    assert row["eligible"] is True
    assert scheduler.select_next(view)["content_id"] == content_id


# Every column in ``COLUMNS_STR`` except the two M25 pacing knobs predates
# them, so a real pre-M25 file still has these. The legacy DDL above is the
# minimal shape; adding them back lets the test call the read path the app
# uses instead of only inspecting ``PRAGMA table_info``.
PRE_M25_IDEA_COLUMNS = """
ALTER TABLE ideas ADD COLUMN source_idea TEXT;
ALTER TABLE ideas ADD COLUMN link_url TEXT;
ALTER TABLE ideas ADD COLUMN batch_id TEXT;
ALTER TABLE ideas ADD COLUMN hashtags TEXT DEFAULT '[]';
ALTER TABLE ideas ADD COLUMN mentions TEXT DEFAULT '{}';
ALTER TABLE ideas ADD COLUMN ai_rewrites TEXT DEFAULT '[]';
ALTER TABLE ideas ADD COLUMN prepared_content TEXT DEFAULT '{}';
ALTER TABLE ideas ADD COLUMN error_log TEXT;
ALTER TABLE ideas ADD COLUMN metadata TEXT DEFAULT '{}';
"""


def test_legacy_ideas_gain_pacing_columns_on_init_db_without_migration_001(
    tmp_path, monkeypatch
):
    """App start alone upgrades a pre-M25 ideas table and keeps it queryable."""
    db_file = tmp_path / "legacy-pacing.db"
    conn = _legacy_ideas_db(db_file)
    conn.executescript(PRE_M25_IDEA_COLUMNS)
    conn.commit()
    conn.close()

    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(db_file))
    close_connection()
    try:
        init_db()

        # COLUMNS_STR names cooldown_hours: this read is the query that
        # crashes when the additive column list forgets it.
        preserved = get_idea("legacy-1")
        assert preserved["topic"] == "Legacy topic"

        fresh_id = store_idea("Fresh topic", "Fresh base.", ["mastodon"])
        assert get_idea(fresh_id)["topic"] == "Fresh topic"

        columns = {row[1] for row in get_pool().execute("PRAGMA table_info(ideas)")}
        assert columns >= PACING_COLUMNS
        assert DEAD_IDEA_COLUMNS.isdisjoint(columns)
    finally:
        close_connection()


@pytest.mark.parametrize(
    "legacy_unique", [False, True], ids=["no-legacy-unique", "legacy-unique"]
)
def test_legacy_post_history_is_upgraded_in_place_and_accepts_repeats(
    tmp_path, monkeypatch, legacy_unique
):
    """Evidence columns arrive in place; the legacy unique becomes a repeat guard."""
    db_file = tmp_path / "legacy-history.db"
    unique = ",\n    UNIQUE (idea_id, platform)" if legacy_unique else ""
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        f"""
        CREATE TABLE post_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idea_id TEXT NOT NULL,
            platform TEXT NOT NULL,
            status TEXT NOT NULL,
            error_log TEXT,
            published_url TEXT,
            execution_duration REAL,
            last_posted_at TIMESTAMP,
            content_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP{unique}
        )
        """
    )
    conn.execute(
        "INSERT INTO post_history (idea_id, platform, status, error_log) "
        "VALUES ('idea-1', 'mastodon', 'posted', 'kept')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(db_file))
    close_connection()
    try:
        conn = init_db()
        columns = {row[1] for row in conn.execute("PRAGMA table_info(post_history)")}
        assert {"observed_text", "evidence_path"} <= columns

        preserved = get_post_history("idea-1")[0]
        assert (
            preserved["platform"],
            preserved["status"],
            preserved["error_log"],
            preserved["observed_text"],
            preserved["evidence_path"],
        ) == ("mastodon", "posted", "kept", None, None)

        # Same idea, platform and content: the legacy unique would reject the
        # first insert; two attempts must append one row each.
        record_post(
            "idea-1",
            "mastodon",
            success=True,
            content_id="draft-1",
            observed_text="typed text",
            evidence_path="storage/screenshots/shot.png",
        )
        record_post(
            "idea-1",
            "mastodon",
            success=True,
            content_id="draft-1",
            observed_text="second text",
            evidence_path="storage/screenshots/second.png",
        )

        history = get_post_history("idea-1")
        assert len(history) == 3
        assert (
            history[0]["content_id"],
            history[0]["observed_text"],
            history[0]["evidence_path"],
        ) == ("draft-1", "second text", "storage/screenshots/second.png")
        assert history[1]["content_id"] == "draft-1"
        assert history[2]["error_log"] == "kept"
    finally:
        close_connection()
