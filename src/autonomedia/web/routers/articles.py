"""``/api/articles``: texts for the operator's website (M43).

Everything stays on this computer until the operator presses *Publish* on an
article they approved (M43S3); no route here asks a model.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from pydantic import BaseModel, Field

from autonomedia import worker
from autonomedia.articles import approval, file, publish, write
from autonomedia.articles.fields import BODY_MAX_CHARS, BadArticle
from autonomedia.core import database
from autonomedia.web.routers.notes import note_errors

router = APIRouter(prefix="/articles", tags=["articles"])

#: The text and room for the header.
FILE_MAX_CHARS = BODY_MAX_CHARS + 10_000


class ArticleFields(BaseModel):
    """Any of an article's fields; the ones left out stay as they are."""

    title: str | None = None
    name: str | None = None
    description: str | None = None
    lang: str | None = None
    section: str | None = None
    series: str | None = None
    translation_of: str | None = None
    image: str | None = None
    categories: list[str] | None = None
    tags: list[str] | None = None
    body: str | None = None


class NewArticle(ArticleFields):
    """``source_note_id``: start with that note's words instead."""

    source_note_id: str | None = Field(default=None, max_length=100)


class SavedArticle(ArticleFields):
    """``version``: the one the change was made to."""

    version: int


class ArticleUpload(BaseModel):
    """A Markdown file; with ``article_id`` it is that article's next version."""

    filename: str = Field(max_length=255)
    text: str = Field(max_length=FILE_MAX_CHARS)
    article_id: str | None = Field(default=None, max_length=100)
    version: int | None = None


class Approval(BaseModel):
    """``version``: the one the operator read."""

    version: int


class ForAgents(BaseModel):
    """Whether agents may read and edit the article."""

    allowed: bool


@contextmanager
def _errors() -> Iterator[None]:
    try:
        with note_errors():
            yield
    except BadArticle as exc:
        raise HTTPException(422, str(exc)) from None
    except database.UnknownArticle as exc:
        raise HTTPException(404, str(exc)) from None
    except (
        database.ArticleRefused,
        database.ArticleChanged,
        publish.NotPublishable,
    ) as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("")
def articles(archived: bool = False) -> dict[str, Any]:
    """The articles without their text, and what the site already uses."""
    posts = [post for post in database.list_site_posts() if post["gone_at"] is None]
    return {
        "articles": database.list_articles(archived=archived),
        "archived": database.count_archived_articles(),
        "sections": sorted({post["section"] for post in posts if post["section"]}),
        "series": sorted({post["series"] for post in posts if post["series"]}),
        "categories": sorted({name for post in posts for name in post["categories"]}),
    }


@router.post("", status_code=201)
def create(payload: NewArticle) -> dict[str, Any]:
    """Start an article, or make one from an open note."""
    with _errors():
        if payload.source_note_id is not None:
            return write.from_note(payload.source_note_id)
        return write.create(payload.model_dump(exclude_none=True))


@router.post("/import", status_code=201)
def import_file(payload: ArticleUpload) -> dict[str, Any]:
    """Read a Markdown file; ``not_kept`` names the header fields left out."""
    with _errors():
        if payload.article_id is None:
            article, not_kept = write.import_file(payload.text, payload.filename)
        elif payload.version is None:
            raise HTTPException(422, "say which version the file replaces")
        else:
            article, not_kept = write.read_back(
                payload.article_id, payload.text, payload.filename, payload.version
            )
    return {"article": article, "not_kept": not_kept}


@router.get("/{article_id}")
def article(article_id: str) -> dict[str, Any]:
    """The article as it is now."""
    with _errors():
        return database.get_article(article_id)


@router.put("/{article_id}")
def save(article_id: str, payload: SavedArticle) -> dict[str, Any]:
    """Save the next version; 409 when another one was saved meanwhile."""
    fields = payload.model_dump(exclude_none=True, exclude={"version"})
    with _errors():
        return write.save(article_id, fields, payload.version)


@router.delete("/{article_id}", status_code=204)
def delete(article_id: str) -> None:
    """Delete an archived article for good."""
    with _errors():
        approval.delete(article_id)


@router.get("/{article_id}/versions")
def versions(article_id: str) -> dict[str, Any]:
    """Every saved version, newest first, without its text."""
    with _errors():
        return {"versions": database.article_versions(article_id)}


@router.get("/{article_id}/versions/{number}")
def version(article_id: str, number: int) -> dict[str, Any]:
    """One saved version with its text."""
    with _errors():
        return database.article_version(article_id, number)


@router.get("/{article_id}/file")
def export(article_id: str) -> Response:
    """The article as a Markdown file with the site's header."""
    with _errors():
        found = database.get_article(article_id)
    name = file.file_name(found)
    return Response(
        file.write(found),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/{article_id}/check")
def check(article_id: str) -> dict[str, Any]:
    """What the saved text still needs, what to look at, and what stops publishing."""
    with _errors():
        return {**approval.report(article_id), "held": publish.held()}


@router.post("/{article_id}/approve")
def approve(article_id: str, payload: Approval) -> dict[str, Any]:
    """Approve one version; 409 when it is not the newest or something is missing."""
    with _errors():
        return approval.approve(article_id, payload.version)


@router.post("/{article_id}/unapprove")
def unapprove(article_id: str) -> dict[str, Any]:
    """Take the approval back."""
    with _errors():
        return database.unapprove_article(article_id)


@router.post("/{article_id}/rehearse")
def rehearse(article_id: str) -> dict[str, Any]:
    """Write the approved article's file on this machine; nothing is sent."""
    with _errors():
        return approval.rehearse(article_id)


def _go_on(tasks: BackgroundTasks) -> None:
    if worker.running():
        worker.wake()
    else:
        tasks.add_task(worker.run_one, publish.JOB_KIND)


@router.get("/{article_id}/post")
def post(article_id: str) -> dict[str, Any]:
    """How far the article is on its way to the website."""
    return {"post": database.get_article_post(article_id)}


@router.post("/{article_id}/publish", status_code=202)
def start(article_id: str, payload: Approval, tasks: BackgroundTasks) -> dict[str, Any]:
    """Put the approved version on its way; 409 when something stops it."""
    with _errors():
        started = publish.start(article_id, payload.version)
    _go_on(tasks)
    return {"post": started}


@router.post("/{article_id}/look-again", status_code=202)
def look_again(article_id: str, tasks: BackgroundTasks) -> dict[str, Any]:
    """Go on with an article that stopped on its way."""
    with _errors():
        resumed = publish.look_again(article_id)
    _go_on(tasks)
    return {"post": resumed}


@router.post("/{article_id}/stop")
async def stop(article_id: str) -> dict[str, Any]:
    """Give it up before the merge: close the pull request, drop the branch."""
    with _errors():
        return {"post": await publish.stop(article_id)}


@router.post("/{article_id}/take-back")
async def take_back(article_id: str) -> dict[str, Any]:
    """Open a pull request that removes the published post; you merge it."""
    with _errors():
        return {"post": await publish.take_back(article_id)}


@router.post("/{article_id}/archive")
def archive(article_id: str) -> dict[str, Any]:
    """Put an article away."""
    with _errors():
        return database.archive_article(article_id)


@router.post("/{article_id}/restore")
def restore(article_id: str) -> dict[str, Any]:
    """Take an article back from the archive."""
    with _errors():
        return database.restore_article(article_id)


@router.post("/{article_id}/agents")
def for_agents(article_id: str, payload: ForAgents) -> dict[str, Any]:
    """Say whether agents may read and edit this article."""
    with _errors():
        return database.open_to_agents(article_id, payload.allowed)
