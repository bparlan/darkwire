"""What the bot brings up by itself: the day's question, alerts, a text to approve.

Kept apart from ``inbox.py``, which can only touch notes. This file can answer,
skip and postpone a question, and decide on a draft the way Review does
(``review_steps.decide``): one text, exactly as it was shown, with undo. An idea's
platforms with the very same words are one message.
It publishes nothing and changes no setting (INV-64, INV-69).

Each part has its own setting; approving is off until the operator turns it on.
What was sent is remembered, so that a restart repeats nothing. Other people's
words are never sent, and no log holds a word of what was.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia import review_steps
from autonomedia.apis import ApiError
from autonomedia.core.config import PLATFORM_META, settings
from autonomedia.core.database import (
    BadNote,
    NoteRefused,
    QuestionRefused,
    UnknownQuestion,
    get_content,
    get_idea,
    link_message,
    remember_message,
    reopen_question,
    runtime_json,
    skip_question,
    update_runtime_json,
)
from autonomedia.core.timeutil import local_zone, parse_utc
from autonomedia.questions import job as questions
from autonomedia.telegram.client import Bot

logger = logging.getLogger("autonomedia.telegram")

STATE = "telegram_desk"
#: How often to look for something to say, and for alerts (they cost more).
LOOK_SECONDS = 45.0
ALERT_SECONDS = 300.0
#: Texts to approve come in waking hours; questions have their own hour.
DAY_FROM, DAY_TO = 8, 22
#: After /review the texts come one after the other for this long, at any hour.
ASKED_FOR = timedelta(hours=1)
#: The longest text worth reading here; Telegram's own limit is 4,096.
BODY_MAX = 3_500
QUOTE_MAX = 300
#: Buttons of this many texts stay usable, for an undo or a late answer.
CARDS_KEPT = 50
Q_SKIP, Q_LATER, Q_UNDO = "q-skip", "q-later", "q-undo"
D_YES, D_NO, D_LATER, D_UNDO = "d-yes", "d-no", "d-later", "d-undo"
ACTS = frozenset({Q_SKIP, Q_LATER, Q_UNDO, D_YES, D_NO, D_LATER, D_UNDO})
REMINDER = (
    "From now on I may show you your own notes and texts here. Telegram can read bot "
    "chats; Settings > Telegram turns each part off.\n\n"
)
AFTER_A_CALL = {
    "en": "What did they ask that others also wonder? Leave names out.",
    "tr": "Başkalarının da merak ettiği ne sordular? İsim yazma.",
}

#: What Telegram offers behind its menu button.
COMMANDS = (
    ("review", "Show the next text to approve"),
    ("call", "Keep what a call taught you"),
    ("help", "What this bot does"),
)

Keyboard = list[list[dict[str, str]]]


@dataclass
class Said:
    """One thing to send: its words, its buttons and what it is about."""

    text: str
    buttons: Keyboard
    kind: str
    key: str
    #: The drafts a text to approve stands for.
    ids: list[str] = field(default_factory=list)


def _button(text: str, act: str, key: str) -> dict[str, str]:
    return {"text": text, "callback_data": f"{act}:{key}"}


def _label(platform: str) -> str:
    return PLATFORM_META[platform].label if platform in PLATFORM_META else platform


def _quote(text: str) -> str:
    flat = " ".join(text.split())
    return f"“{flat[:QUOTE_MAX]}…”" if len(flat) > QUOTE_MAX else f"“{flat}”"


def _state() -> dict[str, Any]:
    return runtime_json(STATE)


def _remember(**changes: Any) -> None:
    update_runtime_json(
        STATE, lambda now: {k: v for k, v in {**now, **changes}.items() if v}
    )


def _remember_card(key: str, ids: list[str]) -> None:
    """Which drafts a message's buttons are about: a button holds one id only."""

    def add(now: dict[str, Any]) -> dict[str, Any]:
        cards = {**(now.get("cards") or {}), key: ids}
        return {**now, "cards": dict(list(cards.items())[-CARDS_KEPT:])}

    update_runtime_json(STATE, add)


# --- the question -------------------------------------------------------------------
def question_card(found: dict[str, Any]) -> tuple[str, Keyboard]:
    """The question with the operator's own words it is about."""
    parts = [found["text"]]
    if note := found["note"]:
        parts.append(_quote(note["text"]))
    if post := found["post"]:
        parts.append(f"{_label(post['platform'])}: {_quote(post['text'])}")
    if found["reply"]:
        parts.append("The answer it got is in ownwire, on Today.")
    parts.append("Reply to this message. Your answer becomes a private note.")
    buttons = [_button("Later", Q_LATER, found["id"])]
    buttons.append(_button("Skip", Q_SKIP, found["id"]))
    return "\n\n".join(parts), [buttons]


def _question(state: dict[str, Any]) -> Said | None:
    if not settings.telegram_questions:
        return None
    found = questions.current()
    if found is None or (state.get("question") or {}).get("id") == found["id"]:
        return None
    return Said(*question_card(found), "question", found["id"])


# --- a text to approve ----------------------------------------------------------------
@dataclass
class Card:
    """One text to decide on: the drafts of an idea that have the same words."""

    topic: str
    drafts: list[dict[str, Any]]

    @property
    def key(self) -> str:
        return str(self.drafts[0]["id"])

    @property
    def ids(self) -> list[str]:
        return [str(draft["id"]) for draft in self.drafts]

    def shown(self, *more: str) -> str:
        """The text as the chat shows it, word for word."""
        where = ", ".join(_label(draft["platform"]) for draft in self.drafts)
        parts = [f"{where} · {self.topic}", str(self.drafts[0]["body"]), *more]
        return "\n\n".join(part for part in parts if part)


def draft_card(card: Card, others: int = 0) -> tuple[str, Keyboard]:
    """A text, word for word, with the buttons to decide on it."""
    notes = []
    if any(draft.get("posted") for draft in card.drafts):
        notes.append("New words for a text that was posted before.")
    if others:
        notes.append(f"{others} more {'waits' if others == 1 else 'wait'}.")
    return card.shown(" ".join(notes)), [
        [_button("Approve", D_YES, card.key), _button("Drop", D_NO, card.key)],
        [_button("Later", D_LATER, card.key)],
    ]


def _readable(draft: dict[str, Any]) -> bool:
    """Whether a draft can be judged here: no failed check, no image, not too long."""
    return draft["ok"] and not draft["media"] and len(draft["body"]) <= BODY_MAX


def waiting() -> list[Card]:
    """The texts that can be decided here, in Review's order."""
    found: list[Card] = []
    for step in review_steps.steps():
        same: dict[str, Card] = {}
        for draft in filter(_readable, step["drafts"]):
            words = " ".join(str(draft["body"]).split())
            same.setdefault(words, Card(str(step["topic"]), [])).drafts.append(draft)
        found += same.values()
    return found


def _card_of(ids: list[str]) -> Card | None:
    """The card a message showed, from what is stored; ``None`` when it is gone."""
    rows = [row for key in ids if (row := get_content(key)) is not None]
    idea = get_idea(rows[0]["idea_id"]) if rows else None
    return Card(str(idea["topic"]), rows) if idea else None


def _may_ask(state: dict[str, Any], now: datetime) -> bool:
    """Whether a text may come now: by day, or because the operator asked for it."""
    asked_until = parse_utc(state.get("asked_until"))
    if asked_until is not None and now < asked_until:
        return True
    until = parse_utc(state.get("pause_until"))
    hour = now.astimezone(local_zone()).hour
    return DAY_FROM <= hour < DAY_TO and (until is None or now >= until)


def _draft(state: dict[str, Any], now: datetime) -> Said | None:
    if not settings.telegram_approvals or not _may_ask(state, now):
        return None
    found = waiting()
    shown = (state.get("draft") or {}).get("id")
    if not found or any(shown in card.ids for card in found):
        return None  # one at a time: the last one still waits for an answer
    card = found[0]
    return Said(*draft_card(card, len(found) - 1), "draft", card.key, card.ids)


def _tomorrow(now: datetime) -> str:
    day = now.astimezone(local_zone()) + timedelta(days=1)
    return day.replace(hour=DAY_FROM, minute=0, second=0).astimezone(UTC).isoformat()


# --- alerts ---------------------------------------------------------------------------
def _alerts(state: dict[str, Any]) -> tuple[list[Said], dict[str, str]]:
    """What went wrong since the last look, and all that is wrong now."""
    from autonomedia.rail import rail_payload  # local: it reads every page's facts

    if not settings.telegram_alerts:
        return [], {}
    known = state.get("alerts") or {}
    now = {
        card["key"]: card
        for card in rail_payload()["needs"]
        if card["level"] == "error" and card["key"] != "telegram_silent"
    }
    new = [
        Said(f"⚠️ {card['title']}.\n{card['detail']}", [], "alert", key)
        for key, card in now.items()
        if known.get(key) != card["title"]
    ]
    return new, {key: card["title"] for key, card in now.items()}


# --- the desk -------------------------------------------------------------------------
@dataclass
class Desk:
    """Says what is due, and takes the answers; for one owner's chat."""

    owner: int
    ref: Any  # a message number as its name in storage
    looked: float | None = None
    alerts_looked: float | None = None
    #: The question sent last and when, for an answer that is not a reply.
    asked: tuple[str, float] | None = None
    later: list[Said] = field(default_factory=list)
    menu: bool = False

    def again(self) -> None:
        """Look at once the next time."""
        self.looked = None

    async def look(self, bot: Bot) -> None:
        """Send what is due, if it is time to look."""
        clock = time.monotonic()
        if self.looked is not None and clock - self.looked < LOOK_SECONDS:
            return
        self.looked = clock
        if not self.menu:
            self.menu = True
            commands = [{"command": c, "description": d} for c, d in COMMANDS]
            with suppress(ApiError):  # a nicety: everything works without
                await bot.call("setMyCommands", commands=commands)
        try:
            due = await asyncio.to_thread(self._due, clock)
        except Exception as exc:  # noqa: BLE001 - the notes must go on coming in
            logger.error("telegram look failed", extra={"error": type(exc).__name__})
            return
        for said in due:
            await self._send(bot, said)

    def _due(self, clock: float) -> list[Said]:
        now, state = datetime.now(UTC), _state()
        found = []
        if self.alerts_looked is None or clock - self.alerts_looked >= ALERT_SECONDS:
            self.alerts_looked = clock
            new, standing = _alerts(state)
            found += new
            if standing != (state.get("alerts") or {}):
                _remember(alerts=standing)
        texts = [said for said in (_question(state), _draft(state, now)) if said]
        if texts and not state.get("told"):
            texts[0].text = REMINDER + texts[0].text
            _remember(told=True)
        return found + texts

    async def _send(self, bot: Bot, said: Said) -> None:
        try:
            sent = await bot.call(
                "sendMessage",
                chat_id=self.owner,
                text=said.text,
                link_preview_options={"is_disabled": True},
                reply_markup={"inline_keyboard": said.buttons},
            )
        except ApiError as exc:
            logger.warning("telegram message not sent", extra={"error": str(exc)})
            return
        if said.kind == "alert":
            return
        about = {"id": said.key, "message": int(sent["message_id"])}
        await asyncio.to_thread(_remember, **{said.kind: about})
        if said.ids:
            await asyncio.to_thread(_remember_card, said.key, said.ids)
        if said.kind == "question":
            self.asked = (said.key, time.time())

    # --- answers to a question ------------------------------------------------
    def question_for(
        self, answers: int | None, sent_at: int, within: float
    ) -> str | None:
        """The question a message answers: a reply to it, or the next words."""
        if answers is not None:
            shown = _state().get("question") or {}
            return str(shown["id"]) if shown.get("message") == answers else None
        if self.asked is None or abs(sent_at - self.asked[1]) > within:
            return None
        return self.asked[0]

    def answer(self, question_id: str, text: str, message_id: int) -> str | None:
        """Keep an answer; its note's id, or ``None`` when it is no answer any more."""
        try:
            kept = questions.answer(question_id, text, "telegram")
        except (QuestionRefused, UnknownQuestion, NoteRefused, BadNote):
            self.asked = None
            return None
        note_id = str(kept["note"]["id"])
        remember_message(self.ref(message_id), note_id, text)
        shown = _state().get("question") or {}
        if shown.get("id") == question_id:
            # A further reply to the question adds to the same note.
            link_message(self.ref(int(shown["message"])), note_id)
        self.asked = None
        undo = [[_button("Undo", Q_UNDO, question_id)]]
        self.later.append(Said("Kept as your answer.", undo, "kept", question_id))
        self.again()  # a short answer may bring one more question
        return note_id

    async def confirm(self, bot: Bot) -> None:
        """Say what was kept since the last time."""
        due, self.later = self.later, []
        for said in due:
            try:
                await bot.call(
                    "sendMessage",
                    chat_id=self.owner,
                    text=said.text,
                    disable_notification=True,
                    reply_markup={"inline_keyboard": said.buttons},
                )
            except ApiError as exc:
                logger.warning("telegram answer not sent", extra={"error": str(exc)})

    # --- buttons ----------------------------------------------------------------
    async def press(
        self, bot: Bot, act: str, key: str, pressed: dict[str, Any]
    ) -> None:
        """A button of this file: do it, and show what became of it."""
        said, text, buttons = await asyncio.to_thread(self._act, act, key)
        shown = (pressed.get("message") or {}).get("message_id")
        try:
            await bot.call(
                "answerCallbackQuery", callback_query_id=pressed.get("id"), text=said
            )
            if text and shown is not None:
                await bot.call(
                    "editMessageText",
                    chat_id=self.owner,
                    message_id=shown,
                    text=text,
                    link_preview_options={"is_disabled": True},
                    reply_markup={"inline_keyboard": buttons},
                )
        except ApiError as exc:  # it is done; only the picture of it is old
            logger.warning("telegram answer not sent", extra={"error": str(exc)})
        if act == D_UNDO and buttons and shown is not None:
            about = {"id": key, "message": int(shown)}
            await asyncio.to_thread(_remember, draft=about)
        self.again()

    def _act(self, act: str, key: str) -> tuple[str, str, Keyboard]:
        """Do it: a short word, the message's new text and its buttons."""
        if act in (Q_SKIP, Q_LATER, Q_UNDO):
            return self._on_question(act, key)
        if not settings.telegram_approvals:
            return "Approving here is turned off in ownwire.", "", []
        return self._on_draft(act, key)

    def _on_question(self, act: str, key: str) -> tuple[str, str, Keyboard]:
        self.asked = None
        undo = [[_button("Undo", Q_UNDO, key)]]
        try:
            if act == Q_SKIP:
                skip_question(key)
                return "", "Skipped.", undo
            if act == Q_LATER:
                questions.later(key)
                _remember(question=None)  # it comes back, so it is sent again
                return "", "I will ask again tomorrow.", []
            reopen_question(key)
        except (QuestionRefused, NoteRefused) as exc:
            return str(exc)[:190], "", []
        except UnknownQuestion:
            return "This question is gone.", "", []
        _remember(question=None)
        return "", "Taken back.", []

    def _on_draft(self, act: str, key: str) -> tuple[str, str, Keyboard]:
        ids: list[str] = (_state().get("cards") or {}).get(key) or []
        card = _card_of(ids) if ids else None
        if card is None:
            return "Look at this one in ownwire, please.", "", []
        undo = [[_button("Undo", D_UNDO, key)]]
        if act == D_LATER:
            _remember(
                pause_until=_tomorrow(datetime.now(UTC)), asked_until=None, draft=None
            )
            word = "Later: I will ask again tomorrow. /review asks now."
            return "", card.shown(word), []
        if act == D_UNDO:
            if review_steps.undo(ids)["returned"]:
                return "", *draft_card(card)
            return "Too late: it is posted or being posted.", "", []
        idea_id = card.drafts[0]["idea_id"]
        if act == D_YES:
            result = review_steps.decide(idea_id, ids)
        else:
            result = review_steps.decide(idea_id, [], ids)
        left_out = result["skipped"]
        if len(left_out) == len(ids):
            why = f"Not done: {left_out[0]['reason']}."
            return why[:190], card.shown(why), []
        word = "✓ Approved. It goes out at its time." if act == D_YES else "✗ Dropped."
        if left_out:
            names = ", ".join(_label(str(entry["platform"])) for entry in left_out)
            word = f"{word} Not for {names}: {left_out[0]['reason']}."
        return "", card.shown(word), undo

    # --- commands ---------------------------------------------------------------
    def command(self, name: str) -> str | None:
        """What to say to a command of this file; ``None`` for any other.

        Empty when the next look says it.
        """
        if name == "call":
            return AFTER_A_CALL.get(settings.question_language, AFTER_A_CALL["en"])
        if name != "review":
            return None
        if not settings.telegram_approvals:
            return "Turn on “Approve texts in Telegram” in ownwire, under Settings."
        until = (datetime.now(UTC) + ASKED_FOR).isoformat()
        _remember(pause_until=None, asked_until=until, draft=None)
        self.again()
        return "" if waiting() else "Nothing waits that can be decided here."


__all__ = ["ACTS", "STATE", "Card", "Desk", "draft_card", "question_card", "waiting"]
