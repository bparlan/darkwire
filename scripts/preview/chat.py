"""The pretend Telegram, seen from the phone: both sides of the chat."""

from __future__ import annotations

import json
from typing import Any

import httpx

from tests.fake_telegram import OWNER, FakeTelegram

ADA = {"type": "user", "sender_user": {"id": 7, "first_name": "Ada"}}


class Chat(FakeTelegram):
    """Keeps what was said, for the page that shows it."""

    def __init__(self) -> None:
        super().__init__()
        self.log: list[dict[str, Any]] = []

    def say(
        self, text: str, *, forwarded: bool = False, reply_to: int | None = None
    ) -> None:
        """The person sends something."""
        extra: dict[str, Any] = {}
        if forwarded:
            extra["forward_origin"] = {**ADA, "date": 1_700_000_000}
        elif reply_to is not None:
            extra["reply_to_message"] = {"message_id": reply_to}
        sent = self.send(text, **extra)
        by = "Ada, forwarded by you" if forwarded else "You"
        self.log.append({"id": sent["message_id"], "by": by, "text": text})

    def tap(self, message_id: int, data: str) -> None:
        """The person presses a button."""
        self.deliver(
            "callback_query",
            {
                "id": "tap",
                "from": {"id": OWNER},
                "data": data,
                "message": {"message_id": message_id},
            },
        )

    def answer(self, request: httpx.Request) -> httpx.Response:
        """One API call; what the bot says is remembered."""
        answer = super().answer(request)
        method = request.url.path.rsplit("/", 1)[-1]
        if method not in ("sendMessage", "editMessageText"):
            return answer
        given = json.loads(request.content)
        said = {
            "by": "Bot",
            "text": given["text"],
            "buttons": [
                button
                for row in given["reply_markup"]["inline_keyboard"]
                for button in row
            ],
        }
        if method == "sendMessage":
            self.log.append({"id": answer.json()["result"]["message_id"], **said})
        for line in self.log:
            if method == "editMessageText" and line["id"] == given["message_id"]:
                line.update(said)
        return answer


__all__ = ["Chat"]
