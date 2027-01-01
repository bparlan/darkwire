"""M45S1: what the operator sends to their own bot becomes a note.

* One owner, connected by a link that works once; nobody else is heard.
* Own words and other people's are kept apart; only own words become an idea.
* A message is kept once, whatever Telegram or ownwire repeats.
* No answer, log, event or error holds a word of a note, or the token.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from autonomedia import alerts, apis
from autonomedia.core import events
from autonomedia.core.config import registry
from autonomedia.core.database import (
    NoteRefused,
    create_article,
    drop_note,
    edit_note,
    get_pool,
    init_db,
    list_notes,
    set_runtime_flag,
    store_idea,
)
from autonomedia.questions import triggers
from autonomedia.telegram import bot, inbox, messages
from autonomedia.telegram.client import Bot
from autonomedia.web.app import app
from tests.fake_telegram import NAME, OWNER, TOKEN, FakeTelegram

CANARY = "zebra-canary"
LONG = f"{CANARY} " + "word " * 120
FRIEND = {"type": "user", "sender_user": {"id": 7, "first_name": "Ada"}, "date": 1000}


@pytest.fixture
def telegram(monkeypatch) -> FakeTelegram:
    init_db()
    fake = FakeTelegram()
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(
        apis,
        "http_client",
        lambda transport=None: httpx.AsyncClient(transport=fake.transport()),
    )
    return fake


@pytest.fixture
def connected(telegram) -> FakeTelegram:
    set_runtime_flag(bot.OWNER, json.dumps({"id": OWNER, "name": "Op"}))
    # What the bot brings up by itself has its own tests (test_telegram_desk.py).
    registry.save({"telegram_alerts": False, "telegram_questions": False})
    return telegram


class Talk:
    """A reader that keeps its state between rounds."""

    def __init__(self, fake: FakeTelegram) -> None:
        self.fake = fake
        self.reader: bot.Reader | None = None

    def turns(self, count: int = 2) -> list[float]:
        """The first round reads, the second finds nothing new and answers."""

        async def run() -> list[float]:
            async with httpx.AsyncClient(transport=self.fake.transport()) as client:
                reader = self.reader or bot.Reader(Bot(client, TOKEN))
                reader.bot = Bot(client, TOKEN)
                self.reader = reader
                return [await reader.turn() for _ in range(count)]

        return asyncio.run(run())

    def restart(self) -> None:
        self.reader = None


@pytest.fixture
def talk(connected) -> Talk:
    return Talk(connected)


def _notes(state: str = "open") -> list[dict]:
    return list_notes(state)["notes"]


def _only() -> dict:
    (note,) = _notes()
    return note


# --- connecting ---------------
def test_the_link_connects_whoever_opens_it_once(telegram):
    with TestClient(app) as client:
        before = client.get("/api/telegram").json()
        assert before == {"ready": True, "connected": None, "trouble": None}
        url = client.post("/api/telegram/connect").json()["url"]
    address, code = url.split("?start=")
    assert address == f"https://t.me/{NAME}"

    talk = Talk(telegram)
    telegram.send(f"/start {code}x", who=66)
    telegram.send("let me in", who=66)
    talk.turns()
    assert bot.owner() is None and not telegram.sent

    telegram.send(f"/start {code}")
    talk.turns()
    assert bot.owner() == {"id": OWNER, "name": "Op"}
    assert "Connected" in telegram.sent[-1]["text"]

    telegram.send(f"/start {code}", who=66)  # used up
    talk.turns()
    assert bot.owner()["id"] == OWNER
    assert {m["chat_id"] for m in telegram.sent} == {OWNER}


def test_an_old_link_does_not_work(telegram):
    old = datetime.now(UTC) - timedelta(seconds=1)
    set_runtime_flag(bot.CODE, json.dumps({"code": "abc", "until": old.isoformat()}))
    telegram.send("/start abc")
    Talk(telegram).turns()
    assert bot.owner() is None
    assert not telegram.calls  # nobody to listen to: Telegram is not even asked


def test_a_code_is_not_taken_in_a_group(telegram):
    code = bot.make_code()
    telegram.send(f"/start {code}", chat={"id": -5, "type": "group"})
    Talk(telegram).turns()
    assert bot.owner() is None


def test_strangers_and_groups_are_ignored(talk, connected):
    connected.send(CANARY, who=66)
    connected.send(CANARY, chat={"id": -5, "type": "group"})
    connected.send("mine")
    talk.turns()
    note = _only()
    assert note["text"] == "mine"
    connected.press(f"drop:{note['id']}", who=66)
    talk.turns()
    assert _only()["id"] == note["id"]


def test_disconnect_stops_listening(talk, connected):
    with TestClient(app) as client:
        assert client.post("/api/telegram/disconnect").json()["connected"] is None
    connected.send("too late")
    assert talk.turns(1) == [bot.IDLE_SECONDS]
    assert not _notes()


def test_without_a_token_or_after_moving_out_nothing_listens(connected, monkeypatch):
    registry.set_moved(True)
    assert Talk(connected).turns(1) == [bot.IDLE_SECONDS]
    with TestClient(app) as client:
        assert client.get("/api/telegram").json()["ready"] is False
        assert client.post("/api/telegram/connect").status_code == 409
    registry.set_moved(False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    asyncio.run(bot.run_bot(asyncio.Event()))
    assert not connected.calls


# --- whose words --------------
def test_a_typed_thought_is_the_operators(talk, connected):
    connected.send("  Why does vesting take so long?\n")
    talk.turns()
    note = _only()
    assert note["text"] == "  Why does vesting take so long?\n"
    assert (note["source"], note["theirs"], note["whose_open"]) == ("telegram", None, 0)
    assert connected.sent[-1]["text"].startswith("Kept: ")


def test_forwarded_words_are_kept_apart(talk, connected):
    connected.send(CANARY, forward_origin=FRIEND)
    talk.turns()
    note = _only()
    assert (note["text"], note["theirs"], note["theirs_by"]) == ("", CANARY, "Ada")
    with pytest.raises(NoteRefused, match="someone else's words"):
        store_idea("T", "C", ["mastodon"], source_note_id=note["id"])
    with pytest.raises(NoteRefused, match="someone else's words"):
        create_article({"title": "T"}, note_id=note["id"], agents_may_read=False)

    # An answer, to the message or to the bot's card, adds own words.
    connected.send("I disagree", reply_to_message={"message_id": 1})
    connected.send(
        "Strongly", reply_to_message={"message_id": connected.sent[-1]["message_id"]}
    )
    talk.turns()
    note = _only()
    assert (note["text"], note["theirs"]) == ("I disagree\n\nStrongly", CANARY)
    assert store_idea("T", "C", ["mastodon"], source_note_id=note["id"])


def test_forwarded_from_own_messages_is_own(talk, connected):
    me = {"type": "user", "sender_user": {"id": OWNER, "first_name": "Op"}, "date": 1}
    connected.send(LONG, forward_origin=me)
    talk.turns()
    assert (_only()["text"], _only()["theirs"]) == (LONG, None)


def test_a_channel_post_keeps_its_address(talk, connected):
    channel = {
        "type": "channel",
        "chat": {"id": -100, "title": "News", "username": "news"},
        "message_id": 12,
        "date": 1000,
    }
    connected.send("Big", forward_origin=channel)
    talk.turns()
    note = _only()
    assert (note["theirs_by"], note["theirs_link"]) == ("News", "https://t.me/news/12")


def test_a_long_text_asks_whose_it_is(talk, connected):
    connected.send(LONG)
    talk.turns()
    note = _only()
    assert note["whose_open"] == 1 and note["text"] == ""  # not usable by mistake
    labels = [
        b["text"]
        for row in connected.sent[-1]["reply_markup"]["inline_keyboard"]
        for b in row
    ]
    assert labels == ["Mine", "Someone else's", "Drop"]
    connected.press(f"mine:{note['id']}")
    talk.turns()
    note = _only()
    assert (note["text"], note["theirs"], note["whose_open"]) == (LONG, None, 0)
    connected.press(f"theirs:{note['id']}")
    talk.turns()
    assert (_only()["text"], _only()["theirs"]) == ("", LONG)


def test_the_page_can_say_whose_words_they_are(talk, connected):
    connected.send(CANARY, forward_origin=FRIEND)
    connected.send("My view", reply_to_message={"message_id": 1})
    talk.turns()
    url = f"/api/notes/{_only()['id']}/whose"
    with TestClient(app) as client:
        assert client.post(url, json={"whose": "nobody"}).status_code == 422
        note = client.post(url, json={"whose": "mine"}).json()
        assert note["text"] == f"{CANARY}\n\nMy view" and note["theirs_by"] is None
        client.post(f"/api/notes/{note['id']}/drop")
        assert client.post(url, json={"whose": "theirs"}).status_code == 409


def test_a_question_is_never_about_someone_elses_words():
    now = datetime.now(UTC)
    note = {
        "id": "n",
        "text": "",
        "theirs": "x",
        "question_id": None,
        "created_at": (now - timedelta(days=2)).isoformat(),
    }
    facts = {"now": now, "language": "en"}
    assert triggers.pick(triggers.Facts(**facts, notes=[note])) is None
    asked = triggers.pick(triggers.Facts(**facts, notes=[{**note, "text": "own"}]))
    assert asked is not None and asked.subject == (triggers.A_NOTE, "n")


# --- several messages, one text ------
def test_a_text_telegram_cut_becomes_one_note(talk, connected):
    first, second = "a" * 4000 + " and", "so on."
    connected.send(first, date=100)
    talk.turns(1)  # the rest may well come with the next look
    connected.send(second, date=101)
    talk.turns()
    assert _only()["theirs"] == f"{first} {second}"
    assert len(connected.sent) == 1


def test_a_cut_answer_stays_the_operators(talk, connected):
    connected.send(CANARY, forward_origin=FRIEND)
    connected.send("b" * 4000, date=100, reply_to_message={"message_id": 1})
    connected.send("rest", date=100)
    talk.turns()
    assert _only()["theirs"] == CANARY
    assert _only()["text"].endswith("rest")


def test_messages_forwarded_together_are_one_text(talk, connected):
    for number, minute in enumerate((0, 1, 9)):
        origin = {**FRIEND, "date": 1000 + minute * 60}
        connected.send(f"part {number}", date=100, forward_origin=origin)
    connected.send("other", date=100, forward_origin={**FRIEND, "type": "x"})
    talk.turns()
    assert [n["theirs"] for n in reversed(_notes())] == [
        "part 0\n\npart 1",
        "part 2",  # written much later
        "other",
    ]


def test_links_forwarded_together_stay_apart(talk, connected):
    for number in range(4):
        connected.send(f"https://ex.com/{number}", date=100, forward_origin=FRIEND)
    talk.turns()
    assert len(_notes()) == 4
    assert len(connected.sent) == 1 and "4 notes" in connected.sent[0]["text"]


def test_a_full_note_goes_on_in_a_new_one(talk, connected):
    for _ in range(3):
        connected.send("c" * 4000, date=100)
    talk.turns()
    assert [len(n["theirs"]) for n in _notes()] == [4000, 8001]
    assert any("full" in m["text"] for m in connected.sent)


# --- the bot asked, the next message answers -----------------------------------------
def test_after_a_question_the_next_message_is_the_answer(talk, connected):
    """0.58.1: the operator just wrote on, as anyone would, and got two notes."""
    connected.send("https://ex.com/a")
    talk.turns()
    assert "your next message joins" in connected.sent[-1]["text"]
    connected.send("Worth reading for its last page.")
    talk.turns()
    assert _only()["text"] == "https://ex.com/a\n\nWorth reading for its last page."
    assert connected.sent[-1]["text"] == "Added to the note with the link."

    connected.send("Something else")  # one question, one answer
    talk.turns()
    assert len(_notes()) == 2


def test_the_answer_can_be_kept_separate(talk, connected):
    connected.send(CANARY, forward_origin=FRIEND)
    talk.turns()
    connected.send("Buy milk")
    talk.turns()
    (row,) = connected.sent[-1]["reply_markup"]["inline_keyboard"]
    card_id = connected.sent[-1]["message_id"]
    for _ in range(2):  # pressed twice: the same
        connected.press(row[0]["callback_data"])
        talk.turns()
        milk, theirs = _notes()
        assert (milk["text"], milk["theirs"]) == ("Buy milk", None)
        assert (theirs["text"], theirs["theirs"]) == ("", CANARY)
    connected.send("and bread", reply_to_message={"message_id": card_id})
    talk.turns()
    assert _notes()[0]["text"] == "Buy milk\n\nand bread"


@pytest.mark.parametrize(
    "extra",
    [
        {"text": "https://ex.com/b"},
        {"text": "hello", "forward_origin": FRIEND},
        {"text": LONG},
        {"text": "much later", "date": 5_000_000_000},
    ],
)
def test_what_does_not_look_like_an_answer_is_a_note_of_its_own(talk, connected, extra):
    connected.send("https://ex.com/a")
    talk.turns()
    connected.send(**extra)
    talk.turns()
    assert len(_notes()) == 2


def test_two_questions_at_once_take_no_answer_for_granted(talk, connected):
    connected.send("https://ex.com/a")
    connected.send("https://ex.com/b")
    talk.turns()
    assert all("Reply to this message" in m["text"] for m in connected.sent)
    connected.send("Good one")
    talk.turns()
    assert len(_notes()) == 3


def test_an_answer_to_a_dropped_question_is_a_new_note(talk, connected):
    connected.send("https://ex.com/a")
    talk.turns()
    connected.press(f"drop:{_only()['id']}")
    talk.turns()
    connected.send("New thought")
    talk.turns()
    assert _only()["text"] == "New thought"


# --- once, and never lost ------
def test_a_message_delivered_twice_is_kept_once(talk, connected):
    connected.send("once")
    connected.send("more", reply_to_message={"message_id": 1})
    again = list(connected.updates)
    talk.turns()
    talk.restart()  # stopped before Telegram heard that these were handled
    connected.updates = again
    talk.turns()
    assert _only()["text"] == "once\n\nmore"
    assert len(connected.sent) == 1


def test_a_message_that_cannot_be_stored_is_tried_again(talk, connected, monkeypatch):
    real, failures = inbox.keep_message, iter([OSError("disk"), OSError("disk")])

    def flaky(message):
        if problem := next(failures, None):
            raise problem
        return real(message)

    monkeypatch.setattr(inbox, "keep_message", flaky)
    connected.send("first")
    connected.send("second")
    talk.turns(4)
    assert sorted(n["text"] for n in _notes()) == ["first", "second"]


def test_a_hopeless_message_does_not_block_the_rest(
    talk, connected, monkeypatch, caplog
):
    real = inbox.keep_message

    def picky(message):
        if CANARY in message.words:
            raise RuntimeError(message.words)
        return real(message)

    monkeypatch.setattr(inbox, "keep_message", picky)
    connected.send(CANARY)
    connected.send("fine")
    talk.turns(5)
    assert _only()["text"] == "fine"
    assert "could not be kept" in connected.sent[0]["text"]
    assert CANARY not in caplog.text


def test_when_an_answer_cannot_be_sent_the_note_is_kept(talk, connected):
    connected.send("kept anyway")
    talk.turns(1)
    connected.fail = httpx.Response(500, text="no")
    talk.turns(1)
    connected.fail = None
    talk.turns()
    assert _only()["text"] == "kept anyway"


# --- correcting, dropping ------
def test_an_edited_message_corrects_its_part(talk, connected):
    sent = connected.send("teh idea")
    connected.send("why", reply_to_message={"message_id": 1})
    talk.turns()
    connected.deliver("edited_message", {**sent, "text": "the idea"})
    talk.turns()
    assert _only()["text"] == "the idea\n\nwhy"

    edit_note(_only()["id"], "my own version")
    connected.deliver("edited_message", {**sent, "text": "again"})
    talk.turns()
    assert _only()["text"] == "my own version"
    assert "changed in ownwire" in connected.sent[-1]["text"]


def test_drop_and_bring_back(talk, connected):
    connected.send("hm")
    talk.turns()
    note = _only()
    connected.press(f"drop:{note['id']}")
    talk.turns()
    assert not _notes() and _notes("dropped")
    shown = [
        params for method, params in connected.calls if method == "editMessageText"
    ]
    assert shown[-1]["text"] == "Dropped."
    connected.press(f"restore:{note['id']}")
    talk.turns()
    assert _only()["id"] == note["id"]


def test_an_answer_to_a_dropped_note_becomes_a_new_one(talk, connected):
    connected.send("one")
    talk.turns()
    drop_note(_only()["id"])
    connected.send("two", reply_to_message={"message_id": 1})
    talk.turns()
    assert _only()["text"] == "two"
    assert any("new note" in m["text"] for m in connected.sent)


def test_a_note_deleted_for_good_takes_its_messages_along(talk, connected):
    connected.send(CANARY)
    talk.turns()
    note = _only()["id"]
    connected.press(f"drop:{note}")
    talk.turns()
    with TestClient(app) as client:
        assert client.delete(f"/api/notes/{note}").status_code == 204
    assert get_pool().execute("SELECT COUNT(*) FROM note_messages").fetchone()[0] == 0
    connected.press(f"restore:{note}")
    talk.turns()
    assert ("answerCallbackQuery", "This note is gone.") in [
        (method, params.get("text")) for method, params in connected.calls
    ]


# --- reading a message --------
def test_links_behind_words_are_written_out():
    text = "😀 read this and https://b.com"
    entities = [
        {"type": "text_link", "offset": 8, "length": 4, "url": "https://a.com/x"},
        {"type": "text_link", "offset": 17, "length": 13, "url": "https://b.com/"},
        {"type": "text_link", "offset": 3, "length": 4, "url": "tg://user?id=1"},
    ]
    assert messages.text_of({"text": text, "entities": entities}) == (
        "😀 read this (https://a.com/x) and https://b.com"
    )


def test_only_words_are_kept_and_the_bot_says_so(talk, connected):
    connected.send(photo=[{}], caption="On stage")
    connected.send(voice={})
    connected.send(sticker={})
    talk.turns()
    assert _only()["text"] == "On stage"
    said = " ".join(m["text"] for m in connected.sent)
    assert "only keep words" in said and "no words" in said


def test_a_command_is_no_note(talk, connected):
    connected.send("/help", entities=[{"type": "bot_command", "offset": 0}])
    talk.turns()
    assert not _notes() and "private note" in connected.sent[-1]["text"]


# --- what must never leak ------
def test_no_answer_event_or_log_holds_a_word(talk, connected, caplog):
    caplog.set_level(logging.DEBUG, logger="autonomedia")
    connected.send(CANARY)
    connected.send(LONG)
    connected.send(CANARY, forward_origin=FRIEND)
    connected.send(CANARY, reply_to_message={"message_id": 1})
    talk.turns()
    assert len(_notes()) == 3
    assert CANARY not in json.dumps([p for m, p in connected.calls if m != "getMe"])
    assert CANARY not in json.dumps(events.recent(100))
    assert CANARY not in caplog.text


@pytest.mark.parametrize(
    ("failure", "said", "wait"),
    [
        (httpx.ConnectError(f"https://api.telegram.org/bot{TOKEN}"), "did not", 5.0),
        (httpx.Response(401, json={"ok": False}), "does not know", 600.0),
        (httpx.Response(409, json={"ok": False}), "another program", 60.0),
        (
            httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 9}}),
            None,
            9.0,
        ),
        (httpx.Response(502, text="<html>"), "refused getUpdates", 5.0),
    ],
)
def test_trouble_is_remembered_without_the_token(
    talk, connected, caplog, failure, said, wait
):
    connected.fail = failure
    assert talk.turns(1) == [wait]
    trouble = bot.state()["trouble"]
    assert (said in trouble) if said else trouble is None
    assert TOKEN not in f"{trouble}{caplog.text}"
    connected.fail = None
    talk.turns(1)
    assert bot.state()["trouble"] is None


def test_an_alert_after_six_hours_without_an_answer(connected):
    since = datetime.now(UTC) - timedelta(hours=5)
    set_runtime_flag(
        bot.TROUBLE, json.dumps({"since": since.isoformat(), "text": "no answer"})
    )

    def rules(hours: int) -> list[str]:
        facts = alerts.gather(datetime.now(UTC) + timedelta(hours=hours))
        return [alert["rule"] for alert in alerts.evaluate(facts)]

    assert "telegram_silent" not in rules(0)
    assert "telegram_silent" in rules(2)


def test_the_token_is_not_shown_by_repr():
    assert TOKEN not in repr(Bot(None, TOKEN))  # type: ignore[arg-type]


def test_the_inbox_can_only_touch_notes():
    """INV-64: nothing here approves, publishes, or changes a setting.

    ``desk.py`` may decide on a draft as Review does, and on a question (INV-69).
    """
    allowed = {
        "autonomedia.telegram",
        "autonomedia.apis",
        "autonomedia.core",
        "autonomedia.core.config",
        "autonomedia.core.database",
        "autonomedia.core.timeutil",
        "autonomedia",
    }
    notes_only = {
        *("ANSWER", "CUT", "MINE", "NEXT", "THEIRS", "BadNote", "Message"),
        *("NoteRefused", "UnknownNote", "add_message", "correct_message"),
        *("drop_note", "get_note", "keep_message", "link_message"),
        *("note_of_message", "part_message", "restore_note", "set_whose"),
        *("delete_runtime_flag", "runtime_json", "set_runtime_flag"),
    }
    beside = {
        "autonomedia": {"review_steps"},
        "autonomedia.questions": {"job"},
        "autonomedia.rail": {"rail_payload"},
        "autonomedia.core.config": {"PLATFORM_META", "settings"},
        "autonomedia.core.database": {
            *("BadNote", "NoteRefused", "QuestionRefused", "UnknownQuestion"),
            *("get_content", "get_idea", "link_message", "remember_message"),
            *("reopen_question", "skip_question"),
            *("runtime_json", "update_runtime_json"),
        },
    }
    folder = Path(bot.__file__).parent
    for path in folder.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            if not node.module.startswith("autonomedia"):
                continue
            base = node.module
            if base.startswith("autonomedia.telegram"):
                continue
            names = {item.name for item in node.names}
            if path.name == "desk.py" and base in beside:
                assert names <= beside[base], names - beside[base]
                continue
            assert base in allowed, (path.name, base)
            if base == "autonomedia.core.database":
                assert names <= notes_only, (path.name, names - notes_only)
            if base == "autonomedia":
                assert names == {"apis"}
