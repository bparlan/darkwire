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
    clean_tags,
    delete_note,
    drop_note,
    edit_note,
    get_note,
    list_notes,
    restore_note,
    set_tags,
    set_whose,
)

router = APIRouter(prefix="/notes", tags=["notes"])


class NoteText(BaseModel):
    """A note's text, kept exactly as sent."""

    text: str


class NewNote(NoteText):
    """A new note, with the tags it starts with."""

    tags: list[str] = []


class NoteTags(BaseModel):
    """All the tags a note is to have."""

    tags: list[str]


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
def notes(
    show: Literal["open", "used", "dropped"] = "open", q: str = "", tag: str = ""
) -> dict[str, Any]:
    """The notes in one state, newest first; ``q`` searches them, ``tag`` filters."""
    return list_notes(show, q=q, tag=tag)


@router.get("/{note_id}")
def note(note_id: str) -> dict[str, Any]:
    """One note, its state and the idea that uses it."""
    with note_errors():
        return get_note(note_id)


@router.post("", status_code=201)
def keep(payload: NewNote) -> dict[str, Any]:
    """Keep a note; no model reads it. A refused tag keeps nothing."""
    with note_errors():
        tags = clean_tags(payload.tags)
        note = add_note(payload.text)
        return set_tags(note["id"], tags) if tags else note


@router.patch("/{note_id}")
def edit(note_id: str, payload: NoteText) -> dict[str, Any]:
    """Change an open note's text."""
    with note_errors():
        return edit_note(note_id, payload.text)


@router.put("/{note_id}/tags")
def tags(note_id: str, payload: NoteTags) -> dict[str, Any]:
    """Give a note these tags instead of the ones it has."""
    with note_errors():
        return set_tags(note_id, payload.tags)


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
