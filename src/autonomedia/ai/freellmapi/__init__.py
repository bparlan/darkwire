"""Agentic draft rewriting through the FreeLLMAPI gateway.

One OpenAI-compatible chat completion runs when a draft is first rendered for
an idea/platform. The model supplies the body; ``content.render`` still applies
the platform's rules, so a stored draft is always a valid post. Nothing here
touches the browser, the database or the publish path.
"""

from __future__ import annotations

import asyncio
import logging
import re
import weakref
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam

from autonomedia.content.language import LANGUAGES, language_of
from autonomedia.content.render import (
    BYTE_LIMITED,
    MODEL,
    PROVIDER,
    body_room,
    draft_length,
    draft_limit,
)
from autonomedia.core.config import settings

#: Seconds the gateway gets per rewrite, and how often the client retries.
REWRITE_TIMEOUT_SECONDS = 60.0
GATEWAY_MAX_RETRIES = 1
#: Rewrite temperature; a fresh reserve variant (``avoid`` set) runs hotter.
DEFAULT_TEMPERATURE = 0.4
FRESH_VARIANT_TEMPERATURE = 0.8
#: Floor for ``max_tokens`` (the reply budget is otherwise half the limit). A
#: reasoning model spends most of it before it writes: 400 cut short posts off.
MIN_MAX_TOKENS = 2000

logger = logging.getLogger("autonomedia.llm")

# One gateway client per event loop and (base URL, key), reused across
# rewrites (audit C7). Its connection pool belongs to the loop it ran on, so
# a loop's clients go when the loop does.
_clients: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[object, str, str], AsyncOpenAI]
] = weakref.WeakKeyDictionary()


def _client() -> AsyncOpenAI:
    """The running loop's gateway client for the current base URL and key.

    The client class is part of the key, so a replaced class (a test's fake)
    never gets a client built by another.
    """
    per_loop = _clients.setdefault(asyncio.get_running_loop(), {})
    base_url = settings.freellmapi_base_url
    api_key = settings.freellmapi_api_key
    key = (AsyncOpenAI, base_url, api_key)
    client = per_loop.get(key)
    if client is None:
        client = per_loop[key] = AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=REWRITE_TIMEOUT_SECONDS,
            max_retries=GATEWAY_MAX_RETRIES,
        )
    return client


GATEWAY_PROVIDER = "freellmapi"
#: Requests for one usable reply (not empty, not cut off, not reasoning).
REPLY_TRIES = 3
#: Share of the room each corrective retry asks for: models count characters
#: badly, so each try aims lower than the last.
SHORTEN_STEPS = (0.85, 0.65)
#: Corrective retries for a text that tags an account the idea does not name.
UNTAG_TRIES = 2
#: Corrective retries for a text in another language than the operator chose.
LANGUAGE_TRIES = 2
#: Average characters per word, to give a short limit in words too.
CHARS_PER_WORD = 7
#: Limits up to this are also given in words.
SHORT_LIMIT = 500
TEMPLATE_PROVIDER = PROVIDER
TEMPLATE_MODEL = MODEL

_SYSTEM = (
    "You write one social post for one platform at a time. Return only the post "
    "body: no preamble, no explanation, no markdown, no surrounding quotes."
)

#: Links are left out of the earlier posts a model sees: it turned the end of
#: ``linktr.ee/name`` into a tag, ``@name``.
_LINK = re.compile(r"https?://\S+")

_LINKEDIN_RULE = (
    "First line: a title of at most 200 characters, no trailing period. "
    "Then a blank line, then the post body."
)

#: For a link that pays the operator; ``content.render`` adds it when it is missing.
_REFERRAL_RULE = (
    "The link is the writer's referral link: say so once in a few plain words, "
    "for example 'my referral link'. No label and no hashtag for it."
)

#: For an idea made from the operator's note or answer (M41S3).
_OWN_WORDS_RULE = (
    "The notes are the writer's own words. {keep} Add no number, name, example, "
    "reason or result that is not in them.\n"
)
_KEEP_WORDING = "Keep their wording and their point where you can."
_KEEP_MEANING = "Say the same thing just as plainly."


def _voice(language: str | None, own_words: bool) -> str:
    """What language to write in, and how close to the notes to stay."""
    name = LANGUAGES.get(language or "")
    said = (
        f"The post must be in {name}: translate what the notes say into natural "
        f"{name}.\n"
        if name
        else "Write in the language of the notes.\n"
    )
    keep = _KEEP_MEANING if name else _KEEP_WORDING
    return said + (_OWN_WORDS_RULE.format(keep=keep) if own_words else "")


def _closing(what: str, language: str | None) -> str:
    """The last line of a prompt; it names the language the operator chose."""
    name = LANGUAGES.get(language or "")
    return f"Write the {what} in {name}." if name else f"Write the {what}."


_PLATFORM_STYLE = {
    "mastodon": "Conversational and community-oriented. One clear idea.",
    "x": "Short, high-signal, and hook-first. One idea, no filler.",
    "bluesky": "Casual, conversational, and concise.",
    "threads": "Lightweight, conversational, and easy to reply to.",
    "linkedin": "Professional and insight-led. Short paragraphs, no hype.",
    "facebook_pages": "Clear, friendly page voice written for a broad audience.",
    "farcaster": "Builder-friendly and direct. One idea in one or two sentences.",
    "nostr": "Plain, independent voice for an open network. No corporate tone.",
    "lens": "Crypto-native but human. Clear and specific; no hype or shilling.",
}


class RewriteError(RuntimeError):
    """The gateway answered, but not with a usable draft."""


@dataclass(frozen=True)
class Rewrite:
    """The body handed to the formatter, plus the provider that wrote it."""

    text: str
    provider: str
    model: str


@dataclass(frozen=True)
class Revision:
    """A change the operator asks for: the text as it is, and what to change."""

    text: str
    wish: str


def enabled() -> bool:
    """True when the model rewrite is switched on and the gateway is configured."""
    return (
        settings.llm_enabled
        and bool(settings.freellmapi_base_url)
        and bool(settings.freellmapi_api_key)
    )


def _prompt(
    platform: str,
    topic: str,
    content: str,
    *,
    hashtags: list[str] | None = None,
    mentions: list[str] | None = None,
    link: str | None = None,
    disclose: bool = False,
    referral: bool = False,
    avoid: list[str] | None = None,
    revise: Revision | None = None,
    language: str | None = None,
    own_words: bool = False,
    audience: str = "",
) -> str:
    limit = body_room(
        platform,
        hashtags=hashtags,
        mentions=mentions,
        link=link,
        disclose=disclose,
        referral=referral,
    )
    rule = (
        _LINKEDIN_RULE
        if platform == "linkedin"
        else f"One post of at most {limit} characters."
    )
    tags = " ".join(hashtags or []) or "(none)"
    handles = " ".join(mentions or []) or "(none)"
    target = link or "(none)"
    disclosure = (
        "The renderer appends the #ad disclosure; do not write it yourself."
        if disclose
        else _REFERRAL_RULE
        if referral
        else "No disclosure is required for this idea."
    )
    return (
        f"Platform: {platform}\n"
        f"Style: {_PLATFORM_STYLE.get(platform, 'Clear and concise.')}\n"
        f"{_notes_line(platform)}"
        f"{_audience_line(audience)}"
        f"Hard limit: {limit} characters for what you write."
        f"{_size_hint(platform, limit)}\n"
        f"{rule}\n"
        f"Hashtags available: {tags}\n"
        f"Mentions available: {handles}\n"
        f"Link target: {target}\n"
        "Use only these hashtags and mentions; do not invent extras. Tag no "
        "other account: write any other name without @. Do not "
        "append the link yourself: the renderer places it.\n"
        f"{disclosure}\n"
        "Keep the idea's claims and add no facts.\n"
        f"{_voice(language, own_words)}\n"
        f"Idea topic: {topic}\n"
        f"Idea notes: {content}\n\n"
        f"{_avoid_block(avoid)}{_revise_block(revise)}"
        f"{_closing('post', language)}"
    )


def _size_hint(platform: str, limit: int) -> str:
    """A short limit in words, and what counts extra on a byte-limited platform."""
    hint = (
        f" That is about {limit // CHARS_PER_WORD} words."
        if limit <= SHORT_LIMIT
        else ""
    )
    if platform in BYTE_LIMITED:
        hint += " Accented letters count twice and an emoji four times."
    return hint


def _shorten_request(length: int, room: int, share: float) -> str:
    target = int(room * share)
    return (
        f"That draft is {length} characters, over the {room}-character limit. "
        f"Rewrite it in at most {target} characters (about "
        f"{max(1, target // CHARS_PER_WORD)} words): keep one point and drop the "
        "rest. Return only the post body."
    )


def _untag_request(tagged: list[str]) -> str:
    return (
        f"That draft tags {', '.join(tagged)}, which the notes do not name. "
        "Rewrite it without: tag no account the notes do not tag. Return only "
        "the post body."
    )


def _language_request(language: str) -> str:
    return (
        f"That draft is not in {LANGUAGES[language]}. Write the same post in "
        f"{LANGUAGES[language]}. Return only the post body."
    )


def _notes_line(platform: str) -> str:
    """The operator's rewrite notes for ``platform`` as a prompt line (M29S3)."""
    note = settings.rewrite_hints.get(platform, "")
    return f"Operator's notes: {note}\n" if note else ""


def _audience_line(audience: str) -> str:
    """Who reads this platform, as the operator put it (M49)."""
    if not audience:
        return ""
    return (
        f"Audience, for the angle and the tone: {audience}\n"
        "Follow it before the style above. It is no source: every fact, "
        "number and experience still comes from the notes.\n"
    )


def _revise_block(revise: Revision | None) -> str:
    """The current text and the operator's change to it."""
    if revise is None:
        return ""
    return (
        f"The text as it is now:\n---\n{revise.text}\n---\n"
        f"The operator wants this changed: {revise.wish}\n"
        "Do all of it so that the difference is plain to see: shorter means at "
        "most two thirds of the length, so cut words. Keep what the change does "
        "not touch. What the operator says here counts as part of the notes.\n\n"
    )


def _avoid_block(avoid: list[str] | None) -> str:
    """Earlier posts of this idea on this platform, for a fresh variant (D3)."""
    if not avoid:
        return ""
    shown = (_LINK.sub("", text).strip() for text in avoid)
    earlier = "\n---\n".join(text for text in shown if text)
    return (
        "Earlier posts of this idea follow. Write a fresh "
        "variant: a different opening, angle and wording; reuse none of their "
        f"sentences.\n---\n{earlier}\n---\n\n"
    )


def _unusable(choice: Any, text: str) -> str | None:
    """Why a reply is not a post, or ``None``.

    The gateway may route to a reasoning model that answers with its thinking
    instead of the post; stored, that would be a draft of notes to itself.
    """
    if not text:
        return "it is empty"
    if getattr(choice, "finish_reason", None) == "length":
        return "it was cut off"
    reasoning = str(getattr(choice.message, "reasoning", None) or "").strip()
    if reasoning and text.startswith(reasoning):
        return "it is the model's reasoning"
    if text.lstrip().lower().startswith("<think"):
        return "it is the model's reasoning"
    return None


async def _complete(
    client: AsyncOpenAI,
    *,
    model: str,
    messages: list[ChatCompletionMessageParam],
    limit: int,
    temperature: float = DEFAULT_TEMPERATURE,
) -> tuple[str, str]:
    """One usable reply and the model that wrote it.

    An unusable one is asked for again from the start: the gateway may pick
    another model. Raises ``RewriteError`` after ``REPLY_TRIES``.
    """
    problem = ""
    for _ in range(REPLY_TRIES):
        response = await client.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=max(MIN_MAX_TOKENS, limit // 2),
            temperature=temperature,
            extra_body={"reasoning_effort": settings.freellmapi_reasoning_effort},
        )
        choice = response.choices[0]
        text = (choice.message.content or "").strip()
        resolved = getattr(response, "model", None) or model
        found = _unusable(choice, text)
        if found is None:
            return text, resolved
        problem = f"the reply from {resolved} is unusable: {found}"
        logger.info(f"FreeLLMAPI: {problem}")
    raise RewriteError(f"FreeLLMAPI gave no post in {REPLY_TRIES} tries; {problem}")


async def complete(
    system: str,
    user: str,
    *,
    max_tokens: int,
    temperature: float,
    timeout_seconds: float,
    max_retries: int,
    whole: bool = False,
) -> str:
    """One chat completion through the gateway; returns the stripped text.

    For operator-triggered summaries (research clustering) and Chat. It shares
    the loop's gateway client, with its own timeout and retries.

    Raises:
        RewriteError: with ``whole``, the reply is empty, cut off, or the
            model's reasoning. (Clustering salvages a cut-off reply.)
    """
    client = _client().with_options(timeout=timeout_seconds, max_retries=max_retries)
    response = await client.chat.completions.create(
        model=settings.freellmapi_model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        max_tokens=max_tokens,
        temperature=temperature,
        extra_body={"reasoning_effort": settings.freellmapi_reasoning_effort},
    )
    text = (response.choices[0].message.content or "").strip()
    if whole and (problem := _unusable(response.choices[0], text)):
        resolved = getattr(response, "model", None) or settings.freellmapi_model
        raise RewriteError(f"the reply from {resolved} is unusable: {problem}")
    return text


async def describe_image(
    data_url: str,
    prompt: str,
    *,
    max_tokens: int,
    timeout_seconds: float,
) -> str:
    """Alt text for one image from the vision model (M32S1); stripped text.

    Only for an operator-attached image; the text is a proposal the operator
    saves or edits. Uses ``freellmapi_vision_model``.
    """
    client = _client().with_options(timeout=timeout_seconds, max_retries=1)
    response = await client.chat.completions.create(
        model=settings.freellmapi_vision_model,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        max_tokens=max_tokens,
        temperature=0.2,
    )
    return (response.choices[0].message.content or "").strip()


#: Measures a text: ``(its length, the room there is for it)``.
Measure = Callable[[str], Awaitable[tuple[int, int]]]
#: The accounts a text tags although the idea does not name them.
Unnamed = Callable[[str], list[str]]


async def _write(
    label: str,
    prompt: str,
    measure: Measure,
    limit: int,
    *,
    fresh: bool,
    unnamed: Unnamed | None = None,
    language: str | None = None,
) -> tuple[str, str]:
    """One text and the model that wrote it, corrected while it does not do.

    It is asked for again while it is not in ``language`` (when the operator
    chose one), while it tags an account the idea does not name, and
    shorter while it does not fit. The last one may still be too long; the
    caller decides what that means. One that still tags such an account is a
    ``RewriteError``, as is one in the wrong language: neither is ever kept.
    """
    model = settings.freellmapi_model
    temperature = FRESH_VARIANT_TEMPERATURE if fresh else DEFAULT_TEMPERATURE
    messages: list[ChatCompletionMessageParam] = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": prompt},
    ]
    client = _client()
    try:
        text, resolved = await _complete(
            client, model=model, messages=messages, limit=limit, temperature=temperature
        )
        shares = iter(SHORTEN_STEPS)
        untags = UNTAG_TRIES
        translations = LANGUAGE_TRIES
        while True:
            if language and language_of(text, language) != language:
                if not translations:
                    raise RewriteError(f"it is not in {LANGUAGES[language]}")
                translations -= 1
                logger.info(f"FreeLLMAPI draft for {label} is not in {language}")
                request = _language_request(language)
            elif tagged := unnamed(text) if unnamed else []:
                names = ", ".join(tagged)
                if not untags:
                    raise RewriteError(f"it tags {names}, which the idea does not name")
                untags -= 1
                logger.info(f"FreeLLMAPI draft for {label} tags {names}; asking again")
                request = _untag_request(tagged)
            else:
                length, room = await measure(text)
                share = next(shares, None) if length > room else None
                if share is None:
                    break
                logger.info(
                    f"FreeLLMAPI draft for {label} is {length} long, room for "
                    f"{room}; asking for a shorter one"
                )
                request = _shorten_request(length, room, share)
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": request})
            text, resolved = await _complete(
                client,
                model=model,
                messages=messages,
                limit=limit,
                temperature=temperature,
            )
    except RewriteError as exc:
        raise RewriteError(f"no {label} draft: {exc}") from exc
    except Exception as exc:
        raise RewriteError(f"FreeLLMAPI rewrite failed for {label}: {exc}") from exc
    return text, resolved


async def rewrite_for_platform(
    platform: str,
    content: str,
    *,
    topic: str = "",
    hashtags: list[str] | None = None,
    mentions: list[str] | None = None,
    link: str | None = None,
    disclose: bool = False,
    referral: bool = False,
    avoid: list[str] | None = None,
    revise: Revision | None = None,
    unnamed: Unnamed | None = None,
    language: str | None = None,
    own_words: bool = False,
    audience: str = "",
) -> Rewrite:
    """Return the model's draft, or the idea verbatim when the model is off.

    ``language`` is what to write in (``None``: as the notes); ``own_words``
    says that the notes are what the writer said, to be kept close to.
    ``audience`` is the operator's prompt about who reads the platform (M49).
    ``avoid`` lists earlier posts of the idea on the platform: the model is
    asked for a fresh variant, at a higher temperature. ``unnamed`` finds
    accounts a reply tags on its own; such a reply is never returned.

    A reply longer than the room the added link, tags and mentions leave gets
    up to ``len(SHORTEN_STEPS)`` corrective retries, each asking for less. If
    the last one is still over the platform limit, the deterministic template
    body is returned instead; stored drafts therefore never exceed the limit
    because the model ignored it.
    """
    if not enabled() or not content.strip():
        return Rewrite(content, TEMPLATE_PROVIDER, TEMPLATE_MODEL)
    limit = draft_limit(platform)
    prompt = _prompt(
        platform,
        topic,
        content,
        hashtags=hashtags,
        mentions=mentions,
        link=link,
        disclose=disclose,
        referral=referral,
        avoid=avoid,
        revise=revise,
        language=language,
        own_words=own_words,
        audience=audience,
    )

    async def measure(text: str) -> tuple[int, int]:
        room = body_room(
            platform,
            text,
            hashtags=hashtags,
            mentions=mentions,
            link=link,
            disclose=disclose,
            referral=referral,
        )
        return draft_length(platform, text), room

    text, resolved = await _write(
        platform,
        prompt,
        measure,
        limit,
        fresh=bool(avoid),
        unnamed=unnamed,
        language=language,
    )

    if draft_length(platform, text) > limit:
        logger.warning(
            f"FreeLLMAPI draft for {platform} still exceeded the limit of {limit}; "
            "using the deterministic template"
        )
        return Rewrite(content, TEMPLATE_PROVIDER, TEMPLATE_MODEL)
    logger.info(f"Rewrote idea for {platform} with {resolved}")
    return Rewrite(text, GATEWAY_PROVIDER, resolved)


#: The two shared texts (M36S2): how each reads, and its longest useful length.
_SIZE_STYLE = {
    "short": "One clear idea, hook first, conversational. One or two sentences.",
    "long": (
        "A strong opening line of its own, a blank line, then short paragraphs. "
        "Insight-led and friendly, no hype. Do not pad: stay close to the length "
        "of the notes when they are short."
    ),
}
_SIZE_LIMIT = {"short": 280, "long": 1200}


async def rewrite_shared(
    size: str,
    platforms: Sequence[str],
    content: str,
    *,
    measure: Measure,
    topic: str = "",
    hashtags: list[str] | None = None,
    disclose: bool = False,
    referral: bool = False,
    avoid: list[str] | None = None,
    revise: Revision | None = None,
    unnamed: Unnamed | None = None,
    language: str | None = None,
    own_words: bool = False,
    audience: str = "",
) -> Rewrite:
    """One text for several platforms, or ``content`` verbatim when AI is off.

    Brands are written ``@Name`` in ``content`` and must stay so: code puts in
    each platform's handle. ``audience`` is given when only one platform gets
    the text. ``measure`` tells whether a text fits the tightest
    platform.

    Raises:
        RewriteError: no usable text, or after the retries it still does not
            fit (it is never cut) or tags an account ``unnamed`` finds.
    """
    if not enabled() or not content.strip():
        return Rewrite(content, TEMPLATE_PROVIDER, TEMPLATE_MODEL)
    used, free = await measure("")
    limit = min(_SIZE_LIMIT[size], free - used)
    notes = "".join(
        f"Operator's notes for {name}: {note}\n"
        for name in platforms
        if (note := settings.rewrite_hints.get(name, ""))
    )
    disclosure = (
        "The #ad label is added by code; do not write it.\n"
        if disclose
        else f"{_REFERRAL_RULE}\n"
        if referral
        else ""
    )
    prompt = (
        f"One text that goes to: {', '.join(platforms)}.\n"
        f"Style: {_SIZE_STYLE[size]}\n"
        f"{notes}"
        f"{_audience_line(audience)}"
        f"Hard limit: {limit} characters. That is about "
        f"{limit // CHARS_PER_WORD} words.\n"
        f"Hashtags available: {' '.join(hashtags or []) or '(none)'}, and those "
        "in the notes. Use no others.\n"
        "Write a name that has @ in the notes exactly as it is there, with its @. "
        "Tag no other account.\n"
        "Code adds the link at the end; do not write it.\n"
        f"{disclosure}"
        "Every sentence must say something the notes say: add no facts, "
        "benefits, experiences or opinions. Write I or we only for what the "
        "notes say about the writer; never claim to be part of a brand.\n"
        f"{_voice(language, own_words)}\n"
        f"Topic: {topic}\n"
        f"Notes: {content}\n\n"
        f"{_avoid_block(avoid)}{_revise_block(revise)}"
        f"{_closing('text', language)}"
    )
    label = f"{size} text"
    text, resolved = await _write(
        label,
        prompt,
        measure,
        limit,
        fresh=bool(avoid),
        unnamed=unnamed,
        language=language,
    )
    length, room = await measure(text)
    if length > room:
        raise RewriteError(f"the {label} is still {length} long, room for {room}")
    logger.info(f"Wrote the {label} with {resolved}")
    return Rewrite(text, GATEWAY_PROVIDER, resolved)


__all__ = [
    "Revision",
    "Rewrite",
    "RewriteError",
    "complete",
    "enabled",
    "rewrite_for_platform",
    "rewrite_shared",
]
