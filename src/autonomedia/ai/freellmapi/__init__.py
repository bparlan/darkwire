"""Agentic draft rewriting through the FreeLLMAPI gateway.

One OpenAI-compatible chat completion runs when a draft is first rendered for
an idea/platform. The model supplies the body; ``content.render`` still applies
the platform's rules, so a stored draft is always a valid post. Nothing here
touches the browser, the database or the publish path.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from dataclasses import dataclass

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam

from autonomedia.content.render import MODEL, PROVIDER, draft_limit
from autonomedia.core.config import settings

#: Seconds the gateway gets per rewrite, and how often the client retries.
REWRITE_TIMEOUT_SECONDS = 60.0
GATEWAY_MAX_RETRIES = 1
#: Rewrite temperature; a fresh reserve variant (``avoid`` set) runs hotter.
DEFAULT_TEMPERATURE = 0.4
FRESH_VARIANT_TEMPERATURE = 0.8
#: Floor for ``max_tokens`` (the reply budget is otherwise half the limit).
MIN_MAX_TOKENS = 400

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
TEMPLATE_PROVIDER = PROVIDER
TEMPLATE_MODEL = MODEL

_SYSTEM = (
    "You write one social post for one platform at a time. Return only the post "
    "body: no preamble, no explanation, no markdown, no surrounding quotes."
)

_LINKEDIN_RULE = (
    "First line: a title of at most 200 characters, no trailing period. "
    "Then a blank line, then the post body."
)

_PLATFORM_STYLE = {
    "mastodon": "Conversational and community-oriented. One clear idea.",
    "x": "Short, high-signal, and hook-first. One idea, no filler.",
    "bluesky": "Casual, conversational, and concise.",
    "threads": "Lightweight, conversational, and easy to reply to.",
    "linkedin": "Professional and insight-led. Short paragraphs, no hype.",
    "facebook_pages": "Clear, friendly page voice written for a broad audience.",
    "farcaster": "Builder-friendly and direct. One idea, short; 320 bytes at most.",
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
    avoid: list[str] | None = None,
) -> str:
    limit = draft_limit(platform)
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
        else "No disclosure is required for this idea."
    )
    return (
        f"Platform: {platform}\n"
        f"Style: {_PLATFORM_STYLE.get(platform, 'Clear and concise.')}\n"
        f"{_notes_line(platform)}"
        f"Hard limit: {limit} characters for the finished post.\n"
        f"{rule}\n"
        f"Hashtags available: {tags}\n"
        f"Mentions available: {handles}\n"
        f"Link target: {target}\n"
        "Use only these hashtags and mentions; do not invent extras. Tag no "
        "other account: write any other name without @. Do not "
        "append the link yourself: the renderer places it.\n"
        f"{disclosure}\n"
        "Keep the idea's claims and add no facts.\n\n"
        f"Idea topic: {topic}\n"
        f"Idea notes: {content}\n\n"
        f"{_avoid_block(avoid)}"
        "Write the post."
    )


def _notes_line(platform: str) -> str:
    """The operator's rewrite notes for ``platform`` as a prompt line (M29S3)."""
    note = settings.rewrite_hints.get(platform, "")
    return f"Operator's notes: {note}\n" if note else ""


def _avoid_block(avoid: list[str] | None) -> str:
    """Earlier posts of this idea on this platform, for a fresh variant (D3)."""
    if not avoid:
        return ""
    earlier = "\n---\n".join(text.strip() for text in avoid if text.strip())
    return (
        "Earlier posts of this idea on this platform follow. Write a fresh "
        "variant: a different opening, angle and wording; reuse none of their "
        f"sentences.\n---\n{earlier}\n---\n\n"
    )


async def _complete(
    client: AsyncOpenAI,
    *,
    model: str,
    messages: list[ChatCompletionMessageParam],
    limit: int,
    temperature: float = DEFAULT_TEMPERATURE,
) -> tuple[str, str]:
    response = await client.chat.completions.create(
        model=model,
        messages=messages,
        max_tokens=max(MIN_MAX_TOKENS, limit // 2),
        temperature=temperature,
        extra_body={"reasoning_effort": settings.freellmapi_reasoning_effort},
    )
    text = (response.choices[0].message.content or "").strip()
    return text, getattr(response, "model", None) or model


async def complete(
    system: str,
    user: str,
    *,
    max_tokens: int,
    temperature: float,
    timeout_seconds: float,
    max_retries: int,
) -> str:
    """One chat completion through the gateway; returns the stripped text.

    For operator-triggered summaries (research clustering). It shares the
    loop's gateway client, with its own timeout and retries.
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
    return (response.choices[0].message.content or "").strip()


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


async def rewrite_for_platform(
    platform: str,
    content: str,
    *,
    topic: str = "",
    hashtags: list[str] | None = None,
    mentions: list[str] | None = None,
    link: str | None = None,
    disclose: bool = False,
    avoid: list[str] | None = None,
) -> Rewrite:
    """Return the model's draft, or the idea verbatim when the model is off.

    ``avoid`` lists earlier posts of the idea on the platform: the model is
    asked for a fresh variant, at a higher temperature.

    A reply over the platform limit gets one corrective retry. If the retry is
    still over, the deterministic template body is returned instead; stored
    drafts therefore never exceed the limit because the model ignored it.
    """
    if not enabled() or not content.strip():
        return Rewrite(content, TEMPLATE_PROVIDER, TEMPLATE_MODEL)
    model = settings.freellmapi_model
    limit = draft_limit(platform)
    prompt = _prompt(
        platform,
        topic,
        content,
        hashtags=hashtags,
        mentions=mentions,
        link=link,
        disclose=disclose,
        avoid=avoid,
    )
    temperature = FRESH_VARIANT_TEMPERATURE if avoid else DEFAULT_TEMPERATURE
    messages: list[ChatCompletionMessageParam] = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": prompt},
    ]
    client = _client()
    resolved = model
    try:
        text, resolved = await _complete(
            client,
            model=model,
            messages=messages,
            limit=limit,
            temperature=temperature,
        )
        if not text:
            raise RewriteError(f"FreeLLMAPI returned an empty draft for {platform}")
        if len(text) > limit:
            logger.warning(
                f"FreeLLMAPI draft for {platform} exceeded {limit} characters; "
                "retrying once"
            )
            messages.append({"role": "assistant", "content": text})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"That draft is {len(text)} characters, over the "
                        f"{limit}-character limit. Rewrite it shorter and "
                        "return only the post body."
                    ),
                }
            )
            text, resolved = await _complete(
                client,
                model=model,
                messages=messages,
                limit=limit,
                temperature=temperature,
            )
    except RewriteError:
        raise
    except Exception as exc:
        raise RewriteError(f"FreeLLMAPI rewrite failed for {platform}: {exc}") from exc

    if not text:
        raise RewriteError(f"FreeLLMAPI returned an empty draft for {platform}")
    if len(text) > limit:
        logger.warning(
            f"FreeLLMAPI draft for {platform} still exceeded {limit} characters; "
            "using the deterministic template"
        )
        return Rewrite(content, TEMPLATE_PROVIDER, TEMPLATE_MODEL)
    logger.info(f"Rewrote idea for {platform} with {resolved}")
    return Rewrite(text, GATEWAY_PROVIDER, resolved)


__all__ = ["Rewrite", "RewriteError", "complete", "enabled", "rewrite_for_platform"]
