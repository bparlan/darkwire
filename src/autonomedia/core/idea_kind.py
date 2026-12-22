"""Idea kinds (plan D2): what an idea owes the queue over time.

* ``one_shot`` (default): an idea with no visibility promise.
* ``recurring``: must be visible on every platform it targets at least once
  per ``max_gap_days``; an empty value follows the ``recurring_max_gap_days``
  setting (30).

The shortest gap between two appearances stays the idea's existing
``cooldown_hours`` (the repeat cadence); it is not duplicated here.

Imported idea types ``RefLink`` and ``SelfPromotion`` start recurring. The
kind is the truth afterwards: the operator may change it either way.
"""

from __future__ import annotations

import re
from typing import Any, Final

ONE_SHOT: Final = "one_shot"
RECURRING: Final = "recurring"
KINDS: tuple[str, ...] = (ONE_SHOT, RECURRING)

# Exporter types whose ideas start recurring (import and migration v3).
RECURRING_TYPES = frozenset({"RefLink", "SelfPromotion"})

MAX_GAP_DAYS_LIMIT = 365.0
# The longest repeat window an idea may have (ten years; audit v2.0 D5). Larger
# values overflow ``datetime`` arithmetic and broke every schedule view.
LIFETIME_DAYS_LIMIT = 3650.0
# Input bounds (audit A7), shared by the web API and the action layer.
# Generous: a topic is a short label; the base text is longer than any
# platform's post limit (Facebook's 63,206 is the largest).
IDEA_TOPIC_MAX_CHARS = 200
IDEA_CONTENT_MAX_CHARS = 100_000


MAX_HASHTAGS = 10
HASHTAG_MAX_CHARS = 50


def clean_hashtags(values: list[str]) -> list[str]:
    """``#Tag`` for each word given, once each; ``ValueError`` when one is not a tag."""
    tags: list[str] = []
    seen: set[str] = set()
    for raw in values:
        name = raw.strip().lstrip("#")
        if not name:
            continue
        if not re.fullmatch(r"\w+", name) or len(name) > HASHTAG_MAX_CHARS:
            raise ValueError(f"{raw.strip()} is not a hashtag")
        if name.casefold() not in seen:
            seen.add(name.casefold())
            tags.append(f"#{name}")
    if len(tags) > MAX_HASHTAGS:
        raise ValueError(f"at most {MAX_HASHTAGS} hashtags")
    return tags


def kind_for_type(idea_type: str | None) -> str:
    """The starting kind for an imported idea type."""
    return RECURRING if (idea_type or "") in RECURRING_TYPES else ONE_SHOT


def effective_max_gap_days(idea: dict[str, Any]) -> float | None:
    """The longest allowed gap for a recurring idea; ``None`` for one-shot."""
    if idea.get("kind") != RECURRING:
        return None
    own = idea.get("max_gap_days")
    if own is not None:
        return float(own)
    from autonomedia.core.config import settings  # local: config imports database

    return float(settings.recurring_max_gap_days)


__all__ = [
    "KINDS",
    "MAX_GAP_DAYS_LIMIT",
    "ONE_SHOT",
    "RECURRING",
    "RECURRING_TYPES",
    "clean_hashtags",
    "effective_max_gap_days",
    "kind_for_type",
]
