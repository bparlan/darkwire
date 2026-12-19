"""Only official accounts are tagged: the Brand Ledger is the only source of @.

A draft may mention an account on a platform only if that handle is in the
ledger for that platform. Brand mentions without a handle fall back to the
hashtag (or the display name when the hashtag is already there); unknown
mentions lose their ``@``. The imported Mentions field is folded through the
ledger per platform. Review flags and publishing refuses a stray mention.
"""

from __future__ import annotations

import pytest

from autonomedia.content.brand_usage import MENTION
from autonomedia.content.checks import check_variant
from autonomedia.content.drafts import ensure_draft
from autonomedia.content.mentions import (
    Ledger,
    guard_mentions,
    ledger_mentions,
    stray_mentions,
)
from autonomedia.core.database import (
    archive_brand,
    create_brand,
    get_idea,
    get_pool,
    init_db,
    set_brand_handle,
    store_idea,
)


@pytest.fixture(autouse=True)
def _db():
    init_db()
    create_brand("bariadao", "BariaDAO", None)
    set_brand_handle("bariadao", "x", "@BariaDAO")
    create_brand("me", "Me", None)
    set_brand_handle("me", "mastodon", "@siyah@mastodon.social")


def test_official_handles_stay_on_their_platform():
    assert guard_mentions("Hi @BariaDAO", "x")[0] == "Hi @BariaDAO"
    assert guard_mentions("Hi @siyah@mastodon.social", "mastodon")[0] == (
        "Hi @siyah@mastodon.social"
    )
    assert stray_mentions("Hi @BariaDAO", "x") == []


def test_a_brand_without_a_handle_here_becomes_its_hashtag():
    body, changes = guard_mentions("Join @BariaDAO today", "bluesky")

    assert body == "Join #BariaDAO today"
    assert changes == [{"mention": "@BariaDAO", "replacement": "#BariaDAO"}]


def test_the_display_name_when_the_hashtag_is_already_in_the_post():
    body, _ = guard_mentions("Join @BariaDAO today #BariaDAO", "facebook_pages")

    assert body == "Join BariaDAO today #BariaDAO"


def test_a_brand_handle_of_another_platform_is_swapped_for_this_one():
    body, _ = guard_mentions("Ping @siyah", "mastodon")

    assert body == "Ping @siyah@mastodon.social"


def test_an_unknown_account_is_never_tagged():
    body, _ = guard_mentions("Thanks @someone and mail a@b.co", "x")

    assert body == "Thanks someone and mail a@b.co"


def test_stray_mentions_lists_what_is_not_official():
    assert stray_mentions("@BariaDAO and @nobody", "bluesky") == [
        "@BariaDAO",
        "@nobody",
    ]


def test_the_imported_mentions_field_folds_through_the_ledger():
    ledger = Ledger()

    assert ledger_mentions(["@BariaDAO", "@ghost"], "x", ledger) == (["@BariaDAO"], [])
    assert ledger_mentions(["@BariaDAO", "@ghost"], "bluesky", ledger) == (
        [],
        ["#BariaDAO"],
    )


def test_the_check_fails_on_a_stray_mention():
    checks = {
        check.name: check
        for check in check_variant("Hi @BariaDAO", platform="bluesky", link=None)
    }

    assert not checks["mentions"].ok
    assert "@BariaDAO" in checks["mentions"].detail


async def test_a_new_draft_tags_only_official_accounts():
    idea_id = store_idea("Baria", "Building @BariaDAO with @friend", ["bluesky", "x"])
    get_pool().execute(
        "UPDATE ideas SET mentions = ? WHERE id = ?", ('["@BariaDAO"]', idea_id)
    )
    get_pool().commit()
    idea = get_idea(idea_id)

    bluesky = await ensure_draft(idea, "bluesky")
    x = await ensure_draft(idea, "x")

    assert stray_mentions(bluesky["body"], "bluesky") == []
    assert "@BariaDAO" not in bluesky["body"]
    assert "#BariaDAO" in bluesky["body"]
    assert "@friend" not in bluesky["body"]
    assert "@BariaDAO" in x["body"]
    assert stray_mentions(x["body"], "x") == []


def test_redraft_strays_redrafts_every_live_variant(monkeypatch, capsys):
    from autonomedia.cli import main as cli_main
    from autonomedia.content.mentions import stray_drafts
    from autonomedia.core.database import save_content

    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    idea_id = store_idea("Baria", "Building @BariaDAO", ["bluesky"])
    older = save_content(idea_id, "bluesky", "Old @BariaDAO line")["id"]
    newer = save_content(idea_id, "bluesky", "Reserve @BariaDAO", new_line=True)["id"]
    assert {row["id"] for row in stray_drafts()} == {older, newer}

    cli_main.main(["redraft-strays", "--dry-run"])
    assert stray_drafts() != []  # a dry run changes nothing

    cli_main.main(["redraft-strays"])

    assert stray_drafts() == []
    replaced = {
        row[0]
        for row in get_pool().execute(
            "SELECT replaces FROM contents WHERE replaces IS NOT NULL"
        )
    }
    assert replaced == {older, newer}  # each exact variant, not only the newest
    assert "redrafted 2, failed 0" in capsys.readouterr().out


# --- handle grammars (audit v2.0 D3) -----------------------------------------
@pytest.mark.parametrize(
    ("platform", "handle"),
    [
        ("bluesky", "@acme-labs.bsky.social"),  # domain labels allow "-"
        ("bluesky", "@news.acme-labs.org"),  # a custom domain handle
        ("farcaster", "@acme-labs"),  # fnames: lowercase, digits, "-"
        ("farcaster", "@acme.eth"),
        ("mastodon", "@acme_labs@social.acme-labs.org"),  # user@instance
        ("x", "@Acme_Labs1"),  # letters, digits, "_"
    ],
)
def test_each_platforms_handle_grammar_is_one_whole_mention(platform, handle):
    create_brand("acme", "Acme", None)
    set_brand_handle("acme", platform, handle)

    body = f"Thanks {handle}. More soon"

    assert [m.group(0) for m in MENTION.finditer(body)] == [handle]
    assert stray_mentions(body, platform) == []
    assert guard_mentions(body, platform) == (body, [])


def test_a_hyphenated_handle_is_rewritten_whole_on_another_platform():
    create_brand("acme", "Acme Labs", "#AcmeLabs")
    set_brand_handle("acme", "bluesky", "@acme-labs.bsky.social")

    body, _ = guard_mentions("Thanks @acme-labs.bsky.social!", "x")

    assert body == "Thanks #AcmeLabs!"


def test_a_trailing_dash_or_stop_is_not_part_of_the_handle():
    assert [m.group(0) for m in MENTION.finditer("ask @acme- or @acme.")] == [
        "@acme",
        "@acme",
    ]


# --- archived brands (audit v2.0 D9) -----------------------------------------
def test_an_archived_brand_has_no_official_handle():
    archive_brand("bariadao")

    assert Ledger().official("x") == set()
    assert stray_mentions("Hi @BariaDAO", "x") == ["@BariaDAO"]
    # Still recognised as the brand: its hashtag, never a plain stranger.
    assert guard_mentions("Hi @BariaDAO", "x")[0] == "Hi #BariaDAO"


def test_an_active_brand_wins_an_alias_an_archived_one_also_claims():
    create_brand("acme", "Acme", None)
    set_brand_handle("acme", "x", "@BariaDAO")
    archive_brand("bariadao")

    assert Ledger().brand_for("@BariaDAO") == "acme"
    assert guard_mentions("Hi @BariaDAO", "x")[0] == "Hi @BariaDAO"
