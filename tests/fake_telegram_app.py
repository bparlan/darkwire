"""The app with a pretend Telegram, for a browser (M45S1).

``uvicorn tests.fake_telegram_app:app`` reads messages from memory. A test sends
them through ``POST /fake/telegram``.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from typing import Any

import httpx

from autonomedia import apis
from autonomedia.core.database import init_db
from autonomedia.telegram import bot
from autonomedia.web.app import app
from tests.fake_telegram import TOKEN, FakeTelegram

if not os.environ.get("AUTONOMEDIA_DB_PATH"):
    raise SystemExit("set AUTONOMEDIA_DB_PATH: this writes notes into it")
os.environ["TELEGRAM_BOT_TOKEN"] = TOKEN
bot.IDLE_SECONDS = 0.1


class Patient(FakeTelegram):
    """Holds a question for messages a moment, as Telegram does."""

    def answer(self, request: httpx.Request) -> httpx.Response:
        time.sleep(0.1)
        return super().answer(request)


TELEGRAM = Patient()
apis.http_client = lambda transport=None: httpx.AsyncClient(  # type: ignore[assignment]
    transport=TELEGRAM.transport()
)


@app.post("/fake/telegram")
def send(message: dict[str, Any]) -> list[dict[str, Any]]:
    """The operator sends something; answers what the bot said so far."""
    if message:
        TELEGRAM.send(**message)
    return TELEGRAM.sent


def _read() -> None:
    init_db()
    asyncio.run(bot.run_bot(asyncio.Event()))


threading.Thread(target=_read, daemon=True).start()

__all__ = ["app"]
