"""M35: categories, the ideas that follow them, and the routes and actions."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions, frequency
from autonomedia.actions import ActionError
from autonomedia.content.render import (
    discloses,
    render_idea_draft,
    say_referral,
    without_disclosure,
)
from autonomedia.core import migrations
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    close_connection,
    get_content,
    get_idea,
    get_pool,
    init_db,
    live_drafts_of_category,
    pause_content,
    pause_idea,
    reject_content,
    save_content,
    set_idea_policy,
    store_idea,
    update_category,
    upsert_imported_idea,
)
from autonomedia.web.main import app


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "categories.db"))
    init_db()
    try:
        yield get_pool()
    finally:
        close_connection()


@pytest.fixture
def client(db) -> TestClient:
    return TestClient(app)


def _create(client: TestClient, **fields) -> dict:
    body = {"topic": "T", "content": "Body.", "platforms": ["mastodon"], **fields}
    answer = client.post("/api/ideas", json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()


# --- migration ---------------------------------------------------------------------
def _idea(conn, idea_id: str, kind: str, hours: float, gap: float | None, **more):
    conn.execute(
        "INSERT INTO ideas (id, topic, type, kind, cooldown_hours, max_gap_days, "
        "platforms, paused_at) VALUES (?, 't', ?, 'recurring', ?, ?, ?, ?)",
        (idea_id, kind, hours, gap, more.get("on", '["x"]'), more.get("paused")),
    )


def test_v19_keeps_every_rhythm_and_marks_only_exact_followers(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.row_factory = sqlite3.Row
    for migration in migrations.MIGRATIONS[:18]:
        migration.apply(conn)
    for n in range(3):
        _idea(conn, f"monthly{n}", "RefLink", 672, 45, on='["x", "lens"]')
    _idea(conn, "slower", "RefLink", 1344, 73)
    _idea(conn, "resting", "RefLink", 168, None, paused="2026-12-22")
    _idea(conn, "tip", "Tip", 240, None)
    before = [tuple(r) for r in conn.execute("SELECT id, cooldown_hours FROM ideas")]

    migrations.MIGRATIONS[18].apply(conn)
    migrations.MIGRATIONS[18].apply(conn)  # a second run changes nothing

    assert before == [
        tuple(r) for r in conn.execute("SELECT id, cooldown_hours FROM ideas")
    ]
    ref = dict(conn.execute("SELECT * FROM categories WHERE key='RefLink'").fetchone())
    assert (ref["cooldown_hours"], ref["max_gap_days"]) == (672, 45)
    assert ref["platforms"] == '["x", "lens"]' and ref["disclose"] == 1
    followers = {
        row[0] for row in conn.execute("SELECT id FROM ideas WHERE own_frequency = 0")
    }
    assert followers == {"monthly0", "monthly1", "monthly2", "tip"}
    conn.close()


# --- following ---------------------------------------------------------------------
def test_a_category_change_reaches_followers_and_nobody_else(db):
    follower = store_idea("a", "b", ["x"], category="RefLink", follow=True)
    own = store_idea("a", "b", ["x"], 240.0, kind="recurring", category="RefLink")
    draft = save_content(follower, "x", "text")
    approve_content(draft["id"])

    update_category("RefLink", cooldown_hours=336.0, max_gap_days=None)

    assert get_idea(follower)["cooldown_hours"] == 336
    assert get_idea(own)["cooldown_hours"] == 240
    assert get_content(draft["id"])["approved_at"]  # approvals are untouched


def test_setting_a_policy_makes_the_rhythm_the_ideas_own(db):
    idea = store_idea("a", "b", ["x"], category="RefLink", follow=True)
    set_idea_policy(idea, 24, None)
    update_category("RefLink", cooldown_hours=999.0)
    assert get_idea(idea)["cooldown_hours"] == 24


def test_an_imported_idea_follows_its_category(db):
    upsert_imported_idea(
        "r1", "t", "b", ["x"], idea_type="RefLink", batch_id="b", follow=True
    )
    assert get_idea("r1")["cooldown_hours"] == 672
    assert get_idea("r1")["own_frequency"] == 0


def test_the_ad_label_follows_the_category(db):
    assert discloses("RefLink") and not discloses("SelfPromotion")
    update_category("RefLink", disclose=False)
    assert not discloses("RefLink")


@pytest.mark.parametrize(
    ("body", "left"),
    [
        ("Try it. #ad https://a.io", "Try it. https://a.io"),
        ("Try it.\n\n#ad\n\nhttps://a.io", "Try it.\n\nhttps://a.io"),
        ("Try it.\nhttps://a.io\n#ad", "Try it.\nhttps://a.io"),
        ("Try it. #AD\n\nhttps://a.io", "Try it.\n\nhttps://a.io"),
        ("#adventure and #ad-hoc, a.io/#ad", "#adventure and #ad-hoc, a.io/#ad"),
        ("Kept  as it is.\n\n\nTwo gaps", "Kept  as it is.\n\n\nTwo gaps"),
    ],
)
def test_only_the_ad_label_is_taken_out(body, left):
    assert without_disclosure(body) == left


REF = "https://a.io/?ref=me"


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("Try it", "Try it. My referral link is below."),
        (f"Try it. {REF}", f"Try it. My referral link is below. {REF}"),
        (f"Try #it\n\n{REF}", f"Try #it My referral link is below.\n\n{REF}"),
        (f"Join me:\n{REF}", f"Join me (my referral link):\n{REF}"),
        (REF, f"{REF}\n\nThis is my referral link."),
        (f"With my referral. {REF}", f"With my referral. {REF}"),
        (f"My reflink: {REF}", f"My reflink: {REF}"),
    ],
)
def test_a_referral_link_is_named_in_words_once(body, said):
    assert say_referral(body, REF) == said
    assert say_referral(said, REF) == said


def test_referral_words_replace_the_label_and_need_a_review(client):
    idea = store_idea("Ref", "Body.", ["mastodon", "x"], category="RefLink")
    get_pool().execute("UPDATE ideas SET link_url = ? WHERE id = ?", (REF, idea))
    get_pool().commit()
    plain = save_content(idea, "mastodon", f"Good. #ad {REF}")
    named = save_content(idea, "x", f"My ref link. #ad {REF}")
    approve_content(plain["id"])
    approve_content(named["id"])

    client.put("/api/categories/RefLink", json={"disclose": False})

    now = {row["platform"]: row for row in live_drafts_of_category("RefLink")}
    assert now["mastodon"]["body"] == f"Good. My referral link is below. {REF}"
    assert now["mastodon"]["approved_at"] is None
    assert now["x"]["body"] == f"My ref link. {REF}" and now["x"]["approved_at"]
    new = render_idea_draft("mastodon", "Words.", get_idea(idea))
    assert new == f"Words. My referral link is below {REF}"  # Mastodon drops the stop

    save_content(idea, "mastodon", f"Edited. {REF}", provider="operator")
    (item,) = [i for i in client.get("/api/review").json()["items"] if not i["ok"]]
    assert [c["name"] for c in item["checks"] if not c["ok"]] == ["referral"]


def test_turning_the_ad_label_off_takes_it_out_of_the_drafts(client):
    idea = store_idea("Ref", "Body.", ["mastodon", "x"], category="RefLink")
    text = "Body. #ad https://a.io"
    ready = save_content(idea, "mastodon", text, provider="freellmapi", model="m")
    approve_content(ready["id"])
    pause_content(ready["id"])
    waiting = save_content(idea, "x", text)
    dropped = save_content(idea, "x", text, new_line=True)
    reject_content(dropped["id"])
    own = store_idea("Own", "Body.", ["x"], category="SelfPromotion")
    other = save_content(own, "x", text)

    saved = client.put("/api/categories/RefLink", json={"disclose": False})

    assert (saved.status_code, saved.json()["cleaned"]) == (200, 2)
    now = {row["platform"]: row for row in live_drafts_of_category("RefLink")}
    assert {row["body"] for row in now.values()} == {"Body. https://a.io"}
    kept = now["mastodon"]
    assert kept["approved_at"] and kept["paused_at"]
    assert (kept["provider"], kept["model"]) == ("freellmapi", "m")
    assert now["x"]["approved_at"] is None
    for untouched in (dropped, other, waiting):
        assert get_content(untouched["id"])["body"] == text
    again = client.put("/api/categories/RefLink", json={"disclose": False})
    assert again.json()["cleaned"] == 0


# --- ideas over HTTP ---------------------------------------------------------------
def test_a_new_idea_follows_its_category_or_keeps_its_own_rhythm(client):
    follows = _create(client, category="RefLink")
    assert follows["follows_category"] and follows["cooldown_hours"] == 672
    assert (follows["kind"], follows["category"]) == ("recurring", "RefLink")

    own = _create(client, category="RefLink", frequency={"every_days": 56})
    assert not own["follows_category"] and own["cooldown_hours"] == 1344
    assert own["max_gap_days"] == 56 + frequency.SLACK_DAYS

    once = _create(client, category="RefLink", frequency={"kind": "one_shot"})
    assert once["kind"] == "one_shot"

    legacy = _create(client, cooldown_hours=24)  # as before M35
    assert legacy["cooldown_hours"] == 24 and not legacy["follows_category"]


def test_a_new_idea_takes_link_and_the_categorys_hashtags(client):
    update_category("RefLink", hashtags=["#deal"])
    created = _create(client, category="RefLink", link_url="https://a.test/x")
    idea = get_idea(created["idea_id"])
    assert idea["link_url"] == "https://a.test/x" and idea["hashtags"] == '["#deal"]'


@pytest.mark.parametrize(
    "bad",
    [
        {"category": "nope"},
        {"link_url": "javascript:alert(1)"},
        {"hashtags": ["two words"]},
        {"frequency": {"kind": "recurring"}},
        {"frequency": {"every_days": 0}},
    ],
)
def test_wrong_idea_input_is_refused(client, bad):
    body = {"topic": "T", "content": "B", "platforms": ["x"], **bad}
    assert client.post("/api/ideas", json=body).status_code == 422
    idea = store_idea("a", "b", ["x"])
    assert client.patch(f"/api/ideas/{idea}", json=bad).status_code == 422
    assert get_idea(idea)["type"] == "idea"


def test_one_edit_changes_everything_an_idea_has(client):
    idea = store_idea("a", "b", ["x", "mastodon"])
    save_content(idea, "x", "old")
    answer = client.patch(
        f"/api/ideas/{idea}",
        json={
            "topic": "New",
            "category": "RefLink",
            "frequency": {"follow": True},
            "link_url": "https://a.test",
            "hashtags": ["one", "#Two", "two"],
            "platforms": ["x", "nostr"],
        },
    ).json()

    stored = answer["idea"]
    assert stored["topic"] == "New" and stored["hashtags"] == ["#one", "#Two"]
    assert set(stored["platforms"]) == {"x", "nostr"}
    assert stored["follows_category"] and stored["cooldown_hours"] == 672
    assert answer["drafted"] == ["x"]  # link, tags and #ad rule changed


def test_a_frequency_edit_does_not_offer_a_redraft(client):
    idea = store_idea("a", "b", ["x"])
    save_content(idea, "x", "old")
    answer = client.patch(
        f"/api/ideas/{idea}", json={"frequency": {"every_days": 14}}
    ).json()
    assert answer["changed"] == ["frequency"] and answer["drafted"] == []
    assert answer["idea"]["cooldown_hours"] == 336


def test_moving_to_another_category_moves_a_followers_rhythm(client):
    idea = store_idea("a", "b", ["x"], category="idea", follow=True)
    client.patch(f"/api/ideas/{idea}", json={"category": "SelfPromotion"})
    assert get_idea(idea)["kind"] == "recurring"


# --- categories over HTTP ----------------------------------------------------------
def test_categories_are_added_changed_and_deleted_when_empty(client):
    made = client.post("/api/categories", json={"label": "Tips & Tricks"})
    assert made.status_code == 201 and made.json()["key"] == "tips-tricks"
    again = client.post("/api/categories", json={"label": "tips & tricks"})
    assert again.status_code == 409

    saved = client.put("/api/categories/tips-tricks", json={"every_days": 7}).json()
    assert (saved["cooldown_hours"], saved["max_gap_days"]) == (168, None)

    idea = _create(client, category="tips-tricks")["idea_id"]
    assert client.delete("/api/categories/tips-tricks").status_code == 409
    client.patch(f"/api/ideas/{idea}", json={"category": "idea"})
    assert client.delete("/api/categories/tips-tricks").json() == {"deleted": True}
    assert client.delete("/api/categories/RefLink").status_code == 409
    assert client.put("/api/categories/none", json={}).status_code == 404


def test_the_overview_lists_categories_with_their_ideas(client):
    _create(client, category="RefLink")
    data = client.get("/api/categories").json()
    ref = next(c for c in data["categories"] if c["key"] == "RefLink")
    assert (ref["ideas"], ref["following"], ref["built_in"]) == (1, 1, True)
    assert {row["platform"] for row in data["fit"]} >= {"x", "nostr"}


# --- actions -----------------------------------------------------------------------
def test_agents_read_categories_but_do_not_change_them(db):
    assert actions.run("categories.list", {}, origin="agent")["categories"]
    made = actions.run(
        "ideas.create",
        {"topic": "t", "content": "c", "platforms": ["x"], "category": "RefLink"},
        origin="agent",
    )
    assert made["idea"]["own_frequency"] == 0
    with pytest.raises(ActionError) as caught:
        actions.run("categories.set", {"key": "RefLink"}, origin="agent")
    assert caught.value.code == "refused"


def test_the_chat_may_change_a_rhythm_but_not_the_ad_label(db):
    done = actions.run(
        "categories.set", {"key": "RefLink", "every_days": 14}, origin="chat"
    )
    assert done["category"]["cooldown_hours"] == 336
    with pytest.raises(ActionError, match="#ad"):
        actions.run(
            "categories.set", {"key": "RefLink", "disclose": False}, origin="chat"
        )


# --- fit ---------------------------------------------------------------------------
def _asked(platform: str, **kwargs) -> dict:
    return next(r for r in frequency.fit(**kwargs) if r["platform"] == platform)


def test_the_fit_counts_active_recurring_ideas_against_the_cap(db):
    registry.save({"publishable_platforms": ["linkedin", "x"]})
    for _ in range(8):
        store_idea("a", "b", ["linkedin"], 168.0, kind="recurring")
    store_idea("once", "b", ["linkedin"])
    paused = store_idea("rest", "b", ["linkedin"], 168.0, kind="recurring")
    pause_idea(paused)

    row = _asked("linkedin")
    assert (row["asked"], row["allowed"], row["over"]) == (8, 7, True)
    assert not _asked("x")["over"]
    # The idea being edited counts with its new rhythm, not its stored one.
    edited = store_idea("edit", "b", ["linkedin"], 168.0, kind="recurring")
    with_edit = _asked("linkedin", platforms=["linkedin"], days=28, exclude=edited)
    assert with_edit["asked"] == 8.2


def test_the_proposal_slows_categories_until_all_fits(db):
    registry.save({"publishable_platforms": ["linkedin"]})
    update_category("RefLink", cooldown_hours=168.0)
    for _ in range(10):
        store_idea("a", "b", ["linkedin"], category="RefLink", follow=True)
    assert frequency.propose() == [{"key": "RefLink", "from_days": 7, "to_days": 14}]
    update_category("RefLink", cooldown_hours=336.0)
    assert frequency.propose() == []


def test_the_longest_gap_leaves_two_weeks_of_slack(db):
    assert frequency.longest_gap(7) is None  # the 30-day setting is longer
    assert frequency.longest_gap(28) == 42
    assert frequency.longest_gap(365) == 365


def test_a_one_time_idea_may_go_out_right_away(client):
    news = _create(client, frequency={"kind": "one_shot", "right_away": True})
    assert get_idea(news["idea_id"])["right_away"] == 1
    path = f"/api/ideas/{news['idea_id']}"
    client.patch(path, json={"frequency": {"kind": "one_shot"}})
    assert get_idea(news["idea_id"])["right_away"] == 0
    client.patch(path, json={"frequency": {"kind": "one_shot", "right_away": True}})
    client.patch(path, json={"frequency": {"follow": True}})
    assert get_idea(news["idea_id"])["right_away"] == 0
