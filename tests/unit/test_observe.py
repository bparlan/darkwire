"""Observe (M29S1): history readers, rules, cards, accept and dismiss, the job.

Every request goes to an ``httpx.MockTransport``: nothing reaches a platform.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.apis import OwnPost, bluesky, mastodon
from autonomedia.core import jobs
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    create_brand,
    get_brand,
    get_pool,
    init_db,
    set_brand_handle,
)
from autonomedia.observe import job, rules, store

NOW = datetime.now(UTC)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    init_db()
    for name in ("MASTODON_ACCESS_TOKEN", "BLUESKY_HANDLE", "BLUESKY_APP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MASTODON_URL", "https://social.example")
    bluesky._session.clear()


def _transport(route):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return route(request)

    return httpx.MockTransport(handler), seen


def _ago(days: float, hour: int | None = None) -> str:
    at = NOW - timedelta(days=days)
    if hour is not None:
        at = at.replace(hour=hour, minute=15, second=0, microsecond=0)
    return at.isoformat()


def _post(
    n: int, *, days: float = 1, hour: int = 9, likes: int = 0, mentions=()
) -> OwnPost:
    return OwnPost(
        external_id=str(n),
        url=f"https://social.example/@me/{n}",
        text=f"post {n}",
        posted_at=_ago(days, hour),
        likes=likes,
        reposts=0,
        replies=0,
        mentions=list(mentions),
    )


def _events(kind: str) -> list[Any]:
    return get_pool().execute("SELECT * FROM events WHERE kind = ?", (kind,)).fetchall()


# --- history readers --------------------------------------------------------------
def _status(n: int, days: float, **extra: Any) -> dict[str, Any]:
    return {
        "id": str(n),
        "url": f"https://social.example/@me/{n}",
        "created_at": _ago(days).replace("+00:00", "Z"),
        "content": f"<p>post {n}</p>",
        "favourites_count": n,
        "reblogs_count": 1,
        "replies_count": 0,
        **extra,
    }


def test_mastodon_history_pages_until_since_and_full_handles(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "token")

    def route(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("verify_credentials"):
            return httpx.Response(200, json={"id": "7", "acct": "me"})
        assert path == "/api/v1/accounts/7/statuses"
        assert request.url.params["exclude_reblogs"] == "true"
        if "max_id" not in request.url.params:
            return httpx.Response(
                200,
                json=[
                    _status(3, 1, mentions=[{"acct": "acme"}], tags=[{"name": "Go"}]),
                    _status(2, 10, mentions=[{"acct": "bob@other.example"}]),
                ],
            )
        assert request.url.params["max_id"] == "2"
        return httpx.Response(200, json=[_status(1, 20), _status(0, 120)])

    transport, seen = _transport(route)

    async def read() -> list[OwnPost]:
        async with httpx.AsyncClient(transport=transport) as client:
            return await mastodon.CLIENT.history(client, NOW - timedelta(days=90))

    found = asyncio.run(read())

    assert [p.external_id for p in found] == ["3", "2", "1"]  # the 120-day one stops it
    assert found[0].mentions == ["@acme@social.example"]
    assert found[1].mentions == ["@bob@other.example"]
    assert found[0].tags == ["Go"]
    assert (found[0].likes, found[0].reposts, found[0].text) == (3, 1, "post 3")
    assert len(seen) == 3


def test_bluesky_history_skips_reposts_and_others(monkeypatch):
    monkeypatch.setenv("BLUESKY_HANDLE", "me.bsky.social")
    monkeypatch.setenv("BLUESKY_APP_PASSWORD", "app-pass")
    did = "did:plc:me"

    def item(rkey: str, days: float, *, author: str = did, reason: bool = False):
        entry: dict[str, Any] = {
            "post": {
                "uri": f"at://{author}/app.bsky.feed.post/{rkey}",
                "author": {"did": author},
                "record": {
                    "text": f"hi @acme.bsky.social #tag {rkey}",
                    "createdAt": _ago(days).replace("+00:00", "Z"),
                },
                "likeCount": 4,
                "repostCount": 2,
                "replyCount": 1,
            }
        }
        if reason:
            entry["reason"] = {"$type": "app.bsky.feed.defs#reasonRepost"}
        return entry

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("createSession"):
            return httpx.Response(
                200, json={"did": did, "handle": "me.bsky.social", "accessJwt": "jwt"}
            )
        assert request.url.path.endswith("app.bsky.feed.getAuthorFeed")
        assert request.url.params["actor"] == did
        assert request.url.params["filter"] == "posts_no_replies"
        if "cursor" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "feed": [
                        item("a", 1),
                        item("b", 2, reason=True),
                        item("c", 3, author="did:plc:other"),
                    ],
                    "cursor": "next",
                },
            )
        return httpx.Response(200, json={"feed": [item("d", 30), item("e", 100)]})

    transport, _ = _transport(route)

    async def read() -> list[OwnPost]:
        async with httpx.AsyncClient(transport=transport) as client:
            return await bluesky.CLIENT.history(client, NOW - timedelta(days=90))

    found = asyncio.run(read())

    assert [p.external_id.rsplit("/", 1)[-1] for p in found] == ["a", "d"]
    assert found[0].url == "https://bsky.app/profile/me.bsky.social/post/a"
    assert found[0].mentions == ["@acme.bsky.social"]
    assert found[0].tags == ["tag"]
    assert (found[0].likes, found[0].reposts, found[0].replies) == (4, 2, 1)


# --- storage ----------------------------------------------------------------------
def test_saving_again_updates_instead_of_duplicating():
    store.save_posts("mastodon", [_post(1, likes=1)])
    store.save_posts("mastodon", [_post(1, likes=9)])

    rows = store.platform_posts()
    assert len(rows) == 1
    assert rows[0][1].likes == 9


def test_prune_drops_posts_older_than_ninety_days():
    store.save_posts("mastodon", [_post(1, days=5), _post(2, days=95)])

    assert store.prune() == 1
    assert [p.external_id for _, p in store.platform_posts(days=365)] == ["1"]


# --- rules ------------------------------------------------------------------------
def _habit() -> list[tuple[str, OwnPost]]:
    """Twelve posts: six at 09:xx, four at 18:xx, two at 03:xx (too few)."""
    hours = [9] * 6 + [18] * 4 + [3] * 2
    return [
        ("mastodon", _post(n, days=n + 1, hour=h, likes=2)) for n, h in enumerate(hours)
    ]


def test_window_card_proposes_the_blocks_the_operator_uses():
    card = rules.window_card(_habit(), current="any", timezone="UTC")

    assert card is not None
    assert card["action"] == "settings.set"
    assert card["input"] == {
        "key": "posting_windows",
        "value": "09:00-11:00, 18:00-20:00",
    }
    assert card["evidence"]["in_windows"] == 10
    assert card["evidence"]["posts"] == 12
    assert len(card["evidence"]["examples"]) == rules.EVIDENCE_POSTS


def test_window_card_follows_the_operator_timezone():
    card = rules.window_card(_habit(), current="any", timezone="Europe/Istanbul")

    assert card is not None
    assert card["input"]["value"] == "12:00-14:00, 21:00-23:00"  # UTC+3


def test_no_window_card_without_enough_posts_or_when_it_matches():
    assert rules.window_card(_habit()[:9], current="any", timezone="UTC") is None
    assert (
        rules.window_card(_habit(), current="09:00-11:00,18:00-20:00", timezone="UTC")
        is None
    )


def test_brand_cards_for_frequent_unknown_handles():
    history = [
        ("mastodon", _post(n, mentions=["@acme@social.example"])) for n in range(4)
    ] + [
        ("mastodon", _post(10 + n, mentions=["@rare@social.example"])) for n in range(2)
    ]

    found = rules.brand_cards(history, brands=[])

    assert len(found) == 1
    card = found[0]
    assert card["key"] == "brand:mastodon:acme@social.example"
    assert card["input"] == {
        "key": "acme",
        "display_name": "acme",
        "platform": "mastodon",
        "username": "@acme@social.example",
    }
    assert card["evidence"]["mentions"] == 4


def test_no_brand_card_for_a_handle_already_in_the_ledger():
    history = [("bluesky", _post(n, mentions=["@Acme.bsky.social"])) for n in range(4)]
    brands = [
        {
            "key": "acme",
            "display_name": "Acme",
            "handles": {"bluesky": {"username": "acme.bsky.social"}},
        }
    ]

    assert rules.brand_cards(history, brands) == []
    # On another platform the same brand is offered the new handle.
    other = [("mastodon", p) for _, p in history]
    (card,) = rules.brand_cards(other, brands)
    assert card["input"]["display_name"] == "Acme"
    assert card["evidence"]["existing_brand"] is True


# --- cards: sync, accept, dismiss -------------------------------------------------
def _seed_habit() -> None:
    store.save_posts("mastodon", [post for _, post in _habit()])
    store.save_posts(
        "mastodon",
        [_post(100 + n, mentions=["@acme@social.example"]) for n in range(3)],
    )


def _open_cards() -> dict[str, dict[str, Any]]:
    return {card["rule"]: card for card in store.list_cards()}


def test_refresh_produces_window_and_brand_cards_with_ai_off():
    assert settings.posting_windows == "any"
    _seed_habit()

    counts = job.refresh_cards()

    assert counts["opened"] == 3
    cards = _open_cards()
    assert set(cards) == {"window", "brand", "hint"}
    assert cards["window"]["score"] > cards["brand"]["score"]


def test_accept_runs_exactly_the_action_and_records_it(monkeypatch):
    monkeypatch.delenv("POSTING_WINDOWS", raising=False)
    registry.save({"posting_windows": "any"})
    _seed_habit()
    job.refresh_cards()
    window = _open_cards()["window"]

    result = actions.run("suggestions.accept", {"id": window["id"]}, origin="operator")

    assert result["card"]["status"] == "accepted"
    assert settings.posting_windows == window["input"]["value"]
    assert len(_events("suggestion.accepted")) == 1
    assert get_pool().execute("SELECT COUNT(*) FROM post_history").fetchone()[0] == 0
    with pytest.raises(ActionError) as again:
        actions.run("suggestions.accept", {"id": window["id"]}, origin="operator")
    assert again.value.code == "conflict"


def test_accepting_a_brand_card_adds_the_brand():
    _seed_habit()
    job.refresh_cards()
    brand = _open_cards()["brand"]

    result = actions.run("suggestions.accept", {"id": brand["id"]}, origin="operator")

    assert result["result"]["created"] is True
    assert (
        get_brand("acme")["handles"]["mastodon"]["username"] == "@acme@social.example"
    )
    job.refresh_cards()  # the handle is known now: no card comes back
    assert "brand" not in _open_cards()


def test_dismissed_card_stays_closed_until_its_input_changes():
    _seed_habit()
    job.refresh_cards()
    window = _open_cards()["window"]

    actions.run("suggestions.dismiss", {"id": window["id"]}, origin="operator")
    assert len(_events("suggestion.dismissed")) == 1
    job.refresh_cards()
    assert "window" not in _open_cards()

    # New posts at 13:xx change the proposal: the card reopens.
    store.save_posts("mastodon", [_post(200 + n, hour=13, likes=50) for n in range(5)])
    job.refresh_cards()
    reopened = _open_cards()["window"]
    assert reopened["id"] == window["id"]
    assert "13:00-15:00" in reopened["input"]["value"]


def test_two_concurrent_accepts_run_the_action_once(monkeypatch):
    """Audit v3.0 B3: the card is claimed before its action runs."""
    import threading

    from autonomedia.actions import registry as action_registry
    from autonomedia.observe import cards

    _seed_habit()
    job.refresh_cards()
    window = _open_cards()["window"]
    entered, release = threading.Event(), threading.Event()
    runs: list[str] = []
    real_run = action_registry.run

    def slow_run(name, params=None, *, origin):
        runs.append(name)
        entered.set()
        release.wait(5)
        return real_run(name, params, origin=origin)

    monkeypatch.setattr(action_registry, "run", slow_run)
    outcomes: list[str] = []

    def accept() -> None:
        try:
            cards.accept(window["id"])
            outcomes.append("ok")
        except ActionError as exc:
            outcomes.append(exc.code)

    first = threading.Thread(target=accept)
    first.start()
    assert entered.wait(5)
    second = threading.Thread(target=accept)
    second.start()
    second.join(5)
    release.set()
    first.join(5)

    assert runs == ["settings.set"]
    assert sorted(outcomes) == ["conflict", "ok"]
    assert store.get_card(window["id"])["status"] == store.ACCEPTED


def test_a_failed_accept_leaves_the_card_open(monkeypatch):
    from autonomedia.actions import registry as action_registry

    _seed_habit()
    job.refresh_cards()
    window = _open_cards()["window"]

    def refuse(name, params=None, *, origin):
        raise ActionError("invalid", "nope")

    monkeypatch.setattr(action_registry, "run", refuse)
    with pytest.raises(ActionError):
        from autonomedia.observe import cards

        cards.accept(window["id"])

    card = store.get_card(window["id"])
    assert (card["status"], card["decided_at"]) == (store.OPEN, None)


def test_open_cards_no_longer_produced_are_removed():
    _seed_habit()
    job.refresh_cards()
    get_pool().execute("DELETE FROM observed_posts")
    get_pool().commit()

    assert job.refresh_cards()["removed"] == 3
    assert store.list_cards() == []


def test_open_cards_are_capped():
    history = [
        ("mastodon", _post(n * 10 + i, mentions=[f"@b{n}@social.example"]))
        for n in range(8)
        for i in range(3)
    ]
    store.sync_cards(rules.brand_cards(history, []))

    assert len(store.list_cards()) == min(rules.MAX_BRAND_CARDS, store.MAX_OPEN)
    assert store.open_count() <= store.MAX_OPEN


def test_unknown_card_is_not_found():
    with pytest.raises(ActionError) as missing:
        actions.run("suggestions.dismiss", {"id": 999}, origin="operator")
    assert missing.value.code == "not_found"


@pytest.mark.parametrize(
    ("name", "params"),
    [
        ("suggestions.accept", {"id": 1}),
        ("suggestions.dismiss", {"id": 1}),
        ("observe.run", {}),
        ("brands.add", {"key": "a", "platform": "mastodon", "username": "@a"}),
    ],
)
def test_deciding_and_observing_are_refused_to_agents(name, params):
    with pytest.raises(ActionError) as refused:
        actions.run(name, params, origin="agent")
    assert refused.value.code == "refused"


def test_agents_may_list_cards():
    _seed_habit()
    job.refresh_cards()

    listed = actions.run("suggestions.list", {}, origin="agent")

    assert listed["count"] == 3


def test_brands_add_adds_a_handle_to_an_existing_brand():
    create_brand("acme", "Acme")
    set_brand_handle("acme", "bluesky", "acme.bsky.social")

    result = actions.run(
        "brands.add",
        {"key": "acme", "platform": "mastodon", "username": "@acme@social.example"},
        origin="operator",
    )

    assert (result["created"], result["handle_added"]) == (False, True)
    assert set(result["brand"]["handles"]) == {"bluesky", "mastodon"}


# --- observe and the weekly job ---------------------------------------------------
def test_observe_stores_posts_and_records_the_read(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "token")

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("verify_credentials"):
            return httpx.Response(200, json={"id": "7", "acct": "me"})
        if "max_id" in request.url.params:
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[_status(1, 1), _status(2, 2)])

    transport, _ = _transport(route)
    result = asyncio.run(job.observe("mastodon", transport_override=transport))

    assert (result["stored"], result["errors"]) == (2, [])
    assert store.last_read("mastodon")["stored"] == 2
    assert len(_events("observe.read")) == 1


def test_a_failed_read_is_recorded_not_raised(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "token")
    transport, _ = _transport(lambda request: httpx.Response(401, json={}))

    result = asyncio.run(job.observe("mastodon", transport_override=transport))

    assert result["stored"] == 0
    assert result["errors"]
    assert store.last_read("mastodon")["errors"] == result["errors"]


def test_plan_queues_readable_platforms_never_or_long_ago_read(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "token")
    assert job.platforms() == ["mastodon"]

    assert job.plan() == {"queued": 1}
    assert job.plan() == {"queued": 0}  # already active
    (active,) = jobs.active(job.JOB_KIND)
    jobs.finish(active["id"])

    store.record_read("mastodon", {"at": _ago(1), "stored": 0, "errors": []})
    assert job.plan() == {"queued": 0}
    store.record_read("mastodon", {"at": _ago(job.OBSERVE_EVERY_DAYS), "stored": 0})
    assert job.plan() == {"queued": 1}


def test_a_failed_read_is_due_again_after_the_retry_wait(monkeypatch):
    """Audit v3.0 B5: a read with errors is retried in hours, not a week."""
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "token")
    hours = job.OBSERVE_RETRY_HOURS

    def failed(age_hours: float) -> None:
        at = (NOW - timedelta(hours=age_hours)).isoformat()
        store.record_read("mastodon", {"at": at, "stored": 0, "errors": ["401"]})

    failed(hours - 1)
    assert job.plan() == {"queued": 0}
    failed(hours + 0.1)
    assert job.plan() == {"queued": 1}


def test_observe_run_refuses_a_platform_that_cannot_be_read():
    with pytest.raises(ActionError) as bad:
        actions.run("observe.run", {"platform": "x"}, origin="operator")
    assert bad.value.code == "invalid"


# --- rewrite hints (M29S3) --------------------------------------------------------
def _styled(
    n: int, *, text: str, tags=(), link: bool = False, likes: int = 0
) -> OwnPost:
    return OwnPost(
        external_id=f"s{n}",
        url=f"https://social.example/@me/s{n}",
        text=text,
        posted_at=_ago(n + 1),
        likes=likes,
        reposts=0,
        replies=0,
        tags=list(tags),
        has_link=link,
    )


def test_hint_joins_length_hashtags_and_links():
    posts = [_styled(n, text="x" * 148, likes=10) for n in range(8)] + [
        _styled(10 + n, text="y" * 152, link=True, likes=1) for n in range(4)
    ]

    note, evidence = rules.platform_hint(posts)

    assert note == (
        "Write about 150 characters. Use no hashtags. "
        "Posts with links do worse here; keep them short."
    )
    assert evidence["engagement_with_link"] == 1.0
    assert evidence["engagement_without_link"] == 10.0


def test_hint_counts_hashtags_and_skips_links_without_numbers():
    posts = [
        OwnPost(f"t{n}", "", "z" * 90, _ago(n + 1), tags=["a", "b"], has_link=n < 5)
        for n in range(10)
    ]

    note, _ = rules.platform_hint(posts)

    assert note == "Write about 90 characters. Use about 2 hashtags."
    assert rules.platform_hint(posts[:9]) is None


def test_hint_card_names_only_its_platform_and_skips_equal_ones():
    history = [("bluesky", _styled(n, text="x" * 100)) for n in range(10)]
    current = {"mastodon": "Keep it warm."}

    (card,) = rules.hint_cards(history, current)

    # Audit v3.0 D1: the card carries its own note, never the whole map.
    assert card["action"] == "settings.set_hint"
    assert card["input"] == {
        "platform": "bluesky",
        "note": "Write about 100 characters. Use no hashtags.",
    }
    same = {"bluesky": "Write about 100 characters. Use no hashtags."}
    assert rules.hint_cards(history, same) == []


def test_a_stale_hint_card_keeps_notes_edited_since():
    """Audit v3.0 D1: accepting merges into the map as it is now."""
    store.save_posts("bluesky", [_styled(n, text="x" * 100) for n in range(10)])
    job.refresh_cards()
    (card,) = [c for c in store.list_cards() if c["rule"] == "hint"]

    registry.save({"rewrite_hints": {"mastodon": "Keep it warm."}})
    actions.run("suggestions.accept", {"id": card["id"]}, origin="operator")

    assert settings.rewrite_hints == {
        "bluesky": "Write about 100 characters. Use no hashtags.",
        "mastodon": "Keep it warm.",
    }


def test_a_dismissed_hint_card_ignores_other_platforms_notes():
    """Audit v3.0 D1: the hash covers only the card's own platform note."""
    store.save_posts("bluesky", [_styled(n, text="x" * 100) for n in range(10)])
    job.refresh_cards()
    (card,) = [c for c in store.list_cards() if c["rule"] == "hint"]
    actions.run("suggestions.dismiss", {"id": card["id"]}, origin="operator")

    registry.save({"rewrite_hints": {"mastodon": "Keep it warm."}})
    job.refresh_cards()

    assert [c for c in store.list_cards() if c["rule"] == "hint"] == []


def test_set_hint_removes_a_note_when_empty():
    registry.save({"rewrite_hints": {"bluesky": "a", "lens": "b"}})

    actions.run(
        "settings.set_hint", {"platform": "lens", "note": " "}, origin="operator"
    )

    assert settings.rewrite_hints == {"bluesky": "a"}
    with pytest.raises(ActionError) as bad:
        actions.run(
            "settings.set_hint", {"platform": "myspace", "note": "x"}, origin="operator"
        )
    assert bad.value.code == "invalid"


def test_accepting_a_hint_saves_the_note_and_refreshes_the_others():
    store.save_posts("bluesky", [_styled(n, text="x" * 100) for n in range(10)])
    store.save_posts("lens", [_styled(50 + n, text="y" * 200) for n in range(10)])
    job.refresh_cards()
    hints = {c["platform"]: c for c in store.list_cards() if c["rule"] == "hint"}

    actions.run("suggestions.accept", {"id": hints["bluesky"]["id"]}, origin="operator")
    lens_card = next(c for c in store.list_cards() if c["rule"] == "hint")
    actions.run("suggestions.accept", {"id": lens_card["id"]}, origin="operator")

    assert settings.rewrite_hints == {
        "bluesky": "Write about 100 characters. Use no hashtags.",
        "lens": "Write about 200 characters. Use no hashtags.",
    }


def test_platform_texts_setting_checks_platforms_and_length():
    spec = registry.SPECS["rewrite_hints"]

    assert registry.coerce(spec, {"bluesky": "  a   b ", "lens": ""}) == {
        "bluesky": "a b"
    }
    with pytest.raises(ValueError):
        registry.coerce(spec, {"myspace": "x"})
    with pytest.raises(ValueError):
        registry.coerce(spec, {"bluesky": "x" * (registry.PLATFORM_TEXT_MAX_CHARS + 1)})


def test_the_rewrite_prompt_carries_the_operator_note():
    from autonomedia.ai import freellmapi

    registry.save({"rewrite_hints": {"bluesky": "Use no hashtags."}})

    assert "Operator's notes: Use no hashtags." in freellmapi._prompt(
        "bluesky", "t", "c"
    )
    assert "Operator's notes" not in freellmapi._prompt("mastodon", "t", "c")
