"""An article as a Markdown file with the site's header, and back; pure (M43S1).

The header is the block between two ``---`` lines. Only the YAML that such a
header needs is read: text, quoted text and lists. Anything else is refused with
its line, never guessed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from autonomedia.articles.fields import BadArticle, name_from

#: The site's name for each field, in the order the site's files have them.
_KEYS = {
    "title": "title",
    "lang": "lang",
    "section": "section",
    "series": "series",
    "translationOf": "translation_of",
    "description": "description",
    "image": "image",
    "categories": "categories",
    "tags": "tags",
}
_LISTS = ("categories", "tags")

_HEADER = re.compile(
    r"\A---[^\S\n]*\n(.*?)^---[^\S\n]*(?:\n|\Z)", re.DOTALL | re.MULTILINE
)
_PAIR = re.compile(r"([A-Za-z_][\w-]*):(?:[^\S\n]+(.*))?")
_ITEM = re.compile(r"\s*-\s+(.*)")
_QUOTED = r'"(?:[^"\\]|\\.)*"|' + r"'(?:[^']|'')*'"
_SCALAR = re.compile(rf"({_QUOTED})\s*(?:\s#.*)?")
_PART = re.compile(rf"\s*({_QUOTED}|[^,\[\]{{}}\"']+?)\s*(,|$)")
_PLAIN = re.compile(r"[a-z][a-z0-9/-]*")
#: How YAML starts what is not plain text: blocks, maps, anchors, tags.
_NOT_TEXT = tuple("|>{&*!%@`")
#: Words YAML reads as something else than text.
_YAML_WORDS = frozenset({"true", "false", "yes", "no", "on", "off", "null", "y", "n"})
_FILE_NAME = re.compile(r"(?:\d{4}-\d{2}-\d{2}-)?(.*?)(?:\.(?:md|markdown|txt))*", re.I)
_TITLE = re.compile(r"\A\s*#[^\S\n]+(.+?)[^\S\n]*#*[^\S\n]*(?:\n|\Z)")


@dataclass(frozen=True)
class ArticleFile:
    """What a file says about an article."""

    #: Only the fields the file has.
    fields: dict[str, Any]
    #: Header fields Darkwire does not keep, as the file names them.
    not_kept: list[str] = field(default_factory=list)


def _text(value: str) -> str:
    """One value: quoted, or plain up to a comment."""
    if value.startswith(('"', "'")):
        found = _SCALAR.fullmatch(value)
        if found is None:
            raise ValueError("a quote is not closed")
        quoted = found[1]
        if quoted[0] == "'":
            return quoted[1:-1].replace("''", "'")
        try:
            return str(json.loads(quoted, strict=False))
        except ValueError:
            raise ValueError("a backslash that cannot be read") from None
    if value.startswith(_NOT_TEXT):
        raise ValueError("only text and lists can be read")
    return re.split(r"\s+#", value, maxsplit=1)[0].strip()


def _list(value: str) -> list[str]:
    inner = re.fullmatch(r"\[(.*)\]\s*(?:\s#.*)?", value)
    if inner is None:
        raise ValueError("a list is not closed")
    items: list[str] = []
    rest = inner[1].strip()
    while rest:
        part = _PART.match(rest)
        if part is None:
            raise ValueError("a list that cannot be read")
        items.append(_text(part[1]))
        rest = rest[part.end() :]
    return items


def _header(block: str) -> dict[str, str | list[str]]:
    """The header's fields.

    Raises:
        BadArticle: a line that is not ``field: value`` in the forms known here.
    """
    found: dict[str, str | list[str]] = {}
    open_list: list[str] | None = None
    for number, line in enumerate(block.splitlines(), start=2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            item = _ITEM.fullmatch(line)
            if item is not None and open_list is not None:
                open_list.append(_text(item[1].strip()))
                continue
            pair = _PAIR.fullmatch(line.rstrip())
            if pair is None:
                raise ValueError("it is not 'field: value'")
            key, value = pair[1], (pair[2] or "").strip()
            if key in found:
                raise ValueError(f"{key} is there twice")
            open_list = None
            if not value or value.startswith("#"):
                open_list = found[key] = []
            else:
                found[key] = _list(value) if value[0] == "[" else _text(value)
        except ValueError as exc:
            raise BadArticle(f"line {number} of the file's header: {exc}") from None
    return found


def read(text: str, filename: str = "") -> ArticleFile:
    """Read a Markdown file, with or without the site's header.

    Raises:
        BadArticle: its header cannot be read.
    """
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    fields: dict[str, Any] = {}
    not_kept: list[str] = []
    header = _HEADER.match(text)
    if header is not None:
        text = text[header.end() :]
        for key, value in _header(header[1]).items():
            name = _KEYS.get(key)
            if name is None:
                not_kept.append(key)
            elif name in _LISTS:
                fields[name] = value if isinstance(value, list) else [value]
            elif isinstance(value, list) and value:
                raise BadArticle(f"{key} in the file's header must be text, not a list")
            else:
                fields[name] = value or ""
        # What the header leaves out is empty, as it would be on the site.
        for key, name in _KEYS.items():
            if key not in ("title", "lang"):
                fields.setdefault(name, [] if name in _LISTS else "")
    if not fields.get("title"):
        fields.pop("title", None)
        first = _TITLE.match(text)
        if first is not None:
            fields["title"] = first[1]
            text = text[first.end() :]
    fields["body"] = text
    stem = _FILE_NAME.fullmatch(filename.strip())
    name = name_from(stem[1]) if stem is not None else ""
    if name:
        fields["name"] = name
    return ArticleFile(fields, not_kept)


def _quoted(value: str) -> str:
    # JSON text is YAML text; plain words stay plain, as in the site's files.
    if _PLAIN.fullmatch(value) and value not in _YAML_WORDS:
        return value
    return json.dumps(value, ensure_ascii=False)


def write(article: Mapping[str, Any], day: date | None = None) -> str:
    """The article as a file; ``day`` is the day of publishing, once it is known."""
    lines = []
    for key, name in _KEYS.items():
        value = article[name]
        if not value:
            continue
        if isinstance(value, list):
            lines.append(f"{key}: [{', '.join(map(_quoted, value))}]")
        else:
            lines.append(f"{key}: {_quoted(value)}")
    if day is not None:
        lines.insert(1, f"date: {_quoted(day.isoformat())}")
    return "\n".join(["---", *lines, "---", "", str(article["body"]), ""])


def file_name(article: Mapping[str, Any]) -> str:
    """The export's name, which gives the address name back when it is read."""
    return f"{article['name'] or 'article'}.md"


__all__ = ["ArticleFile", "file_name", "read", "write"]
