"""The one rule that decides which text a platform will receive.

The scheduler types the draft this module returns and the preview endpoint shows
it, so both sides cannot drift: an existing draft row wins, and only a first use
rewrites the idea through the model, formats it and stores it.

Brand tokens resolve *before* rewriting and storage, so a stored body already
contains the platform's username or hashtag; fallback hashtags also join the
renderer envelope so a rewrite cannot drop them. An unknown token survives as a
visible marker and an accompanying warning.
"""

import asyncio
from collections.abc import Iterable
from typing import Any

from autonomedia.ai.freellmapi import (
    GATEWAY_PROVIDER,
    Revision,
    Unnamed,
    rewrite_for_platform,
)
from autonomedia.content import audiences
from autonomedia.content.brands import resolve_brands_with_tags
from autonomedia.content.checks import Check, check_variant, failed
from autonomedia.content.mentions import (
    Ledger,
    guard_mentions,
    ledger_mentions,
    unnamed_tags,
)
from autonomedia.content.render import (
    draft_length,
    draft_limit,
    idea_envelope,
    render_draft,
)
from autonomedia.core.config import settings
from autonomedia.core.database import latest_content, save_content, site_post_at


def _decorate(
    row: dict[str, Any],
    platform: str,
    warnings: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    body = row.get("body") or ""
    return {
        **row,
        "warnings": warnings or [],
        "chars": draft_length(platform, body),
        "limit": draft_limit(platform),
    }


class VariantUnavailable(RuntimeError):
    """The model did not write a fresh variant, so nothing was stored."""


class VariantRejected(VariantUnavailable):
    """A variant failed a mechanical check (P4.2), so nothing was stored."""

    def __init__(self, platform: str, checks: list[Check]) -> None:
        self.checks = checks
        names = ", ".join(f"{c.name} ({c.detail})" for c in failed(checks))
        super().__init__(f"the {platform} variant failed: {names}")


async def _generate_draft(
    idea: dict[str, Any],
    platform: str,
    *,
    avoid: list[str] | None = None,
    new_line: bool = False,
    earlier: list[str] | None = None,
    replaces: str | None = None,
    revise: Revision | None = None,
) -> dict[str, Any]:
    """Resolve handles, rewrite, render and store one new draft spec.

    ``replaces`` names the variant this one continues (default: the pair's
    newest live row), so an older variant line can be redrafted too.

    With ``new_line`` (a reserve variant) the model must have written it (the
    verbatim template would repeat earlier text, which D3 forbids) and it must
    pass every mechanical check against ``earlier`` (P4.2) to be stored.
    """
    # Brand and ledger reads, rendering and the save touch SQLite: they run in
    # a worker thread around the model call (audit v2.0 E1).
    prepared = await asyncio.to_thread(prepare, idea, platform)
    envelope, source, warnings, hashtags, mentions, ledger = prepared
    audience = (await asyncio.to_thread(audiences.active)).get(platform, "")
    rewrite = await rewrite_for_platform(
        platform,
        source,
        topic=idea.get("topic") or "",
        hashtags=hashtags,
        mentions=mentions,
        link=envelope["link"],
        disclose=envelope["disclose"],
        referral=envelope["referral"],
        avoid=avoid,
        revise=revise,
        unnamed=tag_check(idea, envelope, [platform], ledger, revise, audience),
        audience=audience,
        **await asyncio.to_thread(voice, idea),
    )
    if new_line and rewrite.provider != GATEWAY_PROVIDER:
        raise VariantUnavailable(
            f"the model did not write a {platform} variant (got {rewrite.provider})"
        )
    return await asyncio.to_thread(
        finish,
        idea,
        platform,
        rewrite,
        prepared,
        replaces=replaces,
        new_line=new_line,
        earlier=earlier if earlier is not None else avoid or [],
    )


_Prepared = tuple[
    dict[str, Any], str, list[dict[str, str]], list[str], list[str], Ledger
]


def source_text(idea: dict[str, Any]) -> str:
    """What a draft of ``idea`` is written from: its text, or topic and link."""
    text = str(idea.get("base_content") or "")
    if not text.strip() and idea.get("link_url"):
        # A bare-URL idea has no body left after extraction; its one line is
        # the topic plus the link, which the model (or the template) can carry.
        topic = (idea.get("topic") or "").strip()
        text = f"{topic}\n\n{idea['link_url']}".strip()
    return text


def voice(idea: dict[str, Any]) -> dict[str, Any]:
    """How the model writes ``idea``'s posts: the language, and how freely (sync).

    The text is the operator's own when it comes from a note or shares a post of
    their site.
    """
    link = str(idea.get("link_url") or "")
    return {
        "language": idea.get("post_language"),
        "own_words": bool(idea.get("source_note_id"))
        or (bool(link) and site_post_at(link) is not None),
    }


def tag_check(
    idea: dict[str, Any],
    envelope: dict[str, Any],
    platforms: Iterable[str],
    ledger: Ledger,
    revise: Revision | None = None,
    audience: str = "",
) -> Unnamed:
    """Finds the accounts a text tags that the operator did not name.

    Named is what the idea's text, topic or mentions say, the operator's
    rewrite notes for one of ``platforms``, its audience, or the change they ask for.
    """
    named = [
        source_text(idea),
        str(idea.get("topic") or ""),
        revise.wish if revise else "",
        audience,
        " ".join(f"@{str(name).lstrip('@')}" for name in envelope["mentions"]),
        *(settings.rewrite_hints.get(platform, "") for platform in platforms),
    ]
    return lambda text: unnamed_tags(text, named, ledger)


def prepare(idea: dict[str, Any], platform: str, text: str | None = None) -> _Prepared:
    """Resolve brands and official mentions for one draft (sync).

    ``text`` is the wording to prepare; by default the idea's own.
    """
    envelope = idea_envelope(idea)
    wording = source_text(idea) if text is None else text
    source, warnings, brand_hashtags = resolve_brands_with_tags(wording, platform)
    # Only official accounts are tagged: the imported Mentions field goes
    # through the ledger, and the finished body is guarded below.
    ledger = Ledger()
    mentions, mention_tags = ledger_mentions(envelope["mentions"], platform, ledger)
    hashtags = [*envelope["hashtags"], *brand_hashtags, *mention_tags]
    if text is None and not source.strip():
        raise ValueError("draft body is empty")
    return envelope, source, warnings, hashtags, mentions, ledger


def rendered(platform: str, text: str, prepared: _Prepared) -> str:
    """The exact post ``text`` becomes: tags, link and official mentions (sync).

    Raises:
        ValueError: it is empty, or too long for the platform.
    """
    envelope, _source, _warnings, hashtags, mentions, ledger = prepared
    body = render_draft(
        platform,
        text,
        hashtags=hashtags,
        mentions=mentions,
        link=envelope["link"],
        disclose=envelope["disclose"],
        referral=envelope["referral"],
        profile_dir=str(settings.profile_dir(platform)),
    ).strip()
    body, _ = guard_mentions(body, platform, ledger)
    if not body:
        raise ValueError("draft body is empty")
    length = draft_length(platform, body)
    if length > draft_limit(platform):
        raise ValueError(f"{platform} draft is {length} long after mentions")
    return body


def finish(
    idea: dict[str, Any],
    platform: str,
    rewrite: Any,
    prepared: _Prepared,
    *,
    replaces: str | None,
    new_line: bool = False,
    earlier: list[str] | None = None,
    text_id: str | None = None,
    refreshes: str | None = None,
) -> dict[str, Any]:
    """Render, guard, check and store the rewritten draft (sync)."""
    envelope, warnings = prepared[0], prepared[2]
    body = rendered(platform, rewrite.text, prepared)
    if new_line:
        checks = check_variant(
            body,
            platform=platform,
            link=envelope["link"],
            earlier=earlier or [],
            referral=envelope["referral"],
        )
        if failed(checks):
            raise VariantRejected(platform, checks)
    row = save_content(
        idea["id"],
        platform,
        body,
        provider=rewrite.provider,
        model=rewrite.model,
        replaces=replaces,
        new_line=new_line,
        text_id=text_id,
        refreshes=refreshes,
    )
    return _decorate(row, platform, warnings)


async def ensure_draft(idea: dict[str, Any], platform: str) -> dict[str, Any]:
    """Return the newest stored draft, rewriting and storing one on first use.

    Platforms of one size share a text (M36S2, ``content/texts.py``); a size
    with one target, and a platform with an audience (M49), gets its own rewrite.
    """
    from autonomedia.content import texts  # local: it builds on this module

    draft = await asyncio.to_thread(latest_content, idea["id"], platform)
    if draft is not None:
        return await asyncio.to_thread(_decorate, draft, platform)
    if len(await asyncio.to_thread(texts.peers, idea, platform)) > 1:
        return await texts.shared_draft(idea, platform)
    return await _generate_draft(idea, platform)


async def rerender_draft(
    idea: dict[str, Any],
    platform: str,
    *,
    replaces: str | None = None,
    avoid: list[str] | None = None,
    revise: Revision | None = None,
) -> dict[str, Any]:
    """Generated from the current handles and append the result as a new spec.

    ``replaces`` redrafts that exact variant; by default the newest one.
    ``avoid`` holds texts the new one must not be worded like; ``revise`` is
    the text to change and what the operator wants changed.
    """
    return await _generate_draft(
        idea, platform, replaces=replaces, avoid=avoid, revise=revise
    )


async def generate_variant(
    idea: dict[str, Any],
    platform: str,
    avoid: list[str],
    earlier: list[str] | None = None,
) -> dict[str, Any]:
    """Write one reserve variant: a new line, worded unlike ``avoid`` (D3, D11).

    It is stored only if it passes the checks against ``earlier`` (every
    stored body of the pair; ``avoid`` when not given).
    """
    return await _generate_draft(
        idea, platform, avoid=avoid, new_line=True, earlier=earlier
    )


__all__ = [
    "VariantRejected",
    "VariantUnavailable",
    "ensure_draft",
    "finish",
    "generate_variant",
    "idea_envelope",
    "prepare",
    "rendered",
    "rerender_draft",
    "source_text",
    "tag_check",
    "voice",
]
