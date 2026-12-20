"""Rules over observed history that produce suggestion cards (M29).

Pure functions, no I/O and no AI: the same history always gives the same
cards. A card names one typed action and its input, says why in plain words,
and carries the numbers and example posts it came from.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from autonomedia.apis import OwnPost
from autonomedia.core import windows
from autonomedia.core.config import PLATFORM_META

#: Posts needed before a posting-window card is worth proposing.
MIN_POSTS_FOR_WINDOW = 10
#: Posts a two-hour block needs to be proposed, and the most blocks proposed.
MIN_POSTS_PER_BLOCK = 3
WINDOW_BLOCKS = 3
BLOCK_HOURS = 2
#: Posts that must mention a handle before it is proposed as a brand.
MIN_MENTIONS = 3
MAX_BRAND_CARDS = 3
#: Example posts per card, and how much of each one's text is kept.
EVIDENCE_POSTS = 3
EVIDENCE_CHARS = 140
#: Card scores: the window card leads; a brand scores per mentioning post.
WINDOW_SCORE_BASE = 100.0
BRAND_SCORE_PER_POST = 5.0

_KEY_CHARS = re.compile(r"[^a-z0-9_-]+")


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def engagement(post: OwnPost) -> int:
    """Likes, reposts and replies together (missing counts as zero)."""
    return (post.likes or 0) + (post.reposts or 0) + (post.replies or 0)


def _example(platform: str, post: OwnPost) -> dict[str, Any]:
    text = (
        post.text
        if len(post.text) <= EVIDENCE_CHARS
        else post.text[: EVIDENCE_CHARS - 1] + "…"
    )
    return {
        "platform": platform,
        "url": post.url,
        "posted_at": post.posted_at,
        "text": text,
    }


def _label(platform: str) -> str:
    spec = PLATFORM_META.get(platform)
    return spec.label if spec else platform


def window_card(
    history: list[tuple[str, OwnPost]], *, current: str, timezone: str
) -> dict[str, Any] | None:
    """A ``posting_windows`` card from when the operator's posts went out.

    Each post counts in its local hour. A two-hour block scores its posts plus
    their engagement; the best blocks that hold :data:`MIN_POSTS_PER_BLOCK`
    posts and do not overlap become the proposal, earliest first.

    Args:
        history: ``(platform, post)`` pairs across every observed platform.
        current: the ``posting_windows`` setting now.
        timezone: the operator's IANA timezone.

    Returns:
        The card, or ``None`` with too few posts, no qualifying block, or a
        proposal equal to the current setting.
    """
    if len(history) < MIN_POSTS_FOR_WINDOW:
        return None
    zone = _zone(timezone)
    by_hour: dict[int, list[tuple[str, OwnPost]]] = defaultdict(list)
    for platform, post in history:
        local = datetime.fromisoformat(post.posted_at).astimezone(zone)
        by_hour[local.hour].append((platform, post))

    def block(start: int) -> list[tuple[str, OwnPost]]:
        return [
            item for h in range(start, start + BLOCK_HOURS) for item in by_hour[h % 24]
        ]

    candidates = []
    for start in range(24):
        items = block(start)
        if len(items) >= MIN_POSTS_PER_BLOCK:
            score = len(items) + sum(engagement(p) for _, p in items)
            candidates.append((score, start, items))
    # Equal scores: prefer the block that opens on the busier hour (posts at
    # 09:xx give 09:00-11:00, not 08:00-10:00), then the earlier one.
    candidates.sort(key=lambda c: (-c[0], -len(by_hour[c[1]]), c[1]))
    chosen: list[tuple[int, int, list[tuple[str, OwnPost]]]] = []
    used: set[int] = set()
    for score, start, items in candidates:
        hours = {(start + i) % 24 for i in range(BLOCK_HOURS)}
        if hours & used:
            continue
        chosen.append((score, start, items))
        used |= hours
        if len(chosen) == WINDOW_BLOCKS:
            break
    if not chosen:
        return None
    chosen.sort(key=lambda c: c[1])
    proposal = ", ".join(
        f"{start:02d}:00-{(start + BLOCK_HOURS) % 24:02d}:00" for _, start, _ in chosen
    )
    try:
        if windows.canonical(proposal) == windows.canonical(current):
            return None
    except ValueError:
        pass  # an unreadable current setting is worth replacing
    covered = [item for _, _, items in chosen for item in items]
    total_engagement = sum(engagement(p) for _, p in history)
    covered_engagement = sum(engagement(p) for _, p in covered)
    share = (
        round(100 * covered_engagement / total_engagement) if total_engagement else None
    )
    detail = (
        f"{len(covered)} of your {len(history)} posts in the last 90 days went out "
        f"in these hours ({timezone})"
    )
    detail += (
        f", with {share}% of their likes, reposts and replies."
        if share is not None
        else "."
    )
    best = sorted(covered, key=lambda item: -engagement(item[1]))[:EVIDENCE_POSTS]
    return {
        "key": "window::posting_windows",
        "rule": "window",
        "platform": "",
        "title": f"Use {proposal} as your posting windows?",
        "detail": detail,
        "action": "settings.set",
        "input": {"key": "posting_windows", "value": proposal},
        "evidence": {
            "posts": len(history),
            "in_windows": len(covered),
            "engagement_share": share,
            "current": current,
            "timezone": timezone,
            "blocks": [
                {
                    "window": f"{start:02d}:00-{(start + BLOCK_HOURS) % 24:02d}:00",
                    "posts": len(items),
                    "engagement": sum(engagement(p) for _, p in items),
                }
                for _, start, items in chosen
            ],
            "examples": [_example(platform, post) for platform, post in best],
        },
        "score": WINDOW_SCORE_BASE + len(covered),
    }


def _plain_handle(handle: str) -> str:
    return handle.strip().lstrip("@").lower()


def brand_key(handle: str) -> str:
    """A brand key from a handle: its first part, lowercased, safe characters."""
    local = _plain_handle(handle).split("@", 1)[0].split(".", 1)[0]
    return _KEY_CHARS.sub("-", local).strip("-") or "brand"


def brand_cards(
    history: list[tuple[str, OwnPost]], brands: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """``brands.add`` cards for handles the operator mentions often.

    Per platform, a handle mentioned in at least :data:`MIN_MENTIONS` posts and
    not yet a handle of any brand there (archived brands count) is proposed,
    the most mentioned first, at most :data:`MAX_BRAND_CARDS` per platform.

    Args:
        history: ``(platform, post)`` pairs.
        brands: the Brand Ledger rows (``key``, ``display_name``, ``handles``).

    Returns:
        The cards, in no particular order (scores rank them).
    """
    known: dict[str, set[str]] = defaultdict(set)
    for brand in brands:
        for platform, handle in (brand.get("handles") or {}).items():
            known[platform].add(_plain_handle(str(handle.get("username") or "")))
    by_key = {str(b["key"]).lower(): b for b in brands}
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    spelled: dict[tuple[str, str], str] = {}
    examples: dict[tuple[str, str], list[OwnPost]] = defaultdict(list)
    for platform, post in history:
        for handle in {_plain_handle(m): m for m in post.mentions}.items():
            plain, written = handle
            if not plain or plain in known[platform]:
                continue
            counts[platform][plain] += 1
            spelled.setdefault(
                (platform, plain), written if written.startswith("@") else f"@{written}"
            )
            examples[(platform, plain)].append(post)
    cards = []
    for platform, counter in counts.items():
        top = [(h, n) for h, n in counter.most_common() if n >= MIN_MENTIONS]
        for plain, n in top[:MAX_BRAND_CARDS]:
            handle = spelled[(platform, plain)]
            key = brand_key(plain)
            existing = by_key.get(key)
            display = str(existing["display_name"]) if existing else key
            username = handle if platform == "mastodon" else handle.lstrip("@")
            cards.append(
                {
                    "key": f"brand:{platform}:{plain}",
                    "rule": "brand",
                    "platform": platform,
                    "title": f"Add {handle} to your brands?",
                    "detail": (
                        f"You mentioned {handle} in {n} posts on {_label(platform)} "
                        "in the last 90 days. As a brand, drafts write its handle "
                        "right on every platform it has."
                    ),
                    "action": "brands.add",
                    "input": {
                        "key": key,
                        "display_name": display,
                        "platform": platform,
                        "username": username,
                    },
                    "evidence": {
                        "mentions": n,
                        "existing_brand": bool(existing),
                        "examples": [
                            _example(platform, p)
                            for p in examples[(platform, plain)][:EVIDENCE_POSTS]
                        ],
                    },
                    "score": BRAND_SCORE_PER_POST * n,
                }
            )
    return cards


def cards(
    history: list[tuple[str, OwnPost]],
    *,
    current_windows: str,
    timezone: str,
    brands: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Every card the rules produce for ``history``, best first."""
    found = brand_cards(history, brands)
    window = window_card(history, current=current_windows, timezone=timezone)
    if window is not None:
        found.append(window)
    return sorted(found, key=lambda card: (-float(card["score"]), card["key"]))


__all__ = [
    "MIN_MENTIONS",
    "MIN_POSTS_FOR_WINDOW",
    "MIN_POSTS_PER_BLOCK",
    "brand_cards",
    "brand_key",
    "cards",
    "engagement",
    "window_card",
]
