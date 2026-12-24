"""Read a pasted text into a new idea, in code (M39S1).

The quick box sends what was typed; :func:`read` answers what the idea would
be: link, hashtags, brands, category, platforms, and which campaign it seems to
belong to. Nothing is stored and no model is asked; the operator sees the
answer before adding, and joining a campaign is only offered.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from autonomedia.content.brand_usage import convert_text, current_aliases, mentions
from autonomedia.content.brands import BRAND_TOKEN
from autonomedia.core.config import CONNECTABLE_PLATFORMS, settings
from autonomedia.core.database import (
    get_ideas_by_status,
    list_brands,
    list_categories,
)
from autonomedia.core.database.ideas import DEFAULT_CATEGORY
from autonomedia.core.idea_kind import HASHTAG_MAX_CHARS, MAX_HASHTAGS

TOPIC_CHARS = 60
#: A brand's plain name counts from this length: shorter ones are common words.
NAME_MIN_CHARS = 4

_LINK = re.compile(r"https?://[^\s<>\"]+", re.IGNORECASE)
_LINK_TAIL = ".,;:!?)]}»”’'"
_TAG = re.compile(r"(?<![\w&/#])#(\w+)")
_TAG_ROW = re.compile(r"(?:(?:^|\s+)#\w+)+\s*$")
_SENTENCE_END = re.compile(r"[.!?…:)\"”»]$|^$")
#: Query names and path words of invitation links.
_REFERRAL_KEYS = re.compile(
    r"^(ref|rf|r|referr(al|er)(code)?|referralcode|invite(code)?|aff(iliate)?|code"
    r"|utm_rid)$",
    re.IGNORECASE,
)
_REFERRAL_PATH = re.compile(r"/(ref(erral)?s?|invite|affiliates?)(/|$)", re.IGNORECASE)
#: Where a referral link goes when no category labels its posts ``#ad``.
REFERRAL_CATEGORY = "RefLink"


def _first_link(text: str) -> str | None:
    found = _LINK.search(text)
    return found.group(0).rstrip(_LINK_TAIL) if found else None


def _without_link(text: str, link: str) -> str:
    """The text without a link that stands apart; inside a sentence it stays."""
    lines = [line for line in text.splitlines() if line.strip() != link]
    rest = "\n".join(lines).strip()
    if rest.startswith(link):
        rest = rest[len(link) :].lstrip()
    tags = _TAG_ROW.search(rest)
    head, tail = (rest[: tags.start()], rest[tags.start() :]) if tags else (rest, "")
    head = head.rstrip().rstrip(_LINK_TAIL)
    if head.endswith(link):
        rest = head[: -len(link)].rstrip() + tail
    return rest.strip()


def _hashtags(text: str) -> list[str]:
    """Every tag once, as typed; numbers alone are not tags."""
    found: dict[str, str] = {}
    for name in _TAG.findall(_LINK.sub(" ", text)):
        if len(name) <= HASHTAG_MAX_CHARS and not name.isdigit():
            found.setdefault(name.casefold(), f"#{name}")
    return list(found.values())[:MAX_HASHTAGS]


def _without_tag_row(text: str) -> str:
    """The text without a closing row of tags; one that ends a sentence stays."""
    before, newline, last = text.rpartition("\n")
    row = _TAG_ROW.search(last)
    if row is None:
        return text
    head = last[: row.start()].rstrip()
    if not _SENTENCE_END.search(head):
        return text
    return f"{before}{newline}{head}".rstrip()


def _same_link(link: str | None) -> str:
    """A link's address for comparing: no scheme, ``www.`` or closing slash."""
    if not link:
        return ""
    parts = urlsplit(link.strip())
    host = parts.netloc.casefold().removeprefix("www.")
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{parts.path.rstrip('/')}{query}".rstrip("/")


def looks_like_referral(link: str | None) -> bool:
    """Whether a link carries an invitation code or an affiliate path."""
    if not link:
        return False
    parts = urlsplit(link)
    names = [name for name, _ in parse_qsl(parts.query, keep_blank_values=True)]
    return any(_REFERRAL_KEYS.match(name) for name in names) or bool(
        _REFERRAL_PATH.search(parts.path)
    )


def _brand_keys(text: str, brands: list[dict[str, Any]]) -> list[str]:
    """Brands the text names: tokens first, then display names as written."""
    keys = [key.strip().casefold() for key in BRAND_TOKEN.findall(text)]
    plain = BRAND_TOKEN.sub(" ", _LINK.sub(" ", text))
    for brand in brands:
        name = str(brand.get("display_name") or "")
        if len(name) >= NAME_MIN_CHARS and re.search(
            rf"(?<![\w@#]){re.escape(name)}(?!\w)", plain
        ):
            keys.append(brand["key"].casefold())
    return list(dict.fromkeys(keys))


def _topic_key(topic: Any) -> str:
    return " ".join(str(topic or "").casefold().split())


def _match(
    link: str | None, keys: list[str], brands: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], bool]:
    """Ideas on the same thing, one campaign's worth; and whether by link."""
    ideas = list(reversed(get_ideas_by_status(limit=None)))  # oldest first
    address = _same_link(link)
    first = next(
        (row for row in ideas if address and _same_link(row["link_url"]) == address),
        None,
    )
    by_link = first is not None
    names = {
        brand["key"].casefold(): _topic_key(brand.get("display_name") or brand["key"])
        for brand in brands
    }
    for key in keys if first is None else []:
        name = names.get(key, key)
        about = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
        first = next(
            (row for row in ideas if about.search(_topic_key(row["topic"]))), None
        ) or next(
            (
                row
                for row in ideas
                if key
                in {
                    found.strip().casefold()
                    for found in BRAND_TOKEN.findall(row["base_content"] or "")
                }
            ),
            None,
        )
        if first is not None:
            break
    if first is None:
        return [], False
    joined = first["campaign_id"]
    topic = _topic_key(first["topic"])
    same = [
        row
        for row in ideas
        if row is first
        or (joined and row["campaign_id"] == joined)
        or (not joined and _topic_key(row["topic"]) == topic)
    ]
    return same, by_link


def _first_words(text: str) -> str:
    """The first sentence or line as a topic, cut at a word."""
    line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    line = BRAND_TOKEN.sub(lambda found: found.group(1).strip(), line)
    line = re.split(r"(?<=[.!?…])\s", _LINK.sub("", line).strip(), maxsplit=1)[0]
    line = line.rstrip(".:, ")
    if len(line) <= TOPIC_CHARS:
        return line
    return line[:TOPIC_CHARS].rsplit(" ", 1)[0].rstrip(",;: ") + "…"


def _category(
    match: list[dict[str, Any]], link: str | None, categories: list[dict[str, Any]]
) -> dict[str, Any] | None:
    known = {row["key"]: row for row in categories}
    if match and match[0]["type"] in known:
        return known[match[0]["type"]]
    if looks_like_referral(link):
        paid = next((row for row in categories if row["disclose"]), None)
        paid = paid or known.get(REFERRAL_CATEGORY)
        if paid is not None:
            return paid
    return known.get(DEFAULT_CATEGORY)


def _platforms(names: Iterable[str]) -> list[str]:
    wanted = set(names)
    return [name for name in CONNECTABLE_PLATFORMS if name in wanted]


def _offer(
    match: list[dict[str, Any]], category: dict[str, Any] | None
) -> dict[str, Any]:
    """The campaign the idea could join, and what it takes over when it does."""
    return {
        "topic": match[0]["topic"],
        "idea_ids": [row["id"] for row in match],
        "category": category["key"] if category else DEFAULT_CATEGORY,
    }


def read(text: str, campaign_id: str | None = None) -> dict[str, Any]:
    """What a new idea from ``text`` would be; stores nothing.

    ``campaign_id`` names the campaign to offer, when the text answers a
    question about it (M41S2).

    ``content`` may be empty (a link alone): such an idea cannot be added yet.
    """
    link = _first_link(text)
    tags = _hashtags(text)
    body = _without_tag_row(_without_link(text, link) if link else text.strip())
    aliases = current_aliases()
    body, _converted = convert_text(body, aliases)
    brands = list_brands()
    keys = _brand_keys(body, brands)
    match, by_link = _match(link, keys, brands)
    asked_about = [
        row
        for row in reversed(get_ideas_by_status(limit=None))  # oldest first
        if campaign_id and row["campaign_id"] == campaign_id
    ]
    if asked_about:
        match, by_link = asked_about, False
    categories = list_categories()
    # A brand's name alone says what it is about, not that it is a referral.
    category = _category(match if by_link else [], link, categories)
    names = {brand["key"].casefold(): brand["display_name"] for brand in brands}
    topic = (
        str(match[0]["topic"])
        if by_link
        else next((names[key] for key in keys if names.get(key)), "")
        or _first_words(body)
    )
    return {
        "topic": topic,
        "content": body,
        "link_url": link,
        "hashtags": tags or (category["hashtags"] if category else []),
        "category": category["key"] if category else DEFAULT_CATEGORY,
        "platforms": _platforms(
            (category or {}).get("platforms") or settings.publishable_platforms
        ),
        "campaign": _offer(match, _category(match, link, categories))
        if match
        else None,
        "unknown_handles": list(
            dict.fromkeys(
                hit["mention"]
                for hit in mentions(body, aliases)
                if not hit["brand_key"]
            )
        ),
    }


__all__ = ["looks_like_referral", "read"]
