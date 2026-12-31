"""Two texts per idea instead of one per platform (M36S2).

The short text goes to the micro-blogs, the long one to LinkedIn and Facebook.
The model writes each once, with brands as ``@Name``; it is stored with
``{{brand:key}}`` tokens, and code turns it into every platform's draft with
that platform's handle or hashtag, tags and link. So the operator reads two
texts, and each platform still has its own draft to approve, drop or change.

A size with only one target platform has nothing to share: that platform keeps
its own rewrite (``content/drafts.py``). So does a platform with an audience
(``content/audiences.py``, M49): it leaves the shared text to the others.
"""

from __future__ import annotations

import asyncio
import re
import weakref
from collections.abc import Iterable, Mapping
from typing import Any

from openai import OpenAIError

from autonomedia.ai.freellmapi import (
    GATEWAY_PROVIDER,
    Revision,
    Rewrite,
    RewriteError,
    rewrite_shared,
)
from autonomedia.content import audiences, drafts
from autonomedia.content.brand_usage import MENTION
from autonomedia.content.brands import BRAND_TOKEN
from autonomedia.content.checks import check_variant
from autonomedia.content.checks import failed as failing
from autonomedia.content.mentions import Ledger
from autonomedia.content.render import body_room, draft_length
from autonomedia.core.database import (
    LONG,
    OPERATOR_PROVIDER,
    SHORT,
    create_text,
    current_text,
    drop_unused_text,
    get_content,
    get_text,
    latest_content,
    published_texts,
)
from autonomedia.core.targets import idea_targets

#: Platforms that get the long text; every other platform gets the short one.
LONG_PLATFORMS = frozenset({"linkedin", "facebook_pages"})
#: Earlier posts shown to the model, so a new text does not repeat them.
AVOID_LIMIT = 6


class TextTooLong(ValueError):
    """The operator's text does not fit every platform it is for."""


def size_of(platform: str) -> str:
    """``long`` or ``short``: which of the idea's two texts ``platform`` gets."""
    return LONG if platform in LONG_PLATFORMS else SHORT


def peers(idea: dict[str, Any], platform: str) -> list[str]:
    """The idea's targets that share ``platform``'s text, itself included (sync)."""
    own = audiences.active()
    if platform in own:
        return [platform]
    size = size_of(platform)
    found = [
        name
        for name in idea_targets(idea["platforms"])
        if size_of(name) == size and name not in own
    ]
    return found if platform in found else [*found, platform]


# --- brands: tokens in storage, @Name for the model --------------------------------
def with_tokens(text: str, ledger: Ledger) -> str:
    """Every typed mention of an active brand as its ``{{brand:key}}`` token."""
    result = text
    for match in reversed(list(MENTION.finditer(text))):
        key = ledger.brand_for(match.group(0))
        if key is None or ledger.by_key[key.casefold()].get("archived_at"):
            continue
        result = f"{result[: match.start()]}{{{{brand:{key}}}}}{result[match.end() :]}"
    return result


def _name(ledger: Ledger, key: str) -> str:
    brand = ledger.by_key[key.casefold()]
    return str(brand.get("display_name") or brand["key"]).replace(" ", "")


def for_model(text: str, ledger: Ledger) -> tuple[str, dict[str, str]]:
    """``text`` with each token as ``@Name``, and ``{name: key}`` for the way back."""
    names: dict[str, str] = {}

    def show(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        if key.casefold() not in ledger.by_key:
            return match.group(0)  # unknown: the draft shows it as unresolved
        name = _name(ledger, key)
        names[name] = key
        return f"@{name}"

    return BRAND_TOKEN.sub(show, text), names


def from_model(text: str, names: Mapping[str, str], ledger: Ledger) -> str:
    """The model's text with tokens again.

    A brand it wrote without ``@`` gets its token at the first place it is
    named, so an official handle is never lost to a missing character.
    """
    result = with_tokens(text, ledger)
    for name, key in names.items():
        token = f"{{{{brand:{key}}}}}"
        if token.casefold() in result.casefold():
            continue
        plain = re.compile(rf"(?<![\w@/#])#?{re.escape(name)}(?!\w)", re.IGNORECASE)
        if found := plain.search(result):
            result = result[: found.start()] + token + result[found.end() :]
    return result


# --- does it fit everywhere --------------------------------------------------------
def _tightest(
    idea: dict[str, Any], platforms: Iterable[str], text: str
) -> tuple[str, int, int]:
    """The platform with the least room to spare: ``(platform, length, room)``."""
    worst: tuple[str, int, int] | None = None
    for platform in platforms:
        envelope, body, _warnings, tags, mentions, _ledger = drafts.prepare(
            idea, platform, text
        )
        length = draft_length(platform, body)
        room = body_room(
            platform,
            body,
            hashtags=tags,
            mentions=mentions,
            link=envelope["link"],
            disclose=envelope["disclose"],
            referral=envelope["referral"],
        )
        if worst is None or room - length < worst[2] - worst[1]:
            worst = (platform, length, room)
    assert worst is not None  # callers pass at least one platform
    return worst


async def _write(
    idea: dict[str, Any],
    size: str,
    platforms: list[str],
    avoid: list[str],
    revise: Revision | None = None,
) -> Rewrite:
    """The model's text for ``platforms``, with tokens; AI off: the idea's own."""
    ledger = await asyncio.to_thread(Ledger)
    source = with_tokens(drafts.source_text(idea), ledger)
    shown, names = for_model(source, ledger)
    if revise:
        now, more = for_model(with_tokens(revise.text, ledger), ledger)
        revise, names = Revision(now, revise.wish), {**more, **names}
    envelope = await asyncio.to_thread(drafts.idea_envelope, idea)

    own = await asyncio.to_thread(audiences.active) if len(platforms) == 1 else {}
    audience = own.get(platforms[0], "")

    async def measure(text: str) -> tuple[int, int]:
        stored = from_model(text, names, ledger)
        _, length, room = await asyncio.to_thread(_tightest, idea, platforms, stored)
        return length, room

    rewrite = await rewrite_shared(
        size,
        platforms,
        shown,
        measure=measure,
        topic=idea.get("topic") or "",
        hashtags=envelope["hashtags"],
        disclose=envelope["disclose"],
        referral=envelope["referral"],
        avoid=avoid,
        revise=revise,
        unnamed=drafts.tag_check(idea, envelope, platforms, ledger, revise, audience),
        audience=audience,
        **await asyncio.to_thread(drafts.voice, idea),
    )
    if rewrite.text == shown:  # AI off: the operator's own words
        return Rewrite(source, rewrite.provider, rewrite.model)
    return Rewrite(
        from_model(rewrite.text, names, ledger), rewrite.provider, rewrite.model
    )


# --- drafts from one text ----------------------------------------------------------
def _spread(
    idea: dict[str, Any],
    text_id: str | None,
    rewrite: Rewrite,
    replaces: Mapping[str, str | None],
    refreshes: Mapping[str, str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """One draft per platform from a stored text; and why a platform has none.

    ``refreshes`` names the posted draft each one follows: a new line, so that
    the posted draft stays as it is.
    """
    made: list[dict[str, Any]] = []
    failed: dict[str, str] = {}
    for platform, old in replaces.items():
        prepared = drafts.prepare(idea, platform, rewrite.text)
        try:
            row = drafts.finish(
                idea,
                platform,
                Rewrite(prepared[1], rewrite.provider, rewrite.model),
                prepared,
                replaces=old,
                text_id=text_id,
                new_line=refreshes is not None,
                refreshes=(refreshes or {}).get(platform),
            )
        except ValueError as exc:
            failed[platform] = str(exc)
            continue
        made.append(row)
    return made, failed


def _store(
    idea: dict[str, Any],
    size: str,
    rewrite: Rewrite,
    replaces: Mapping[str, str | None],
    refreshes: Mapping[str, str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Store the text and its drafts; nothing stays when no platform takes it."""
    text = create_text(
        idea["id"],
        size,
        rewrite.text,
        source=drafts.source_text(idea),
        provider=rewrite.provider,
        model=rewrite.model,
    )
    made, failed = _spread(idea, text["id"], rewrite, replaces, refreshes)
    if not made:
        drop_unused_text(text["id"])
    return made, failed


_locks: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[str, str], asyncio.Lock]
] = weakref.WeakKeyDictionary()


def _lock(idea_id: str, size: str) -> asyncio.Lock:
    """One writer per idea and size: a second request takes the first one's text."""
    per_loop = _locks.setdefault(asyncio.get_running_loop(), {})
    return per_loop.setdefault((idea_id, size), asyncio.Lock())


async def shared_draft(idea: dict[str, Any], platform: str) -> dict[str, Any]:
    """``platform``'s first draft: from the idea's current text, or a new one."""
    size = size_of(platform)
    async with _lock(idea["id"], size):
        text = await asyncio.to_thread(
            current_text, idea["id"], size, drafts.source_text(idea)
        )
        if text is not None:
            rewrite = Rewrite(text["body"], text["provider"], text["model"])
            made, failed = await asyncio.to_thread(
                _spread, idea, text["id"], rewrite, {platform: None}
            )
        else:
            sharing = await asyncio.to_thread(peers, idea, platform)
            rewrite = await _write(idea, size, sharing, [])
            made, failed = await asyncio.to_thread(
                _store, idea, size, rewrite, {platform: None}
            )
    if not made:
        raise ValueError(failed[platform])
    return made[0]


def _without_draft(idea: dict[str, Any]) -> list[str]:
    """The idea's target platforms that never had a draft."""
    return [
        platform
        for platform in idea_targets(idea["platforms"])
        if latest_content(idea["id"], platform) is None
    ]


def _swaps(
    made: list[dict[str, Any]], old: Mapping[str, str | None]
) -> list[dict[str, Any]]:
    """Which draft took the place of which (``None``: of nothing), for an undo."""
    return [
        {"platform": row["platform"], "old": old[row["platform"]], "new": row["id"]}
        for row in made
    ]


def _revision(
    idea: dict[str, Any], group: Mapping[str, dict[str, Any]], wish: str
) -> Revision:
    """The wording these drafts have now, without the added link, and the wish."""
    row = next(iter(group.values()))
    text = get_text(row["text_id"]) if row["text_id"] else None
    body = str(text["body"] if text else row["body"])
    link = str(idea.get("link_url") or "").strip()
    return Revision((body.replace(link, "") if link else body).strip(), wish)


def _groups(
    rows: list[dict[str, Any]], empty: list[str], own: Mapping[str, str]
) -> list[tuple[str, dict[str, dict[str, Any]], dict[str, str | None]]]:
    """Which drafts one text each replaces: ``(size, its rows, old id per platform)``.

    Platforms of a size share a text; one with an audience (``own``) stands
    alone. A platform of ``empty`` counts when its size is asked for at all.
    """
    found = []
    for size in (SHORT, LONG):
        asked = {
            row["platform"]: row for row in rows if size_of(row["platform"]) == size
        }
        if not asked:
            continue
        old: dict[str, str | None] = {name: row["id"] for name, row in asked.items()}
        old |= {name: None for name in empty if size_of(name) == size}
        shared = [name for name in old if name not in own]
        for names in (shared, *([name] for name in old if name in own)):
            if names:
                group = {name: asked[name] for name in names if name in asked}
                found.append((size, group, {name: old[name] for name in names}))
    return found


# --- the operator asks for new texts, or writes one --------------------------------
async def write_texts(
    idea: dict[str, Any],
    rows: list[dict[str, Any]],
    *,
    fresh: bool = False,
    fill: bool = False,
    wish: str = "",
) -> dict[str, Any]:
    """Write one new text per size in place of the given drafts of ``idea``.

    ``fill`` also gives the text to target platforms of that size that have no
    draft at all. ``fresh`` also avoids the wording of those drafts; earlier
    posts are always avoided. A platform with an audience gets a text of its own.
    ``wish`` is what the operator wants changed: the
    model then changes the current text instead of writing another one. A size
    with one platform gets that platform's own rewrite. One size failing leaves
    its drafts as they are and does not stop the other.
    """
    changed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    empty = await asyncio.to_thread(_without_draft, idea) if fill else []
    own = await asyncio.to_thread(audiences.active)
    for size, group, replaces in _groups(rows, empty, own):
        avoid = await asyncio.to_thread(published_texts, idea["id"], list(replaces))
        if fresh:
            avoid = [*(row["body"] for row in group.values()), *avoid]
        avoid = list(dict.fromkeys(avoid))[:AVOID_LIMIT]
        revise = None
        if wish and group:
            revise = await asyncio.to_thread(_revision, idea, group, wish)
            avoid = []  # the change starts from the current wording
        try:
            if len(replaces) == 1:
                ((platform, old),) = replaces.items()
                made = [
                    await drafts.rerender_draft(
                        idea,
                        platform,
                        replaces=old,
                        avoid=avoid or None,
                        revise=revise,
                    )
                ]
                refused: dict[str, str] = {}
            else:
                rewrite = await _write(idea, size, list(replaces), avoid, revise)
                made, refused = await asyncio.to_thread(
                    _store, idea, size, rewrite, replaces
                )
        except (RewriteError, OpenAIError, ValueError) as exc:
            failed.append({"platforms": list(replaces), "error": exc})
            continue
        changed += _swaps(made, replaces)
        failed += [
            {"platforms": [name], "error": ValueError(why)}
            for name, why in refused.items()
        ]
    return {"changed": changed, "failed": failed}


def _store_refresh(
    idea: dict[str, Any],
    size: str,
    rewrite: Rewrite,
    posted: Mapping[str, str],
    earlier: Mapping[str, list[str]],
    *,
    own: bool,
) -> list[dict[str, Any]]:
    """Check every platform's post first, then store them all, or nothing."""
    for platform in posted:
        prepared = drafts.prepare(idea, platform, rewrite.text)
        checks = check_variant(
            drafts.rendered(platform, prepared[1], prepared),
            platform=platform,
            link=prepared[0]["link"],
            earlier=earlier.get(platform, []),
            referral=prepared[0]["referral"],
        )
        if failing(checks):
            raise drafts.VariantRejected(platform, checks)
    replaces = dict.fromkeys(posted)
    if own:  # a text for one audience is nobody else's: no shared text is stored
        made, _ = _spread(idea, None, rewrite, replaces, posted)
    else:
        made, _ = _store(idea, size, rewrite, replaces, posted)
    return made


async def write_refresh(
    idea: dict[str, Any],
    size: str,
    posted: Mapping[str, str],
    *,
    avoid: list[str],
    earlier: Mapping[str, list[str]],
    own: bool = False,
) -> list[dict[str, Any]]:
    """One new text to follow the ``posted`` draft of each platform (M36S3).

    Written from the idea's own text, so its claims do not drift from refresh
    to refresh. ``own``: it is for one platform with an audience. ``earlier``
    holds what each platform's post must differ from.

    Raises:
        VariantUnavailable: the model did not write it, or a check failed.
        RewriteError: the model gave no usable text.
    """
    async with _lock(idea["id"], size):
        rewrite = await _write(idea, size, list(posted), avoid)
        if rewrite.provider != GATEWAY_PROVIDER:
            raise drafts.VariantUnavailable("the model did not write the refresh")
        return await asyncio.to_thread(
            _store_refresh, idea, size, rewrite, posted, earlier, own=own
        )


def edit_text(
    idea: dict[str, Any], rows: list[dict[str, Any]], body: str
) -> dict[str, Any]:
    """Store the operator's wording for several drafts at once (sync).

    Typed handles of known brands become tokens, so each platform gets its own.

    Raises:
        TextTooLong: it does not fit one of the platforms; nothing is stored.
    """
    text = with_tokens(body.strip(), Ledger())
    platforms: dict[str, str | None] = {row["platform"]: row["id"] for row in rows}
    platform, length, room = _tightest(idea, platforms, text)
    if length > room:
        raise TextTooLong(
            f"too long for {platform}: {length} characters, room for {room} "
            "with its link and tags"
        )
    made, failed = _store(
        idea,
        size_of(platform),
        Rewrite(text, OPERATOR_PROVIDER, OPERATOR_PROVIDER),
        platforms,
    )
    return {
        "changed": _swaps(made, platforms),
        "failed": [
            {"platforms": [name], "error": ValueError(why)}
            for name, why in failed.items()
        ],
    }


def rows_of(idea_id: str, content_ids: Iterable[str]) -> list[dict[str, Any]]:
    """The live drafts ``content_ids`` names, all of ``idea_id``.

    Raises:
        ValueError: one is unknown, replaced, or of another idea.
    """
    rows = []
    for content_id in dict.fromkeys(content_ids):
        row = get_content(content_id)
        if row is None or row["idea_id"] != idea_id or not row["is_latest"]:
            raise ValueError(f"{content_id} is not a current draft of {idea_id}")
        rows.append(row)
    return rows


__all__ = [
    "LONG_PLATFORMS",
    "TextTooLong",
    "edit_text",
    "peers",
    "rows_of",
    "shared_draft",
    "size_of",
    "write_texts",
]
