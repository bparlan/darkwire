"""Check, approve and rehearse an article (M43S2). Nothing here leaves the machine.

An approval names one version and the hash of its file. Any later save, and any
change of what the file would hold, means there is no approval.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from autonomedia.articles import checks, file, write
from autonomedia.content.mentions import Ledger
from autonomedia.core import database, events
from autonomedia.core import origin as work_origin
from autonomedia.core.config import settings
from autonomedia.core.timeutil import local_zone

#: Where the site keeps its posts.
SITE_FOLDER = "content/blog"


def today() -> date:
    """The day of publishing, in the operator's time zone."""
    return datetime.now(local_zone()).date()


def site_path(article: Mapping[str, Any], day: date) -> str:
    """The article's file in the site's repository."""
    return f"{SITE_FOLDER}/{day.isoformat()}-{article['name']}.md"


def site_address(article: Mapping[str, Any], day: date) -> str:
    """The article's address on the site."""
    return f"/{day:%Y/%m/%d}/{article['name']}/"


def fingerprint(article: Mapping[str, Any]) -> str:
    """The hash of the article's file without its date, the day of publishing."""
    return hashlib.sha256(file.write(article).encode()).hexdigest()


def _own_words(article: Mapping[str, Any]) -> list[str] | None:
    """The operator's text from before an agent worked on it, and the note.

    ``None`` when no agent did: the operator's own article needs no comparing.
    """
    versions = database.article_versions(article["id"])
    by_agents = [
        version["version"]
        for version in versions
        if version["origin"] != work_origin.OPERATOR
    ]
    if not by_agents:
        return None
    said = []
    if article["source_note_id"]:
        with suppress(database.UnknownNote):
            said.append(str(database.get_note(article["source_note_id"])["text"]))
    if (before := min(by_agents) - 1) > 0:
        own = database.article_version(article["id"], before)
        said += [own["title"], own["description"], own["body"]]
    return said


def _problems(article: Mapping[str, Any]) -> list[checks.Problem]:
    said = _own_words(article)
    return checks.problems(
        article,
        site=checks.site_facts(database.list_site_posts(), settings.site_url),
        # Only those the caller may see: a name can tell what an article is about.
        other_names=[
            other["name"] for other in write.listed() if other["id"] != article["id"]
        ],
        said=said,
        ledger=None if said is None else Ledger(),
    )


def report(article_id: str) -> dict[str, Any]:
    """What the newest version still needs; raises ``UnknownArticle``."""
    article = write.get(article_id)
    found = _problems(article)
    return {
        "version": article["version"],
        "ready": not any(problem.must for problem in found),
        "problems": [asdict(problem) for problem in found],
    }


def approve(article_id: str, version: int) -> dict[str, Any]:
    """Approve exactly this version, which must be the newest one.

    Raises:
        UnknownArticle, ArticleChanged: there is none, or a newer one.
        ArticleRefused: it is archived, or something is still missing.
    """
    article = database.get_article(article_id)
    if article["version"] == version:
        missing = [problem.text for problem in _problems(article) if problem.must]
        if missing:
            raise database.ArticleRefused(f"not approved. {' '.join(missing)}")
    return database.approve_article(article_id, version, fingerprint(article))


def approved(article_id: str) -> dict[str, Any]:
    """The article, when the operator approved what its file holds now.

    Raises:
        UnknownArticle: there is no such article.
        ArticleRefused: this text is not approved.
    """
    article = database.get_article(article_id)
    if not article["approved"] or article["archived_at"] is not None:
        raise database.ArticleRefused("approve the article first")
    if article["approved_hash"] != fingerprint(article):
        raise database.ArticleRefused(
            "the file is no longer the one you approved; approve the article again"
        )
    return article


# --- the rehearsal --------------------------------------------------------------
def _folder(article_id: str) -> Path:
    # Beside the database, never in the repository: the text is not public yet.
    return settings.db_path.parent / "rehearsals" / article_id


def rehearse(article_id: str) -> dict[str, Any]:
    """Write the file as it would be published today, on this machine only.

    Returns:
        ``file`` (where it is), ``path`` (in the site's repository), ``address``
        (on the site) and ``text``.

    Raises:
        UnknownArticle, ArticleRefused: as :func:`approved`.
    """
    article = approved(article_id)
    day = today()
    path = site_path(article, day)
    text = file.write(article, day)
    forget_rehearsal(article_id)
    target = _folder(article_id) / path
    target.parent.mkdir(parents=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    events.record("article.rehearsed", article_id=article_id)
    return {
        "file": str(target),
        "path": path,
        "address": site_address(article, day),
        "text": text,
    }


def forget_rehearsal(article_id: str) -> None:
    """Remove the rehearsal's file, if there is one."""
    with suppress(FileNotFoundError):
        shutil.rmtree(_folder(article_id))


def delete(article_id: str) -> None:
    """Delete an archived article for good, and its rehearsal.

    Raises:
        UnknownArticle, ArticleRefused: there is none, or it is not archived.
    """
    database.delete_article(article_id)
    forget_rehearsal(article_id)


__all__ = [
    "approve",
    "approved",
    "delete",
    "fingerprint",
    "rehearse",
    "report",
    "site_address",
    "site_path",
    "today",
]
