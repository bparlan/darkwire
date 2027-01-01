"""M45S4, M45S5: the day's question, alerts and approving in the operator's chat.

* Each part has its own setting; approving is off until the operator turns it on.
* One text at a time, word for word; the button decides on exactly that text.
* Other people's words never go into the chat, and nothing of a text into a log.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.core.config import registry
from autonomedia.core.database import (
    add_note,
    ask_question,
    get_content,
    get_question,
    list_notes,
    save_content,
    set_runtime_flag,
    store_idea,
)
from autonomedia.telegram import bot, desk
from autonomedia.web.app import app
from tests.fake_telegram import OWNER, FakeTelegram
from tests.unit.test_telegram import Talk, telegram  # noqa: F401

CANARY = "zebra-canary"
LINK = "https://start.example.com/page"


@pytest.fixture
def chat(telegram: FakeTelegram, monkeypatch) -> FakeTelegram:  # noqa: F811
    set_runtime_flag(bot.OWNER, json.dumps({"id": OWNER, "name": "Op"}))
    registry.save({"telegram_alerts": False, "publishable_platforms": ["mastodon"]})
    monkeypatch.setattr(desk, "LOOK_SECONDS", 0.0)
    monkeypatch.setattr(desk, "DAY_FROM", 0)
    monkeypatch.setattr(desk, "DAY_TO", 24)
    return telegram


@pytest.fixture
def talk(chat) -> Talk:
    return Talk(chat)


def question(text: str = "What changed?") -> str:
    row = ask_question("opinion", "opinion", text, text, "en", datetime.now(UTC))
    return str(row["id"])


def draft(body: str = f"Words {CANARY}.", topic: str = "Topic") -> str:
    idea_id = store_idea(topic, "Base.", ["mastodon"])
    return str(save_content(idea_id, "mastodon", body)["id"])


def texts(chat: FakeTelegram) -> list[str]:
    return [str(sent["text"]) for sent in chat.sent]


def edited(chat: FakeTelegram) -> dict:
    return [given for name, given in chat.calls if name == "editMessageText"][-1]


def command(chat: FakeTelegram, text: str) -> None:
    entity = {"type": "bot_command", "offset": 0, "length": len(text)}
    chat.send(text, entities=[entity])


def reply(chat: FakeTelegram, text: str) -> dict:
    """An answer to the bot's first message."""
    return chat.send(text, reply_to_message={"message_id": chat.sent[0]["message_id"]})


def approving() -> None:
    registry.save({"telegram_approvals": True, "telegram_questions": False})


# --- the question -----------------------------------------------------------------
def test_the_question_is_sent_once_and_a_reply_answers_it(talk, chat):
    asked = question()
    talk.turns(3)
    talk.restart()
    talk.turns(2)
    (said,) = texts(chat)
    assert "What changed?" in said and "Telegram can read bot chats" in said

    reply(chat, "A long enough answer, for example 3.")
    talk.turns(2)
    assert get_question(asked)["status"] == "answered"
    note = list_notes()["notes"][0]
    assert note["text"].startswith("A long enough") and note["source"] == "telegram"
    assert "Kept as your answer." in texts(chat)

    chat.press(f"q-undo:{asked}")
    talk.turns(1)
    assert edited(chat)["text"] == "Taken back."
    assert get_question(asked)["status"] == "open" and list_notes()["notes"] == []


def test_the_next_words_are_the_answer_but_not_a_link_or_a_forward(talk, chat):
    asked = question()
    talk.turns(1)
    chat.send("https://example.com/a")
    friend = {"type": "user", "sender_user": {"id": 7, "first_name": "Ada"}, "date": 1}
    chat.send("Their words", forward_origin=friend)
    talk.turns(2)
    assert get_question(asked)["status"] == "open"
    talk.restart()  # long ago: what comes now is a thought of its own
    chat.send("Just a thought")
    talk.turns(2)
    assert get_question(asked)["status"] == "open"


def test_plain_words_right_after_the_question_answer_it(talk, chat):
    asked = question()
    talk.turns(1)
    chat.send("That everyone is busy, for example me.")
    talk.turns(2)
    assert get_question(asked)["status"] == "answered"


def test_an_answer_delivered_twice_is_kept_once_and_can_be_corrected(talk, chat):
    question()
    talk.turns(1)
    answer = reply(chat, "First words here")
    again = list(chat.updates)
    talk.turns(2)
    talk.restart()
    chat.updates = again
    talk.turns(2)
    assert len(list_notes()["notes"]) == 1
    chat.deliver("edited_message", {**answer, "text": "Better words here"})
    talk.turns(2)
    assert list_notes()["notes"][0]["text"] == "Better words here"


def test_skip_later_and_the_switch(talk, chat):
    first = question()
    talk.turns(1)
    chat.press(f"q-later:{first}")
    talk.turns(2)
    assert "tomorrow" in edited(chat)["text"] and len(chat.sent) == 1
    TestClient(app).post(f"/api/questions/{first}/reopen")
    talk.turns(1)
    assert len(chat.sent) == 2  # it came back
    chat.press(f"q-skip:{first}")
    talk.turns(1)
    assert get_question(first)["status"] == "skipped"

    registry.save({"telegram_questions": False})
    question("Another?")
    talk.turns(2)
    assert len(chat.sent) == 2


def test_other_peoples_words_stay_out_of_the_chat():
    found = {
        "id": "q",
        "text": "What would you say back?",
        "note": None,
        "post": {"platform": "x", "text": "My post", "url": None},
        "reply": {"author": "ada", "author_name": "Ada", "text": CANARY, "url": None},
    }
    said, _ = desk.question_card(found)
    assert "My post" in said and CANARY not in said and "Ada" not in said


# --- approving --------------------------------------------------------------------
def test_nothing_is_offered_or_approved_until_it_is_turned_on(talk, chat):
    key = draft()
    talk.turns(2)
    assert chat.sent == []
    chat.send("hi")
    talk.turns(2)
    chat.press(f"d-yes:{key}")  # made up, or from before it was turned off
    talk.turns(1)
    assert get_content(key)["approved_at"] is None
    asked = {"key": "telegram_approvals", "value": "true"}
    with pytest.raises(ActionError):
        actions.run("settings.set", asked, origin="agent")


def test_one_text_at_a_time_word_for_word_with_undo(talk, chat):
    approving()
    one, two = draft(f"Words {CANARY} {LINK}."), draft("The second.", "Other")
    talk.turns(3)
    (said,) = texts(chat)
    shown, waits = (one, two) if CANARY in said else (two, one)
    assert get_content(shown)["body"] in said and "1 more waits." in said

    chat.press(f"d-yes:{shown}")
    talk.turns(1)
    assert get_content(shown)["approved_at"] and "Approved" in edited(chat)["text"]
    assert get_content(waits)["approved_at"] is None
    chat.press(f"d-undo:{shown}")
    talk.turns(1)
    assert get_content(shown)["approved_at"] is None
    buttons = edited(chat)["reply_markup"]["inline_keyboard"]
    assert buttons[0][0]["callback_data"] == f"d-yes:{shown}"

    chat.press(f"d-no:{shown}")
    talk.turns(2)
    assert get_content(shown)["rejected_at"]
    assert get_content(waits)["body"] in texts(chat)[-1]  # the next one


def test_the_same_words_for_several_platforms_are_one_message(talk, chat):
    approving()
    registry.save({"publishable_platforms": ["mastodon", "bluesky", "linkedin"]})
    idea_id = store_idea("Topic", "Base.", ["mastodon", "bluesky", "linkedin"])
    same = [
        str(save_content(idea_id, name, f"Same words.{gap}{LINK}")["id"])
        for name, gap in (("mastodon", " "), ("bluesky", "\n\n"))
    ]
    own = str(save_content(idea_id, "linkedin", "Other words.")["id"])
    talk.turns(3)
    (said,) = texts(chat)
    assert (
        "Mastodon, Bluesky · Topic\n\nSame words." in said and "1 more waits." in said
    )
    yes = chat.sent[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    chat.press(yes)
    talk.turns(2)
    assert all(get_content(key)["approved_at"] for key in same)
    assert get_content(own)["approved_at"] is None and "LinkedIn" in texts(chat)[-1]
    chat.press(yes.replace("d-yes", "d-undo"))
    talk.turns(1)
    assert not any(get_content(key)["approved_at"] for key in same)


def test_a_button_nobody_was_shown_does_nothing(talk, chat):
    approving()
    registry.save({"publishable_platforms": ["mastodon"]})
    talk.turns(1)
    key = draft("Stops in the middle of the...")  # not offered here
    chat.send("hi")
    talk.turns(2)
    chat.press(f"d-yes:{key}")
    talk.turns(1)
    assert get_content(key)["approved_at"] is None


def test_a_text_changed_meanwhile_is_not_approved_by_an_old_button(talk, chat):
    approving()
    key = draft()
    talk.turns(1)
    idea_id = get_content(key)["idea_id"]
    newer = save_content(idea_id, "mastodon", "Edited.", replaces=key)["id"]
    chat.press(f"d-yes:{key}")
    talk.turns(1)
    assert "Not done" in edited(chat)["text"]
    assert get_content(key)["approved_at"] is None
    assert get_content(newer)["approved_at"] is None


def test_what_cannot_be_judged_here_is_left_to_review(talk, chat):
    approving()
    draft("Stops in the middle of the...")
    talk.turns(2)
    assert chat.sent == []
    command(chat, "/review")
    talk.turns(2)
    assert texts(chat) == ["Nothing waits that can be decided here."]


def test_later_waits_until_tomorrow_and_review_asks_now(talk, chat):
    approving()
    key = draft()
    talk.turns(1)
    chat.press(f"d-later:{key}")
    talk.turns(3)
    assert len(chat.sent) == 1 and get_content(key)["approved_at"] is None
    command(chat, "/review")
    talk.turns(2)
    assert len(chat.sent) == 2


def test_no_text_to_approve_comes_at_night(chat, monkeypatch):
    monkeypatch.setattr(desk, "DAY_FROM", 8)
    monkeypatch.setattr(desk, "DAY_TO", 22)
    registry.save({"timezone": "UTC"})
    day = datetime(2027, 1, 4, tzinfo=UTC)
    assert not desk._may_ask({}, day + timedelta(hours=7))
    assert desk._may_ask({}, day + timedelta(hours=8))
    assert not desk._may_ask({}, day + timedelta(hours=22))


def test_review_answers_at_night_too_and_goes_on(talk, chat, monkeypatch):
    approving()
    monkeypatch.setattr(desk, "DAY_TO", 0)  # no hour is waking time
    one, two = draft("The first."), draft("The second.", "Other")
    talk.turns(2)
    assert chat.sent == []
    command(chat, "/review")
    talk.turns(2)
    assert len(chat.sent) == 1
    shown = one if "The first." in texts(chat)[0] else two
    chat.press(f"d-yes:{shown}")
    talk.turns(2)
    assert len(chat.sent) == 2  # the next one, without asking again
    chat.press(f"d-later:{two if shown == one else one}")
    talk.turns(2)
    assert len(chat.sent) == 2


def test_a_stranger_presses_in_vain(talk, chat):
    approving()
    key = draft()
    talk.turns(1)
    chat.press(f"d-yes:{key}", who=7)
    talk.turns(1)
    assert get_content(key)["approved_at"] is None


# --- alerts, commands, logs -------------------------------------------------------
def test_an_alert_is_sent_once_and_again_when_it_returns(talk, chat, monkeypatch):
    registry.save({"telegram_alerts": True, "telegram_questions": False})
    monkeypatch.setattr(desk, "ALERT_SECONDS", 0.0)
    card = {"key": "failed", "level": "error", "title": "1 post failed", "detail": "x"}
    cards = [card]
    monkeypatch.setattr("autonomedia.rail.rail_payload", lambda: {"needs": [*cards]})
    talk.turns(3)
    assert len(chat.sent) == 1 and "1 post failed" in texts(chat)[0]
    cards.clear()
    talk.turns(1)
    cards.append(card)
    talk.turns(2)
    assert len(chat.sent) == 2
    card["level"] = "warning"
    talk.turns(2)
    assert len(chat.sent) == 2


def test_after_a_call_it_asks_and_the_answer_is_a_note(talk, chat):
    registry.save({"question_language": "tr", "telegram_questions": False})
    command(chat, "/call")
    talk.turns(2)
    assert "İsim yazma" in texts(chat)[0]
    chat.send("They asked about prices")
    talk.turns(2)
    assert list_notes()["notes"][0]["text"] == "They asked about prices"


def test_a_failing_look_stops_no_note_and_logs_no_word(talk, chat, monkeypatch, caplog):
    def broken(*_):
        raise RuntimeError(CANARY)

    monkeypatch.setattr(desk.questions, "current", broken)
    caplog.set_level(logging.DEBUG)
    add_note("before")
    chat.send("after")
    talk.turns(2)
    assert len(list_notes()["notes"]) == 2
    assert CANARY not in caplog.text and "telegram look failed" in caplog.text
