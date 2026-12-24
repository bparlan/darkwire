"""``/api/questions``: the day's question and what the operator does with it (M41S2).

Plain ``def`` routes: SQLite work runs in FastAPI's threadpool.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, HTTPException

from autonomedia.core.database import (
    QuestionRefused,
    UnknownQuestion,
    reopen_question,
    skip_question,
)
from autonomedia.questions import job
from autonomedia.web.routers.notes import NoteText, note_errors

router = APIRouter(prefix="/questions", tags=["questions"])


@contextmanager
def _question_errors() -> Iterator[None]:
    try:
        yield
    except QuestionRefused as exc:
        raise HTTPException(409, str(exc)) from None
    except UnknownQuestion as exc:
        raise HTTPException(404, str(exc)) from None


@router.get("/current")
def current() -> dict[str, Any]:
    """The question to show, or ``null``."""
    return {"question": job.current()}


@router.post("/{question_id}/answer", status_code=201)
def answer(question_id: str, payload: NoteText) -> dict[str, Any]:
    """Keep the answer as a note, and ask one more question when it is short."""
    with _question_errors(), note_errors():
        return job.answer(question_id, payload.text)


@router.post("/{question_id}/skip")
def skip(question_id: str) -> dict[str, Any]:
    """Close the question without an answer."""
    with _question_errors():
        return skip_question(question_id)


@router.post("/{question_id}/later")
def later(question_id: str) -> dict[str, Any]:
    """Hide the question until asking starts again."""
    with _question_errors():
        return job.later(question_id)


@router.post("/{question_id}/reopen")
def reopen(question_id: str) -> dict[str, Any]:
    """Take back an answer, a skip or a *later*."""
    with _question_errors(), note_errors():
        return reopen_question(question_id)
