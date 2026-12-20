"""The scorecard: each origin's review record per scope, read-only (M29S2).

A scope is origin × platform × idea kind (plan §3 Phase 6). The bands use the
plan's starting thresholds; M31 turns them into settings and lets a band
unlock something. Here a band is only reported, together with what the next
one needs, so an agent (or the operator) can see how to draft better.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

#: Band thresholds (plan §3 Phase 6 defaults; settings in M31).
FAMILIAR_REVIEWED = 15
FAMILIAR_UNCHANGED_PCT = 80
TRUSTED_REVIEWED = 30
TRUSTED_DAYS = 14
TRUSTED_UNCHANGED_PCT = 90
TRUSTED_RECENT = 10
BANDS = ("learning", "familiar", "trusted")


def _when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace(" ", "T"))
    except ValueError:
        return None


def outcome(row: dict[str, Any]) -> str:
    """``edited``, ``rejected``, ``approved`` or ``pending`` for one draft row."""
    if row.get("edited_at"):
        return "edited"
    if row.get("rejected_at"):
        return "rejected"
    if row.get("approved_at"):
        return "approved"
    return "pending"


def _decided_at(row: dict[str, Any], result: str) -> datetime | None:
    column = {
        "edited": "edited_at",
        "rejected": "rejected_at",
        "approved": "approved_at",
    }
    return _when(row.get(column.get(result, ""))) if result in column else None


def band(
    reviewed: int, unchanged_pct: float | None, days: float, recent_rejected: int
) -> tuple[int, str]:
    """The band a record reaches and, in words, what the next band needs."""
    pct = unchanged_pct or 0.0
    trusted = (
        reviewed >= TRUSTED_REVIEWED
        and days >= TRUSTED_DAYS
        and pct >= TRUSTED_UNCHANGED_PCT
        and recent_rejected == 0
    )
    if trusted:
        return (
            2,
            "Delegated needs M31: two more weeks clean, then the operator's switch.",
        )
    if reviewed >= FAMILIAR_REVIEWED and pct >= FAMILIAR_UNCHANGED_PCT:
        needs = []
        if reviewed < TRUSTED_REVIEWED:
            needs.append(f"{TRUSTED_REVIEWED - reviewed} more reviewed")
        if days < TRUSTED_DAYS:
            needs.append(f"reviews spread over {TRUSTED_DAYS} days ({days:.0f} so far)")
        if pct < TRUSTED_UNCHANGED_PCT:
            needs.append(
                f"{TRUSTED_UNCHANGED_PCT}% approved unchanged ({pct:.0f}% now)"
            )
        if recent_rejected:
            needs.append(f"no rejection in the last {TRUSTED_RECENT}")
        return 1, "Trusted needs " + ", ".join(needs) + "."
    needs = []
    if reviewed < FAMILIAR_REVIEWED:
        needs.append(f"{FAMILIAR_REVIEWED - reviewed} more reviewed")
    if pct < FAMILIAR_UNCHANGED_PCT:
        needs.append(f"{FAMILIAR_UNCHANGED_PCT}% approved unchanged ({pct:.0f}% now)")
    return 0, "Familiar needs " + ", ".join(needs) + "."


def scorecard(origin: str | None = None) -> list[dict[str, Any]]:
    """Every scope's record, most reviewed first.

    Returns:
        Dicts with ``origin``, ``platform``, ``kind``, ``reviewed``,
        ``approved_unchanged``, ``edited``, ``rejected``, ``pending``,
        ``unchanged_pct``, ``days``, ``rejected_in_last_10``, ``band``,
        ``band_name`` and ``next``.
    """
    from autonomedia.core.database import draft_outcomes

    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in draft_outcomes():
        if origin is None or row["origin"] == origin:
            groups[(row["origin"], row["platform"], row["kind"])].append(row)
    cards: list[dict[str, Any]] = []
    for (who, platform, kind), rows in groups.items():
        counts = {"approved": 0, "edited": 0, "rejected": 0, "pending": 0}
        decided: list[tuple[datetime, str]] = []
        for row in rows:
            result = outcome(row)
            counts[result] += 1
            at = _decided_at(row, result)
            if at is not None:
                decided.append((at, result))
        reviewed = counts["approved"] + counts["edited"] + counts["rejected"]
        pct = round(100 * counts["approved"] / reviewed, 1) if reviewed else None
        decided.sort()
        days = (
            (decided[-1][0] - decided[0][0]).total_seconds() / 86400 if decided else 0.0
        )
        recent = sum(1 for _, r in decided[-TRUSTED_RECENT:] if r == "rejected")
        level, next_needs = band(reviewed, pct, days, recent)
        cards.append(
            {
                "origin": who,
                "platform": platform,
                "kind": kind,
                "reviewed": reviewed,
                "approved_unchanged": counts["approved"],
                "edited": counts["edited"],
                "rejected": counts["rejected"],
                "pending": counts["pending"],
                "unchanged_pct": pct,
                "days": round(days, 1),
                "rejected_in_last_10": recent,
                "band": level,
                "band_name": BANDS[level],
                "next": next_needs,
            }
        )
    cards.sort(key=lambda c: (-c["reviewed"], c["origin"], c["platform"], c["kind"]))
    return cards


__all__ = ["BANDS", "band", "outcome", "scorecard"]
