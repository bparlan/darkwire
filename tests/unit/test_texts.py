"""M36S2: two texts per idea (short, long) instead of one per platform.

* Platforms of one size share one text; each draft has its own handle, tags
  and link. A size with one target keeps its own rewrite.
* A platform added later gets the current text without asking the model.
* The model sees brands as ``@Name``; storage keeps tokens.
* New texts and edits replace drafts in one go and can be taken back.
* v20 only adds; review's repetition check looks at what went out or waits.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from autonomedia import reserve, review_steps
from autonomedia.ai import freellmapi
from autonomedia.ai.freellmapi import Rewrite, RewriteError
from autonomedia.content import texts
from autonomedia.content.drafts import ensure_draft
from autonomedia.content.mentions import Ledger
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    close_connection,
    create_brand,
    finish_publish_attempt,
    get_content,
    get_idea,
    get_pool,
    get_text,
    init_db,
    latest_content,
    reject_content,
    save_content,
    set_brand_handle,
    store_idea,
)
from autonomedia.core.status import PUBLISHED
from autonomedia.web.main import app

LINK = "https://start.example.com/page"
ON = ["mastodon", "x", "bluesky", "linkedin", "facebook_pages"]


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "texts.db"))
    init_db()
    registry.save({"publishable_platforms": ON})
    try:
        yield
    finally:
        close_connection()


@pytest.fixture
def model(monkeypatch):
    """A stand-in writer; returns what it was asked."""
    asked: list[dict] = []

    async def fake(size, platforms, content, *, measure, avoid=None, **rest):
        await measure("")
        asked.append(
            {"size": size, "platforms": list(platforms), "content": content}
            | {"avoid": avoid, **rest}
        )
        return Rewrite(f"The {size} words, take {len(asked)}.", "freellmapi", "m")

    monkeypatch.setattr(texts, "rewrite_shared", fake)
    return asked


def idea(platforms=tuple(ON), text: str = "My own words.") -> dict:
    idea_id = store_idea("Topic", text, list(platforms), kind="recurring")
    get_pool().execute("UPDATE ideas SET link_url = ? WHERE id = ?", (LINK, idea_id))
    get_pool().commit()
    found = get_idea(idea_id)
    assert found is not None
    return found


def draft_all(row: dict, platforms=tuple(ON)) -> dict[str, dict]:
    async def run():
        return {name: await ensure_draft(row, name) for name in platforms}

    return asyncio.run(run())


def brand(key: str, name: str, on_x: str) -> None:
    """A brand with a handle on X only."""
    create_brand(key, name)
    set_brand_handle(key, "x", on_x)


def publish(content_id: str) -> None:
    approve_content(content_id)
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, PUBLISHED, url="https://m/@o/1")


# --- first drafts ----------------------------------------------------------------
def test_one_text_per_size_goes_to_every_platform_of_it(model):
    made = draft_all(idea())

    assert [call["size"] for call in model] == ["short", "long"]
    assert model[0]["platforms"] == ["mastodon", "x", "bluesky"]  # must fit them all
    short = {made[name]["text_id"] for name in ("mastodon", "x", "bluesky")}
    long = {made[name]["text_id"] for name in ("linkedin", "facebook_pages")}
    assert len(short) == len(long) == 1 and short != long
    assert all(LINK in row["body"] for row in made.values())


def test_a_size_with_one_platform_keeps_its_own_rewrite(model):
    made = draft_all(idea(("mastodon", "linkedin")), ("mastodon", "linkedin"))
    assert model == [] and {row["text_id"] for row in made.values()} == {None}


def test_a_platform_added_later_gets_the_current_text_for_free(model):
    row = idea(("mastodon", "x", "bluesky"))
    first = draft_all(row, ("mastodon", "x"))
    late = draft_all(row, ("bluesky",))["bluesky"]
    assert len(model) == 1 and late["text_id"] == first["x"]["text_id"]


def test_new_words_or_rejected_drafts_ask_for_a_new_text(model):
    row = idea(("mastodon", "x"))
    draft_all(row, ("mastodon",))
    changed = {**row, "base_content": "Quite different words."}
    draft_all(changed, ("x",))
    assert len(model) == 2


def test_two_requests_at_once_write_one_text(model):
    row = idea(("mastodon", "x"))

    async def both():
        await asyncio.gather(ensure_draft(row, "mastodon"), ensure_draft(row, "x"))

    asyncio.run(both())
    assert len(model) == 1


# --- brands ----------------------------------------------------------------------
def test_each_platform_gets_its_own_handle_from_one_text(monkeypatch):
    brand("audius", "Audius", "@audius")
    seen = []

    async def fake(size, platforms, content, **_rest):
        seen.append(content)
        return Rewrite("Artists own their music on @Audius.", "freellmapi", "m")

    monkeypatch.setattr(texts, "rewrite_shared", fake)
    made = draft_all(
        idea(("mastodon", "x"), "{{brand:audius}} rocks"), ("mastodon", "x")
    )

    assert seen == ["@Audius rocks"]
    assert "@audius" in made["x"]["body"] and "#Audius" in made["mastodon"]["body"]
    stored = get_text(made["x"]["text_id"])
    assert stored and stored["body"] == "Artists own their music on {{brand:audius}}."


def test_a_brand_written_without_its_at_sign_still_gets_its_handle():
    brand("lombard", "Lombard Fi", "@Lombard_Finance")
    ledger = Ledger()
    shown, names = texts.for_model("Try {{brand:lombard}} and @lombard_finance", ledger)
    assert shown == "Try @LombardFi and @lombard_finance"
    assert texts.from_model("See #LombardFi now, LombardFi", names, ledger) == (
        "See {{brand:lombard}} now, LombardFi"
    )
    assert texts.with_tokens("Hi @nobody, a@b.co", ledger) == "Hi @nobody, a@b.co"


def test_only_accounts_the_operator_named_may_be_tagged():
    brand("audius", "Audius", "@audius_x")
    brand("me", "Me", "@my_handle")
    row = idea(("x",), "{{brand:audius}} and @stranger")
    envelope = {"mentions": ["listed"]}
    registry.save({"rewrite_hints": {"x": "Thank @helper."}})
    ledger = Ledger()
    tagged = texts.drafts.tag_check(row, envelope, ["x"], ledger)

    named = "@Audius @audius_x {{brand:audius}} @Stranger @listed @helper a@b.co"
    assert tagged(named) == []
    assert tagged("By @my_handle, @me and @nobody") == ["@my_handle", "@nobody"]
    # A note for another platform names nobody here.
    elsewhere = texts.drafts.tag_check(row, envelope, ["bluesky"], ledger)
    assert elsewhere("@helper") == ["@helper"]


def test_a_wish_changes_the_current_text(model):
    brand("audius", "Audius", "@audius_x")
    row = idea(("mastodon", "x", "linkedin"), "{{brand:audius}} rocks")
    made = draft_all(row, ("mastodon", "x"))
    text = get_text(made["x"]["text_id"])
    assert text is not None

    rows = texts.rows_of(row["id"], [draft["id"] for draft in made.values()])
    result = asyncio.run(texts.write_texts(row, rows, wish="Thank @helper"))

    assert len(result["changed"]) == 2
    asked = model[-1]
    assert asked["revise"] == freellmapi.Revision(text["body"], "Thank @helper")
    assert asked["avoid"] == []  # it starts from the current wording
    assert asked["unnamed"]("Thanks @helper and @nobody") == ["@nobody"]


def test_the_model_reads_the_current_text_and_the_wish():
    prompt = freellmapi._prompt(
        "x",
        "Topic",
        "Notes",
        link=LINK,
        referral=True,
        revise=freellmapi.Revision("Old words", "Make it shorter"),
    )
    assert "Old words" in prompt and "Make it shorter" in prompt
    assert "my referral link" in prompt and "No disclosure" not in prompt


async def test_a_shared_text_with_a_wrong_tag_is_refused_and_drafts_stay(monkeypatch):
    brand("me", "Me", "@my_handle")
    row = idea(("mastodon", "x"), "How I map my work.")
    old = [
        save_content(row["id"], name, "Old", provider="freellmapi", model="m")
        for name in ("mastodon", "x")
    ]
    monkeypatch.setattr(freellmapi, "enabled", lambda: True)
    monkeypatch.setenv("FREELLMAPI_API_KEY", "test-key")

    async def complete(_client, **_):
        return "@me maps work.", "m"

    monkeypatch.setattr(freellmapi, "_complete", complete)
    result = await texts.write_texts(row, old)

    assert result["changed"] == []
    assert "tags @me" in str(result["failed"][0]["error"])
    latest = latest_content(row["id"], "x")
    assert latest and latest["id"] == old[1]["id"]


# --- new texts for drafts that exist ----------------------------------------------
def test_shared_texts_replace_separate_drafts_and_fill_the_gaps(model):
    row = idea()
    old = {
        name: save_content(row["id"], name, f"Own words for {name}. {LINK}")["id"]
        for name in ("mastodon", "x", "linkedin")
    }
    (step,) = review_steps.steps()
    assert set(step["shareable"]) == {old["mastodon"], old["x"]}  # long: only one

    result = asyncio.run(
        texts.write_texts(row, texts.rows_of(row["id"], step["shareable"]), fill=True)
    )

    swaps = {change["platform"]: change["old"] for change in result["changed"]}
    assert swaps == {"mastodon": old["mastodon"], "x": old["x"], "bluesky": None}
    assert result["failed"] == [] and len(model) == 1
    (step,) = review_steps.steps()
    assert step["shareable"] == [] and len(step["texts"]) == 1

    pairs = [(change["old"], change["new"]) for change in result["changed"]]
    undone = review_steps.restore_texts(pairs)

    assert len(undone["restored"]) == 3 and undone["kept"] == []
    (step,) = review_steps.steps()
    bodies = {d["platform"]: d["body"] for d in step["drafts"]}
    assert bodies["x"].startswith("Own words for x") and "bluesky" not in bodies


def test_a_platform_changed_by_hand_is_no_reason_to_offer_again(model):
    row = idea(("mastodon", "x", "bluesky"))
    made = draft_all(row, ("mastodon", "x", "bluesky"))
    save_content(row["id"], "x", f"Mine. {LINK}", provider="operator")
    (step,) = review_steps.steps()
    assert step["shareable"] == []
    # But separate drafts saved by hand can be joined when nothing is shared yet.
    other = idea(("mastodon", "x"))
    ids = {
        save_content(other["id"], name, f"By {name}. {LINK}", provider="operator")["id"]
        for name in ("mastodon", "x")
    }
    (step,) = review_steps.steps(other["id"])
    assert set(step["shareable"]) == ids and made


def test_a_new_version_avoids_the_old_words_and_what_was_posted(model):
    row = idea(("mastodon", "x"))
    publish(save_content(row["id"], "x", f"Posted before. {LINK}")["id"])
    ids = [
        save_content(row["id"], name, f"Current. {LINK}", new_line=True)["id"]
        for name in ("mastodon", "x")
    ]
    asyncio.run(texts.write_texts(row, texts.rows_of(row["id"], ids), fresh=True))
    assert model[0]["avoid"] == [f"Current. {LINK}", f"Posted before. {LINK}"]


def test_a_failed_size_keeps_its_drafts_and_the_other_goes_on(monkeypatch):
    row = idea()
    ids = {name: save_content(row["id"], name, f"{name} {LINK}")["id"] for name in ON}

    async def fake(size, platforms, content, **_rest):
        if size == "short":
            raise RewriteError("a private word from the gateway")
        return Rewrite("The long words.", "freellmapi", "m")

    monkeypatch.setattr(texts, "rewrite_shared", fake)
    answer = (
        TestClient(app)
        .post(
            "/api/texts/write",
            json={"idea_id": row["id"], "content_ids": list(ids.values())},
        )
        .json()
    )

    assert {c["platform"] for c in answer["changed"]} == {"linkedin", "facebook_pages"}
    assert answer["failed"][0]["error"] == "the model gave no usable text"
    assert latest_content(row["id"], "x")["id"] == ids["x"]


# --- the operator's own wording ---------------------------------------------------
def test_editing_a_text_changes_every_platform_of_it(model):
    brand("audius", "Audius", "@audius")
    row = idea(("mastodon", "x"))
    made = draft_all(row, ("mastodon", "x"))
    client = TestClient(app)
    body = {
        "idea_id": row["id"],
        "content_ids": [draft["id"] for draft in made.values()],
        "body": "Better, says @audius.",
    }

    changed = client.put("/api/texts", json=body).json()["changed"]

    new = {change["platform"]: get_content(change["new"]) for change in changed}
    assert "@audius" in new["x"]["body"] and "#Audius" in new["mastodon"]["body"]
    assert new["x"]["provider"] == "operator"
    assert new["x"]["text_id"] == new["mastodon"]["text_id"]
    # The old drafts are no longer current: a second tab cannot overwrite.
    assert client.put("/api/texts", json=body).status_code == 409


def test_a_text_that_does_not_fit_is_refused_and_nothing_changes(model):
    row = idea(("mastodon", "x"))
    made = draft_all(row, ("mastodon", "x"))
    answer = TestClient(app).put(
        "/api/texts",
        json={
            "idea_id": row["id"],
            "content_ids": [draft["id"] for draft in made.values()],
            "body": "word " * 70,
        },
    )
    assert answer.status_code == 422 and "too long for x" in answer.json()["detail"]
    assert latest_content(row["id"], "mastodon")["id"] == made["mastodon"]["id"]
    assert get_pool().execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 1


def test_the_routes_refuse_what_makes_no_sense(model):
    row = idea()
    made = draft_all(row)
    client = TestClient(app)
    both = [made["x"]["id"], made["linkedin"]["id"]]
    edit = {"idea_id": row["id"], "content_ids": both, "body": "One for both."}
    assert client.put("/api/texts", json=edit).status_code == 422
    assert client.put("/api/texts", json={**edit, "body": " "}).status_code == 422
    assert client.post("/api/texts/write", json={"idea_id": "no"}).status_code == 404
    nothing = client.post("/api/texts/write", json={"idea_id": row["id"]})
    assert nothing.status_code == 422
    by_name = {"idea_id": row["id"], "platforms": ["x", "mastodon"]}
    assert len(client.post("/api/texts/write", json=by_name).json()["changed"]) == 2


# --- the prompt ------------------------------------------------------------------
async def test_a_text_that_never_fits_is_an_error_not_a_cut(monkeypatch):
    monkeypatch.setattr(freellmapi, "enabled", lambda: True)

    async def long_reply(*_args, **_rest):
        return "far too long", "m"

    monkeypatch.setattr(freellmapi, "_write", long_reply)

    async def measure(text: str) -> tuple[int, int]:
        return len(text), 5

    with pytest.raises(RewriteError, match="still 12 long, room for 5"):
        await freellmapi.rewrite_shared("short", ["x"], "Notes", measure=measure)


async def test_with_ai_off_the_text_is_the_operators_own():
    async def measure(text: str) -> tuple[int, int]:
        raise AssertionError("nothing to measure")

    kept = await freellmapi.rewrite_shared("short", ["x"], "Mine", measure=measure)
    assert kept.text == "Mine" and kept.provider == "template"


# --- the repetition check ---------------------------------------------------------
def test_only_posted_or_waiting_texts_count_as_a_repeat():
    row = idea(("mastodon",))
    dropped = save_content(row["id"], "mastodon", f"The very same words. {LINK}")["id"]
    reject_content(dropped)
    again = save_content(
        row["id"], "mastodon", f"The very same words. {LINK}", new_line=True
    )["id"]

    assert reserve.draft_checks(again)["ok"]  # it never went out
    assert reserve.earlier_posts(row["id"], "mastodon", exclude=again)  # reserve: still

    publish(again)
    third = save_content(
        row["id"], "mastodon", f"The very same words. {LINK}", new_line=True
    )["id"]
    assert not reserve.draft_checks(third)["ok"]
