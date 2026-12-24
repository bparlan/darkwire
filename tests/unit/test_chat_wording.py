"""Chat's proposal cards say in plain words what they change (v0.44.1)."""

from __future__ import annotations

import pytest

from autonomedia.actions import registry
from autonomedia.actions.registry import Permission
from autonomedia.chat import converse, wording
from autonomedia.core.database import (
    get_category,
    init_db,
    join_campaign,
    set_idea_media,
    store_idea,
    store_media,
    update_category,
)


@pytest.fixture(autouse=True)
def _db():
    init_db()


@pytest.fixture
def grass() -> str:
    return store_idea("Grass Ref", "Share your idle\nbandwidth. " * 9, ["mastodon"])


def test_one_change_to_one_idea_is_its_title(grass):
    says = wording.describe("ideas.change", {"idea_ids": [grass], "paused": True})

    assert says["title"] == "Pause: Grass Ref"
    assert says["lines"] == []
    (idea,) = says["ideas"]
    assert idea["name"] == "Grass Ref"
    assert idea["words"].startswith("Share your idle bandwidth.")
    assert idea["words"].endswith("…")


def test_several_changes_are_listed_and_twins_told_apart(grass):
    other = store_idea("Grass Ref", "Another angle.", ["mastodon"])
    says = wording.describe(
        "ideas.change",
        {
            "idea_ids": [grass, other],
            "paused": False,
            "every_days": 30,
            "add_platforms": ["x"],
            "remove_platforms": ["mastodon"],
        },
    )

    assert says["title"] == "Change 2 ideas"
    assert says["lines"] == [
        "Resume",
        "Repeat every 30 days",
        "Add X (Twitter)",
        "Remove Mastodon (approvals there are withdrawn)",
    ]
    assert says["ideas"][1] == {"name": "Grass Ref", "words": "Another angle."}


def test_an_invented_idea_is_named_as_missing():
    says = wording.describe("ideas.change", {"idea_ids": ["nope"], "archived": True})

    assert says["title"] == f"Archive: {wording.NOBODY}"
    assert says["ideas"] == [{"name": wording.NOBODY, "words": "nope"}]


def test_a_new_idea_shows_its_whole_text():
    text = "Long text. " * 60
    says = wording.describe(
        "ideas.create", {"topic": "Launch", "content": text, "platforms": ["bluesky"]}
    )

    assert says["title"] == "New idea: Launch"
    assert says["lines"] == ["Platforms: Bluesky", "Post once", f"Text: {text}"]


def test_a_campaign_is_named(grass):
    other = store_idea("Grass two", "Angle.", ["mastodon"])
    third = store_idea("Grass three", "Angle.", ["mastodon"])
    new = wording.describe(
        "campaigns.join", {"idea_ids": [grass, other], "name": "Grass"}
    )
    assert new["title"] == "Make one campaign: Grass"

    join_campaign([grass, other], "Grass")
    # The members' campaign wins over the name, as join_campaign does it.
    more = wording.describe(
        "campaigns.join", {"idea_ids": [third, grass], "name": "New name"}
    )
    assert more["title"] == "Put into the campaign Grass: 2 ideas"
    assert more["lines"] == ["The name “New name” is not used"]
    out = wording.describe("campaigns.leave", {"idea_ids": [other]})
    assert out["title"] == "Take out of its campaign: Grass two"
    assert out["lines"] == ["Campaign: Grass"]


def test_a_category_and_a_setting_show_new_and_now():
    update_category("RefLink", kind="recurring", cooldown_hours=240.0)
    says = wording.describe("categories.set", {"key": "RefLink", "every_days": 45})
    assert says["title"] == f"Change the category {get_category('RefLink')['label']}"
    assert says["lines"] == [
        "Repeat every 45 days (now: repeat every 10 days)",
        "0 ideas follow this category",
    ]
    # Days alone do not make a post-once category repeat.
    update_category("RefLink", kind="one_shot")
    says = wording.describe("categories.set", {"key": "RefLink", "every_days": 45})
    once = "Post once (45 days between repeats, unused) (now: post once)"
    assert says["lines"][0] == once

    says = wording.describe("settings.set", {"key": "show_progress", "value": "false"})
    assert says["title"] == "Change the setting Show progress, quests, streak and recap"
    assert says["lines"] == ["New: off", "Now: on"]

    says = wording.describe("settings.set", {"key": "show_progress", "value": "maybe"})
    assert says["lines"][0] == "New: maybe (not a valid value)"


def test_only_the_changed_platforms_of_a_setting_are_listed():
    says = wording.describe(
        "settings.set_hint", {"platform": "x", "note": "Short  words"}
    )
    assert says["title"] == "Change the rewrite note for X (Twitter)"
    assert says["lines"] == ["New: Short words", "Now: none"]

    says = wording.describe(
        "settings.set", {"key": "rewrite_hints", "value": '{"x": "Short"}'}
    )
    assert says["lines"] == ["X (Twitter): Short (now: none)"]


def test_a_share_says_which_texts_and_where():
    says = wording.describe("posts.share", {"name": "a-post", "question": "Why?"})
    assert says["title"] == "Share your site's post a-post"
    assert says["lines"] == [
        "With the site's description",
        "With this question: Why?",
        "Platforms: as for Own work",
    ]
    says = wording.describe(
        "posts.share", {"name": "a", "description": False, "platforms": ["x"]}
    )
    assert says["lines"] == ["Platforms: X (Twitter)"]


SAMPLE = {
    "str": "zebra",
    "int": 41,
    "float": 41.0,
    "bool": True,
    "list[str]": ["zebra"],
}
#: Shown in another form: checked by the tests above, or never proposed.
IN_OTHER_WORDS = {
    ("campaigns.join", "name"),
    ("ideas.create", "cooldown_hours"),
    ("media.attach", "data_base64"),
    ("media.set_alt", "media_id"),
    ("posts.share", "description"),
}


def _proposable() -> list[registry.Action]:
    granted = registry.ORIGINS[converse.ORIGIN] - {Permission.READ}
    return [
        action
        for name, action in sorted(registry.ACTIONS.items())
        if action.cls in granted and not name.startswith(converse.CARD_ACTIONS)
    ]


@pytest.mark.parametrize("action", _proposable(), ids=lambda a: a.name)
def test_no_input_is_hidden_from_the_card(action):
    """Leaving any one input out must change what the card says."""
    full = {param.name: SAMPLE[param.kind] for param in action.params}
    if "kind" in full:
        full["kind"] = "one_shot" if action.name != "ideas.create" else "recurring"
    shown = wording.describe(action.name, full)
    for param in action.params:
        if param.required or (action.name, param.name) in IN_OTHER_WORDS:
            continue
        without = {k: v for k, v in full.items() if k != param.name}
        assert wording.describe(action.name, without) != shown, param.name


def test_every_change_chat_can_propose_has_its_own_words():
    operators = {"media.draft_alt"}  # refused for chat; the plain listing is enough
    assert {a.name for a in _proposable()} - operators == set(wording.WORDINGS)


def test_an_older_card_still_reads():
    says = wording.describe("no.such", {"some_input": 3})
    assert says == {"title": "no.such", "lines": ["some input: 3"], "ideas": []}


def test_alt_text_names_the_idea_that_uses_the_image(grass):
    store_media("m1", "sha", "a.png", "image/png", 1, 1, 1)
    set_idea_media(grass, "m1")
    says = wording.describe("media.set_alt", {"media_id": "m1", "alt_text": "A map"})
    assert says["title"] == "Save the image's alt text: Grass Ref"
    assert says["lines"] == ["Text: A map"]
