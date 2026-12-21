"""Images (M32S1): attach to an idea, the stored file, alt text.

Plain ``def`` routes: each calls one action as the operator in FastAPI's
threadpool, so SQLite, Pillow and the gateway never run on the event loop.
A body larger than an upload can be is refused on its ``Content-Length``
before it is read (audit E1).
"""

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.core.database import get_media
from autonomedia.media.files import MAX_BASE64_CHARS, MAX_SOURCE_BYTES, stored_file
from autonomedia.media.limits import MB

#: Room for the JSON around the base64 text (keys, the file name).
BODY_OVERHEAD_BYTES = 64 * 1024
MAX_BODY_BYTES = MAX_BASE64_CHARS + BODY_OVERHEAD_BYTES
HTTP_TOO_LARGE = 413


def _too_large(request: Request) -> bool:
    raw = request.headers.get("content-length")
    if not raw:
        return False
    try:
        return int(raw) > MAX_BODY_BYTES
    except ValueError:
        return False


class CappedRoute(APIRoute):
    """A route that refuses an oversized body before FastAPI reads it."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def capped(request: Request) -> Response:
            if _too_large(request):
                error = ActionError(
                    "invalid",
                    f"the upload is larger than an image of "
                    f"{MAX_SOURCE_BYTES // MB} MB can be",
                )
                return JSONResponse(
                    {"detail": error.as_dict()}, status_code=HTTP_TOO_LARGE
                )
            return await handler(request)

        return capped


router = APIRouter(tags=["media"], route_class=CappedRoute)

#: HTTP status per action error code.
HTTP_STATUS = {"invalid": 422, "not_found": 404, "refused": 403, "conflict": 409}


class Upload(BaseModel):
    """One image file, base64-encoded by the dashboard."""

    filename: str = ""
    data_base64: str


class AltText(BaseModel):
    """Alt text the operator saves."""

    alt_text: str
    drafted_by_ai: bool = False


class Unapprove(BaseModel):
    """Drafts that still carry an image the idea dropped (audit A5)."""

    content_ids: list[str]


def _run(name: str, params: dict[str, Any]) -> Any:
    try:
        return actions.run(name, params, origin="operator")
    except ActionError as exc:
        raise HTTPException(HTTP_STATUS[exc.code], detail=exc.as_dict()) from None


@router.post("/ideas/{idea_id}/media")
def attach_media(idea_id: str, upload: Upload) -> Any:
    """Attach an image to the idea; drafts written from now on carry it."""
    return _run(
        "media.attach",
        {
            "idea_id": idea_id,
            "data_base64": upload.data_base64,
            "filename": upload.filename or None,
        },
    )


@router.delete("/ideas/{idea_id}/media")
def detach_media(idea_id: str) -> Any:
    """Remove the idea's image; lists approved drafts that still carry it."""
    return _run("media.detach", {"idea_id": idea_id})


@router.get("/ideas/{idea_id}/draft-images")
def draft_images(idea_id: str) -> Any:
    """Each draft's own image and approved alt text (audit A5)."""
    return _run("media.drafts", {"idea_id": idea_id})


@router.post("/media/{media_id}/unapprove")
def unapprove_drafts(media_id: str, body: Unapprove) -> Any:
    """Take approval from the listed drafts that still carry this image."""
    return _run(
        "media.unapprove", {"media_id": media_id, "content_ids": body.content_ids}
    )


@router.get("/media/{media_id}")
def show_media(media_id: str) -> Any:
    """One image's size, type and alt text, and whether AI alt text is on."""
    return _run("media.show", {"media_id": media_id})


@router.get("/media/{media_id}/file")
def media_file(media_id: str) -> FileResponse:
    """The stored (metadata-free) file, only from the media folder."""
    row = get_media(media_id)
    path = stored_file(row) if row else None
    if row is None or path is None:
        raise HTTPException(status_code=404, detail=f"no image file for {media_id}")
    return FileResponse(path, media_type=str(row["mime"]))


@router.put("/media/{media_id}/alt")
def set_alt(media_id: str, body: AltText) -> Any:
    """Save the image's alt text."""
    return _run(
        "media.set_alt",
        {
            "media_id": media_id,
            "alt_text": body.alt_text,
            "drafted_by_ai": body.drafted_by_ai,
        },
    )


@router.post("/media/{media_id}/alt/draft")
def draft_alt(media_id: str) -> Any:
    """Proposed alt text from the vision model; nothing is saved."""
    return _run("media.draft_alt", {"media_id": media_id})
