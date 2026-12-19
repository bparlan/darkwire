"""Mechanical checks a variant passes before review (plan P4.2).

Five checks, each a plain rule with no model involved:

* ``link``: the idea's exact link is in the body (when the idea has one).
* ``brands``: no brand token is left unresolved.
* ``mentions``: every ``@`` mention is an official handle for this platform
  in the Brand Ledger (``content/mentions.py``).
* ``limit``: the body fits the platform's character limit.
* ``fresh``: the body is not too close to an earlier variant of the same idea
  on the same platform: ``difflib`` similarity below ``similarity_threshold``
  (0.85), compared without links, hashtags, mentions, case or spacing, which
  every variant shares by design.

A reserve rewrite that fails any check is not stored: ``rewrite.rejected``
records why, and the reserve writes another later. Review shows the same
checks for any stored draft.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from typing import Any

from autonomedia.content.brands import UNRESOLVED_MARKER
from autonomedia.content.mentions import stray_mentions
from autonomedia.content.render import draft_limit
from autonomedia.core.config import settings

_SHARED = re.compile(r"https?://\S+|[#@][\w.@-]+")


@dataclass(frozen=True)
class Check:
    """One check's result: its name, whether it passed, and why."""

    name: str
    ok: bool
    detail: str


def _comparable(text: str) -> str:
    """The wording of a post, without what every variant shares by design."""
    return " ".join(_SHARED.sub(" ", text).casefold().split())


def similarity(a: str, b: str) -> float:
    """``difflib`` ratio of two posts' wording, 0 to 1."""
    return SequenceMatcher(None, _comparable(a), _comparable(b)).ratio()


def check_variant(
    body: str,
    *,
    platform: str,
    link: str | None,
    earlier: Iterable[str] = (),
    threshold: float | None = None,
) -> list[Check]:
    """Every check for one body, in a fixed order."""
    limit_value = draft_limit(platform)
    clean_link = (link or "").strip()
    checks = [
        Check(
            "link",
            not clean_link or clean_link in body,
            f"contains {clean_link}" if clean_link else "the idea has no link",
        ),
        Check(
            "brands",
            UNRESOLVED_MARKER not in body,
            "every brand token resolved"
            if UNRESOLVED_MARKER not in body
            else "a brand token is unresolved",
        ),
        Check(
            "mentions",
            not (strays := stray_mentions(body, platform)),
            "every mention is an official handle"
            if not strays
            else f"not in the Brand Ledger for {platform}: {', '.join(strays)}",
        ),
        Check(
            "limit",
            len(body) <= limit_value,
            f"{len(body)}/{limit_value} characters",
        ),
    ]
    bound = settings.similarity_threshold if threshold is None else threshold
    # The caller leaves the draft itself out; an exact copy must fail.
    others = [text for text in earlier if text.strip()]
    closest = max((similarity(body, text) for text in others), default=0.0)
    checks.append(
        Check(
            "fresh",
            closest < bound,
            f"closest earlier variant {closest:.2f} (must be below {bound:.2f})"
            if others
            else "no earlier variant to compare",
        )
    )
    return checks


def failed(checks: Iterable[Check]) -> list[Check]:
    """Return the checks that did not pass, in order."""
    return [check for check in checks if not check.ok]


def as_dicts(checks: Iterable[Check]) -> list[dict[str, Any]]:
    """Return each check as a plain dict, for JSON."""
    return [asdict(check) for check in checks]


__all__ = ["Check", "as_dicts", "check_variant", "failed", "similarity"]
