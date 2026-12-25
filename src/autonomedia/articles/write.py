"""Start, save and import articles, and what an agent may see of them (M43S1).

An article may hold private words. An agent gets one only when it created it or
the operator opened it; any other article does not exist for it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePath
from typing import Any

from autonomedia.articles import file
from autonomedia.articles.fields import clean
from autonomedia.content.language import ENGLISH, language_of
from autonomedia.core import database
from autonomedia.core import origin as work_origin

#: The title an article made from a note starts with: the note's first line.
NOTE_TITLE_MAX_CHARS = 80


def _by_operator() -> bool:
    return work_origin.current() == work_origin.OPERATOR


def _readable(article: dict[str, Any]) -> dict[str, Any]:
    if not _by_operator() and (
        not article["agents_may_read"] or article["archived_at"] is not None
    ):
        raise database.UnknownArticle(f"no article {article['id']}")
    return article


def get(article_id: str) -> dict[str, Any]:
    """An article the caller may read; raises ``UnknownArticle``."""
    return _readable(database.get_article(article_id))


def listed() -> list[dict[str, Any]]:
    """The live articles the caller may read, last saved first."""
    return database.list_articles(for_agents=not _by_operator())


def create(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Start an article; raises ``BadArticle``. An agent may read its own."""
    return database.create_article(clean(fields), agents_may_read=not _by_operator())


def save(article_id: str, fields: Mapping[str, Any], based_on: int) -> dict[str, Any]:
    """Save the given fields as the next version; the others stay.

    Raises:
        BadArticle, UnknownArticle, ArticleRefused, ArticleChanged.
    """
    before = get(article_id)
    return database.save_article(article_id, clean(fields, before), based_on)


def _first_line(text: str) -> str:
    line = text.strip().splitlines()[0].lstrip("# ").strip() if text.strip() else ""
    if len(line) <= NOTE_TITLE_MAX_CHARS:
        return line
    return line[:NOTE_TITLE_MAX_CHARS].rsplit(" ", 1)[0]


def from_note(note_id: str) -> dict[str, Any]:
    """Start an article with a note's words, unchanged; no model is asked.

    Raises:
        UnknownNote, NoteRefused: the note is missing, used or dropped.
    """
    text = str(database.get_note(note_id)["text"])
    fields = {
        "title": _first_line(text) or "Untitled",
        "body": text,
        "lang": language_of(text, ENGLISH),
    }
    return database.create_article(
        clean(fields), note_id=note_id, agents_may_read=False
    )


def import_file(text: str, filename: str) -> tuple[dict[str, Any], list[str]]:
    """Start an article from a Markdown file.

    Returns:
        The article, and the header fields that were not kept.
    """
    found = file.read(text, filename)
    fields = {"lang": language_of(found.fields["body"], ENGLISH)} | found.fields
    fields.setdefault("title", PurePath(filename).stem or "Untitled")
    return create(fields), found.not_kept


def read_back(
    article_id: str, text: str, filename: str, based_on: int
) -> tuple[dict[str, Any], list[str]]:
    """Save a file as the article's next version; its address name stays.

    A browser may have called the file ``my-article (1).md``.
    """
    found = file.read(text, filename)
    found.fields.pop("name", None)
    return save(article_id, found.fields, based_on), found.not_kept


__all__ = [
    "create",
    "from_note",
    "get",
    "import_file",
    "listed",
    "read_back",
    "save",
]
