"""Resolve ``{{brand:key}}`` tokens into an official mention or hashtag.

Tokens resolve before the model rewrite: a draft body receives the platform's
username when the brand ledger has one, otherwise the brand's stored baseline
hashtag instead of a wrong or unofficial account. The fallback hashtags are
also returned to the renderer envelope, so a rewrite that drops one cannot hide
it. An unknown key still becomes a visible ``⟨unresolved:key⟩`` marker plus a
warning so the operator sees the gap instead of shipping broken text; publishing
refuses such a body.
"""

from __future__ import annotations

import re

from autonomedia.core.database import brand_hashtag, brand_index

BRAND_TOKEN = re.compile(r"\{\{brand:([^{}]+)\}\}", re.IGNORECASE)
UNRESOLVED_MARKER = "⟨unresolved:"
UNRESOLVED_CLOSE = "⟩"

Warning = dict[str, str]


def _hashtag(entry: dict[str, object]) -> str:
    """Return the stored baseline hashtag used when a platform handle is absent."""
    stored = str(entry.get("hashtag") or "").strip()
    if stored:
        return stored
    return brand_hashtag(
        str(entry.get("display_name") or entry["key"]), str(entry["key"])
    )


def _resolve(text: str, platform: str) -> tuple[str, list[Warning], list[str]]:
    """Resolve tokens, returning the body, warnings, and fallback hashtags."""
    if not text:
        return text, [], []
    index = brand_index()
    warnings: dict[str, Warning] = {}
    hashtags: list[str] = []
    seen_tags: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        key = match.group(1).strip()
        entry = index.get(key.casefold())
        if entry is None:
            warnings.setdefault(raw, {"token": raw, "key": key, "reason": "unknown"})
            return f"{UNRESOLVED_MARKER}{key}{UNRESOLVED_CLOSE}"
        username = entry["handles"].get(platform)
        if not username:
            tag = _hashtag(entry)
            if tag.casefold() not in seen_tags:
                seen_tags.add(tag.casefold())
                hashtags.append(tag)
            return tag
        return str(username)

    body = BRAND_TOKEN.sub(replace, text)
    return body, list(warnings.values()), hashtags


def resolve_brands(text: str, platform: str) -> tuple[str, list[Warning]]:
    """Replace every brand token for ``platform`` and collect one warning each.

    Duplicate tokens collapse to one warning, keyed by the token as typed.
    """
    body, warnings, _hashtags = _resolve(text, platform)
    return body, warnings


def resolve_brands_with_tags(
    text: str, platform: str
) -> tuple[str, list[Warning], list[str]]:
    """Resolve tokens and return fallback hashtags for the renderer envelope."""
    return _resolve(text, platform)


def unknown_brand_keys(text: str) -> list[str]:
    """Keys of ``{{brand:key}}`` tokens in ``text`` that no active brand has."""
    index = brand_index()
    unknown: dict[str, str] = {}  # casefolded key -> first spelling seen
    for raw in BRAND_TOKEN.findall(text or ""):
        key = raw.strip()
        if key.casefold() not in index:
            unknown.setdefault(key.casefold(), key)
    return list(unknown.values())


def unresolved_warnings(text: str) -> list[Warning]:
    """Describe every unresolved marker already stored in a draft body."""
    keys = dict.fromkeys(
        part.split(UNRESOLVED_CLOSE, 1)[0]
        for part in (text or "").split(UNRESOLVED_MARKER)[1:]
    )
    return [
        {
            "token": f"{UNRESOLVED_MARKER}{key}{UNRESOLVED_CLOSE}",
            "key": key,
            "reason": "unresolved",
        }
        for key in keys
    ]


__all__ = [
    "BRAND_TOKEN",
    "UNRESOLVED_CLOSE",
    "UNRESOLVED_MARKER",
    "resolve_brands",
    "unknown_brand_keys",
    "resolve_brands_with_tags",
    "unresolved_warnings",
]
