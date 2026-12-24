"""M41S3: what a draft says and the operator did not is found, in code."""

from __future__ import annotations

import pytest

from autonomedia import actions, reserve, review_steps
from autonomedia.ai import freellmapi
from autonomedia.content import drafts
from autonomedia.content.mentions import Ledger
from autonomedia.content.said import unsaid
from autonomedia.core.config import registry
from autonomedia.core.database import (
    OPERATOR_PROVIDER,
    add_note,
    create_brand,
    get_idea,
    save_content,
    set_brand_handle,
    store_idea,
)


def _new(draft: str, *said: str) -> list[str]:
    return unsaid(draft, said, ledger=Ledger())


@pytest.mark.parametrize(
    ("said", "draft"),
    [
        ("It took 1.000 days", "It took 1,000 days"),
        ("It took a thousand days", "It took 1000 days, 1k in short"),
        ("We lost 40% of them", "We lost 40 percent of them"),
        ("the last twenty five of them", "The last 25 of them"),
        ("It cost 3 million", "It cost 3M"),
        ("two hundred and more", "200 and more"),
        ("Müşterilerin yüzde kırkı ve kırk kişi", "%40, 40 kişi"),
        ("On beş bin kişi için", "15.000 kişi için"),
        ("bin beş yüz kişi ve ben", "1500 kişi"),
        ("On 24.12.2026", "24 December 2026"),
        ("We start at 17:00", "Be there at 17:00"),
        ("Do it well", "One thing: do it well"),  # an article, not a claim
        ("Do it, then rest", "1. Do it\n2. Rest"),  # a list, not a claim
        ("About web3", "Web3 and M41 are names, #Top10 is a tag"),
        ("See https://www.a.example/x/", "See https://a.example/x."),
        ("See https://grass.io/ref/1", "More on grass.io"),
        ("Bugün 3 kişi için", "Today it was for three of them"),
    ],
)
def test_the_same_thing_in_other_words_is_said(said, draft):
    assert _new(draft, said) == []


@pytest.mark.parametrize(
    ("said", "draft", "found"),
    [
        ("Many of them", "80% of them", ["80"]),
        ("We lost 25", "We lost 2.5", ["2.5"]),
        ("For the team", "For the team of twelve", ["twelve"]),
        ("two of the three", "It is five", ["five"]),
        ("two, three of the many", "The answer is 5", ["5"]),
        ("Birçok kişi için", "Üç yüz kişi için", ["Üç yüz"]),
        ("I said so", "10x better", ["10"]),
        ("I said so", "Read a.example.com/x now", ["a.example.com/x"]),
        ("At https://a.io/x", "At https://a.io/y", ["https://a.io/y"]),
        ("Why it matters", "It matters 3 times, 3 times", ["3"]),
    ],
)
def test_what_was_not_said_is_found_as_written(said, draft, found):
    assert _new(draft, said) == found


def test_a_brand_is_known_by_handle_tag_name_and_link():
    create_brand("grass", "Grass")
    create_brand("audius", "Audius", hashtag="#AudiusMusic")
    set_brand_handle("grass", "x", "@getgrass")
    for draft in ("Try @getgrass", "Try #Grass", "Try Grass today"):
        assert _new(draft, "Try {{brand:grass}}") == []
        assert _new(draft, "Try it: https://app.grass.io/r") == []
        assert _new(draft, "Try it") == [draft.split()[1]]
    assert _new("The grass is green", "Look outside") == []
    assert _new("On #AudiusMusic", "On a platform") == ["#AudiusMusic"]


# --- in review ------------------------------------------------------------------------
def _draft(body: str, *, note: bool = True, provider: str = "freellmapi"):
    source = add_note("A client waited too long")["id"] if note else None
    idea = store_idea("Waiting", "A client waited", ["mastodon"], source_note_id=source)
    row = save_content(idea, "mastodon", body, provider=provider, model="m")
    return row, get_idea(idea)


def _check(row, idea):
    found = {c["name"]: c for c in reserve.checks_for(row, idea)["checks"]}
    return found.get("said")


def test_a_draft_that_adds_a_number_needs_a_look():
    registry.save({"publishable_platforms": ["mastodon"]})
    row, idea = _draft("A client waited 3 weeks too long")
    check = _check(row, idea)
    assert (check["ok"], check["detail"]) == (False, "not in your words: 3")
    (step,) = review_steps.steps(idea["id"])
    (draft,) = step["drafts"]
    assert (draft["ok"], draft["unsaid"]) == (False, ["3"])
    decided = review_steps.decide(idea["id"], [row["id"]])
    assert decided["approved"] == [] and decided["skipped"][0]["failed"] == ["said"]
    decided = review_steps.decide(idea["id"], [row["id"]], anyway=[row["id"]])
    assert decided["approved"] == [row["id"]]


def test_only_the_models_words_for_a_note_are_compared():
    assert _check(*_draft("A client waited too long"))["ok"]
    assert _check(*_draft("It took 3 weeks", note=False)) is None
    assert _check(*_draft("It took 3 weeks", provider=OPERATOR_PROVIDER)) is None


def test_agents_never_get_the_note_from_review():
    registry.save({"publishable_platforms": ["mastodon"]})
    note = add_note("zebra-private words")["id"]
    idea = store_idea("Waiting", "Public", ["mastodon"], source_note_id=note)
    save_content(idea, "mastodon", "Public", provider="freellmapi", model="m")
    for name in ("review.steps", "review.list", "ideas.list"):
        assert "zebra" not in str(actions.run(name, {}, origin="agent"))


# --- how it is written ----------------------------------------------------------------
def test_the_prompt_names_the_language_and_the_writers_words():
    note = add_note("Müşteri çok bekledi")["id"]
    own = get_idea(store_idea("T", "C", ["x"], source_note_id=note, post_language="en"))
    voice = drafts.voice(own)
    assert voice == {"language": "en", "own_words": True}
    asked = freellmapi._prompt("x", "T", "C", **voice)
    assert asked.endswith("Write the post in English.")
    assert "writer's own words" in asked
    assert "Keep their wording" not in asked  # a model then leaves it untranslated
    assert "Keep their wording" in freellmapi._prompt("x", "T", "C", own_words=True)
    plain = freellmapi._prompt("x", "T", "C")
    assert "in the language of the notes" in plain
    assert "writer's own words" not in plain


def _replies(monkeypatch, *texts: str) -> list[str]:
    """A model that answers ``texts`` in order; returns what it was asked last."""
    left, asked = list(texts), []

    async def complete(client, *, messages, **_rest):
        asked.append(messages[-1]["content"])
        return left.pop(0), "m"

    monkeypatch.setenv("AUTONOMEDIA_LLM", "on")
    monkeypatch.setenv("FREELLMAPI_API_KEY", "test-key")
    monkeypatch.setenv("FREELLMAPI_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(freellmapi, "_client", lambda: None)
    monkeypatch.setattr(freellmapi, "_complete", complete)
    return asked


async def test_a_text_in_the_wrong_language_is_asked_for_again(monkeypatch):
    turkish = "Müşteri çok bekledi"
    asked = _replies(monkeypatch, turkish, "The client waited too long")
    made = await freellmapi.rewrite_for_platform("x", turkish, language="en")
    assert made.text == "The client waited too long"
    assert "not in English" in asked[1]


async def test_it_is_never_kept_in_the_wrong_language(monkeypatch):
    turkish = "Müşteri çok bekledi"
    _replies(monkeypatch, *[turkish] * 3)
    with pytest.raises(freellmapi.RewriteError, match="not in English"):
        await freellmapi.rewrite_for_platform("x", turkish, language="en")
