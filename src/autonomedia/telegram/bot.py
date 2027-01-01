"""Connect one Telegram account, and read what it sends for as long as we run.

ownwire asks Telegram for messages; nothing can call in. Whoever opens the link
the dashboard made, once and within ten minutes, is the owner.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia import apis
from autonomedia.apis import ApiError, AuthError
from autonomedia.core import events
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    delete_runtime_flag,
    runtime_json,
    set_runtime_flag,
)
from autonomedia.core.timeutil import parse_utc
from autonomedia.telegram.client import POLL_SECONDS, AnotherReader, Bot, TooMany
from autonomedia.telegram.inbox import HELP, Inbox

logger = logging.getLogger("autonomedia.telegram")

OWNER, CODE, TROUBLE = "telegram_owner", "telegram_code", "telegram_trouble"
CODE_MINUTES = 10
#: Nothing new for this long: the operator has finished sending, so answer.
SETTLE_SECONDS = 2
IDLE_SECONDS = 3.0
RETRY_SECONDS = (5.0, 15.0, 60.0)
REFUSED_SECONDS = 600.0
#: A message that cannot be stored is tried this often, then left out.
TRIES = 3


# --- who the owner is -------------------------------------------------------------
def owner() -> dict[str, Any] | None:
    """The connected account, ``{"id", "name"}``, or ``None``."""
    found = runtime_json(OWNER)
    return found if isinstance(found.get("id"), int) else None


def _open_code() -> str | None:
    found = runtime_json(CODE)
    until = parse_utc(found.get("until"))
    if until is None or datetime.now(UTC) >= until:
        return None
    return str(found["code"])


def make_code() -> str:
    """A new code that works once; an older one stops working."""
    code = secrets.token_urlsafe(24)
    until = datetime.now(UTC) + timedelta(minutes=CODE_MINUTES)
    set_runtime_flag(CODE, json.dumps({"code": code, "until": until.isoformat()}))
    return code


def disconnect() -> None:
    """Let the account go; its notes stay."""
    delete_runtime_flag(CODE)
    if delete_runtime_flag(OWNER):
        events.record("telegram.disconnected")


def _pair(message: dict[str, Any]) -> int | None:
    """Make the sender the owner if they bring the open code."""
    code = _open_code()
    writer, chat = message.get("from") or {}, message.get("chat") or {}
    said = str(message.get("text") or "")
    if (
        code is None
        or chat.get("type") != "private"
        or not isinstance(writer.get("id"), int)
        or chat.get("id") != writer["id"]
        or not hmac.compare_digest(said.encode(), f"/start {code}".encode())
    ):
        return None
    delete_runtime_flag(CODE)
    name = str(writer.get("first_name") or writer.get("username") or "connected")
    set_runtime_flag(OWNER, json.dumps({"id": writer["id"], "name": name}))
    events.record("telegram.connected")
    return int(writer["id"])


async def connect_link() -> str:
    """The link that connects whoever opens it; asks Telegram for the bot's name.

    Raises:
        ApiError: there is no token, or Telegram refused it or did not answer.
    """
    token = settings.telegram_bot_token
    if not token:
        raise ApiError("TELEGRAM_BOT_TOKEN is not set", None)
    async with apis.http_client() as client:
        name = (await Bot(client, token).me()).get("username")
    code = await asyncio.to_thread(make_code)
    return f"https://t.me/{name}?start={code}"


def state() -> dict[str, Any]:
    """What the Notes page shows about the connection."""
    found = owner()
    return {
        "ready": bool(settings.telegram_bot_token) and not registry.moved(),
        "connected": found["name"] if found else None,
        "trouble": runtime_json(TROUBLE).get("text"),
    }


# --- reading ------------------------------------------------------------------------
def _trouble(text: str | None) -> None:
    """Remember since when reading fails; ``None`` when it works again."""
    if text is None:
        if runtime_json(TROUBLE):
            delete_runtime_flag(TROUBLE)
        return
    known = runtime_json(TROUBLE)
    if known.get("text") != text:
        since = known.get("since") or datetime.now(UTC).isoformat()
        set_runtime_flag(TROUBLE, json.dumps({"since": since, "text": text}))


def _listening() -> tuple[int | None, bool]:
    """The owner's id, and whether somebody may connect now."""
    if registry.moved():
        return None, False
    found = owner()
    return (found["id"] if found else None), _open_code() is not None


class Reader:
    """Ask, handle, answer; one :meth:`turn` at a time."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.inbox: Inbox | None = None
        self.after: int | None = None
        self.failed = 0  # turns in a row
        self.tries = 0  # of the same update

    async def turn(self) -> float:
        """One round; returns how long to wait before the next."""
        who, open_code = await asyncio.to_thread(_listening)
        if who is None and not open_code:
            self.inbox = None
            return IDLE_SECONDS
        if who is not None:
            if self.inbox is None or self.inbox.owner != who:
                self.inbox = self._inbox(who)
            if self.inbox.quiet:  # first what the operator just sent
                await self.inbox.desk.look(self.bot)
        waits = self.inbox is not None and not self.inbox.quiet
        try:
            updates = await self.bot.updates(
                self.after, SETTLE_SECONDS if waits else POLL_SECONDS
            )
        except TooMany as exc:
            return exc.seconds
        except ApiError as exc:
            await asyncio.to_thread(_trouble, str(exc))
            if isinstance(exc, AuthError):
                return REFUSED_SECONDS
            self.failed += 1
            if isinstance(exc, AnotherReader):
                return RETRY_SECONDS[-1]
            return RETRY_SECONDS[min(self.failed, len(RETRY_SECONDS)) - 1]
        self.failed = 0
        await asyncio.to_thread(_trouble, None)
        for update in updates:
            if not await self._one(update):
                return RETRY_SECONDS[0]  # asked for again, from this one on
            self.after = int(update["update_id"])
        if self.inbox is not None and not updates and not self.inbox.quiet:
            await self.inbox.answer(self.bot)
        return 0.0

    async def _one(self, update: dict[str, Any]) -> bool:
        """Handle one update; ``False`` to try it again."""
        try:
            await self._handle(update)
        except Exception as exc:  # noqa: BLE001 - one message must not stop the rest
            # Its text could hold the operator's words: only the kind is logged.
            self.tries += 1
            logger.error(
                "telegram message not kept",
                extra={"error": type(exc).__name__, "tries": self.tries},
            )
            if self.tries < TRIES:
                return False
            if self.inbox is not None:
                self.inbox.remarks.append(
                    "One message could not be kept. Please send it again."
                )
        self.tries = 0
        return True

    async def _handle(self, update: dict[str, Any]) -> None:
        # Read again: a poll takes a while, and the account may be let go meanwhile.
        who, open_code = await asyncio.to_thread(_listening)
        message = update.get("message")
        if open_code and message:
            new = await asyncio.to_thread(_pair, message)
            if new is not None:
                self.inbox = self._inbox(new)
                self.inbox.remarks.append(f"Connected.\n\n{HELP}")
                return
        if who is None:
            return
        if self.inbox is None or self.inbox.owner != who:
            self.inbox = self._inbox(who)
        await self.inbox.handle(self.bot, update)

    def _inbox(self, who: int) -> Inbox:
        return Inbox(who, self.bot.token.partition(":")[0])


async def run_bot(stop: asyncio.Event) -> None:
    """Read messages until ``stop``; does nothing without a token."""
    token = settings.telegram_bot_token
    if not token:
        await asyncio.to_thread(_trouble, None)
        return
    async with apis.http_client() as client:
        reader = Reader(Bot(client, token))
        while not stop.is_set():
            try:
                wait = await reader.turn()
            except Exception as exc:  # noqa: BLE001 - never end the loop
                logger.error(
                    "telegram turn failed", extra={"error": type(exc).__name__}
                )
                wait = RETRY_SECONDS[-1]
            if wait:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), wait)


__all__ = [
    "OWNER",
    "TROUBLE",
    "Reader",
    "connect_link",
    "disconnect",
    "make_code",
    "owner",
    "run_bot",
    "state",
]
