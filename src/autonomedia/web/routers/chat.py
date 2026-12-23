"""``/api/chat``: the chat panel (M30S1).

Plain ``def`` routes in FastAPI's threadpool: the conversation runs its own
event loop there (``asyncio.run``), so SQLite and the gateway never block the
app's loop. Confirming a proposal runs its action with origin ``chat``.
"""

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autonomedia.actions import ActionError
from autonomedia.chat import converse, wording
from autonomedia.observe import cards, store

router = APIRouter(prefix="/chat", tags=["chat"])

#: HTTP status per action error code.
HTTP_STATUS = {"invalid": 422, "not_found": 404, "refused": 403, "conflict": 409}


class Message(BaseModel):
    """One turn of the thread the browser keeps."""

    role: str = Field(max_length=20)
    content: str = Field(max_length=converse.MAX_MESSAGE_CHARS)


class Thread(BaseModel):
    """The conversation so far; the last message is the operator's question."""

    messages: list[Message] = Field(max_length=converse.MAX_MESSAGES)


def _error(exc: ActionError) -> HTTPException:
    return HTTPException(HTTP_STATUS[exc.code], detail=exc.as_dict())


@router.get("/status")
def chat_status() -> dict[str, Any]:
    """Whether the chat panel works (AI on and configured)."""
    return {"enabled": converse.enabled()}


@router.post("")
def ask(thread: Thread) -> dict[str, Any]:
    """Answer the last question from read actions; store proposals as cards."""
    try:
        return asyncio.run(converse.reply([m.model_dump() for m in thread.messages]))
    except converse.ChatOff as exc:
        raise HTTPException(503, detail=str(exc)) from None
    except converse.ChatError:
        raise HTTPException(
            502, detail="The model did not answer; try again."
        ) from None
    except ActionError as exc:
        raise _error(exc) from None


@router.get("/proposals")
def proposals() -> dict[str, Any]:
    """Open chat proposals, newest first, each with ``says``: it in plain words."""
    found = [wording.with_words(card) for card in store.list_cards(chat=True)]
    return {"proposals": found, "count": len(found)}


def _chat_card(card_id: int) -> None:
    card = store.get_card(card_id)
    if card is None or card["rule"] != "chat":
        raise HTTPException(404, detail=f"no chat proposal {card_id}")


@router.post("/proposals/{card_id}/confirm")
def confirm(card_id: int) -> dict[str, Any]:
    """Run the proposal's action as ``chat`` and close it."""
    _chat_card(card_id)
    try:
        return cards.accept(card_id)
    except ActionError as exc:
        raise _error(exc) from None


@router.post("/proposals/{card_id}/dismiss")
def dismiss(card_id: int) -> dict[str, Any]:
    """Close the proposal without running it."""
    _chat_card(card_id)
    try:
        return {"card": cards.dismiss(card_id)}
    except ActionError as exc:
        raise _error(exc) from None
