"""A pretend Telegram in memory (M45S1): no request leaves the machine."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

TOKEN = "4242:pretend-token_canary"
OWNER = 1001
NAME = "darkwire_test_bot"


class FakeTelegram:
    """One bot's messages: what the owner sends, and what the bot answers."""

    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []
        self.sent: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.next_id = 0
        self.fail: httpx.Response | Exception | None = None

    # --- what a person does ---------------------------------------------------
    def _id(self) -> int:
        self.next_id += 1
        return self.next_id

    def message(self, text: str | None = None, **extra: Any) -> dict[str, Any]:
        """A message as Telegram delivers it."""
        who = extra.pop("who", OWNER)
        body = {
            "message_id": self._id(),
            "date": extra.pop("date", int(time.time())),
            "chat": {"id": who, "type": "private"},
            "from": {"id": who, "first_name": "Op"},
            **extra,
        }
        return body if text is None else {**body, "text": text}

    def deliver(self, kind: str, body: dict[str, Any]) -> dict[str, Any]:
        """Queue one update."""
        self.updates.append({"update_id": 500 + self._id(), kind: body})
        return body

    def send(self, text: str | None = None, **extra: Any) -> dict[str, Any]:
        """The person sends a message."""
        return self.deliver("message", self.message(text, **extra))

    def press(self, data: str, who: int = OWNER) -> None:
        """The person presses a button under the bot's last answer."""
        self.deliver(
            "callback_query",
            {
                "id": str(self._id()),
                "from": {"id": who},
                "data": data,
                "message": {"message_id": self.sent[-1]["message_id"]},
            },
        )

    # --- what Telegram answers ------------------------------------------------
    def answer(self, request: httpx.Request) -> httpx.Response:
        """One API call."""
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail is not None:
            return self.fail
        assert request.url.host == "api.telegram.org"
        token, method = request.url.path.removeprefix("/bot").split("/")
        assert token == TOKEN
        params = json.loads(request.content)
        self.calls.append((method, params))
        result: Any = True
        if method == "getMe":
            result = {"id": 4242, "is_bot": True, "username": NAME}
        elif method == "getUpdates":
            after = params.get("offset", 0)
            self.updates = [u for u in self.updates if u["update_id"] >= after]
            result = list(self.updates)
        elif method == "sendMessage":
            result = {**params, "message_id": self._id()}
            self.sent.append(result)
        return httpx.Response(200, json={"ok": True, "result": result})

    def transport(self) -> httpx.MockTransport:
        """For an ``httpx.AsyncClient``."""
        return httpx.MockTransport(self.answer)
