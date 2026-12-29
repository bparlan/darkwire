"""The few Telegram Bot API calls the inbox needs.

The token is part of every address, so an address is never logged and never part
of an error: errors name the method only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from autonomedia.apis import ApiError, AuthError

API = "https://api.telegram.org"
#: How long Telegram holds a question for messages before it answers "none".
POLL_SECONDS = 25
ANSWER_SECONDS = 20.0
#: What the inbox asks for; everything else stays at Telegram.
UPDATES = ["message", "edited_message", "callback_query"]

_TOKEN = re.compile(r"\d+:[\w-]+", re.ASCII)


class AnotherReader(ApiError):
    """Telegram gives a bot's messages to one program only."""


class TooMany(ApiError):
    """Telegram asks to wait."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"Telegram asks to wait {seconds:.0f} s", 429)
        self.seconds = seconds


@dataclass(frozen=True)
class Bot:
    """One bot, through a client and its token."""

    client: httpx.AsyncClient
    token: str = field(repr=False)

    async def call(self, method: str, *, held: float = 0, **params: Any) -> Any:
        """Call one method and return its ``result``.

        ``held``: how many seconds Telegram may take on purpose.

        Raises:
            AuthError: Telegram does not know the token.
            AnotherReader: another program reads this bot's messages.
            TooMany: wait before the next call.
            ApiError: any other error, or no answer.
        """
        if not _TOKEN.fullmatch(self.token):
            raise AuthError("TELEGRAM_BOT_TOKEN does not look like a bot's token", 401)
        try:
            response = await self.client.post(
                f"{API}/bot{self.token}/{method}",
                json=params,
                timeout=held + ANSWER_SECONDS,
            )
        except httpx.HTTPError as exc:
            # Its text and its cause may hold the address.
            raise ApiError(
                f"Telegram did not answer {method} ({type(exc).__name__})", None
            ) from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if isinstance(answer, dict) and answer.get("ok") is True:
            return answer.get("result")
        status = response.status_code
        answer = answer if isinstance(answer, dict) else {}
        if status in (401, 404):  # 404: no bot has this token
            raise AuthError("Telegram does not know TELEGRAM_BOT_TOKEN", status)
        if status == 409:
            raise AnotherReader("another program reads this bot's messages", status)
        if status == 429:
            wait = (answer.get("parameters") or {}).get("retry_after")
            raise TooMany(float(wait or 5))
        said = str(answer.get("description") or "")[:200]
        raise ApiError(f"Telegram refused {method}: {said or status}", status)

    async def me(self) -> dict[str, Any]:
        """The bot itself; its ``username`` is what a link needs."""
        found: dict[str, Any] = await self.call("getMe")
        return found

    async def updates(self, after: int | None, seconds: int) -> list[dict[str, Any]]:
        """What came in since ``after``; waits up to ``seconds`` for something.

        Asking for what comes after an update tells Telegram it was handled.
        """
        params: dict[str, Any] = {"timeout": seconds, "allowed_updates": UPDATES}
        if after is not None:
            params["offset"] = after + 1
        found: list[dict[str, Any]] = await self.call(
            "getUpdates", held=seconds, **params
        )
        return found


__all__ = ["API", "POLL_SECONDS", "AnotherReader", "Bot", "TooMany"]
