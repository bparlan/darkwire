"""Group items into topics: the model when it is on, plain code otherwise.

Grounding rule (plan Phase 7, INV-38): the model sees item ids, titles and
snippets only, and every topic it returns must cite item ids. A topic that
cites an id it was not given, or no id at all, is dropped, so every stored
topic links back to real fetched items. The model writes the topic title,
2-3 sentences of context and suggested tags; it never matches brands or ideas.

Without the model (switched off, not configured, or a bad reply) items are
grouped in code by shared title words, and a topic is titled by its best
item; it has no context and no tags. Research works either way.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from autonomedia.ai.freellmapi import enabled as model_enabled
from autonomedia.core.config import settings

#: Topic clustering reads many items at once: a longer timeout and reply.
CLUSTER_TIMEOUT_SECONDS = 120.0
CLUSTER_MAX_RETRIES = 1
CLUSTER_MAX_TOKENS = 4000
CLUSTER_TEMPERATURE = 0.2

logger = logging.getLogger("autonomedia.research")

MAX_TOPICS = 12
MODEL_ITEMS = 120  # most items shown to the model, best signal first
MIN_SHARED_WORDS = 2
COMMON_SHARE = 0.1  # a word in more than this share of items is ignored
MAX_TAGS = 4
MODEL_TRIES = 2  # an unusable reply is asked for once more

METHOD_MODEL = "model"
METHOD_CODE = "code"

_SYSTEM = (
    "You group news items into topics for a social media editor. Answer with one "
    "JSON object and nothing else."
)

_STOP = frozenset(
    """a an and are as at be by for from has have how in into is it its new of on or
    over says the their this to up was what when who why will with after about
    more than you your we our not but just can now out vs""".split()
)


class ClusterError(RuntimeError):
    """The model answered, but not with usable topics."""


@dataclass(frozen=True)
class Clustered:
    """The outcome of one clustering run.

    Attributes:
        topics: The topics found, each citing the item ids it groups.
        method: ``METHOD_MODEL`` or ``METHOD_CODE``, whichever produced them.
        dropped: How many model topics the grounding rule removed.
        note: Why the code grouping was used instead of the model, if it was.
    """

    topics: list[dict[str, Any]]
    method: str
    dropped: int = 0  # model topics removed by the grounding rule
    note: str | None = None


# --- grounding ----------------------------------------------------------------
def ground(raw: list[Any], known: set[int]) -> tuple[list[dict[str, Any]], int]:
    """Keep topics whose every cited id is known; return them and the drop count."""
    kept: list[dict[str, Any]] = []
    dropped = 0
    for entry in raw:
        if not isinstance(entry, dict):
            dropped += 1
            continue
        cited = entry.get("items")
        if not isinstance(cited, list) or not cited:
            dropped += 1
            continue
        ids: list[int] = []
        for value in cited:
            try:
                number = int(str(value).strip().lstrip("#"))
            except ValueError:
                number = -1
            if number not in known:
                ids = []
                break
            if number not in ids:
                ids.append(number)
        title = " ".join(str(entry.get("title") or "").split())[:160]
        if not ids or not title:
            dropped += 1
            continue
        tags = [
            re.sub(r"[^\w]", "", str(tag)).strip("_")
            for tag in entry.get("tags") or []
            if isinstance(tag, str)
        ]
        kept.append(
            {
                "title": title,
                "context": " ".join(str(entry.get("context") or "").split())[:800],
                "tags": [tag for tag in dict.fromkeys(tags) if tag][:MAX_TAGS],
                "item_ids": ids,
            }
        )
    return kept[:MAX_TOPICS], dropped


# --- model --------------------------------------------------------------------
def _prompt(items: list[dict[str, Any]]) -> str:
    lines = []
    for item in items:
        snippet = f" — {item['snippet']}" if item.get("snippet") else ""
        lines.append(f"[{item['id']}] ({item['source']}) {item['title']}{snippet}")
    listing = "\n".join(lines)
    return (
        f"Group these items into at most {MAX_TOPICS} topics worth commenting on "
        "today. A topic is one story or one conversation; do not bundle unrelated "
        "items (such as a list of trending hashtags) into one topic. An item may "
        "stay in no topic. Use only what the items say; add no facts.\n\n"
        'Answer as JSON: {"topics": [{"title": "...", "context": "2-3 sentences", '
        '"tags": ["word", ...], "items": [item ids]}]}\n'
        f"- items: the ids in square brackets that the topic is about; at least one.\n"
        f"- tags: up to {MAX_TAGS} hashtag words without '#'.\n"
        "- Order topics from most to least discussed.\n\n"
        f"Items:\n{listing}"
    )


def parse_reply(text: str) -> list[Any]:
    """The ``topics`` list from a reply that may wrap its JSON in a code fence."""
    body = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", body, re.S)
    if fence:
        body = fence.group(1).strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        raise ClusterError("the reply holds no JSON object")
    try:
        payload = json.loads(body[start : end + 1])
    except ValueError as exc:
        salvaged = _salvage(body)
        if salvaged:
            return salvaged
        raise ClusterError(f"the reply is not valid JSON: {exc}") from exc
    topics = payload.get("topics") if isinstance(payload, dict) else None
    if not isinstance(topics, list):
        raise ClusterError("the reply has no topics list")
    return topics


def _salvage(body: str) -> list[Any]:
    """The complete topic objects of a reply cut off mid-way (token limit)."""
    match = re.search(r'"topics"\s*:\s*\[', body)
    if not match:
        return []
    decoder = json.JSONDecoder()
    position = match.end()
    topics: list[Any] = []
    while True:
        while position < len(body) and body[position] in " \t\r\n,":
            position += 1
        try:
            topic, position = decoder.raw_decode(body, position)
        except ValueError:
            return topics
        topics.append(topic)


async def ask_model(items: list[dict[str, Any]]) -> str:
    """One chat completion through the configured gateway; returns the text."""
    from openai import AsyncOpenAI

    client = AsyncOpenAI(
        base_url=settings.freellmapi_base_url,
        api_key=settings.freellmapi_api_key,
        timeout=CLUSTER_TIMEOUT_SECONDS,
        max_retries=CLUSTER_MAX_RETRIES,
    )
    try:
        response = await client.chat.completions.create(
            model=settings.freellmapi_model,
            messages=[
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": _prompt(items)},
            ],
            max_tokens=CLUSTER_MAX_TOKENS,
            temperature=CLUSTER_TEMPERATURE,
            extra_body={"reasoning_effort": settings.freellmapi_reasoning_effort},
        )
    finally:
        await client.close()
    return (response.choices[0].message.content or "").strip()


# --- code fallback ------------------------------------------------------------
def _words(title: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-z0-9]+", title.casefold())
        if len(word) > 2 and word not in _STOP
    }


def group_in_code(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group items whose titles share words with a group's lead item.

    Words found in many items (the watch terms every search result carries)
    say nothing about which story an item tells, so they are ignored. An item
    joins the first group whose *lead* title shares ``MIN_SHARED_WORDS`` of
    the remaining words; comparing with the lead only keeps groups from
    chaining unrelated stories together. A lone item is not a topic. Items
    arrive best first, so topics come out best first.
    """
    titles = [_words(item["title"]) for item in items]
    counts: dict[str, int] = {}
    for words in titles:
        for word in words:
            counts[word] = counts.get(word, 0) + 1
    common = max(3, int(len(items) * COMMON_SHARE))
    groups: list[dict[str, Any]] = []
    for item, words in zip(items, titles, strict=True):
        telling = {word for word in words if counts[word] <= common}
        for group in groups:
            if len(telling & group["lead"]) >= MIN_SHARED_WORDS:
                group["item_ids"].append(item["id"])
                break
        else:
            groups.append(
                {"title": item["title"], "item_ids": [item["id"]], "lead": telling}
            )
    return [
        {"title": group["title"][:160], "context": "", "tags": [], "item_ids": ids}
        for group in groups
        if len(ids := group["item_ids"]) >= 2
    ][:MAX_TOPICS]


async def cluster(items: list[dict[str, Any]], *, ask: Any = None) -> Clustered:
    """Topics for ``items`` (each with ``id``, ``source``, ``title``, ``snippet``)."""
    if not items:
        return Clustered([], METHOD_CODE)
    if ask is None and not model_enabled():
        return Clustered(
            group_in_code(items), METHOD_CODE, note="model rewrites are off"
        )
    shown = items[:MODEL_ITEMS]
    try:
        for attempt in range(1, MODEL_TRIES + 1):
            try:
                raw = parse_reply(await (ask or ask_model)(shown))
                break
            except ClusterError:  # an unusable reply; the gateway may do better
                if attempt == MODEL_TRIES:
                    raise
        topics, dropped = ground(raw, {item["id"] for item in shown})
    except Exception as exc:  # noqa: BLE001 - the code grouping stands in
        logger.warning("topic clustering by model failed", extra={"error": str(exc)})
        return Clustered(
            group_in_code(items),
            METHOD_CODE,
            note=f"the model failed ({type(exc).__name__}: {str(exc)[:120]}); "
            "grouped in code",
        )
    return Clustered(topics, METHOD_MODEL, dropped=dropped)


__all__ = [
    "METHOD_CODE",
    "METHOD_MODEL",
    "ClusterError",
    "Clustered",
    "cluster",
    "ground",
    "group_in_code",
    "parse_reply",
]
