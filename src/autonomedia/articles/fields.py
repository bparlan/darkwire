"""An article's fields: their limits and form, and a name from a title; pure (M43S1).

Only the form is checked here, so a half-written article can be saved. Whether
it is complete is checked before it is approved.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from autonomedia.content.language import ENGLISH, LANGUAGES

BODY_MAX_CHARS = 200_000
NAME_MAX_CHARS = 80
ITEM_MAX_CHARS = 60
ITEMS_MAX = 20

#: Text on one line, and how long it may be.
_LINES = {
    "title": 200,
    "name": NAME_MAX_CHARS,
    "description": 500,
    "lang": 10,
    "section": ITEM_MAX_CHARS,
    "series": ITEM_MAX_CHARS,
    "translation_of": NAME_MAX_CHARS,
    "image": 300,
}
_LISTS = ("categories", "tags")
FIELDS = (*_LINES, *_LISTS, "body")
EMPTY: dict[str, Any] = {
    **dict.fromkeys(_LINES, ""),
    "lang": ENGLISH,
    **{name: [] for name in _LISTS},
    "body": "",
}

_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
#: Letters that Unicode does not take apart into a Latin one and a mark.
_LATIN = str.maketrans({"ı": "i", "ß": "ss", "æ": "ae", "ø": "o", "đ": "d", "ł": "l"})
_LABELS = {"translation_of": "translation of", "name": "address name"}


class BadArticle(ValueError):
    """A field has a form no article can have; the text says which."""


def name_from(title: str) -> str:
    """The address name for a title: ``Zamanın Akışı`` is ``zamanin-akisi``."""
    lower = title.replace("İ", "i").lower().translate(_LATIN)
    plain = "".join(
        char
        for char in unicodedata.normalize("NFD", lower)
        if not unicodedata.combining(char)
    )
    # An apostrophe joins: "don't" is "dont", not "don-t".
    words = re.findall(r"[a-z0-9]+", re.sub(r"['’]", "", plain))
    name = ""
    for word in words:
        longer = f"{name}-{word}" if name else word[:NAME_MAX_CHARS]
        if len(longer) > NAME_MAX_CHARS:
            break
        name = longer
    return name


def _line(name: str, value: str) -> str:
    text = value.strip()
    label = _LABELS.get(name, name)
    if len(text.splitlines()) > 1:
        raise BadArticle(f"the {label} must be one line")
    if len(text) > _LINES[name]:
        raise BadArticle(f"the {label} has at most {_LINES[name]} characters")
    return text


def _items(name: str, values: list[str]) -> list[str]:
    items = [item for value in values if (item := value.strip())]
    if len(items) > ITEMS_MAX:
        raise BadArticle(f"at most {ITEMS_MAX} {name}")
    for item in items:
        if len(item) > ITEM_MAX_CHARS or len(item.splitlines()) > 1:
            raise BadArticle(
                f"{name}: one line of at most {ITEM_MAX_CHARS} characters each"
            )
    return list(dict.fromkeys(items))


def clean(
    given: Mapping[str, Any], before: Mapping[str, Any] = EMPTY
) -> dict[str, Any]:
    """All fields of an article: those ``given``, and the others as ``before``.

    Raises:
        BadArticle: no title, or a field that no article can have.
    """
    unknown = sorted(set(given) - set(FIELDS))
    if unknown:
        raise BadArticle(f"an article has no {', '.join(unknown)}")
    fields = {name: before[name] for name in FIELDS} | dict(given)
    for name in _LINES:
        fields[name] = _line(name, fields[name])
    for name in _LISTS:
        fields[name] = _items(name, fields[name])
    body = fields["body"].replace("\r\n", "\n").replace("\r", "\n")
    fields["body"] = re.sub(r"\A(?:[^\S\n]*\n)+", "", body).rstrip()
    if len(fields["body"]) > BODY_MAX_CHARS:
        raise BadArticle(f"an article has at most {BODY_MAX_CHARS:,} characters")
    if not fields["title"]:
        raise BadArticle("an article needs a title")
    if fields["lang"] not in LANGUAGES:
        raise BadArticle(f"the language is one of {', '.join(LANGUAGES)}")
    fields["name"] = fields["name"] or name_from(fields["title"])
    for name in ("name", "translation_of"):
        if fields[name] and not _NAME.fullmatch(fields[name]):
            raise BadArticle(
                f"the {_LABELS[name]} is made of lower-case Latin letters, digits "
                "and single hyphens"
            )
    if fields["image"] and not re.fullmatch(r"/[^/\s]\S*", fields["image"]):
        raise BadArticle("the image is a path on your site that starts with /")
    return fields


__all__ = [
    "BODY_MAX_CHARS",
    "EMPTY",
    "FIELDS",
    "NAME_MAX_CHARS",
    "BadArticle",
    "clean",
    "name_from",
]
