"""Deterministic per-platform draft rendering.

The template provider owns no posting logic: it reuses each platform's handler
formatter, and the runtime types the rendered text into the composer verbatim.
This module is the only place formatting happens; the LLM provider in
``ai/freellmapi`` supplies the body and these rules still apply on top.

The renderer owns the envelope (hashtags, mentions, link, disclosure). Handlers
own how their platform lays that envelope out. Envelope fields already present
in the body are not appended twice, and the final body must fit the platform
limit before it can be stored or composed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from autonomedia.content.brands import unresolved_warnings
from autonomedia.content.endings import cut_off
from autonomedia.core.platform import handler_classes
from autonomedia.core.platform.base import PlatformHandler

PROVIDER = "template"
MODEL = "v1"

DISCLOSURE = "#ad"
#: Idea types that earn a commission: every post of one says so (MVP plan v4,
#: "Disclosure"). The operator's own projects are not paid placements.
DISCLOSURE_TYPES = frozenset({"RefLink"})

#: The label as a tag of its own, with the spaces around it (never in a link).
_DISCLOSURE_TAG = re.compile(
    rf"(?:^[ \t]*{DISCLOSURE}(?![\w-])[ \t]*|[ \t]+{DISCLOSURE}(?![\w-]))",
    re.IGNORECASE | re.MULTILINE,
)

#: Said once by every post with the operator's referral link that has no ``#ad``.
REFERRAL_WORDS = "My referral link is below."
_SAYS_REFERRAL = re.compile(
    r"\b(?:ref|referral|reflink|affiliate|invite (?:link|code))\b", re.IGNORECASE
)
_URL = re.compile(r"https?://\S+")

_HANDLERS: dict[str, type[PlatformHandler]] = handler_classes()

_LIMIT_KEYS = {
    "bluesky": "post",
    "facebook_pages": "post",
    "farcaster": "cast",
    "lens": "post",
    "linkedin": "summary",
    "mastodon": "note",
    "nostr": "note",
    "threads": "post",
    "x": "tweet",
}

_TAG_FIELDS = {
    "bluesky": "tags",
    "facebook_pages": "tags",
    "farcaster": "tags",
    "lens": "tags",
    "linkedin": "tags",
    "mastodon": "tags",
    "nostr": "tags",
    "threads": "tags",
    "x": "hashtags",
}


def _as_list(value: Any) -> list[str]:
    """Decode a JSON list (or accept a list) of strings; never raise."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    if isinstance(value, dict):
        value = list(value)
    if not isinstance(value, list | tuple):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _tag_name(raw: str) -> str:
    name = raw.strip().lstrip("#").strip()
    return f"#{name}" if name else ""


def _tag_present(content: str, tag: str) -> bool:
    return bool(re.search(rf"#\s*{re.escape(tag)}\b", content, re.IGNORECASE))


def _mention_present(content: str, mention: str) -> bool:
    return mention in content


def _missing_mentions(content: str, mentions: Sequence[str]) -> list[str]:
    missing: list[str] = []
    seen: set[str] = set()
    for raw in mentions:
        mention = raw.strip()
        key = mention.casefold()
        if not mention or key in seen or _mention_present(content, mention):
            continue
        seen.add(key)
        missing.append(mention)
    return missing


def _envelope(
    platform: str,
    content: str,
    hashtags: Sequence[str],
    mentions: Sequence[str],
    link: str | None,
    disclose: bool,
    referral: bool,
) -> tuple[str, list[str], str | None]:
    """Return the body (with missing mentions), tags, and link to append."""
    body = say_referral(content, link) if referral else content
    missing = _missing_mentions(body, mentions)
    if missing:
        body = f"{body.rstrip()}\n\n{' '.join(missing)}"

    handler = _HANDLERS[platform]
    field = _TAG_FIELDS[platform]
    max_tags = int(handler.FIELD_LIMITS[field]["max_count"])
    candidates = ([DISCLOSURE] if disclose else []) + list(hashtags)
    tags: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        tag = _tag_name(raw)
        name = tag.lstrip("#")
        key = name.casefold()
        if not name or key in seen or _tag_present(body, name):
            continue
        seen.add(key)
        tags.append(tag)
        if len(tags) >= max_tags:
            break

    clean_link = link.strip() if link and link.strip() else None
    if clean_link and clean_link in body:
        clean_link = None
    return body, tags, clean_link


def render_draft(
    platform: str,
    content: str,
    *,
    hashtags: Sequence[str] | None = None,
    mentions: Sequence[str] | None = None,
    link: str | None = None,
    disclose: bool = False,
    referral: bool = False,
    profile_dir: str = "",
) -> str:
    """Render ``content`` for one platform with that platform's own rules.

    The result fits ``draft_limit(platform)``. A handler that cannot fit the
    body raises instead of returning truncated text silently; X, Threads,
    Bluesky and Facebook truncate inside their own formatter as their UI does.
    """
    handler = _HANDLERS.get(platform)
    if handler is None:
        raise ValueError(f"unsupported platform: {platform}")
    body, tags, clean_link = _envelope(
        platform,
        content,
        hashtags or [],
        mentions or [],
        link,
        disclose,
        referral,
    )
    rendered = handler(profile_dir).format_post(body, tags, clean_link)
    rendered = rendered.strip()
    limit = draft_limit(platform)
    if draft_length(platform, rendered) > limit:
        raise ValueError(
            f"{platform} draft is {draft_length(platform, rendered)} long; "
            f"limit is {limit}"
        )
    return rendered


def draft_limit(platform: str) -> int:
    """Longest body one post may carry, read from the platform's own handler."""
    handler = _HANDLERS.get(platform)
    if handler is None:
        raise ValueError(f"unsupported platform: {platform}")
    return handler.CHARACTER_LIMITS[_LIMIT_KEYS[platform]]


#: Platforms whose limit counts UTF-8 bytes, not characters.
BYTE_LIMITED = frozenset({"farcaster"})
#: Blank lines and spaces the formatters put between body, tags and link.
_SEPARATORS = 4


def draft_length(platform: str, text: str) -> int:
    """``text``'s length as the platform counts it: bytes on Farcaster."""
    return len(text.encode("utf-8")) if platform in BYTE_LIMITED else len(text)


def body_room(
    platform: str,
    content: str = "",
    *,
    hashtags: Sequence[str] | None = None,
    mentions: Sequence[str] | None = None,
    link: str | None = None,
    disclose: bool = False,
    referral: bool = False,
) -> int:
    """How long a body may be before the formatter must cut it.

    The limit less the mentions, tags and link the renderer adds to
    ``content``; never under half the limit, so a long link leaves a body.
    """
    limit = draft_limit(platform)
    body, tags, clean_link = _envelope(
        platform, content, hashtags or [], mentions or [], link, disclose, referral
    )
    added = " ".join(
        part for part in (body[len(content) :].strip(), *tags, clean_link) if part
    )
    if not added:
        return limit
    return max(limit // 2, limit - draft_length(platform, added) - _SEPARATORS)


def decorate_draft(row: dict[str, Any]) -> dict[str, Any]:
    """Add the length budget and the warnings a rail row needs."""
    body = row.get("body") or ""
    try:
        limit: int | None = draft_limit(row["platform"])
    except ValueError:
        limit = None
    warnings = unresolved_warnings(body)
    if end := cut_off(body):
        warnings.append({"token": end, "key": "Text", "reason": f"stops at “{end}”"})
    return {
        **row,
        "chars": draft_length(row["platform"], body),
        "limit": limit,
        "warnings": warnings,
        # ``api``: posts through an official API, so there is no composer.
        "transport": _transport(row["platform"]),
    }


def _transport(platform: str) -> str:
    from autonomedia import apis

    return apis.transport(platform)


def without_disclosure(body: str) -> str:
    """``body`` without ``#ad``, and without the empty lines that leaves."""
    if not _DISCLOSURE_TAG.search(body):
        return body
    lines: list[str] = []
    for line in body.split("\n"):
        kept = _DISCLOSURE_TAG.sub("", line)
        if kept.strip() or kept == line:
            lines.append(kept)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def says_referral(text: str) -> bool:
    """Whether the words of ``text``, not its link, name a referral link."""
    return bool(_SAYS_REFERRAL.search(_URL.sub(" ", text)))


def say_referral(body: str, link: str | None) -> str:
    """``body`` saying in plain words that its link is the operator's referral.

    Unchanged when it says so already. The words go right before the link when
    it is in the body, else at the end, where the link is added.
    """
    if says_referral(body):
        return body
    at = body.find(link) if link else -1
    head, tail = (body, "") if at < 0 else (body[:at], body[at:])
    text = head.rstrip()
    gap = head[len(text) :]
    if text.endswith(":"):
        return f"{text[:-1]} (my referral link):{gap}{tail}"
    if not text and tail:
        return f"{body.rstrip()}\n\nThis is my referral link."
    last = text.rsplit(None, 1)[-1] if text else ""
    stop = "." if last[-1:].isalnum() and last[0] not in "#@" else ""
    return f"{text}{stop} {REFERRAL_WORDS}{gap}{tail}".lstrip()


def discloses(category: str) -> bool:
    """Whether posts of ``category`` carry ``#ad``: the category's own rule."""
    from autonomedia.core.database import category_discloses  # local: storage

    own = category_discloses(category)
    return category in DISCLOSURE_TYPES if own is None else own


def idea_envelope(idea: dict[str, Any]) -> dict[str, Any]:
    """The renderer/prompt envelope stored on one idea row."""
    category = str(idea.get("type") or "")
    disclose = discloses(category)
    return {
        "hashtags": _as_list(idea.get("hashtags")),
        "mentions": _as_list(idea.get("mentions")),
        "link": idea.get("link_url") or None,
        "disclose": disclose,
        "referral": bool(idea.get("link_url"))
        and not disclose
        and category in DISCLOSURE_TYPES,
    }


def render_idea_draft(
    platform: str,
    content: str,
    idea: dict[str, Any],
    *,
    profile_dir: str = "",
) -> str:
    """Render a model/template body using the idea's stored envelope."""
    return render_draft(
        platform,
        content,
        profile_dir=profile_dir,
        **idea_envelope(idea),
    )


__all__ = [
    "DISCLOSURE",
    "DISCLOSURE_TYPES",
    "MODEL",
    "PROVIDER",
    "decorate_draft",
    "draft_limit",
    "idea_envelope",
    "render_draft",
    "render_idea_draft",
    "say_referral",
    "says_referral",
    "without_disclosure",
]
