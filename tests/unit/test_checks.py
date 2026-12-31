"""P4.2: mechanical checks before review.

A reserve rewrite is stored only when it keeps the idea's exact link, leaves
no brand token unresolved, fits the platform limit, and is worded below the
similarity threshold against the pair's earlier variants. Otherwise it is
``rewrite.rejected`` and written again later. Review reads the same checks.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia import reserve
from autonomedia.ai import freellmapi
from autonomedia.content import checks, drafts
from autonomedia.content.render import decorate_draft, draft_limit
from autonomedia.core import events, jobs
from autonomedia.core.config import registry
from autonomedia.core.database import (
    close_connection,
    get_pool,
    init_db,
    save_content,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.web.main import app

LINK = "https://start.example.com/page"


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "checks.db"))
    init_db()
    registry.save({"variant_reserve": 2})
    try:
        yield
    finally:
        close_connection()


def by_name(found: list[checks.Check]) -> dict[str, bool]:
    return {check.name: check.ok for check in found}


# --- each check --------------------------------------------------------------------
def test_a_good_variant_passes_every_check():
    found = checks.check_variant(
        f"A new way to say it.\n\n{LINK}",
        platform="mastodon",
        link=LINK,
        earlier=["Something else entirely, about another angle."],
    )
    assert by_name(found) == {
        "link": True,
        "brands": True,
        "mentions": True,
        "limit": True,
        "ending": True,
        "fresh": True,
    }
    assert checks.failed(found) == []


def test_the_link_must_be_exact():
    found = checks.check_variant(
        "Body https://start.example.com/other", platform="mastodon", link=LINK
    )
    assert by_name(found)["link"] is False
    assert by_name(checks.check_variant("Body", platform="mastodon", link=None))["link"]


def test_an_unresolved_brand_token_fails():
    found = checks.check_variant(
        "Thanks ⟨unresolved:acme⟩ for this", platform="mastodon", link=None
    )
    assert by_name(found)["brands"] is False


def test_the_body_must_fit_the_platform_limit():
    found = checks.check_variant("x" * (draft_limit("x") + 1), platform="x", link=None)
    assert by_name(found)["limit"] is False


@pytest.mark.parametrize(
    ("text", "end"),
    [
        (f"Make sure to subscribe to new... #own {LINK}", "to subscribe to new..."),
        (f"Make sure to subscribe to the\n\n#own #web3\n\n{LINK}", "subscribe to the"),
        ("Kripto ve", "Kripto ve"),
        ("We build, we ship,", "we ship,"),
        ("Teach what you know -", "you know -"),
        ("Welcome to #Audius", None),
        (f"Read more: {LINK}", None),
        ("The people I work with", None),
        ("Join us today 🚀", None),
        ("Bu proje için\n\n#a, #b", None),
        ("Plan A", None),
        ("#only #tags", None),
        ("", None),
    ],
)
def test_a_text_that_stops_in_mid_sentence(text, end):
    found = checks.cut_off(text)
    assert found is None if end is None else found.endswith(end)
    ending = by_name(checks.check_variant(text, platform="mastodon", link=None))
    assert ending["ending"] is (end is None)


def test_a_stored_draft_that_stops_in_mid_sentence_has_a_warning():
    row = {"platform": "mastodon", "body": "Subscribe to new... #own"}
    (warning,) = decorate_draft(row)["warnings"]
    assert warning["reason"] == "stops at “Subscribe to new...”"
    assert decorate_draft({**row, "body": "Subscribe. #own"})["warnings"] == []


def test_freshness_ignores_what_every_variant_shares():
    earlier = (
        f"Real onchain usage is low and centralization fills the gap. #onchain {LINK}"
    )
    reworded = (
        f"Real onchain usage is low and centralization fills the gap. #web3 {LINK}"
    )
    fresh = f"Most wallets sit idle; custodians quietly do the work instead. {LINK}"

    assert checks.similarity(earlier, reworded) == 1.0  # only tags and link differ
    assert (
        by_name(
            checks.check_variant(reworded, platform="x", link=LINK, earlier=[earlier])
        )["fresh"]
        is False
    )
    assert (
        by_name(
            checks.check_variant(fresh, platform="x", link=LINK, earlier=[earlier])
        )["fresh"]
        is True
    )


def test_an_exact_copy_is_never_fresh():
    found = checks.check_variant(
        "Same words.", platform="x", link=None, earlier=["Same words."]
    )
    assert by_name(found)["fresh"] is False


def test_the_threshold_comes_from_the_setting(db):
    a, b = "One two three four five six", "One two three four five seven"
    ratio = checks.similarity(a, b)
    registry.save({"similarity_threshold": 0.99})
    assert by_name(checks.check_variant(b, platform="x", link=None, earlier=[a]))[
        "fresh"
    ]
    registry.save({"similarity_threshold": round(ratio - 0.01, 2)})
    assert not by_name(checks.check_variant(b, platform="x", link=None, earlier=[a]))[
        "fresh"
    ]


# --- the reserve gate --------------------------------------------------------------
def _recurring() -> str:
    idea_id = store_idea("Ref", "Base content.", ["mastodon"], kind=RECURRING)
    get_pool().execute("UPDATE ideas SET link_url = ? WHERE id = ?", (LINK, idea_id))
    get_pool().commit()
    return idea_id


def _model_says(monkeypatch, text: str) -> None:
    async def rewrite(platform, content, **kwargs):
        return freellmapi.Rewrite(text, freellmapi.GATEWAY_PROVIDER, "m1")

    monkeypatch.setattr(drafts, "rewrite_for_platform", rewrite)
    monkeypatch.setattr(reserve, "model_enabled", lambda: True)


async def test_a_too_similar_rewrite_is_rejected_recorded_and_retried(db, monkeypatch):
    idea_id = _recurring()
    save_content(
        idea_id, "mastodon", f"Real usage is low, so custodians fill the gap. {LINK}"
    )
    _model_says(monkeypatch, "Real usage is low, so custodians fill the gap!")
    reserve.plan()
    job = jobs.claim_next("rewrite")

    with pytest.raises(drafts.VariantRejected, match="fresh"):
        await reserve.handle(job)

    assert get_pool().execute("SELECT COUNT(*) FROM contents").fetchone()[0] == 1
    rejected = events.latest("rewrite.rejected")
    assert rejected["data"]["failed"] == ["fresh"]
    assert {c["name"] for c in rejected["data"]["checks"]} == {
        "link",
        "brands",
        "mentions",
        "limit",
        "ending",
        "fresh",
    }
    assert jobs.fail(job["id"], "rejected") == jobs.QUEUED  # written again later
    assert reserve.calls_last_hour() == 1  # a rejection spends a model call


async def test_a_passing_rewrite_is_stored_with_the_link_placed(db, monkeypatch):
    idea_id = _recurring()
    save_content(
        idea_id, "mastodon", f"Real usage is low, so custodians fill the gap. {LINK}"
    )
    _model_says(monkeypatch, "Most wallets sit idle while exchanges do the real work.")
    reserve.plan()

    result = await reserve.handle(jobs.claim_next("rewrite"))

    body = (
        get_pool()
        .execute("SELECT body FROM contents WHERE id = ?", (result["content_id"],))
        .fetchone()[0]
    )
    assert LINK in body  # the renderer places it; the link check confirms it


# --- review surfaces ---------------------------------------------------------------
def test_the_checks_of_a_stored_draft_leave_the_draft_itself_out(db):
    idea_id = _recurring()
    first = save_content(idea_id, "mastodon", f"One angle on the idea. {LINK}")["id"]
    copy = save_content(
        idea_id, "mastodon", f"One angle on the idea. {LINK}", new_line=True
    )["id"]
    client = TestClient(app)

    alone = client.get(f"/api/contents/{first}/checks").json()

    assert alone["content_id"] == first
    assert [c["name"] for c in alone["checks"]] == [
        "link",
        "brands",
        "mentions",
        "limit",
        "ending",
        "fresh",
    ]
    # The copy is a second line with the same words: it fails, and so does the first.
    assert client.get(f"/api/contents/{copy}/checks").json()["ok"] is False
    assert alone["ok"] is False
    assert client.get("/api/contents/nope/checks").status_code == 404


def test_the_cli_prints_the_checks_and_fails_on_a_failing_draft(
    db, capsys, monkeypatch
):
    from autonomedia.cli import main as cli_main
    from autonomedia.cli.main import main

    # main() reads the operator's .env into the environment; keep it out.
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    idea_id = _recurring()
    good = save_content(idea_id, "mastodon", f"A clear post. {LINK}")["id"]
    bad = save_content(idea_id, "mastodon", "No link here.", new_line=True)["id"]

    main(["checks", good])
    with pytest.raises(SystemExit):
        main(["checks", bad])

    out = capsys.readouterr().out
    assert "ok   link" in out and "FAIL link" in out


def test_a_draft_is_not_measured_against_its_own_unpublished_edits(db):
    from autonomedia.core.database import (
        approve_content,
        claim_content_for_publish,
        finish_publish_attempt,
    )

    idea_id = _recurring()
    first = save_content(idea_id, "mastodon", f"The first take on it. {LINK}")["id"]
    edit = save_content(idea_id, "mastodon", f"The first take on it! {LINK}")["id"]
    client = TestClient(app)
    assert client.get(f"/api/contents/{edit}/checks").json()["ok"] is True

    approve_content(first)  # pretend the first version went out
    attempt = claim_content_for_publish(first)
    assert attempt is not None
    finish_publish_attempt(attempt, first, "published", url="https://m/@o/1")
    # A near copy of a published post fails, even on its own line (D3).
    assert client.get(f"/api/contents/{edit}/checks").json()["ok"] is False
