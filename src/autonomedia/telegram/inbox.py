"""Turn the owner's messages into notes, and answer in a few words (M45S1).

This file can only keep, add to, correct, drop and restore a note, and say whose
words it holds. It never repeats a word of a note. Answers to the day's question,
and the buttons under a text to approve, go to ``desk.py``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from autonomedia.apis import ApiError
from autonomedia.core.database import (
    ANSWER,
    CUT,
    MINE,
    NEXT,
    THEIRS,
    BadNote,
    Message,
    NoteRefused,
    UnknownNote,
    add_message,
    correct_message,
    drop_note,
    get_note,
    keep_message,
    link_message,
    note_of_message,
    part_message,
    restore_note,
    set_whose,
)
from autonomedia.telegram.client import Bot
from autonomedia.telegram.desk import ACTS, Desk
from autonomedia.telegram.messages import (
    Incoming,
    goes_on,
    only_a_link,
    read,
    was_cut,
)

logger = logging.getLogger("autonomedia.telegram")

SOURCE = "telegram"
#: More notes than this at once get one answer together.
CARDS_MAX = 3
DROP, RESTORE, APART = "drop", "restore", "apart"
#: After the bot asked something, the next message this soon is the answer.
ANSWER_SECONDS = 10 * 60
HELP = (
    "Send or forward me a thought, a link or a long text. It becomes a private note "
    "in ownwire, and nothing is posted.\n\n"
    "• When I ask what you think, just write: your next message joins that note.\n"
    "• Reply to an earlier message to add to its note.\n"
    "• Edit a message to correct it.\n"
    "• Other people's words are kept apart; only your own can become a post.\n"
    "• /review shows the next text to approve, /call asks what a call taught you.\n\n"
    "Telegram can read bot chats, so send no passwords, keys or clients' secrets."
)
#: What a message can hold besides words.
_MEDIA = (
    "photo",
    "video",
    "voice",
    "audio",
    "document",
    "video_note",
    "animation",
)

Keyboard = list[list[dict[str, str]]]


def _button(text: str, act: str, note: dict[str, Any]) -> dict[str, str]:
    return {"text": text, "callback_data": f"{act}:{note['id']}"}


def asks(note: dict[str, Any]) -> bool:
    """Whether a note waits for the operator's view: a link, or others' words."""
    if note["state"] != "open" or note["whose_open"]:
        return False
    if note["theirs"] is not None:
        return not note["text"]
    return only_a_link(note["text"])


def card(note: dict[str, Any], *, next_joins: bool = False) -> tuple[str, Keyboard]:
    """What the bot says about a note, and its buttons; none of its words.

    ``next_joins``: the next message will be taken as the answer to it.
    """
    how = (
        "Just write it: your next message joins this note."
        if next_joins
        else "Reply to this message, and your words join the note."
    )
    drop = _button("Drop", DROP, note)
    mine = _button("Mine", MINE, note)
    theirs = _button("Someone else's", THEIRS, note)
    if note["state"] == "dropped":
        return "Dropped.", [[_button("Bring it back", RESTORE, note)]]
    if note["state"] == "used":
        return "This note is already used in ownwire.", []
    if note["whose_open"]:
        kept = f"Kept: {len(note['theirs']):,} characters. Whose words are these?"
        return kept, [[mine, theirs], [drop]]
    if note["theirs"] is not None:
        by = f" ({note['theirs_by']})" if note["theirs_by"] else ""
        kept = f"Kept as someone else's words{by}."
        if note["text"]:
            return f"{kept} Your own thoughts are with them.", [[mine, drop]]
        return (
            f"{kept} What do you think of it? {how} Only your own words can become a "
            "post.",
            [[mine, drop]],
        )
    if only_a_link(note["text"]):
        return (
            f"Kept the link. What do you think of it? {how}",
            [[drop]],
        )
    return f"Kept: {len(note['text']):,} characters.", [[theirs, drop]]


def joined_card(note: dict[str, Any], message_id: int) -> tuple[str, Keyboard]:
    """What the bot says when a message was taken as an answer; it can be undone."""
    about = "someone else's words" if note["theirs"] is not None else "the link"
    apart = {"text": "Keep it separate", "callback_data": f"{APART}:{message_id}"}
    return f"Added to the note with {about}.", [[apart]]


@dataclass
class Inbox:
    """The notes made of one owner's messages, and the answers still to give."""

    owner: int
    bot_id: str
    last: tuple[Incoming, str, bool] | None = None
    #: Notes to speak about; the number of a message taken as an answer, if any.
    waiting: dict[str, int | None] = field(default_factory=dict)
    #: The note the bot asked about last, and when.
    asked: tuple[str, float] | None = None
    remarks: list[str] = field(default_factory=list)
    desk: Desk = field(init=False)

    def __post_init__(self) -> None:
        self.desk = Desk(self.owner, self._ref)

    @property
    def quiet(self) -> bool:
        """Whether nothing waits for an answer."""
        return not (self.waiting or self.remarks or self.desk.later)

    def _ref(self, message_id: int) -> str:
        # A new bot counts its messages from the start again.
        return f"telegram:{self.bot_id}:{self.owner}:{message_id}"

    def _remark(self, text: str) -> None:
        if text not in self.remarks:
            self.remarks.append(text)

    async def handle(self, bot: Bot, update: dict[str, Any]) -> None:
        """One update; whatever is not from the owner's own chat is ignored."""
        if pressed := update.get("callback_query"):
            if (pressed.get("from") or {}).get("id") == self.owner:
                await self._press(bot, pressed)
            return
        edited = update.get("edited_message")
        message = edited or update.get("message") or {}
        if not is_from(message, self.owner):
            return
        if edited:
            await asyncio.to_thread(self._correct, message)
        elif _command(message):
            said = await asyncio.to_thread(self.desk.command, _command_name(message))
            if said != "":
                self._remark(HELP if said is None else said)
        else:
            await asyncio.to_thread(self._keep, message)

    # --- storage: runs in a worker thread -------------------------------------
    def _keep(self, message: dict[str, Any]) -> None:
        got = read(message, self.owner)
        media = any(kind in message for kind in _MEDIA)
        if media:
            self._remark("I can only keep words so far, not pictures, sound or files.")
        if not got.text.strip():
            if not media:
                self._remark("I found no words to keep in that.")
            return
        words = Message(
            ref=self._ref(got.message_id),
            words=got.text,
            source=SOURCE,
            theirs=not got.mine,
            by=got.by,
            link=got.link,
            ask=got.ask,
        )
        if self._answers_question(got):
            return
        joined = None
        note, answered = self._add(got, words)
        if note is None and self._is_answer(got):
            note = self._take_as_answer(words)
            answered, joined = note is not None, got.message_id
        if note is None:
            note, answered, joined = keep_message(words), False, None
        if note is not None:  # else: delivered twice
            self.last = (got, note["id"], answered)
            self.waiting[note["id"]] = joined or self.waiting.get(note["id"])
            self.asked = None

    def _answers_question(self, got: Incoming) -> bool:
        """Keep the message as the answer to the day's question, if it is one."""
        if got.forwarded or note_of_message(self._ref(got.message_id)) is not None:
            return False  # someone else's words, or delivered twice
        if got.answers is None and (self.asked or got.ask or only_a_link(got.text)):
            return False
        question = self.desk.question_for(got.answers, got.sent_at, ANSWER_SECONDS)
        if question is None:
            return False
        note_id = self.desk.answer(question, got.text, got.message_id)
        if note_id is None:
            return False
        self.last, self.asked = (got, note_id, True), None
        return True

    def _is_answer(self, got: Incoming) -> bool:
        """Whether a message answers what the bot just asked.

        Not a forwarded text, another link, or a text so long it may be pasted.
        """
        return (
            self.asked is not None
            and got.answers is None
            and not (got.forwarded or got.ask or only_a_link(got.text))
            and abs(got.sent_at - self.asked[1]) <= ANSWER_SECONDS
        )

    def _take_as_answer(self, words: Message) -> dict[str, Any] | None:
        assert self.asked is not None
        try:
            return add_message(self.asked[0], words, ANSWER)
        except (NoteRefused, BadNote, UnknownNote):
            return None  # it went its own way meanwhile: this is a new note

    def _add(self, got: Incoming, words: Message) -> tuple[dict[str, Any] | None, bool]:
        """Add to an earlier note; ``None`` when this is a note of its own."""
        note_id, how = None, ANSWER
        if got.answers is not None:
            note_id = note_of_message(self._ref(got.answers))
        elif self.last is not None:
            before, last_id, answered = self.last
            if was_cut(before, got):
                note_id, how = last_id, ANSWER if answered else CUT
            elif goes_on(before, got):
                note_id, how = last_id, NEXT
        if note_id is None:
            return None, False
        try:
            return add_message(note_id, words, how), how == ANSWER
        except NoteRefused as exc:
            self._remark(f"Kept as a new note, because {exc}.")
        except BadNote:
            self._remark("That note is full, so the rest is a new note.")
        return None, False

    def _correct(self, message: dict[str, Any]) -> None:
        got = read(message, self.owner)
        try:
            note = correct_message(self._ref(got.message_id), got.text)
        except (NoteRefused, BadNote) as exc:
            self._remark(f"I left the note as it was: {exc}.")
            return
        if note is not None:
            self._remark("Corrected in the note.")

    def _act(self, act: str, note_id: str) -> dict[str, Any]:
        if act == DROP:
            return drop_note(note_id)
        if act == APART:
            return part_message(self._ref(int(note_id) if note_id.isdigit() else 0))
        if act == RESTORE:
            return restore_note(note_id)
        if act in (MINE, THEIRS):
            return set_whose(note_id, act)
        return get_note(note_id)

    # --- talking back ---------------------------------------------------------
    async def _press(self, bot: Bot, pressed: dict[str, Any]) -> None:
        act, _, note_id = str(pressed.get("data") or "").partition(":")
        if act in ACTS:
            await self.desk.press(bot, act, note_id, pressed)
            return
        said = ""
        note = None
        try:
            note = await asyncio.to_thread(self._act, act, note_id)
        except (NoteRefused, BadNote) as exc:
            said = str(exc)[:190]
        except UnknownNote:
            said = "This note is gone."
        try:
            await bot.call(
                "answerCallbackQuery", callback_query_id=pressed.get("id"), text=said
            )
            shown = (pressed.get("message") or {}).get("message_id")
            if note is not None and shown is not None:
                # A message kept apart: an answer to the bot belongs to its new note.
                await asyncio.to_thread(link_message, self._ref(shown), note["id"])
                text, buttons = card(note)
                await bot.call(
                    "editMessageText",
                    chat_id=self.owner,
                    message_id=shown,
                    text=text,
                    reply_markup={"inline_keyboard": buttons},
                )
        except ApiError as exc:  # the note is right; only the picture of it is old
            logger.warning("telegram answer not sent", extra={"error": str(exc)})

    async def _say(
        self, bot: Bot, text: str, buttons: Keyboard | None = None
    ) -> int | None:
        try:
            sent = await bot.call(
                "sendMessage",
                chat_id=self.owner,
                text=text,
                disable_notification=True,
                reply_markup={"inline_keyboard": buttons or []},
            )
        except ApiError as exc:  # the notes are kept; only the answer is lost
            logger.warning("telegram answer not sent", extra={"error": str(exc)})
            return None
        return int(sent["message_id"])

    async def answer(self, bot: Bot) -> None:
        """Say what became of everything since the last answer."""
        notes, remarks = dict(self.waiting), list(self.remarks)
        self.waiting.clear()
        self.remarks.clear()
        for remark in remarks:
            await self._say(bot, remark)
        await self.desk.confirm(bot)
        if len(notes) > CARDS_MAX:
            await self._say(
                bot,
                f"Kept {len(notes)} notes. They wait in ownwire under Library, Notes. "
                "Answer one of your messages to add your thoughts to it.",
            )
            return
        for note_id, joined in notes.items():
            try:
                note = await asyncio.to_thread(get_note, note_id)
            except UnknownNote:
                continue
            alone = len(notes) == 1 and asks(note)
            if joined is not None and note["state"] == "open":
                sent = await self._say(bot, *joined_card(note, joined))
            else:
                sent = await self._say(bot, *card(note, next_joins=alone))
            if sent is not None:
                if alone:
                    self.asked = (note_id, time.time())
                await asyncio.to_thread(link_message, self._ref(sent), note_id)


def is_from(message: dict[str, Any], owner: int) -> bool:
    """Whether a message is this person's, in their own chat with the bot."""
    chat = message.get("chat") or {}
    writer = message.get("from") or {}
    return (
        chat.get("type") == "private"
        and chat.get("id") == owner
        and writer.get("id") == owner
    )


def _command(message: dict[str, Any]) -> bool:
    return "forward_origin" not in message and any(
        item.get("type") == "bot_command" and item.get("offset") == 0
        for item in message.get("entities") or []
    )


def _command_name(message: dict[str, Any]) -> str:
    """``review`` of ``/review`` or ``/review@the_bot``."""
    first = str(message.get("text") or "").split(maxsplit=1)[:1]
    return first[0].lstrip("/").partition("@")[0].lower() if first else ""


__all__ = ["CARDS_MAX", "HELP", "Inbox", "card", "is_from"]
