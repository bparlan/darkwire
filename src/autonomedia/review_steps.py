"""Review one idea at a time (UX plan §4.2, M36S1).

``review.queue()`` lists every draft; this module turns it into steps, one
idea each, that ask only what is still needed:

* one text per platform, the newest draft; older ones come along as spares;
* no platform that is turned off, or that already has an approved text
  waiting to post.

Ideas with a failed check come first, then the ones due soonest.
:func:`decide` applies one step and :func:`undo` takes it back while nothing
was posted. Where the platform has posted the idea before, the operator may keep
that text instead of the new one (M36S3). Nothing here publishes.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia import review
from autonomedia.content import audiences
from autonomedia.content.changes import changed_words
from autonomedia.content.checks import check_variant
from autonomedia.content.checks import failed as failing
from autonomedia.content.render import (
    DISCLOSURE,
    draft_length,
    draft_limit,
    idea_envelope,
    without_disclosure,
)
from autonomedia.content.texts import size_of
from autonomedia.core.config import PLATFORM_META, settings
from autonomedia.core.content_state import (
    APPROVED,
    ARCHIVED,
    DRAFT,
    ELIGIBLE,
    FAILED,
    NEEDS_REVIEW,
    PAUSED,
    PUBLISHED,
)
from autonomedia.core.database import (
    OPERATOR_PROVIDER,
    ContentNotRejectable,
    _spec_number,
    approve_content,
    get_content,
    get_idea,
    get_text,
    last_posts,
    list_categories,
    list_contents,
    reject_content,
    return_to_review,
    save_content,
)
from autonomedia.core.targets import idea_targets
from autonomedia.core.timeutil import parse_utc
from autonomedia.lifecycle import with_states
from autonomedia.scheduler.pacing import NO_REUSE_PLATFORMS, reuse_from

#: An approved text that has not been posted: the platform needs no other.
_READY = frozenset({APPROVED, ELIGIBLE})
_ORDER = {name: position for position, name in enumerate(PLATFORM_META)}
#: What Review says about a platform, the first that fits (a pair may have
#: several drafts); its own words for the other cases are in :func:`_platforms`.
_SHOWN_STATES = (
    (APPROVED, _READY),
    (PAUSED, {PAUSED}),
    ("problem", {NEEDS_REVIEW, FAILED}),
    ("posted", {PUBLISHED}),
    ("dropped", {ARCHIVED}),
)
NOT_WAITING = "no longer waiting for review"
#: What :func:`standing` says about a platform of an idea.
STANDS_READY = "ready"
STANDS_REVIEW = "review"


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


def standing() -> dict[str, dict[str, str]]:
    """Per idea and platform: ``ready`` or ``review``, by the rule Review uses.

    ``ready`` is an approved text not posted yet, ``review`` a draft that waits
    for the operator. A platform that is turned off has nothing to review.
    """
    rows = with_states(list_contents(latest_only=True, limit=None))
    found: dict[str, dict[str, str]] = {}
    for idea_id, platform in pairs(rows, settings.publishable_platforms):
        found.setdefault(idea_id, {})[platform] = STANDS_REVIEW
    for row in rows:
        if row["state"] in _READY:
            found.setdefault(row["idea_id"], {})[row["platform"]] = STANDS_READY
    return found


def ideas_waiting(rows: Iterable[dict[str, Any]]) -> int:
    """How many ideas have a text to review: the number on the Review button."""
    return len({idea for idea, _ in pairs(rows, settings.publishable_platforms)})


def _due(
    idea: dict[str, Any],
    platforms: Iterable[str],
    last: dict[tuple[str, str], dict[str, Any]],
) -> datetime:
    """When the idea can first use one of these texts; long past = right away."""
    planned = parse_utc(idea.get("scheduled_at"))
    rest = timedelta(hours=float(idea.get("cooldown_hours") or 0))
    never = datetime.min.replace(tzinfo=UTC)
    dates = []
    for platform in platforms:
        posted = parse_utc(last.get((idea["id"], platform), {}).get("at"))
        dates.append(posted + rest if posted else planned or never)
    return min(dates, default=never)


def _keep_problem(
    idea: dict[str, Any], platform: str, post: dict[str, Any] | None
) -> str | None:
    """Why the text last posted on ``platform`` cannot be used again."""
    if post is None or post["body"] is None:
        return "nothing was posted here before"
    if platform in NO_REUSE_PLATFORMS:
        return f"{PLATFORM_META[platform].label} does not allow the same text twice"
    envelope = idea_envelope(idea)
    broken = failing(
        check_variant(
            post["body"],
            platform=platform,
            link=envelope["link"],
            referral=envelope["referral"],
        )
    )
    if broken:
        return f"the old text fails a check: {', '.join(c.name for c in broken)}"
    if envelope["disclose"] and DISCLOSURE not in post["body"].split():
        return f"the old text has no {DISCLOSURE}"
    if not envelope["disclose"] and without_disclosure(post["body"]) != post["body"]:
        return f"the old text carries {DISCLOSURE}"
    return None


def _posted(
    idea: dict[str, Any], draft: dict[str, Any], post: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The text a new draft follows, for *old | new*; ``None`` on a first post.

    ``keep_from`` is when the old text may go out again, or ``None`` with the
    reason in ``keep_problem``.
    """
    if post is None or post["body"] is None:
        return None
    problem = _keep_problem(idea, draft["platform"], post)
    again = None if problem else reuse_from(draft["platform"], post["at"])
    return {
        "at": post["at"],
        "keep_from": again.isoformat() if again else None,
        "keep_problem": problem,
        "changes": changed_words(post["body"], draft["body"]),
    }


def _platforms(
    idea: dict[str, Any],
    reviewed: Collection[str],
    states: dict[str, set[str]],
    last: dict[tuple[str, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Every platform of the idea, or that is on, and where its text stands.

    ``state`` is ``review`` (a draft of this step), ``off`` (platform turned
    off), ``approved``, ``paused``, ``problem`` (the last post failed or needs a
    check), ``posted``, ``dropped``, ``none`` (no text yet) or ``unused`` (on,
    but the idea does not go there).
    """
    targets = set(idea_targets(idea.get("platforms"))) | set(reviewed)
    switched_on = settings.publishable_platforms
    found = []
    for name in sorted(targets | set(switched_on), key=lambda n: _ORDER.get(n, 99)):
        if name in reviewed:
            state = "review"
        elif name not in targets:
            state = "unused"
        elif name not in switched_on:
            state = "off"
        else:
            has = states.get(name, set())
            state = next((word for word, fits in _SHOWN_STATES if has & fits), "none")
        posted = last.get((idea["id"], name), {}).get("at")
        found.append(
            {"platform": name, "size": size_of(name), "state": state, "at": posted}
        )
    return found


def _texts(drafts: list[dict[str, Any]]) -> dict[str, str]:
    """The shared texts these drafts were made from: ``{text_id: wording}``."""
    ids = dict.fromkeys(d["text_id"] for d in drafts if d["text_id"])
    return {key: row["body"] for key in ids if (row := get_text(key)) is not None}


def _shareable(drafts: list[dict[str, Any]]) -> list[str]:
    """Drafts one text per size could replace, when the operator asks for it.

    A size counts when its platforms have more than one wording between them.
    Once a text is shared, a platform the operator changed by hand is no reason
    to ask again, and is left out. So is one with an audience: its text is its own.
    """
    own = audiences.active()
    sizes: dict[str, list[dict[str, Any]]] = {}
    for draft in drafts:
        if draft["platform"] not in own:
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
    states: dict[str, dict[str, set[str]]] = {}
    for row in rows:
        there = states.setdefault(row["idea_id"], {})
        there.setdefault(row["platform"], set()).add(row["state"])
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
    last = last_posts(per_idea.keys())
    now = datetime.now(UTC)
    found: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for owner, drafts in per_idea.items():
        idea = get_idea(owner)
        if idea is None:
            continue
        drafts.sort(key=lambda d: _ORDER.get(d["platform"], len(_ORDER)))
        for draft in drafts:
            draft["posted"] = _posted(idea, draft, last.get((owner, draft["platform"])))
        due = _due(idea, [d["platform"] for d in drafts], last)
        failing = any(not draft["ok"] for draft in drafts)
        step = {
            "idea_id": owner,
            "topic": idea.get("topic") or owner,
            "category": labels.get(idea.get("type"), idea.get("type")),
            "link_url": idea.get("link_url"),
            "source_text": idea.get("base_content") or "",
            # Its id only: agents may read steps, never a note.
            "source_note_id": idea.get("source_note_id"),
            "due_at": due.isoformat() if due > now else None,
            "texts": _texts(drafts),
            "shareable": _shareable(drafts),
            "platforms": _platforms(
                idea, {d["platform"] for d in drafts}, states.get(owner, {}), last
            ),
            "drafts": drafts,
        }
        order = (not failing, due, str(idea.get("created_at") or ""), owner)
        found.append((order, step))
    return [step for _, step in sorted(found, key=lambda pair: pair[0])]


def _keep_posted(idea: dict[str, Any], draft: dict[str, Any]) -> str:
    """Approve the text last posted on the draft's platform instead of the draft.

    The old text becomes a new row, because a posted row is spent; the draft is
    rejected. The scheduler lets it out only when ``pacing.reuse_from`` allows.

    Raises:
        ValueError: the old text cannot be used again; nothing changes.
    """
    platform = draft["platform"]
    post = last_posts([idea["id"]]).get((idea["id"], platform))
    problem = _keep_problem(idea, platform, post)
    old = get_content(str(post["content_id"])) if post and not problem else None
    if old is None:
        raise ValueError(problem or "the old text is gone")
    row = save_content(
        idea["id"],
        platform,
        old["body"],
        provider=old["provider"],
        model=old["model"],
        new_line=True,
        text_id=old["text_id"],
    )
    try:
        approve_content(row["id"])
    except ValueError:  # its image has no alt text
        reject_content(row["id"])
        raise
    reject_content(draft["id"])
    return str(row["id"])


def decide(
    idea_id: str,
    approve: Iterable[str],
    reject: Iterable[str] = (),
    anyway: Iterable[str] = (),
    keep: Iterable[str] = (),
) -> dict[str, Any]:
    """Approve and reject drafts of one idea in one step.

    For a draft in ``keep`` the text last posted on its platform is used again
    and the draft is rejected; ``kept`` pairs the draft (``old``) with the row
    that carries the kept text (``new``).

    A draft whose checks fail is approved only when it is also in ``anyway``:
    the operator saw the failure and chose it. A draft that is no longer in
    review, or cannot be approved, is skipped with the reason and does not
    stop the others.

    Raises:
        ValueError: a draft is in more than one of ``approve``, ``reject`` and
            ``keep``.
    """
    wanted, unwanted = list(dict.fromkeys(approve)), list(dict.fromkeys(reject))
    keeping = list(dict.fromkeys(keep))
    every = [*wanted, *unwanted, *keeping]
    if twice := {content_id for content_id in every if every.count(content_id) > 1}:
        raise ValueError(f"decided in two ways: {', '.join(sorted(twice))}")
    idea = get_idea(idea_id) or {}
    knowingly = set(anyway)
    waiting = {item["id"]: item for item in review.queue(idea_id)}
    approved: list[str] = []
    rejected: list[str] = []
    kept: list[dict[str, str]] = []
    skipped: list[dict[str, Any]] = []
    for content_id in every:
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
            if content_id in keeping:
                new = _keep_posted(idea, item)
                kept.append({"old": content_id, "new": new})
                continue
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
        "kept": kept,
        "skipped": skipped,
    }


def undo(content_ids: Iterable[str], kept_texts: Iterable[str] = ()) -> dict[str, Any]:
    """Put decided drafts back in review; a draft already posting stays.

    ``kept_texts`` are the rows :func:`decide` stored for old texts it kept:
    they are withdrawn. One that is posting stays, and so does the draft it was
    chosen over.
    """
    wanted, texts = list(dict.fromkeys(content_ids)), list(dict.fromkeys(kept_texts))
    withdrawn = return_to_review(texts)
    for content_id in withdrawn:
        reject_content(content_id)
    staying = [
        row for key in texts if key not in withdrawn and (row := get_content(key))
    ]
    taken = {(row["idea_id"], row["platform"]) for row in staying}
    free = [
        key
        for key in wanted
        if not (row := get_content(key))
        or (row["idea_id"], row["platform"]) not in taken
    ]
    returned = return_to_review(free)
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
    "STANDS_READY",
    "STANDS_REVIEW",
    "ideas_waiting",
    "standing",
    "pairs",
    "restore_text",
    "restore_texts",
    "steps",
    "undo",
]
