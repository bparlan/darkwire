"""The site's public list of posts, checked before anything is stored (M42S1).

Everything in it is data from the web. A list that cannot be right is refused as
a whole; one bad entry is left out and counted.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from autonomedia.core.netutil import public_hostname

LIST_PATH = "/blog.json"
KNOWN_VERSION = 1
POSTS_MAX = 2_000
NAME_MAX_CHARS = 200
TITLE_MAX_CHARS = 300
DESCRIPTION_MAX_CHARS = 1_000
LINK_MAX_CHARS = 2_000
LABEL_MAX_CHARS = 80
LABELS_MAX = 30

_NAME = re.compile(r"[\w.-]+")
_LANG = re.compile(r"[a-z]{2,3}")
_DATE = re.compile(r"\d{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?")
#: Control characters, and marks that turn the reading direction of a line.
_HIDDEN = re.compile("[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]+")


class BadList(ValueError):
    """The list cannot be used; the message says why."""


@dataclass(frozen=True)
class Listed:
    """The usable posts of a list, and how many entries were left out."""

    posts: list[dict[str, Any]]
    left_out: int


def site_address(raw: str) -> str:
    """``raw`` as ``https://host``.

    Raises:
        ValueError: it is not a public https address, or has more than a host.
    """
    text = raw.strip()
    parts = urlsplit(text if "://" in text else f"https://{text}")
    if parts.scheme.lower() != "https":
        raise ValueError("must start with https://")
    if parts.path.strip("/") or parts.query or parts.fragment or "@" in parts.netloc:
        raise ValueError(
            "must be the site's address alone, such as https://example.com"
        )
    return f"https://{public_hostname(parts.netloc)}"


def host_of(url: str) -> str:
    """The host of an address, without ``www.``; empty when there is none."""
    try:
        return (urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def on_site(url: str | None) -> bool:
    """Whether ``url`` is on the site the operator has set."""
    from autonomedia.core.config import settings  # local: settings check addresses

    return bool(url and settings.site_url) and host_of(str(url)) == host_of(
        settings.site_url
    )


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    folded = " ".join(_HIDDEN.sub(" ", value).split())
    return folded if len(folded) <= limit else f"{folded[: limit - 1].rstrip()}…"


def _link(value: Any, host: str) -> str | None:
    """``value`` when it is an https link on the site's host."""
    if not isinstance(value, str) or len(value) > LINK_MAX_CHARS:
        return None
    link = value.strip()
    if _HIDDEN.search(link) or " " in link:
        return None
    try:
        parts = urlsplit(link)
        plain = parts.scheme == "https" and parts.port in (None, 443)
    except ValueError:
        return None
    return link if plain and "@" not in parts.netloc and host_of(link) == host else None


def _labels(value: Any) -> list[str]:
    labels = [
        _text(label, LABEL_MAX_CHARS)
        for label in (value if isinstance(value, list) else [])
    ]
    return list(dict.fromkeys(label for label in labels if label))[:LABELS_MAX]


def _post(entry: Any, host: str) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    name, lang, date = (entry.get(key) for key in ("name", "lang", "date"))
    url, title = (
        _link(entry.get("url"), host),
        _text(entry.get("title"), TITLE_MAX_CHARS),
    )
    usable = (
        isinstance(name, str)
        and len(name) <= NAME_MAX_CHARS
        and _NAME.fullmatch(name)
        and isinstance(lang, str)
        and _LANG.fullmatch(lang)
        and isinstance(date, str)
        and _DATE.fullmatch(date)
    )
    if not usable or not url or not title:
        return None
    return {
        "name": name,
        "url": url,
        "text_url": _link(entry.get("text_url"), host),
        "title": title,
        "description": _text(entry.get("description"), DESCRIPTION_MAX_CHARS),
        "lang": lang,
        "date": date,
        "section": _text(entry.get("section"), LABEL_MAX_CHARS),
        "series": _text(entry.get("series"), LABEL_MAX_CHARS) or None,
        "tags": _labels(entry.get("tags")),
        # A list from before the site named them has none.
        "categories": _labels(entry.get("categories")),
        "image": _link(entry.get("image"), host),
        "translation": _link(entry.get("translation"), host),
        "shareable": entry.get("shareable") is True,
    }


def parse(data: bytes, site: str) -> Listed:
    """The posts in the list of ``site``.

    Raises:
        BadList: it is no such list, of another version, empty or too long.
    """
    try:
        found = json.loads(data)
    except (ValueError, RecursionError):
        raise BadList("the list is not JSON") from None
    entries = found.get("posts") if isinstance(found, dict) else None
    if not isinstance(entries, list):
        raise BadList("the list has another shape than expected")
    version = found.get("version")
    if type(version) is not int or version != KNOWN_VERSION:
        raise BadList(
            f"the list has version {_text(str(version), LABEL_MAX_CHARS)}; "
            f"this Darkwire reads version {KNOWN_VERSION}"
        )
    if len(entries) > POSTS_MAX:
        raise BadList(f"the list has more than {POSTS_MAX:,} posts")
    posts: dict[str, dict[str, Any]] = {}
    for entry in entries:
        post = _post(entry, host_of(site))
        if post is not None:
            posts.setdefault(post["name"], post)
    if not posts:
        raise BadList("the list has no usable post")
    return Listed(list(posts.values()), len(entries) - len(posts))


__all__ = [
    "LIST_PATH",
    "BadList",
    "Listed",
    "host_of",
    "on_site",
    "parse",
    "site_address",
]
