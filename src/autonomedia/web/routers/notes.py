"""Notes: private thoughts that can become ideas (M41S1)."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from autonomedia.core.database import (
    BadNote,
    NoteRefused,
    UnknownNote,
    add_note,
    delete_note,
    drop_note,
    edit_note,
    get_note,
    list_notes,
    restore_note,
    set_whose,
)

router = APIRouter(prefix="/notes", tags=["notes"])


class NoteText(BaseModel):
    """A note's text, kept exactly as sent."""

    text: str


class Whose(BaseModel):
    """Whose words a note holds."""

    whose: Literal["mine", "theirs"]


@contextmanager
def note_errors(unknown: int = 404) -> Iterator[None]:
    """Answer a refused note with its reason."""
    try:
        yield
    except BadNote as exc:
        raise HTTPException(422, str(exc)) from None
    except NoteRefused as exc:
        raise HTTPException(409, str(exc)) from None
    except UnknownNote as exc:
        raise HTTPException(unknown, str(exc)) from None


@router.get("")
def notes(show: Literal["open", "used", "dropped"] = "open") -> dict[str, Any]:
    """The notes in one state, newest first, with how many each state has."""
    return list_notes(show)


@router.get("/{note_id}")
def note(note_id: str) -> dict[str, Any]:
    """One note, its state and the idea that uses it."""
    with note_errors():
        return get_note(note_id)


@router.post("", status_code=201)
def keep(payload: NoteText) -> dict[str, Any]:
    """Keep a note; no model reads it."""
    with note_errors():
        return add_note(payload.text)


@router.patch("/{note_id}")
def edit(note_id: str, payload: NoteText) -> dict[str, Any]:
    """Change an open note's text."""
    with note_errors():
        return edit_note(note_id, payload.text)


@router.post("/{note_id}/whose")
def whose(note_id: str, payload: Whose) -> dict[str, Any]:
    """Say whether an open note holds the operator's own words."""
    with note_errors():
        return set_whose(note_id, payload.whose)


@router.post("/{note_id}/drop")
def drop(note_id: str) -> dict[str, Any]:
    """Put an open note away."""
    with note_errors():
        return drop_note(note_id)


@router.post("/{note_id}/restore")
def restore(note_id: str) -> dict[str, Any]:
    """Open a dropped note again."""
    with note_errors():
        return restore_note(note_id)


@router.delete("/{note_id}", status_code=204)
def delete(note_id: str) -> None:
    """Delete a dropped note for good."""
    with note_errors():
        delete_note(note_id)
