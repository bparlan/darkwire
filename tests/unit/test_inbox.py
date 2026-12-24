"""M40S2: what counts as new, the filters, and hidden senders."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import rail
from autonomedia.apis import InboxItem
from autonomedia.core import events
from autonomedia.core.database import get_pool, init_db
from autonomedia.engagement import store
from autonomedia.progress import quests
from autonomedia.web.app import app

client = TestClient(app)


def wrote(
    author: str, kind: str = "reply", days_ago: float = 1, platform: str = "x"
) -> int:
    """One stored item; its id."""
    at = datetime.now(UTC) - timedelta(days=days_ago)
    external = f"{author}-{kind}-{days_ago}"
    text = f"{kind} by {author}"
    store.save_inbox(
        platform,
        [InboxItem(external, kind, author, text, "", published_at=at.isoformat())],
        {},
    )
    row = get_pool().execute("SELECT MAX(id) FROM inbox_items").fetchone()
    return int(row[0])


@pytest.fixture(autouse=True)
def _db():
    init_db()


def _authors(**params) -> list[str]:
    items = client.get("/api/inbox", params=params).json()["items"]
    return [item["author"] for item in items]


def test_old_unread_items_stay_but_no_longer_count():
    wrote("@old", days_ago=store.NEW_DAYS + 0.1)
    wrote("@fresh", days_ago=store.NEW_DAYS - 0.1)

    data = client.get("/api/inbox").json()

    assert [(i["author"], i["is_new"]) for i in data["items"]] == [
        ("@fresh", True),
        ("@old", False),
    ]
    assert data["unread"] == 1 and data["counts"]["all"] == 1
    assert _authors(unread=True) == ["@fresh"]
    panel = rail.rail_payload()
    assert panel["counts"]["inbox_unread"] == 1
    assert [row["author"] for row in panel["replies"]] == ["@fresh"]
    [quest] = quests.quests("replies_waiting")
    assert quest["count"] == 1


def test_the_platforms_time_formats_compare_and_a_missing_time_uses_the_read():
    now = datetime.now(UTC)
    day = timedelta(days=1)
    for name, at in (
        ("@z", (now - 2 * day).strftime("%Y-%m-%dT%H:%M:%S.000Z")),
        ("@offset", (now - 3 * day).isoformat()),
        ("@none", None),
        ("@odd", "yesterday"),
    ):
        item = InboxItem(name, "reply", name, "hi", "", published_at=at)
        store.save_inbox("x", [item], {})
    assert store.unread_count() == 4
    assert _authors()[-2:] == ["@z", "@offset"]


def test_filters_narrow_the_list_and_what_mark_all_covers():
    wrote("@reply")
    wrote("@quote", "quote", 2)
    wrote("@mention", "mention", 3)
    wrote("@else", platform="bluesky", days_ago=4)

    assert _authors(show="replies") == ["@reply", "@quote", "@else"]
    assert _authors(show="mentions") == ["@mention"]
    assert _authors(show="replies", platform="x") == ["@reply", "@quote"]
    counts = client.get("/api/inbox?platform=x").json()["counts"]
    assert counts == {"all": 3, "replies": 2, "mentions": 1}
    assert client.get("/api/inbox?show=likes").status_code == 422

    body = {"show": "replies", "platform": "x"}
    marked = client.post("/api/inbox/read", json=body).json()
    assert marked["changed"] == 2 and marked["unread"] == 2
    undone = {"ids": marked["ids"], "unread": True}
    assert client.post("/api/inbox/read", json=undone).json()["unread"] == 4


def test_reading_twice_keeps_the_first_time():
    item = wrote("@a")
    assert store.mark_read([item]) == [item]
    [first] = store.inbox()
    assert store.mark_read([item]) == []
    assert store.inbox()[0]["read_at"] == first["read_at"]
    assert store.mark_read([]) == []


def test_a_hidden_sender_is_gone_everywhere_and_comes_back_whole():
    wrote("@Noise")
    wrote("@Noise", platform="bluesky")
    wrote("@friend", days_ago=2)

    def send(hidden: bool, author: str = "@Noise"):
        body = {"platform": "x", "author": author, "hidden": hidden}
        return client.post("/api/inbox/senders", json=body)

    assert send(True).json() == {"changed": True, "unread": 2}
    assert send(True).json()["changed"] is False
    wrote("@noise", "mention", 0.5)  # stored, not shown
    data = client.get("/api/inbox").json()
    assert {(i["platform"], i["author"]) for i in data["items"]} == {
        ("bluesky", "@Noise"),
        ("x", "@friend"),
    }
    [hidden] = data["hidden"]
    assert (hidden["author"], hidden["items"]) == ("@Noise", 2)
    assert "@Noise" not in [
        r["author"] for r in rail.rail_payload()["replies"] if r["platform"] == "x"
    ]
    # Mark all read does not reach what is not shown.
    assert client.post("/api/inbox/read", json={}).json()["changed"] == 2

    assert send(False).json() == {"changed": True, "unread": 2}
    assert client.get("/api/inbox").json()["hidden"] == []
    kinds = [e["kind"] for e in events.recent(5, platform="x")]
    assert kinds == ["inbox.sender_shown", "inbox.sender_hidden"]


@pytest.mark.parametrize("author", ["unknown", "@unknown", "@Unknown"])
def test_a_sender_without_a_name_cannot_be_hidden(author):
    wrote(author)
    assert store.inbox()[0]["can_hide"] is False
    body = {"platform": "x", "author": author}
    assert client.post("/api/inbox/senders", json=body).status_code == 422
    body["author"] = "@nobody"
    assert client.post("/api/inbox/senders", json=body).status_code == 404
