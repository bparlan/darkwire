"""M37S1: what needs the operator, as few cards as there are causes.

* Stops come first, then texts, then what can wait.
* Overdue, due soon and low runway are one cause: a missing approved text.
* The panel's next posts come from a young forecast, else from the queue.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import alerts, rail, timeline, today
from autonomedia.core import events
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    close_connection,
    get_pool,
    init_db,
    save_content,
    store_idea,
)
from autonomedia.engagement import store as inbox
from autonomedia.rail import rail_payload
from autonomedia.web.main import app


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "today.db"))
    monkeypatch.setattr(timeline, "_cache", {})
    init_db()
    registry.save({"publishable_platforms": ["mastodon", "x"]})
    try:
        yield
    finally:
        close_connection()


def alert(rule: str, platform: str | None = None, ideas: tuple[str, ...] = ()) -> dict:
    spec = alerts.RULES_BY_KEY[rule]
    return {
        "rule": rule,
        "level": spec.level,
        "view": spec.view,
        "platform": platform,
        "title": f"{platform} {rule}",
        "detail": "why",
        "items": [{"idea_id": key, "topic": key} for key in ideas],
    }


def keys(**facts) -> list[str]:
    return [card["key"] for card in today.needs(today.Needs(**facts))]


# --- the cards -------------------------------------------------------------------
def test_many_alerts_with_one_cause_are_one_card():
    missing = [
        alert("recurring_overdue", "mastodon", ("a", "b")),
        alert("recurring_overdue", "x", ("a",)),
        alert("recurring_due_unready", "x", ("c",)),
        alert("runway_low", "x"),
    ]
    facts = {"alerts": missing, "empty_platforms": ["mastodon", "x"]}

    (card,) = today.needs(today.Needs(**facts, review_ideas=3))
    assert card["title"] == "3 ideas to review" and card["view"] == "review"
    assert "Mastodon" in card["detail"]

    (card,) = today.needs(today.Needs(**facts))  # nothing written yet
    assert card["title"] == "3 ideas need a text" and card["view"] == "ideas"
    assert keys(alerts=missing) == []  # every platform has something approved


def test_signed_out_platforms_are_one_card_and_stops_come_first():
    one = [alert("session_expired", "x")]
    (card,) = today.needs(today.Needs(alerts=one))
    assert card["title"] == "x session_expired" and card["action"] == "Connect"

    both = [alert("halted"), *one, alert("session_expired", "mastodon")]
    found = today.needs(today.Needs(alerts=both, review_ideas=1))
    assert [card["key"] for card in found] == ["halted", "session_expired", "review"]
    assert found[1]["title"] == "2 platforms are signed out"
    assert "Mastodon" in found[1]["detail"]


def test_the_order_is_by_effect_and_nothing_makes_no_card():
    crowded = [{"platform": "x", "asked": 26.0, "allowed": 21}]
    incident = {"platform": "x", "summary": "it broke"}
    assert keys(
        incidents=[incident],
        suggestions=1,
        crowded=crowded,
        first_posts=["x"],
        veto_waiting=2,
        review_ideas=1,
        failed=1,
        unproven=1,
    ) == [
        "unproven",
        "failed",
        "review",
        "veto",
        "first_post",
        "fit",
        "suggestions",
        "problems",
    ]
    assert keys() == []
    (fit,) = today.needs(today.Needs(crowded=crowded))
    assert "26 posts a week asked, 21 possible" in fit["detail"]


# --- the panel -------------------------------------------------------------------
def _approved(topic: str = "Ref", platform: str = "mastodon") -> str:
    idea = store_idea(topic, "Body.", [platform], kind="recurring")
    content = save_content(idea, platform, "A post.")["id"]
    approve_content(content)
    return str(content)


def test_the_panel_carries_cards_posts_and_replies():
    _approved()
    save_content(store_idea("New", "Body.", ["x"]), "x", "To read.")
    now = datetime.now(UTC)
    get_pool().executemany(
        "INSERT INTO inbox_items (platform, external_id, kind, author, text, "
        "published_at, fetched_at) VALUES ('x', ?, 'reply', '@who', ?, ?, ?)",
        [
            (
                str(n),
                f"text {n}",
                (now - timedelta(days=4 - n)).isoformat(),
                now.isoformat(),
            )
            for n in range(4)
        ],
    )
    get_pool().commit()

    data = rail_payload()

    review = next(card for card in data["needs"] if card["key"] == "review")
    assert review["title"] == "1 idea to review"
    assert "Mastodon" not in review["detail"]  # it has an approved text
    assert data["next_posts"] == []  # signed out: it will not go out
    assert [row["text"] for row in data["replies"]] == ["text 3", "text 2"]
    assert inbox.unread_count() == 4 and data["quiet_until"] is None


def test_the_panel_uses_a_young_forecast_and_never_starts_one():
    now = datetime.now(UTC)
    picks = [
        {
            "at": (now + timedelta(minutes=minutes)).isoformat(),
            "platform": "x",
            "idea_id": str(minutes),
            "idea_topic": "T",
        }
        for minutes in (-5, 10, 20, 30)
    ]
    assert timeline.recent_picks(60, now) is None
    timeline._cache[7] = (time.monotonic(), {"picks": picks})
    assert [row["idea_id"] for row in rail_payload(now)["next_posts"]] == ["10", "20"]
    timeline._cache[7] = (time.monotonic(), {"picks": []})
    row = {**picks[0], "next_due": "2027-01-01", "state": "waiting"}
    assert rail._next_posts(row, now) == []  # the forecast says nothing goes out

    timeline._cache[7] = (time.monotonic() - 7200, {"picks": picks})  # too old
    assert [post["at"] for post in rail._next_posts(row, now)] == ["2027-01-01"]
    assert rail._next_posts({**row, "state": "blocked"}, now) == []


def test_all_set_names_the_day_the_next_text_is_wanted():
    now = datetime.now(UTC)
    facts = alerts.gather(now)
    assert today.quiet_until(facts) is None
    pair = {"idea_id": "a", "platform": "x", "within": True}
    due = now + timedelta(days=10)
    object.__setattr__(facts, "pairs", [{**pair, "due_at": due.isoformat()}])
    wanted = due - timedelta(days=alerts.DUE_SOON_DAYS)
    assert today.quiet_until(facts) == wanted.isoformat()


# --- the page --------------------------------------------------------------------
def test_the_page_read_survives_a_failed_forecast(monkeypatch):
    content = _approved()
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "published_url, last_posted_at) SELECT idea_id, platform, 'published', id, "
        "'https://m/1', ? FROM contents WHERE id = ?",
        (datetime.now(UTC).isoformat(), content),
    )
    get_pool().commit()

    async def broken(*_args, **_kw):
        raise RuntimeError("/private/path in a traceback")

    monkeypatch.setattr(timeline, "future", broken)
    data = TestClient(app).get("/api/today").json()
    assert data["next"] is None and "private" not in data["next_error"]
    assert data["posted"][0]["text"] == "A post."

    asked: list[bool] = []

    async def ahead(*_args, fresh=False):
        asked.append(fresh)
        return {"picks": [{"at": "2027-01-01"}] * 30}

    monkeypatch.setattr(timeline, "future", ahead)
    data = TestClient(app).get("/api/today").json()
    assert len(data["next"]) == today.NEXT_LIMIT and data["next_error"] is None
    TestClient(app).get("/api/today?fresh=true")
    assert asked == [False, True]


def test_problems_and_first_posts_reach_the_cards(monkeypatch):
    events.record("publish.failed", platform="x", idea_id="i")
    found = {card["key"]: card for card in rail_payload()["needs"]}
    assert found["problems"]["view"] == "history"
