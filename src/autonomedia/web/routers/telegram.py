"""Connect the operator's Telegram account to Notes (M45S1)."""

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException

from autonomedia.apis import ApiError
from autonomedia.telegram import bot

router = APIRouter(prefix="/telegram", tags=["telegram"])


@router.get("")
def telegram() -> dict[str, Any]:
    """Whether a bot is set up, who is connected, and what is wrong."""
    return bot.state()


@router.post("/connect")
async def connect() -> dict[str, Any]:
    """A link that connects whoever opens it: once, and for some minutes."""
    if not (await asyncio.to_thread(bot.state))["ready"]:
        raise HTTPException(409, "TELEGRAM_BOT_TOKEN is not set on this copy")
    try:
        url = await bot.connect_link()
    except ApiError as exc:
        raise HTTPException(502, str(exc)) from None
    return {"url": url, "minutes": bot.CODE_MINUTES}


@router.post("/disconnect")
def disconnect() -> dict[str, Any]:
    """Let the account go; the notes stay."""
    bot.disconnect()
    return bot.state()
