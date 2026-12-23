"""The Delegated band: auto-approve, offered, vetoable, demoted (M31S2).

The first place Darkwire approves a draft without an operator click, so every
rule fails closed:

- **Offer:** a scope (origin × platform × idea kind) is offered Delegated only
  after ``confidence_delegated_days`` at Trusted with no ``needs_review``, no
  halt and engagement not below the operator's baseline.
- **Switch:** only the operator turns it on (``confidence.delegate``, class
  ``approve``); turning it off always works.
- **Auto-approval:** inside the ``confidence`` job, up to a daily cap per
  scope, only drafts whose checks all pass, never a platform's first post, a
  link or handle new to the ledger, or an idea the operator edited. Each one
  waits a veto window (``veto_until``) that the scheduler and the publish
  preflight both enforce; rejecting it is the veto.
- **Demotion:** a rejected or edited auto-approved draft, a ``needs_review``,
  a halt, engagement under baseline or a lost Trusted band switches the scope
  off and restarts its time at Trusted; ``confidence.demoted`` says why.
"""

from __future__ import annotations

import json
import re
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from autonomedia.actions.registry import ActionError
from autonomedia.core.config import settings
from autonomedia.progress import confidence

DELEGATED_FLAG = "confidence_delegated"
DELEGATED_BAND = 3
#: Engagement is judged only with this many posts with numbers in the week.
MIN_ENGAGEMENT_POSTS = 3
WEEK_DAYS = 7
BASELINE_DAYS = 90
#: How far back halts are read (the longest a scope must stay clean).
HALT_LOOKBACK_LIMIT = 1000

#: A link with a scheme, or a bare domain that X, Threads, LinkedIn and
#: Facebook autolink (``evil.example/login``). Not after ``@`` (handles and
#: addresses) or inside a word.
_LINK = re.compile(
    r"https?://[^\s<>\"')\]]+"
    r"|(?<![\w@./:-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}"
    r"(?::\d+)?(?:/[^\s<>\"')\]]*)?",
    re.IGNORECASE,
)
_NOSTR = re.compile(r"nostr:", re.IGNORECASE)
_TRAILING = ".,;:!?'\""


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace(" ", "T"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _split(key: str) -> tuple[str, str, str]:
    origin, platform, kind = (key.split("|") + ["", "", ""])[:3]
    return origin, platform, kind


def normalize_link(link: str) -> str:
    """One spelling per link: no scheme, lower-case host, no ``www.``, no end ``/``.

    The query is kept; the fragment is dropped (it never reaches the server).
    """
    text = link.strip().rstrip(_TRAILING)
    parts = urlsplit(text if "://" in text else f"http://{text}")
    host = (parts.hostname or "").lower().removeprefix("www.")
    try:
        port = f":{parts.port}" if parts.port else ""
    except ValueError:  # an impossible port: keep it as written
        port = f":{parts.netloc.rsplit(':', 1)[-1]}"
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{port}{parts.path.rstrip('/')}{query}"


def links_in(text: str) -> set[str]:
    """Every link in ``text``, bare domains included, normalized."""
    return {normalize_link(match) for match in _LINK.findall(text)} - {""}


# --- the switch store ---------------------------------------------------------
def delegated() -> dict[str, dict[str, Any]]:
    """Delegated scopes: ``{scope: {"on_at": iso}}``."""
    from autonomedia.core.database import runtime_flag

    try:
        value = json.loads(runtime_flag(DELEGATED_FLAG) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


# --- facts ----------------------------------------------------------------------
def troubles_since(key: str, since: datetime) -> list[str]:
    """``needs_review`` attempts in the scope, and halts on its platform, since then."""
    from autonomedia.core import events
    from autonomedia.core.database import needs_review_since

    origin, platform, kind = _split(key)
    # Attempt times are stored to the second: compare from the whole second.
    since = since.replace(microsecond=0)
    found = [
        f"needs_review at {row['created_at']}"
        for row in needs_review_since(since.isoformat())
        if row["origin"] == origin
        and row["platform"] == platform
        and row["kind"] == kind
    ]
    for row in events.recent(
        HALT_LOOKBACK_LIMIT, kinds=["scheduler.halted"], since=since
    ):
        if row.get("platform") in (None, platform):
            found.append(f"halted at {row['ts']}")
    return found


def engagement(key: str) -> tuple[bool | None, str]:
    """Whether the scope's week is not below the platform's 90-day average.

    ``None`` when there are fewer than :data:`MIN_ENGAGEMENT_POSTS` posts with
    numbers this week: not judged, which does not block.
    """
    from autonomedia.engagement import store

    origin, platform, kind = _split(key)
    rows = [
        row
        for row in store.posts_with_metrics(BASELINE_DAYS, platform)
        if row.get("likes") is not None or row.get("reposts") is not None
    ]

    def score(row: dict[str, Any]) -> int:
        return sum(int(row.get(k) or 0) for k in ("likes", "reposts", "replies"))

    week_start = _now() - timedelta(days=WEEK_DAYS)
    week = [
        score(row)
        for row in rows
        if row.get("origin") == origin
        and row.get("idea_kind") == kind
        and (_parse(row.get("posted_at")) or week_start) > week_start
    ]
    if len(week) < MIN_ENGAGEMENT_POSTS or not rows:
        return None, f"not judged: {len(week)} posts with numbers this week"
    week_mean = statistics.mean(week)
    baseline = statistics.mean(score(row) for row in rows)
    detail = f"this week {week_mean:.1f} per post against {baseline:.1f} over 90 days"
    return week_mean >= baseline, detail


def offer(key: str) -> dict[str, Any]:
    """Whether Delegated is offered for the scope, with each fact behind it."""
    entry = confidence.stored().get(key, {})
    band = int(entry.get("band", 0))
    days_needed = settings.confidence_delegated_days
    since = _parse(entry.get("since"))
    facts: list[dict[str, Any]] = [
        {
            "name": "trusted",
            "ok": band >= confidence.TRUSTED,
            "detail": f"band {band}",
        }
    ]
    held = (_now() - since).total_seconds() / 86400 if since else 0.0
    facts.append(
        {
            "name": "days",
            "ok": band >= confidence.TRUSTED
            and since is not None
            and held >= days_needed,
            "detail": f"{held:.0f} of {days_needed} days at Trusted",
        }
    )
    troubles = troubles_since(key, since) if since else []
    if settings.events_days < days_needed:
        # Halts older than events_days are archived and could not be seen
        # (audit v3.0 D6): fail closed rather than call the scope clean.
        troubles.append(
            f"events are kept {settings.events_days} days, "
            f"fewer than the {days_needed} days to check"
        )
    facts.append(
        {
            "name": "clean",
            "ok": since is not None and not troubles,
            "detail": "; ".join(troubles) or "no needs_review or halt",
        }
    )
    judged, detail = engagement(key)
    facts.append({"name": "engagement", "ok": judged is not False, "detail": detail})
    return {"eligible": all(fact["ok"] for fact in facts), "facts": facts}


# --- the switch -----------------------------------------------------------------
def delegate(key: str, on: bool) -> dict[str, Any]:
    """Turn auto-approve on (needs a current offer) or off (always) for a scope.

    Raises:
        ActionError: ``conflict`` when turning on without an offer.
    """
    from autonomedia.core import events
    from autonomedia.core.database import update_runtime_json

    current = delegated()
    _origin, platform, _kind = _split(key)
    if not on:
        removed: list[bool] = []

        def drop(stored: dict[str, Any]) -> dict[str, Any]:
            removed.append(stored.pop(key, None) is not None)
            return stored

        update_runtime_json(DELEGATED_FLAG, drop)
        if removed and removed[0]:
            events.record(
                "confidence.undelegated", platform=platform or None, scope=key
            )
        return {"scope": key, "delegated": False}
    if key in current:
        return {"scope": key, "delegated": True, "on_at": current[key]["on_at"]}
    offered = offer(key)
    if not offered["eligible"]:
        unmet = [f"{f['name']}: {f['detail']}" for f in offered["facts"] if not f["ok"]]
        raise ActionError(
            "conflict",
            f"auto-approve is not offered for {key}",
            "; ".join(unmet),
        )
    added: list[bool] = []

    def add(stored: dict[str, Any]) -> dict[str, Any]:
        added.append(key not in stored)
        stored.setdefault(key, {"on_at": _now().isoformat()})
        return stored

    on_at = update_runtime_json(DELEGATED_FLAG, add)[key]["on_at"]
    if added and added[0]:
        events.record(
            "confidence.delegated",
            platform=platform or None,
            scope=key,
            daily_cap=settings.confidence_daily_cap,
            veto_hours=settings.confidence_veto_hours,
        )
    return {"scope": key, "delegated": True, "on_at": on_at}


def demote(key: str, reason: str) -> None:
    """Switch a delegated scope off, restart its Trusted time, record why."""
    from autonomedia.core import events
    from autonomedia.core.database import update_runtime_json

    def drop(stored: dict[str, Any]) -> dict[str, Any]:
        stored.pop(key, None)
        return stored

    update_runtime_json(DELEGATED_FLAG, drop)
    confidence.reset_since(key)
    _origin, platform, _kind = _split(key)
    events.record(
        "confidence.demoted",
        platform=platform or None,
        scope=key,
        was=DELEGATED_BAND,
        now=confidence.TRUSTED,
        reason=reason,
    )


def demotion_reason(key: str, on_at: datetime) -> str | None:
    """Why a delegated scope must drop now, or ``None``."""
    from autonomedia.core.database import auto_approved_since

    # The most specific cause first: a veto also lowers the band.
    for row in auto_approved_since(on_at.isoformat()):
        if confidence.scope_key(row["origin"], row["platform"], row["kind"]) != key:
            continue
        if row["rejected_at"]:
            return f"auto-approved draft {row['id']} was rejected"
        if row["edited"]:
            return f"auto-approved draft {row['id']} was edited"
    troubles = troubles_since(key, on_at)
    if troubles:
        return troubles[0]
    if confidence.bands().get(key, 0) < confidence.TRUSTED:
        return "the scope is no longer Trusted"
    judged, detail = engagement(key)
    if judged is False:
        return f"engagement below baseline ({detail})"
    return None


# --- auto-approval --------------------------------------------------------------
def excluded(item: dict[str, Any]) -> str | None:
    """Why a passing draft must still wait for the operator, or ``None``."""
    from autonomedia.apis import text_facts
    from autonomedia.core import events, first_post
    from autonomedia.core import origin as work_origin
    from autonomedia.core.database import (
        OPERATOR_PROVIDER,
        get_idea,
        idea_origin,
        list_brands,
        published_bodies,
    )

    platform = item["platform"]
    if item.get("media") or item.get("media_id"):
        return "drafts with an image always wait for the operator"
    if first_post.confirmed(platform) is None:
        return "the platform's first post is not confirmed"
    # Audit v3.0 A1: a draft of someone else's idea counts in that author's
    # scope; only text the operator typed may sit in the operator's scope.
    author = idea_origin(item["idea_id"])
    drafted_as = item.get("origin") or work_origin.OPERATOR
    typed = item.get("provider") == OPERATOR_PROVIDER
    if drafted_as == work_origin.OPERATOR and author != drafted_as and not typed:
        return f"the idea was written by {author}, not {drafted_as}"
    idea = get_idea(item["idea_id"]) or {}
    body = str(item.get("body") or "")
    if _NOSTR.search(body):
        return "nostr: references always wait for the operator"
    links = links_in(body)
    if idea.get("link_url"):
        links |= links_in(str(idea["link_url"])) or {
            normalize_link(str(idea["link_url"]))
        }
    if links:
        known: set[str] = set()
        for published in published_bodies():
            known |= links_in(published)
        new = sorted(links - known)
        if new:
            return f"link new to the ledger: {new[0]}"
    handles_known = {
        str(handles[platform]["username"]).lstrip("@").lower()
        for brand in list_brands(include_archived=False)
        if (handles := brand.get("handles") or {}).get(platform)
    }
    mentions, _tags, _link = text_facts(body)
    for mention in mentions:
        if mention.lstrip("@").lower() not in handles_known:
            return f"handle not in the Brand Ledger: {mention}"
    if events.recent(1, kinds=["idea.edited"], idea_id=item["idea_id"]):
        return "the operator edited this idea"
    return None


def auto_approve(key: str) -> list[str]:
    """Auto-approve the scope's queued passing drafts, up to today's cap."""
    from autonomedia import review
    from autonomedia.core import events
    from autonomedia.core.database import auto_approved_since, mark_auto_approved

    def still_on() -> bool:
        return key in delegated()

    day_ago = (_now() - timedelta(hours=24)).isoformat()
    used = sum(
        1
        for row in auto_approved_since(day_ago)
        if confidence.scope_key(row["origin"], row["platform"], row["kind"]) == key
    )
    room = settings.confidence_daily_cap - used
    approved: list[str] = []
    if room <= 0:
        return approved
    items = sorted(
        (item for item in review.queue() if item["scope"] == key and item["ok"]),
        key=lambda item: item["created_at"] or "",
    )
    for item in items:
        if len(approved) >= room:
            break
        if item.get("refreshes") or excluded(item) is not None:
            continue
        veto_until = (
            _now() + timedelta(hours=settings.confidence_veto_hours)
        ).isoformat()
        if not still_on():
            break  # switched off mid-run (audit v3.0 A2)
        if mark_auto_approved(item["id"], veto_until, still=still_on) is None:
            continue
        approved.append(item["id"])
        events.record(
            "confidence.auto_approved",
            platform=item["platform"],
            idea_id=item["idea_id"],
            content_id=item["id"],
            scope=key,
            veto_until=veto_until,
        )
    return approved


def run() -> dict[str, Any]:
    """Demote what must drop, then auto-approve for every delegated scope."""
    result: dict[str, Any] = {"demoted": {}, "approved": {}}
    for key, entry in sorted(delegated().items()):
        on_at = _parse(entry.get("on_at"))
        reason = "no switch-on time" if on_at is None else demotion_reason(key, on_at)
        if reason is not None:
            demote(key, reason)
            result["demoted"][key] = reason
            continue
        approved = auto_approve(key)
        if approved:
            result["approved"][key] = approved
    return result


# --- reads ----------------------------------------------------------------------
def waiting() -> list[dict[str, Any]]:
    """Auto-approved drafts still inside their veto window, soonest first."""
    from autonomedia.core.database import auto_approved_since

    now = _now()
    since = (now - timedelta(hours=settings.confidence_veto_hours + 1)).isoformat()
    rows = [
        row
        for row in auto_approved_since(since)
        if row["approved_at"] and (_parse(row["veto_until"]) or now) > now
    ]
    return sorted(rows, key=lambda row: str(row["veto_until"]))


def show() -> list[dict[str, Any]]:
    """Trusted and delegated scopes with their offer, today's count and the cap."""
    from autonomedia.core.database import auto_approved_since

    on = delegated()
    day_ago = (_now() - timedelta(hours=24)).isoformat()
    today: dict[str, int] = {}
    for row in auto_approved_since(day_ago):
        key = confidence.scope_key(row["origin"], row["platform"], row["kind"])
        today[key] = today.get(key, 0) + 1
    found = []
    for key, entry in sorted(confidence.stored().items()):
        if entry["band"] < confidence.TRUSTED and key not in on:
            continue
        origin, platform, kind = _split(key)
        found.append(
            {
                "scope": key,
                "origin": origin,
                "platform": platform,
                "kind": kind,
                "band": DELEGATED_BAND if key in on else entry["band"],
                "delegated": key in on,
                "on_at": on.get(key, {}).get("on_at"),
                "offer": offer(key),
                "auto_approved_today": today.get(key, 0),
                "daily_cap": settings.confidence_daily_cap,
                "veto_hours": settings.confidence_veto_hours,
            }
        )
    return found


__all__ = [
    "DELEGATED_BAND",
    "MIN_ENGAGEMENT_POSTS",
    "auto_approve",
    "delegate",
    "delegated",
    "demote",
    "demotion_reason",
    "engagement",
    "excluded",
    "links_in",
    "normalize_link",
    "offer",
    "run",
    "show",
    "troubles_since",
    "waiting",
]
