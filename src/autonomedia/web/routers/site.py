"""``/api/site``: the posts of the operator's website (M42S1)."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

from autonomedia import worker, writing
from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.site import job
from autonomedia.site import share as sharing
from autonomedia.site.text import PASSAGE_MAX_CHARS, QUESTION_MAX_CHARS

router = APIRouter(prefix="/site", tags=["site"])


class Refresh(BaseModel):
    """``accept_fewer``: use the list although it lost most of its posts."""

    accept_fewer: bool = False


@router.get("/posts")
def posts() -> dict[str, Any]:
    """The site's posts, whether each is an idea already, and the last read."""
    return job.overview()


@router.post("/refresh")
async def refresh(payload: Refresh) -> dict[str, Any]:
    """Read the site's list now; 502 with the reason when that failed."""
    try:
        return await job.read(accept_fewer=payload.accept_fewer)
    except job.ReadFailed as exc:
        raise HTTPException(502, str(exc)) from None


class Share(BaseModel):
    """The angles to share; each becomes an idea."""

    description: bool = True
    passage: str = Field(default="", max_length=PASSAGE_MAX_CHARS)
    question: str = Field(default="", max_length=QUESTION_MAX_CHARS)
    platforms: list[Annotated[str, Field(max_length=40)]] = Field(
        min_length=1, max_length=len(CONNECTABLE_PLATFORMS)
    )


@contextmanager
def _share_errors() -> Iterator[None]:
    try:
        yield
    except sharing.UnknownPost as exc:
        raise HTTPException(404, str(exc)) from None
    except sharing.ShareRefused as exc:
        raise HTTPException(409, str(exc)) from None
    except job.ReadFailed as exc:
        raise HTTPException(502, str(exc)) from None


@router.get("/posts/{name}/share")
async def offer(name: str) -> dict[str, Any]:
    """What can be shared of a post: passages, questions, platforms, tags."""
    with _share_errors():
        return await sharing.prepare(name)


@router.post("/posts/{name}/share", status_code=201)
async def share(name: str, payload: Share, tasks: BackgroundTasks) -> dict[str, Any]:
    """Make an idea per angle; the drafts are written in the background."""
    with _share_errors():
        made = await sharing.share(name, **payload.model_dump())
    if worker.running():
        worker.wake()
    else:
        for _ in made["ideas"]:
            tasks.add_task(worker.run_one, writing.JOB_KIND)
    return made
