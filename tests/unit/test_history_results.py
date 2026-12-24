"""M40S2: the Calendar's History in plain words, and Results."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import history, results
from autonomedia.core import events
from autonomedia.core.config import registry
from autonomedia.core.database import get_pool, init_db, store_idea
from autonomedia.engagement import store
from autonomedia.web.app import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _db():
    init_db()
    get_pool().execute("DELETE FROM events")
    get_pool().commit()


def _lines(**params) -> list[dict]:
    return client.get("/api/history", params=params).json()["lines"]


def _at(event_id: int, at: datetime) -> None:
    get_pool().execute(
        "UPDATE events SET ts = ? WHERE id = ?",
        (at.isoformat(timespec="milliseconds"), event_id),
    )
    get_pool().commit()


# --- history ----------------------------------------------------------------------
def test_technical_events_show_only_when_asked():
    idea = store_idea("Grass", "Body.", ["mastodon"])
    events.record("scheduler.woke")
    events.record(
        "publish.published", platform="mastodon", idea_id=idea, url="https://m/1"
    )
    events.record("backup.failed", error="disk full")

    failed, posted = _lines()
    assert (posted["text"], posted["ideas"]) == ("Posted", ["Grass"])
    assert (posted["platform"], posted["url"]) == ("mastodon", "https://m/1")
    assert failed["detail"] == "disk full"
    assert "scheduler.woke" in [line["kind"] for line in _lines(technical=True)]


def test_same_kind_lines_of_a_day_are_one_line_but_posts_are_not():
    ideas = [store_idea(f"Idea {n}", "Body.", ["mastodon"]) for n in range(5)]
    noon = datetime.now(UTC).replace(hour=12) - timedelta(days=2)
    _at(events.record("content.rejected", idea_id=ideas[0]), noon - timedelta(days=1))
    for n, idea in enumerate(ideas):
        for kind in ("content.rejected", "publish.published"):
            event = events.record(kind, platform="mastodon", idea_id=idea)
            _at(event, noon + timedelta(minutes=n))

    lines = [line for line in _lines() if line["kind"] == "content.rejected"]
    assert [line["text"] for line in lines] == ["5 drafts rejected", "Draft rejected"]
    assert len(lines[0]["ideas"]) == 3 and lines[0]["more"] == 2
    assert len([x for x in _lines() if x["kind"] == "publish.published"]) == 5


def test_a_day_is_the_operators_day_and_old_events_are_left_out():
    registry.save({"timezone": "Asia/Tokyo"})
    get_pool().execute("DELETE FROM events")
    day = datetime.now(UTC).replace(hour=0, minute=0) - timedelta(days=2)
    for hour in (14, 16):  # 23:00 and 01:00 in Tokyo
        _at(events.record("idea.edited"), day + timedelta(hours=hour))
    _at(events.record("idea.edited"), day - timedelta(days=20))
    assert [line["count"] for line in _lines()] == [1, 1]
    assert client.get("/api/history?days=91").status_code == 422


def test_every_worded_kind_exists_and_unknown_kinds_do_not_break_the_page():
    assert set(history.WORDS) <= set(events.KINDS)
    event = events.record("app.started")
    get_pool().execute("UPDATE events SET kind = 'gone.kind' WHERE id = ?", (event,))
    get_pool().commit()
    assert _lines(technical=True)[0]["text"] == "Gone.kind"


def test_a_long_history_says_it_was_cut(monkeypatch):
    monkeypatch.setattr(history, "MAX_LINES", 2)
    for _ in range(3):
        events.record("publish.published", platform="x")
    data = client.get("/api/history").json()
    assert len(data["lines"]) == 2 and data["cut"] is True


# --- results ----------------------------------------------------------------------
def _post(idea: str | None, platform: str, **numbers: int) -> None:
    cursor = get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, last_posted_at) "
        "VALUES (?, ?, 'published', ?)",
        (idea, platform, datetime.now(UTC).isoformat()),
    )
    get_pool().commit()
    if numbers:
        store.save_metrics(cursor.lastrowid, platform, numbers)


def test_the_best_posts_come_first_and_rates_count_measured_posts_only():
    grass, linktree = (store_idea(t, "Body.", ["x"]) for t in ("Grass", "Linktree"))
    _post(grass, "x", likes=1, views=900)
    _post(grass, "mastodon", likes=3, replies=2)
    _post(grass, "linkedin")  # no numbers read
    _post(linktree, "x", likes=0, views=10)
    _post(linktree, "bluesky", likes=0, views=0)

    data = client.get("/api/results?days=7").json()

    assert (data["posts"], data["measured"], data["reactions"]) == (5, 4, 6)
    assert [(p["idea_topic"], p["reactions"]) for p in data["best"]] == [
        ("Grass", 5),
        ("Grass", 1),
        ("Linktree", 0),
    ]
    first, second = data["ideas"]
    assert (first["topic"], first["posts"], first["measured"]) == ("Grass", 3, 2)
    assert first["per_post"] == 3.0 and second["per_post"] == 0.0
    assert (data["views"], first["views"]) == (910, 900)
    linkedin = next(p for p in data["platforms"] if p["platform"] == "linkedin")
    assert linkedin["per_post"] is None and linkedin["views"] is None


def test_ideas_with_one_topic_are_one_row_and_unreported_views_stay_unknown():
    for topic in ("Linktree", "linktree"):
        _post(store_idea(topic, "Body.", ["nostr"]), "nostr", likes=1)
    data = client.get("/api/results").json()
    [idea] = data["ideas"]
    assert (idea["posts"], idea["reactions"], idea["views"]) == (2, 2, None)
    assert data["views"] is None


def test_results_without_posts_are_empty():
    data = results.collect(30)
    assert data["posts"] == 0 and data["best"] == [] and data["ideas"] == []
