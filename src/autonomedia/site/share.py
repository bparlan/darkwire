"""Share a post of the website: one to three ideas, each another angle (M42S2).

The texts are the operator's own: the description, a passage of the post, a
question. The drafts are written like any new idea's and wait for review.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Sequence
from typing import Any

import httpx

from autonomedia import writing
from autonomedia.content.language import LANGUAGES
from autonomedia.content.said import link_address
from autonomedia.core import events
from autonomedia.core.config import CONNECTABLE_PLATFORMS, settings
from autonomedia.core.database import (
    archive_idea,
    get_category,
    get_ideas_by_status,
    join_campaign,
    store_idea,
)
from autonomedia.core.idea_kind import HASHTAG_MAX_CHARS, IDEA_TOPIC_MAX_CHARS
from autonomedia.research import fetch
from autonomedia.site import job, text

logger = logging.getLogger("autonomedia.site")

#: Whose platforms a share starts with.
OWN_WORK = "SelfPromotion"
TAGS_MAX = 3


class ShareRefused(ValueError):
    """The post cannot be shared this way; nothing was stored."""


class UnknownPost(LookupError):
    """The site has no such post."""


def _post(name: str) -> dict[str, Any]:
    """A post that may be shared.

    Raises:
        UnknownPost: it is not on the list.
        ShareRefused: it left the site, or is not meant for sharing.
    """
    post = next((row for row in job.overview()["posts"] if row["name"] == name), None)
    if post is None:
        raise UnknownPost(f"no post {name!r} on the site")
    if post["gone_at"] is not None:
        raise ShareRefused("this post is no longer on the site")
    if not post["shareable"]:
        raise ShareRefused("the site marks this post as not for sharing")
    return dict(post)


def hashtags(tags: Sequence[str], lang: str) -> list[str]:
    """The first tags as hashtags: ``media literacy`` is ``#MediaLiteracy``."""

    def capital(word: str) -> str:
        first = "İ" if lang == "tr" and word[0] == "i" else word[0].upper()
        return first + word[1:]

    found: dict[str, str] = {}
    for tag in tags:
        words = re.findall(r"\w+", tag)
        name = "".join(map(capital, words)) if len(words) > 1 else "".join(words)
        if name and not name.isdigit() and len(name) <= HASHTAG_MAX_CHARS:
            found.setdefault(name.casefold(), f"#{name}")
    return list(found.values())[:TAGS_MAX]


def _platforms() -> list[str]:
    own = (get_category(OWN_WORK) or {}).get("platforms")
    wanted = set(own or settings.publishable_platforms)
    return [name for name in CONNECTABLE_PLATFORMS if name in wanted]


def _shared(post: dict[str, Any]) -> list[dict[str, Any]]:
    """The live ideas with the post's link."""
    address = link_address(post["url"])
    return [
        row
        for row in get_ideas_by_status(limit=None)
        if link_address(row["link_url"]) == address
    ]


async def _prose(post: dict[str, Any], get: fetch.Getter | None) -> text.Prose:
    """The post's text from the site.

    Raises:
        ReadFailed: it has none, or it could not be read.
    """
    url = post["text_url"]
    if not url:
        raise job.ReadFailed("the site offers no text for this post")
    try:
        async with fetch.reader_client() as client:
            getter = get or fetch.http_getter(client)
            data = await asyncio.wait_for(getter(url), timeout=fetch.SOURCE_TIMEOUT)
        return text.read(data.decode("utf-8"), post["description"])
    except (httpx.HTTPError, OSError, ValueError) as exc:
        logger.warning("a post's text was not read: %s", type(exc).__name__)
        raise job.ReadFailed("the post's text could not be read") from exc


async def prepare(name: str, *, get: fetch.Getter | None = None) -> dict[str, Any]:
    """What the *Share* dialog offers for a post.

    Without the post's text ``problem`` says why, and the description is left.

    Raises:
        UnknownPost: it is not on the list.
        ShareRefused: it cannot be shared.
    """
    post = await asyncio.to_thread(_post, name)
    problem = None
    try:
        prose = await _prose(post, get)
    except job.ReadFailed as exc:
        problem = str(exc)
        prose = text.Prose([], text.questions_in([post["description"]]))

    def rest() -> dict[str, Any]:
        return {
            "platforms": _platforms(),
            "shared": [
                {"id": row["id"], "text": row["base_content"]} for row in _shared(post)
            ],
        }

    return {
        "post": post,
        "passages": prose.passages,
        "questions": prose.questions,
        "hashtags": hashtags(post["tags"], post["lang"]),
        "problem": problem,
        **await asyncio.to_thread(rest),
    }


def _question(typed: str) -> str:
    question = text.folded(typed)
    if question and not question.endswith("?"):
        raise ShareRefused("the question must end with a question mark")
    if len(question) > text.QUESTION_MAX_CHARS:
        raise ShareRefused(
            f"the question has more than {text.QUESTION_MAX_CHARS} characters"
        )
    return question


async def share(
    name: str,
    *,
    description: bool = True,
    passage: str = "",
    question: str = "",
    platforms: Sequence[str] = (),
    get: fetch.Getter | None = None,
) -> dict[str, Any]:
    """Make one idea per angle and queue its drafts; nothing is approved.

    Args:
        name: the post.
        description: share the site's description.
        passage: share this part of the post, word for word.
        question: share this question.
        platforms: where to; empty: those of *Own work*.
        get: reads the post's text; tests pass their own.

    Returns:
        ``ideas`` (id and text of each) and ``campaign_id`` (``None``: only one).

    Raises:
        UnknownPost: the site has no such post.
        ShareRefused: the post, an angle or a platform does not do.
        ReadFailed: the passage could not be checked against the post.
    """
    post = await asyncio.to_thread(_post, name)
    asked = _question(question)
    wanted = text.folded(passage)
    if wanted and not text.holds(await _prose(post, get), wanted):
        raise ShareRefused("the passage is not in the post word for word")
    texts = [post["description"] if description else "", wanted, asked]
    texts = list(dict.fromkeys(filter(None, texts)))
    if not texts:
        raise ShareRefused("choose at least one text to share")
    if unknown := sorted(set(platforms) - set(CONNECTABLE_PLATFORMS)):
        raise ShareRefused(f"unknown platform: {', '.join(unknown)}")
    return await asyncio.to_thread(_store, post, texts, list(platforms))


def _store(
    post: dict[str, Any], texts: list[str], platforms: list[str]
) -> dict[str, Any]:
    before = _shared(post)
    known = {text.folded(row["base_content"] or "") for row in before}
    if any(text.folded(words) in known for words in texts):
        raise ShareRefused("an idea already shares the post with this text")
    targets = platforms or _platforms()
    if not targets:
        raise ShareRefused("choose at least one platform")
    made: list[str] = []
    campaign_id = None
    try:
        for words in texts:
            made.append(
                store_idea(
                    post["title"][:IDEA_TOPIC_MAX_CHARS],
                    words,
                    targets,
                    link_url=post["url"],
                    hashtags=hashtags(post["tags"], post["lang"]),
                    post_language=post["lang"] if post["lang"] in LANGUAGES else None,
                )
            )
        # Earlier ideas of one campaign, never of two: joining must not merge them.
        home = next((row["campaign_id"] for row in before if row["campaign_id"]), None)
        mates = [row["id"] for row in before if row["campaign_id"] in (None, home)]
        if len(mates) + len(made) > 1:
            campaign_id = join_campaign([*mates, *made], post["title"])["id"]
        for idea_id in made:
            writing.queue(idea_id)
    except Exception:
        for idea_id in made:  # half a share is none
            archive_idea(idea_id)
        raise
    events.record("site.shared", ideas=made)
    return {
        "ideas": [
            {"id": key, "text": words} for key, words in zip(made, texts, strict=True)
        ],
        "campaign_id": campaign_id,
    }


__all__ = ["ShareRefused", "UnknownPost", "hashtags", "prepare", "share"]
