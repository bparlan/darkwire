"""Review one idea at a time (UX plan §4.2, M36S1).

``review.queue()`` lists every draft; this module turns it into steps, one
idea each, that ask only what is still needed:

* one text per platform, the newest draft; older ones come along as spares;
* no platform that is turned off, or that already has an approved text
  waiting to post.

Ideas with a failed check come first, then the ones due soonest.
:func:`decide` applies one step and :func:`undo` takes it back while nothing
was posted. Nothing here publishes.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia import review
from autonomedia.content.render import draft_length, draft_limit
from autonomedia.content.texts import size_of
from autonomedia.core.config import PLATFORM_META, settings
from autonomedia.core.content_state import APPROVED, DRAFT, ELIGIBLE
from autonomedia.core.database import (
    OPERATOR_PROVIDER,
    ContentNotRejectable,
    _db_lock,
    _spec_number,
    approve_content,
    get_content,
    get_idea,
    get_pool,
    get_text,
    list_categories,
    list_contents,
    reject_content,
    return_to_review,
    save_content,
)
from autonomedia.core.timeutil import parse_utc
from autonomedia.lifecycle import with_states

#: An approved text that has not been posted: the platform needs no other.
_READY = frozenset({APPROVED, ELIGIBLE})
_ORDER = {name: position for position, name in enumerate(PLATFORM_META)}
NOT_WAITING = "no longer waiting for review"


def pairs(
    rows: Iterable[dict[str, Any]], switched_on: Collection[str]
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Drafts still needed per (idea, platform), newest first; pure.

    ``rows`` are live drafts with their ``state``.
    """
    ready: set[tuple[str, str]] = set()
    found: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        pair = (row["idea_id"], row["platform"])
        if row["platform"] not in switched_on:
            continue
        if row["state"] in _READY:
            ready.add(pair)
        elif row["state"] == DRAFT:
            found.setdefault(pair, []).append(row)
    return {
        pair: sorted(drafts, key=lambda d: _spec_number(d["spec_id"]), reverse=True)
        for pair, drafts in found.items()
        if pair not in ready
    }


def ideas_waiting(rows: Iterable[dict[str, Any]]) -> int:
    """How many ideas have a text to review: the number on the Review button."""
    return len({idea for idea, _ in pairs(rows, settings.publishable_platforms)})


def _last_posts(idea_ids: Collection[str]) -> dict[tuple[str, str], str]:
    """When each (idea, platform) last posted, as stored."""
    if not idea_ids:
        return {}
    marks = ", ".join("?" for _ in idea_ids)
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT idea_id, platform, MAX(last_posted_at) AS at "
                "FROM post_history WHERE status = 'published' "
                f"AND idea_id IN ({marks}) GROUP BY idea_id, platform",
                sorted(idea_ids),
            )
            .fetchall()
        )
    return {(row["idea_id"], row["platform"]): row["at"] for row in rows}


def _due(
    idea: dict[str, Any], platforms: Iterable[str], last: dict[tuple[str, str], str]
) -> datetime:
    """When the idea can first use one of these texts; long past = right away."""
    planned = parse_utc(idea.get("scheduled_at"))
    rest = timedelta(hours=float(idea.get("cooldown_hours") or 0))
    never = datetime.min.replace(tzinfo=UTC)
    dates = []
    for platform in platforms:
        posted = parse_utc(last.get((idea["id"], platform)))
        dates.append(posted + rest if posted else planned or never)
    return min(dates, default=never)


def _texts(drafts: list[dict[str, Any]]) -> dict[str, str]:
    """The shared texts these drafts were made from: ``{text_id: wording}``."""
    ids = dict.fromkeys(d["text_id"] for d in drafts if d["text_id"])
    return {key: row["body"] for key in ids if (row := get_text(key)) is not None}


def _shareable(drafts: list[dict[str, Any]]) -> list[str]:
    """Drafts one text per size could replace, when the operator asks for it.

    A size counts when its platforms have more than one wording between them.
    Once a text is shared, a platform the operator changed by hand is no reason
    to ask again, and is left out.
    """
    sizes: dict[str, list[dict[str, Any]]] = {}
    for draft in drafts:
        sizes.setdefault(size_of(draft["platform"]), []).append(draft)
    found: list[str] = []
    for group in sizes.values():
        if any(draft["text_id"] for draft in group):
            group = [d for d in group if d["provider"] != OPERATOR_PROVIDER]
        if len({draft["text_id"] or draft["id"] for draft in group}) > 1:
            found += [draft["id"] for draft in group]
    return found


def steps(
    idea_id: str | None = None, *, items: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """The ideas to review, in order, each with one draft per platform.

    A draft carries its checks, length and ``older`` spares. ``due_at`` is
    ``None`` when the idea can post right away. ``items`` is a review queue
    already read.
    """
    queued = {
        item["id"]: item for item in (review.queue(idea_id) if items is None else items)
    }
    rows = [
        row
        for row in with_states(list_contents(latest_only=True, limit=None))
        if idea_id is None or row["idea_id"] == idea_id
    ]
    per_idea: dict[str, list[dict[str, Any]]] = {}
    for (owner, platform), drafts in pairs(
        rows, settings.publishable_platforms
    ).items():
        known = [queued[draft["id"]] for draft in drafts if draft["id"] in queued]
        if not known:
            continue
        newest, *older = known
        per_idea.setdefault(owner, []).append(
            {
                **newest,
                "size": size_of(platform),
                "chars": draft_length(platform, newest["body"]),
                "limit": draft_limit(platform),
                "older": [
                    {key: item[key] for key in ("id", "spec_id", "body", "ok")}
                    for item in older
                ],
            }
        )
    labels = {row["key"]: row["label"] for row in list_categories()}
    last = _last_posts(per_idea.keys())
    now = datetime.now(UTC)
    found: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for owner, drafts in per_idea.items():
        idea = get_idea(owner)
        if idea is None:
            continue
        drafts.sort(key=lambda d: _ORDER.get(d["platform"], len(_ORDER)))
        due = _due(idea, [d["platform"] for d in drafts], last)
        failing = any(not draft["ok"] for draft in drafts)
        step = {
            "idea_id": owner,
            "topic": idea.get("topic") or owner,
            "category": labels.get(idea.get("type"), idea.get("type")),
            "link_url": idea.get("link_url"),
            "source_text": idea.get("base_content") or "",
            "due_at": due.isoformat() if due > now else None,
            "texts": _texts(drafts),
            "shareable": _shareable(drafts),
            "drafts": drafts,
        }
        order = (not failing, due, str(idea.get("created_at") or ""), owner)
        found.append((order, step))
    return [step for _, step in sorted(found, key=lambda pair: pair[0])]


def decide(
    idea_id: str,
    approve: Iterable[str],
    reject: Iterable[str] = (),
    anyway: Iterable[str] = (),
) -> dict[str, Any]:
    """Approve and reject drafts of one idea in one step.

    A draft whose checks fail is approved only when it is also in ``anyway``:
    the operator saw the failure and chose it. A draft that is no longer in
    review, or cannot be approved, is skipped with the reason and does not
    stop the others.

    Raises:
        ValueError: a draft is in both ``approve`` and ``reject``.
    """
    wanted, unwanted = list(dict.fromkeys(approve)), list(dict.fromkeys(reject))
    if both := set(wanted) & set(unwanted):
        raise ValueError(f"both approved and rejected: {', '.join(sorted(both))}")
    knowingly = set(anyway)
    waiting = {item["id"]: item for item in review.queue(idea_id)}
    approved: list[str] = []
    rejected: list[str] = []
    skipped: list[dict[str, Any]] = []
    for content_id in [*wanted, *unwanted]:
        item = waiting.get(content_id)
        entry: dict[str, Any] = {
            "id": content_id,
            "platform": item["platform"] if item else None,
            "failed": [],
        }
        if item is None:
            skipped.append({**entry, "reason": NOT_WAITING})
            continue
        accept = content_id in wanted
        failed = [check["name"] for check in item["checks"] if not check["ok"]]
        if accept and failed and content_id not in knowingly:
            reason = f"a check failed: {', '.join(failed)}"
            skipped.append({**entry, "failed": failed, "reason": reason})
            continue
        try:
            row = approve_content(content_id) if accept else reject_content(content_id)
        except (ContentNotRejectable, ValueError, sqlite3.Error) as exc:
            skipped.append({**entry, "reason": str(exc)})
            continue
        if row is None:
            skipped.append({**entry, "reason": NOT_WAITING})
            continue
        (approved if accept else rejected).append(content_id)
    return {
        "idea_id": idea_id,
        "approved": approved,
        "rejected": rejected,
        "skipped": skipped,
    }


def undo(content_ids: Iterable[str]) -> dict[str, Any]:
    """Put decided drafts back in review; a draft already posting stays."""
    wanted = list(dict.fromkeys(content_ids))
    returned = return_to_review(wanted)
    kept = [content_id for content_id in wanted if content_id not in returned]
    return {"returned": returned, "kept": kept}


def restore_text(content_id: str, replaces: str) -> dict[str, Any] | None:
    """Store an earlier draft's text again in place of ``replaces``.

    The undo of an edit or a new version. Rows never change, so the old text
    becomes a new row with its own writer and waits for review.

    Raises:
        ValueError: ``replaces`` is not a draft of the same idea and platform.
    """
    old = get_content(content_id)
    if old is None:
        return None
    return save_content(
        old["idea_id"],
        old["platform"],
        old["body"],
        provider=old["provider"],
        model=old["model"],
        replaces=replaces,
        text_id=old["text_id"],
    )


def restore_texts(pairs: Iterable[tuple[str | None, str]]) -> dict[str, Any]:
    """Undo a change of several drafts: ``(earlier draft, its replacement)`` each.

    With no earlier draft the new one is rejected (kept, never posted). A
    replacement that is no longer current, or was decided on, is left (``kept``).
    ``restored`` maps each earlier draft to the row that carries its text now:
    an older undo step has to name that row.
    """
    restored: dict[str, str] = {}
    kept: list[str] = []
    for old, new in pairs:
        now = get_content(new)
        if now is None or not now["is_latest"] or now["approved_at"]:
            kept.append(new)
            continue
        try:
            row = restore_text(old, new) if old else reject_content(new)
        except ValueError:
            row = None
        if row is None:
            kept.append(new)
        else:
            restored[old or new] = row["id"]
    return {"restored": restored, "kept": kept}


__all__ = [
    "decide",
    "ideas_waiting",
    "pairs",
    "restore_text",
    "restore_texts",
    "steps",
    "undo",
]
