"""Read one Telegram message: its words, and whose they are. No I/O."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

#: From here on a typed text may well be pasted: ask whose words it holds.
ASK_FROM_CHARS = 500
#: Telegram cuts a text at 4,096 characters, and its apps a little before.
CUT_FROM_CHARS = 3_500
CUT_MAX_SECONDS = 3
#: Forwarded in one go, written by one author within this time: one text.
FORWARD_GAP_SECONDS = 5 * 60


@dataclass(frozen=True)
class Incoming:
    """One message, read."""

    message_id: int
    sent_at: int
    text: str
    answers: int | None
    forwarded: bool
    author: str | None  # who wrote a forwarded message, for joining
    mine: bool
    by: str | None
    link: str | None
    written_at: int
    ask: bool


def _utf16(text: str) -> bytes:
    return text.encode("utf-16-le")


def text_of(message: dict[str, Any]) -> str:
    """The text or caption, with the addresses of links that hide behind words."""
    text = message.get("text")
    entities = message.get("entities")
    if text is None:
        text, entities = message.get("caption"), message.get("caption_entities")
    if not isinstance(text, str):
        return ""
    # Telegram counts in UTF-16 units, two bytes each.
    raw = _utf16(text)
    hidden = [
        item
        for item in entities or []
        if item.get("type") == "text_link"
        and urlsplit(str(item.get("url") or "")).scheme in ("http", "https")
    ]
    for item in sorted(hidden, key=lambda item: int(item["offset"]), reverse=True):
        start = int(item["offset"]) * 2
        end = start + int(item["length"]) * 2
        shown = raw[start:end].decode("utf-16-le", errors="ignore").strip()
        if item["url"].rstrip("/") != shown.rstrip("/"):
            raw = raw[:end] + _utf16(f" ({item['url']})") + raw[end:]
    return raw.decode("utf-16-le", errors="ignore")


def _name(person: dict[str, Any]) -> str:
    parts = (person.get("first_name"), person.get("last_name"))
    return " ".join(str(part) for part in parts if part) or "someone"


def _origin(
    origin: dict[str, Any], owner: int
) -> tuple[str, bool, str | None, str | None]:
    """Who wrote a forwarded message: ``(author, mine, name, link)``."""
    kind = origin.get("type")
    if kind == "user":
        person = origin.get("sender_user") or {}
        mine = person.get("id") == owner
        return f"user:{person.get('id')}", mine, None if mine else _name(person), None
    if kind == "hidden_user":
        name = str(origin.get("sender_user_name") or "someone")
        return f"hidden:{name}", False, name, None
    chat = origin.get("chat") or origin.get("sender_chat") or {}
    name = str(chat.get("title") or chat.get("username") or "a channel")
    link = None
    if chat.get("username") and origin.get("message_id"):
        link = f"https://t.me/{chat['username']}/{origin['message_id']}"
    return f"chat:{chat.get('id')}", False, name, link


def read(message: dict[str, Any], owner: int) -> Incoming:
    """What the inbox needs to know about one of the owner's messages."""
    text = text_of(message)
    sent_at = int(message.get("date") or 0)
    origin = message.get("forward_origin")
    typed = Incoming(
        message_id=int(message["message_id"]),
        sent_at=sent_at,
        text=text,
        answers=(message.get("reply_to_message") or {}).get("message_id"),
        forwarded=False,
        author=None,
        mine=True,
        by=None,
        link=None,
        written_at=sent_at,
        ask=False,
    )
    if not isinstance(origin, dict):
        ask = typed.answers is None and len(text) >= ASK_FROM_CHARS
        return replace(typed, ask=ask)
    author, mine, by, link = _origin(origin, owner)
    return replace(
        typed,
        answers=None,
        forwarded=True,
        author=author,
        mine=mine,
        by=by,
        link=link,
        written_at=int(origin.get("date") or sent_at),
    )


def was_cut(before: Incoming, after: Incoming) -> bool:
    """Whether ``after`` is the rest of a text Telegram cut in two."""
    return (
        len(before.text) >= CUT_FROM_CHARS
        and before.author == after.author
        and after.answers is None
        and 0 <= after.sent_at - before.sent_at <= CUT_MAX_SECONDS
        and abs(after.written_at - before.written_at) <= CUT_MAX_SECONDS
    )


def goes_on(before: Incoming, after: Incoming) -> bool:
    """Whether ``after`` was forwarded together with ``before``, by one author."""
    return (
        before.forwarded
        and after.forwarded
        and not (only_a_link(before.text) or only_a_link(after.text))
        and before.author == after.author
        and 0 <= after.sent_at - before.sent_at <= CUT_MAX_SECONDS
        and 0 <= after.written_at - before.written_at <= FORWARD_GAP_SECONDS
    )


def only_a_link(text: str) -> bool:
    """Whether a text is one web address and nothing else."""
    words = text.split()
    return len(words) == 1 and urlsplit(words[0]).scheme in ("http", "https")


__all__ = ["ASK_FROM_CHARS", "Incoming", "goes_on", "only_a_link", "read", "was_cut"]
