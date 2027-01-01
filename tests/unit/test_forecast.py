"""P5.4: the 7-day forecast and the Timeline.

The forecast runs the real selector on a simulated clock in a child process
over a copy of the database: it must never change the live database, it
must obey windows, caps and spending exactly as the scheduler would, and the
Calendar shows it a week at a time.
"""

from __future__ import annotations

import io
import os
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from autonomedia import forecast as forecast_module
from autonomedia import scheduler, timeline
from autonomedia.browser.session import write_session
from autonomedia.core import windows
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    approve_content,
    close_connection,
    get_pool,
    init_db,
    save_content,
    set_idea_media,
    set_media_alt,
    set_runtime_flag,
    store_idea,
)
from autonomedia.media import files
from autonomedia.web.main import app

START = datetime(2027, 1, 4, 6, 0, tzinfo=UTC)  # 08:00 in Athens, a Monday
ZONE = "Europe/Athens"


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "live.db"))
    monkeypatch.setenv("POSTING_WINDOWS", windows.DEFAULT)
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "90")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "15")
    monkeypatch.setenv("MASTODON_BROWSER_DATA_DIR", str(tmp_path / "mastodon"))
    init_db()
    registry.save({"timezone": ZONE})
    # The child process sees only what is stored: a connected session and a
    # confirmed first post (the parent's test patches do not reach it).
    write_session(settings.profile_dir("mastodon"), "@operator")
    set_runtime_flag("first_post:mastodon", '{"url": "https://m/@o/0"}')
    timeline.forget()
    timeline._last.clear()
    try:
        yield
    finally:
        close_connection()


def approved(n: int, platform: str = "mastodon") -> str:
    idea_id = store_idea(f"Idea {n}", "Base.", [platform])
    content_id = save_content(idea_id, platform, f"Draft {n}.")["id"]
    approve_content(content_id)
    return content_id


def counts() -> tuple[int, int, int]:
    conn = get_pool()
    return tuple(
        conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("post_history", "events", "contents")
    )


async def test_the_forecast_never_changes_the_live_database(db):
    for n in range(3):
        approved(n)
    before = counts()

    result = await forecast_module.forecast(3, start=START)

    assert counts() == before
    assert result["picks"], "nothing was forecast"


async def test_the_forecast_obeys_windows_spending_and_gaps(db):
    ids = [approved(n) for n in range(4)]

    result = await forecast_module.forecast(2, start=START)

    picks = result["picks"]
    assert sorted(p["content_id"] for p in picks) == sorted(ids)  # each once: spent
    times = [datetime.fromisoformat(p["at"]) for p in picks]
    for at in times:
        assert windows.state(at, windows.DEFAULT, ZONE)["open"], at
    for a, b in zip(times, times[1:], strict=False):
        assert b - a >= timedelta(minutes=90)  # one platform: its minimum gap
    assert result["timezone"] == ZONE and result["days"] == 2


async def test_what_lies_beside_the_database_counts_too(db, monkeypatch):
    """0.57.1: the copy had no access files and no images, so a platform connected
    in the dashboard, and every draft with an image, were left out."""
    beside = settings.db_path.parent
    tokens = beside / "api_tokens"
    tokens.mkdir()
    file = tokens / "mastodon.json"
    file.write_text('{"access_token": "t", "instance": "m.example"}')
    monkeypatch.delenv("MASTODON_ACCESS_TOKEN", raising=False)
    registry.save({"api_platforms": ["mastodon"]})
    set_runtime_flag("api_checked:mastodon", datetime.now(UTC).isoformat())
    plain = approved(1)
    out = io.BytesIO()
    Image.new("RGB", (40, 40), (1, 2, 3)).save(out, "PNG")
    row = files.ingest(out.getvalue())
    set_media_alt(row["id"], "A cat", "operator")
    idea_id = store_idea("With a picture", "Base.", ["mastodon"])
    set_idea_media(idea_id, row["id"])
    pictured = save_content(idea_id, "mastodon", "Look at this cat.")["id"]
    approve_content(pictured)
    stored = sorted(path.name for path in settings.media_dir.rglob("*"))

    picks = (await forecast_module.forecast(3, start=START))["picks"]
    assert {pick["content_id"] for pick in picks} == {plain, pictured}
    # Only read: the real files are as they were.
    assert file.read_text() == '{"access_token": "t", "instance": "m.example"}'
    assert [path.name for path in tokens.iterdir()] == ["mastodon.json"]
    assert sorted(path.name for path in settings.media_dir.rglob("*")) == stored


def test_leaving_out_what_cannot_post_changes_no_pick(db, tmp_path, monkeypatch):
    """Platforms that are off and drafts that are done are skipped for speed."""
    for n in range(4):
        approved(n)
        approved(n + 10, "lens")
    paused = approved(20)
    get_pool().execute("UPDATE contents SET paused_at = 'x' WHERE id = ?", (paused,))
    get_pool().commit()

    def picks() -> list[tuple[str, str]]:
        found = [(p["content_id"], p["at"]) for p in forecast_module.simulate(START, 3)]
        get_pool().execute("DELETE FROM post_history")
        get_pool().commit()
        return found

    real = scheduler.schedule_view
    with monkeypatch.context() as patch:
        patch.setattr(
            scheduler,
            "schedule_view",
            lambda now, mode, open_only: real(now, mode=mode),
        )
        everything = picks()
    forecast_module._leave_out_idle_platforms()
    assert everything and picks() == everything


async def test_the_forecast_days_are_clamped(db):
    result = await forecast_module.forecast(99, start=START)
    assert result["days"] == forecast_module.MAX_DAYS


def test_the_child_refuses_anything_but_a_forecast_copy(db, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", "runtime/autonomedia.db")
    with pytest.raises(SystemExit, match="refusing"):
        forecast_module.main(["--start", START.isoformat()])


def test_the_forecast_answers_for_the_days_asked(db):
    approved(1)
    client = TestClient(app)

    data = client.get("/api/forecast?days=3").json()

    assert data["days"] == 3
    assert "assumes" in data
    assert client.get("/api/forecast?days=0").status_code == 422
    assert client.get("/api/forecast?days=2").json()["days"] == 2


async def test_the_forecast_is_cached_briefly(db, monkeypatch):
    calls: list[int] = []

    async def fake(days):
        calls.append(days)
        return {"days": days, "picks": []}

    monkeypatch.setattr(timeline, "forecast", fake)
    await timeline.future(7)
    await timeline.future(7)
    await timeline.future(7, fresh=True)
    assert calls == [7, 7]


def test_the_cli_prints_the_forecast(db, capsys, monkeypatch):
    from autonomedia.cli import main as cli_main
    from autonomedia.cli.main import main

    # main() reads the operator's .env into the environment; keep it out.
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    approved(1)
    main(["forecast", "--days", "2"])
    out = capsys.readouterr().out
    assert "assumes the app runs throughout" in out
    assert "Idea 1" in out
    assert os.environ["AUTONOMEDIA_DB_PATH"].endswith("live.db")  # untouched


async def test_a_stuck_forecast_child_is_killed(db, monkeypatch):
    """Audit v2.0 B12: a timeout kills the child instead of leaving it running."""
    import asyncio

    started: list[object] = []
    real_exec = asyncio.create_subprocess_exec

    async def sleeper(*_args, **kwargs):
        process = await real_exec("sleep", "30", **kwargs)
        started.append(process)
        return process

    monkeypatch.setattr(forecast_module.asyncio, "create_subprocess_exec", sleeper)
    monkeypatch.setattr(forecast_module, "FORECAST_TIMEOUT_SECONDS", 0.2)

    with pytest.raises(TimeoutError):
        await forecast_module.forecast(1)

    (process,) = started
    assert process.returncode is not None  # killed and reaped
