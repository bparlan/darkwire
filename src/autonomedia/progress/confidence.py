"""Confidence bands at work: review helpers per scope, band events (M31S1).

A scope is origin × platform × idea kind. Its band comes from the scorecard
(``progress/scorecard.py``, thresholds in settings). Familiar (1) sorts the
scope's passing drafts first in review; Trusted (2) allows "approve all
passing" for the scope in one operator click. Nothing here approves on its
own: that is M31S2's Delegated band, offered to the operator and switched on
by them. Band changes are recorded as events by the ``confidence`` job.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.actions.registry import ActionError

JOB_KIND = "confidence"
#: Minutes between two band syncs.
SYNC_MINUTES = 10
BANDS_FLAG = "confidence_bands"
SYNC_FLAG = "confidence_sync"
FAMILIAR, TRUSTED = 1, 2


def scope_key(origin: str | None, platform: str, kind: str | None) -> str:
    """``origin|platform|kind``; an unknown origin or kind is empty."""
    return f"{origin or ''}|{platform}|{kind or ''}"


def scopes() -> dict[str, dict[str, Any]]:
    """Every scope with a record, keyed by :func:`scope_key`."""
    from autonomedia.progress import scorecard

    return {
        scope_key(card["origin"], card["platform"], card["kind"]): card
        for card in scorecard.scorecard()
    }


def bands() -> dict[str, int]:
    """The band of every scope with a record."""
    return {key: int(card["band"]) for key, card in scopes().items()}


def annotate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add ``scope``, ``band`` and ``likely_fine`` to review items; likely fine first.

    A draft with no origin is in no scope and stays at band 0. The sort keeps
    the queue's own order within each group.
    """
    known = bands()
    for item in items:
        key = scope_key(item.get("origin"), item["platform"], item.get("idea_kind"))
        item["scope"] = key
        item["band"] = known.get(key, 0) if item.get("origin") else 0
        item["likely_fine"] = bool(item["ok"]) and item["band"] >= FAMILIAR
    return sorted(items, key=lambda item: not item["likely_fine"])


def trusted_scopes(items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Trusted-or-better scopes with queued passing drafts, for the Review bar.

    ``items`` is a review queue already read (the route passes its own).
    """
    from autonomedia import review

    waiting: dict[str, int] = {}
    for item in items if items is not None else review.queue():
        if item["band"] >= TRUSTED and item["ok"]:
            waiting[item["scope"]] = waiting.get(item["scope"], 0) + 1
    found = []
    for key, n in sorted(waiting.items()):
        origin, platform, kind = key.split("|")
        found.append(
            {
                "scope": key,
                "origin": origin,
                "platform": platform,
                "kind": kind,
                "passing": n,
            }
        )
    return found


def approve_scope(origin: str, platform: str, kind: str) -> dict[str, Any]:
    """Approve every queued passing draft of a Trusted-or-better scope.

    Raises:
        ActionError: ``conflict`` below Trusted.
    """
    from autonomedia import review
    from autonomedia.core.database import approve_content

    key = scope_key(origin, platform, kind)
    band = bands().get(key, 0)
    if band < TRUSTED:
        raise ActionError(
            "conflict",
            f"scope {key} is at band {band}; approving a whole scope needs Trusted",
            "see scorecard.show for what the scope still needs",
        )
    approved: list[str] = []
    skipped: list[dict[str, Any]] = []
    for item in review.queue():
        if item["scope"] != key:
            continue
        if item["ok"]:
            approve_content(item["id"])
            approved.append(item["id"])
        else:
            skipped.append(
                {
                    "id": item["id"],
                    "failed": [c["name"] for c in item["checks"] if not c["ok"]],
                }
            )
    return {"scope": key, "approved": approved, "skipped": skipped}


def sync() -> dict[str, Any]:
    """Record a band event for each scope whose band changed; store the bands.

    Returns:
        ``{"promoted": [keys], "demoted": [keys]}``; each event carries the
        scope, ``was`` and ``now`` (bands) and the record's counts.
    """
    from autonomedia.core import events
    from autonomedia.core.database import set_runtime_flag

    before = stored()
    stamp = datetime.now(UTC).isoformat()
    current = scopes()
    kept: dict[str, dict[str, Any]] = {}
    changes: dict[str, list[str]] = {"promoted": [], "demoted": []}
    for key, card in sorted(current.items()):
        was = int(before.get(key, {}).get("band", 0))
        now = int(card["band"])
        kept[key] = {"band": now, "since": before.get(key, {}).get("since") or stamp}
        if now == was:
            continue
        kept[key]["since"] = stamp
        kind = "promoted" if now > was else "demoted"
        changes[kind].append(key)
        events.record(
            f"confidence.{kind}",
            platform=card["platform"],
            scope=key,
            was=was,
            now=now,
            reviewed=card["reviewed"],
            unchanged_pct=card["unchanged_pct"],
            rejected_in_last_10=card["rejected_in_last_10"],
        )
    for key, entry in before.items():
        if key not in current and int(entry.get("band", 0)):
            changes["demoted"].append(key)
            events.record(
                "confidence.demoted", scope=key, was=int(entry["band"]), now=0
            )
    set_runtime_flag(BANDS_FLAG, json.dumps(kept))
    set_runtime_flag(SYNC_FLAG, stamp)
    return changes


def stored() -> dict[str, dict[str, Any]]:
    """The band store: per scope ``{"band", "since"}`` (when it last changed).

    The M31S1 format (a bare band number) reads with an unknown ``since``.
    """
    from autonomedia.core.database import runtime_flag

    try:
        raw = json.loads(runtime_flag(BANDS_FLAG) or "{}")
    except ValueError:
        return {}
    found: dict[str, dict[str, Any]] = {}
    for key, value in raw.items() if isinstance(raw, dict) else []:
        if isinstance(value, dict):
            found[key] = {
                "band": int(value.get("band", 0)),
                "since": value.get("since"),
            }
        else:
            found[key] = {"band": int(value), "since": None}
    return found


def reset_since(key: str) -> None:
    """Start a scope's time at its band again (after a demotion, M31S2)."""
    from autonomedia.core.database import set_runtime_flag

    current = stored()
    if key in current:
        current[key]["since"] = datetime.now(UTC).isoformat()
        set_runtime_flag(BANDS_FLAG, json.dumps(current))


def plan() -> dict[str, Any]:
    """Queue one sync when the last one is :data:`SYNC_MINUTES` old."""
    from autonomedia.core import jobs
    from autonomedia.core.database import runtime_flag

    try:
        last = datetime.fromisoformat(str(runtime_flag(SYNC_FLAG)))
    except ValueError:
        last = None
    if last is not None and datetime.now(UTC) - last < timedelta(minutes=SYNC_MINUTES):
        return {"queued": 0}
    return {"queued": int(jobs.enqueue(JOB_KIND, "sync", {}) is not None)}


def ready() -> bool:
    """Whether sync jobs may run now: always ``True``."""
    return True


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Run one band sync, then the Delegated band's work (M31S2), off the loop."""
    import asyncio

    from autonomedia.progress import delegation

    def run() -> dict[str, Any]:
        result = sync()
        result["delegated"] = delegation.run()
        return result

    return await asyncio.to_thread(run)


__all__ = [
    "FAMILIAR",
    "JOB_KIND",
    "TRUSTED",
    "annotate",
    "approve_scope",
    "bands",
    "handle",
    "plan",
    "ready",
    "reset_since",
    "scope_key",
    "scopes",
    "stored",
    "sync",
    "trusted_scopes",
]
