"""The scorecard: each origin's review record per scope, read-only (M29S2).

A scope is origin × platform × idea kind (plan §3 Phase 6). The band
thresholds are settings (M31S1, the plan's defaults); a band unlocks review
helpers through ``progress/confidence.py``. Each scope also says what the
next band needs, so an agent (or the operator) can see how to draft better.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

BANDS = ("learning", "familiar", "trusted")


def thresholds() -> dict[str, int]:
    """The band thresholds from the settings (M31S1; plan §3 Phase 6 defaults)."""
    from autonomedia.core.config import settings

    return {
        "familiar_reviewed": settings.confidence_familiar_reviewed,
        "familiar_unchanged_pct": settings.confidence_familiar_unchanged_pct,
        "trusted_reviewed": settings.confidence_trusted_reviewed,
        "trusted_days": settings.confidence_trusted_days,
        "trusted_unchanged_pct": settings.confidence_trusted_unchanged_pct,
        "trusted_recent": settings.confidence_trusted_recent,
    }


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
    t = thresholds()
    familiar_reviewed, familiar_pct = (
        t["familiar_reviewed"],
        t["familiar_unchanged_pct"],
    )
    trusted_reviewed, trusted_days = t["trusted_reviewed"], t["trusted_days"]
    trusted_pct, trusted_recent = t["trusted_unchanged_pct"], t["trusted_recent"]
    pct = unchanged_pct or 0.0
    trusted = (
        reviewed >= trusted_reviewed
        and days >= trusted_days
        and pct >= trusted_pct
        and recent_rejected == 0
    )
    if trusted:
        return (
            2,
            "Delegated needs M31S2: two more weeks clean, then the operator's switch.",
        )
    if reviewed >= familiar_reviewed and pct >= familiar_pct:
        needs = []
        if reviewed < trusted_reviewed:
            needs.append(f"{trusted_reviewed - reviewed} more reviewed")
        if days < trusted_days:
            needs.append(f"reviews spread over {trusted_days} days ({days:.0f} so far)")
        if pct < trusted_pct:
            needs.append(f"{trusted_pct}% approved unchanged ({pct:.0f}% now)")
        if recent_rejected:
            needs.append(f"no rejection in the last {trusted_recent}")
        return 1, "Trusted needs " + ", ".join(needs) + "."
    needs = []
    if reviewed < familiar_reviewed:
        needs.append(f"{familiar_reviewed - reviewed} more reviewed")
    if pct < familiar_pct:
        needs.append(f"{familiar_pct}% approved unchanged ({pct:.0f}% now)")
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
    recent_window = thresholds()["trusted_recent"]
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
        recent = sum(1 for _, r in decided[-recent_window:] if r == "rejected")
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
