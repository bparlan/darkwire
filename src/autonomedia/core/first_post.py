"""The supervised first post per platform (P2.4), as a checklist and a gate.

A platform publishes automatically only after the operator has watched one
post go out by hand and confirmed it. Until then the scheduler skips it
(``first post not confirmed``); a manual "Publish now" is not blocked, since
that is how the first post happens.

The checklist is derived, never typed in: each step reads what already
happened (session state, probes, compose history, approvals, published
posts). Only the confirmation is stored, as a lasting ``runtime_flags`` row
(``first_post:<platform>``), because events are archived after a year and the
gate must not reopen on its own.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from autonomedia import apis
from autonomedia.core import database, events, sessions
from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.core.status import GREEN

# The plan's order; Mastodon first because it already has a published post.
ORDER = (
    "mastodon",
    "bluesky",
    "threads",
    "farcaster",
    "nostr",
    "lens",
    "linkedin",
    "facebook_pages",
    "x",
)
STEPS = ("connected", "checked", "composer", "approved", "published", "confirmed")
FLAG = "first_post:"

_LABELS = {
    "connected": "Connected",
    "checked": "Checked live",
    "composer": "Composer check",
    "approved": "A draft approved",
    "published": "Published with proof",
    "confirmed": "You confirmed it",
}
_HELP = {
    "connected": "Connect the account on the Platforms page.",
    "checked": "Press Check on the Platforms page; it must come back live.",
    "composer": "Run a composer check: the draft is typed in and never submitted.",
    "approved": "Approve one draft for this platform in All drafts.",
    "published": "In All drafts, press Publish now on that approved draft and wait "
    "for the proof link.",
    "confirmed": "Open the link, check the post yourself, then confirm it here.",
}


class NotReady(RuntimeError):
    """Confirmation needs a published post with a link first."""


def _rows(sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    with database._db_lock:
        return [dict(row) for row in database.get_pool().execute(sql, params)]


def confirmed(platform: str) -> dict[str, Any] | None:
    """The operator's first-post confirmation for a platform, or ``None``.

    A flag that is not valid JSON yields ``{"confirmed_at": None, "url": None}``.
    """
    raw = database.runtime_flag(f"{FLAG}{platform}")
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return {"confirmed_at": None, "url": None}
    return record if isinstance(record, dict) else None


def confirmed_platforms() -> set[str]:
    """Platforms the scheduler may publish on by itself."""
    rows = _rows("SELECT name FROM runtime_flags WHERE name LIKE ?", (f"{FLAG}%",))
    return {row["name"][len(FLAG) :] for row in rows}


def _proof(platform: str) -> dict[str, Any] | None:
    rows = _rows(
        "SELECT id, idea_id, content_id, published_url, last_posted_at "
        "FROM post_history WHERE platform = ? AND status = 'published' "
        "AND published_url IS NOT NULL AND published_url != '' "
        "ORDER BY last_posted_at DESC, id DESC LIMIT 1",
        (platform,),
    )
    return rows[0] if rows else None


def _probed_live(platform: str, state: dict[str, Any]) -> bool:
    if state["source"] in ("probe", "api") and state["status"] == GREEN:
        return True
    return any(
        event["data"].get("live") is True
        for event in events.recent(50, kinds=["probe.changed"], platform=platform)
    )


def checklist(platform: str) -> dict[str, Any]:
    """The first-post checklist for one platform.

    Args:
        platform: Platform name.

    Returns:
        ``platform``, ``steps`` (each with key, label, done, detail, help and
        evidence), ``next`` (first unfinished step key or ``None``),
        ``confirmed`` and ``can_confirm``.
    """
    return _checklist(platform, _facts([platform])[platform])


def _facts(platforms: list[str]) -> dict[str, dict[str, Any]]:
    """What every checklist reads, a few queries for all platforms (audit C3)."""
    marks = ", ".join("?" for _ in platforms)
    names = tuple(platforms)
    composed = {
        row["platform"]: row["created_at"]
        for row in _rows(
            "SELECT platform, created_at FROM post_history WHERE id IN ("
            "  SELECT MAX(id) FROM post_history WHERE status = 'composed'"
            f"  AND platform IN ({marks}) GROUP BY platform)",
            names,
        )
    }
    approved = {
        row["platform"]: int(row["n"])
        for row in _rows(
            "SELECT c.platform, COUNT(*) AS n FROM contents c "
            "JOIN ideas i ON i.id = c.idea_id "
            f"WHERE c.platform IN ({marks}) AND c.approved_at IS NOT NULL "
            "AND c.paused_at IS NULL AND i.paused_at IS NULL GROUP BY c.platform",
            names,
        )
    }
    proofs = {
        row["platform"]: {k: row[k] for k in row if k not in ("platform", "newest")}
        for row in _rows(
            "SELECT * FROM ("
            "  SELECT platform, id, idea_id, content_id, published_url,"
            "         last_posted_at, ROW_NUMBER() OVER ("
            "           PARTITION BY platform ORDER BY last_posted_at DESC, id DESC"
            "         ) AS newest"
            "  FROM post_history WHERE status = 'published'"
            "  AND published_url IS NOT NULL AND published_url != ''"
            f"  AND platform IN ({marks})"
            ") WHERE newest = 1",
            names,
        )
    }
    return {
        platform: {
            "state": sessions.session_state(platform),
            "composed": composed.get(platform),
            "approved": approved.get(platform, 0),
            "proof": proofs.get(platform),
            "record": confirmed(platform),
        }
        for platform in platforms
    }


def _checklist(platform: str, facts: dict[str, Any]) -> dict[str, Any]:
    state = facts["state"]
    composed = [{"created_at": facts["composed"]}] if facts["composed"] else []
    approved = facts["approved"]
    proof = facts["proof"]
    record = facts["record"]

    connected = sessions.usable(state)
    # An earlier check says nothing about an account that is gone since.
    checked = connected and _probed_live(platform, state)
    done = {
        "connected": connected,
        "checked": checked,
        # A publish types into the composer and reads it back before clicking,
        # so a published post proves the composer as well as a check does.
        # An official-API platform has no composer to check.
        "composer": bool(composed) or proof is not None or apis.uses_api(platform),
        "approved": approved > 0,
        "published": proof is not None,
        "confirmed": record is not None,
    }
    detail = {
        "connected": state["reason"],
        "checked": "a check found it live" if done["checked"] else "not checked yet",
        "composer": f"last at {composed[0]['created_at']}"
        if composed
        else "the published post used it"
        if proof
        else "not needed: it posts through the official API"
        if apis.uses_api(platform)
        else "none yet",
        "approved": f"{approved} approved" if approved else "none approved",
        "published": f"at {proof['last_posted_at']}"
        if proof
        else "no post with a link",
        "confirmed": f"at {record.get('confirmed_at')}" if record else "not confirmed",
    }
    evidence = {
        "published": proof["published_url"] if proof else None,
        "confirmed": record.get("url") if record else None,
    }
    steps = [
        {
            "key": key,
            "label": _LABELS[key],
            "done": done[key],
            "detail": detail[key],
            "help": _HELP[key],
            "evidence": evidence.get(key),
        }
        for key in STEPS
    ]
    pending = [step["key"] for step in steps if not step["done"]]
    return {
        "platform": platform,
        "steps": steps,
        "next": pending[0] if pending else None,
        "confirmed": record is not None,
        "can_confirm": proof is not None and record is None,
    }


def all_checklists() -> list[dict[str, Any]]:
    """Checklists for every connectable platform, in ``ORDER``."""
    platforms = [p for p in ORDER if p in CONNECTABLE_PLATFORMS]
    facts = _facts(platforms)
    return [_checklist(platform, facts[platform]) for platform in platforms]


def confirm(platform: str) -> dict[str, Any]:
    """Record that the operator looked at the first post and trusts the platform."""
    proof = _proof(platform)
    if proof is None:
        raise NotReady(f"no published post with a link on {platform} yet")
    record = {
        "confirmed_at": datetime.now(UTC).isoformat(),
        "url": proof["published_url"],
        "attempt_id": proof["id"],
        "posted_at": proof["last_posted_at"],
    }
    database.set_runtime_flag(f"{FLAG}{platform}", json.dumps(record))
    events.record(
        "platform.confirmed",
        platform=platform,
        idea_id=proof["idea_id"],
        content_id=proof["content_id"],
        attempt_id=proof["id"],
        url=proof["published_url"],
    )
    return record


def unconfirm(platform: str, *, reason: str = "") -> None:
    """Close the gate again (wrong account, a bad post): manual posts only."""
    if database.delete_runtime_flag(f"{FLAG}{platform}"):
        events.record("platform.unconfirmed", platform=platform, reason=reason)
