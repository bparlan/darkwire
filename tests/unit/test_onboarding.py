"""``setup.next``: what is left until the first post goes out by itself."""

from __future__ import annotations

import json

import pytest

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.core.config import registry
from autonomedia.core.database import init_db, set_runtime_flag


@pytest.fixture(autouse=True)
def _db() -> None:
    init_db()


def _next(*platforms: str) -> dict:
    params = {"platforms": list(platforms)} if platforms else {}
    return actions.run("setup.next", params, origin="agent")


def _open(answer: dict) -> list[tuple[str, str | None]]:
    return [(s["key"], s["platform"]) for s in answer["steps"] if not s["done"]]


def test_a_new_copy_lists_everything_in_order() -> None:
    assert _open(_next()) == [
        ("timezone", None),
        ("connected", None),
        ("publishing", None),
        ("mode", None),
    ]
    answer = _next("bluesky")
    assert answer["platforms"] == ["bluesky"]
    assert _open(answer) == [
        ("timezone", None),
        ("connected", "bluesky"),  # Post here does the rest of it
        ("publishing", None),
        ("drafted", "bluesky"),
        ("approved", "bluesky"),
        ("published", "bluesky"),
        ("confirmed", "bluesky"),
        ("mode", None),
    ]
    assert answer["next"]["key"] == "timezone" and answer["left"] == 8
    for step in answer["steps"]:
        assert step["page"] and step["button"]
        assert step["who"] == ("agent" if step["key"] == "drafted" else "operator")


def test_a_connected_account_still_needs_its_way_to_post(monkeypatch) -> None:
    monkeypatch.setenv("BLUESKY_HANDLE", "me.example")
    monkeypatch.setenv("BLUESKY_APP_PASSWORD", "pretend")
    answer = _next()  # connected, so it need not be named
    assert answer["platforms"] == ["bluesky"]
    assert ("through", "bluesky") in _open(answer)
    assert ("connected", "bluesky") not in _open(answer)
    assert ("on", "bluesky") in _open(answer)

    registry.set_platform("bluesky", through="api")
    registry.switch_platform("bluesky", True)
    registry.save({"timezone": "UTC", "publish_enabled": True})
    left = _open(_next())
    assert ("on", "bluesky") not in left
    assert left[0] == ("checked", "bluesky")  # UTC on purpose is an answer, too
    set_runtime_flag(
        "first_post:bluesky", json.dumps({"confirmed_at": "x", "url": "y"})
    )
    assert ("confirmed", "bluesky") not in _open(_next())


def test_an_unknown_platform_is_said() -> None:
    with pytest.raises(ActionError) as refused:
        _next("myspace")
    assert refused.value.code == "invalid"


def test_x_linkedin_and_facebook_are_sent_to_buffer(monkeypatch) -> None:
    names = ("x", "linkedin", "facebook_pages")
    steps = [step for step in _next(*names)["steps"] if step["key"] == "connected"]
    assert [step["platform"] for step in steps] == list(names)
    for step in steps:
        assert "BUFFER_API_KEY" in step["button"]
    assert "X forbids" in steps[0]["detail"]

    monkeypatch.setenv("BUFFER_API_KEY", "pretend")
    found = _next("linkedin")["steps"]
    assert [s["key"] for s in found[1:5]] == ["connected", "through", "on", "checked"]
    assert found[1]["done"] and found[2]["button"] == "Posts through → Buffer"
