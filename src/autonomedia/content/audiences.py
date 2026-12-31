"""Who reads each platform, and how a rewrite speaks to them (M49).

An audience is a short prompt the operator saves for a platform. A platform with
one gets a text of its own instead of the shared one (``content/texts.py``).
Nothing is on by itself: the texts below are suggestions, researched in
``docs/milestones/M49.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from autonomedia.ai import freellmapi
from autonomedia.core.config import PLATFORM_META, settings
from autonomedia.core.database import (
    AUDIENCE_MAX_CHARS,
    audience_versions,
    saved_audiences,
)

#: Earlier versions the page offers to bring back.
VERSIONS_SHOWN = 10


@dataclass(frozen=True)
class Suggestion:
    """A suggested audience: its approach in a few words, and the prompt."""

    approach: str
    text: str


SUGGESTIONS: dict[str, Suggestion] = {
    "linkedin": Suggestion(
        "useful to my work",
        "Readers: professionals who could learn from me or hire me. First line: "
        "the most useful point in the notes, said plainly. Then what it means "
        "for their work, only as far as the notes say it. Never invent a "
        "problem, a lesson, a step or a result. Short paragraphs. End with one "
        "real question about their own practice, never a request to like or "
        "agree. No hype, no general advice.",
    ),
    "x": Suggestion(
        "one sharp claim",
        "Readers: fast scrollers who do not know me. The first line is the "
        "sharpest claim in the notes and makes sense alone, without the link. "
        "One idea, plain words, under 200 characters. Leave one honest point "
        "open that people can answer. No hashtags, no introduction, no slogans.",
    ),
    "bluesky": Suggestion(
        "people who like the same things",
        "Readers: curious people who share an interest, not a profession. Name "
        "the subject in plain words early, so the right people recognise it. "
        "Sound like one person talking, with a small opinion or observation. "
        "Say what the link holds. At most one hashtag. No marketing words.",
    ),
    "mastodon": Suggestion(
        "a member of the community",
        "Readers: people who value openness, independence and care. Speak as a "
        "member, not as a brand. Keep to what the notes say. Write I only where "
        "the notes speak of me; never add what I feel, think, wonder or have "
        "experienced. If the notes ask a question, end with that question; "
        "otherwise ask none. Complete sentences. Write hashtags exactly as they "
        "are given, each once. No sales tone.",
    ),
    "threads": Suggestion(
        "start a conversation",
        "Readers: people in the mood to talk. Begin with an everyday moment or "
        "a small opinion from the notes. Light and short, two or three "
        "sentences. End with one easy question that anyone can answer from "
        "their own life. One topic only. No jargon, no list, no announcement.",
    ),
    "facebook_pages": Suggestion(
        "someone I know",
        "Readers: people who know me or follow my page, of every age and field. "
        "Tell it as you would tell a friend: what happened, why it matters to "
        "me. Explain every technical word or leave it out. Warm and clear. "
        "Never ask for likes, shares or tags. No hashtags.",
    ),
    "farcaster": Suggestion(
        "builder to builder",
        "Readers: people who build, many of them in crypto. Say what I made, "
        "tried or found, and how it works, in one or two sentences. Be "
        "specific; admit what is unfinished. Ask for one precise opinion if the "
        "notes leave a question open. No price talk, no hype, no hashtags.",
    ),
    "nostr": Suggestion(
        "worth knowing, freely shared",
        "Readers: independent people who care about freedom, privacy and owning "
        "their tools. Give one thing worth knowing, in full, so the note is "
        "useful without the link. Plain and direct. Connect it to independence "
        "only where the notes do. One or two exact hashtags. No corporate tone.",
    ),
    "lens": Suggestion(
        "a maker showing work",
        "Readers: a small circle of makers and collectors in web3. Show the "
        "work or the thought behind it, and what makes it mine. Personal and "
        "specific, two or three sentences. Speak of owning and sharing only "
        "where the notes do. No promotion of tokens, no hype.",
    ),
}


def active() -> dict[str, str]:
    """The audiences rewrites use now; none while no model writes (sync)."""
    return saved_audiences() if freellmapi.enabled() else {}


def overview() -> dict[str, Any]:
    """Every platform with its audience, the suggestion and earlier versions."""
    versions = audience_versions()
    switched_on = settings.publishable_platforms
    rows = []
    for platform, meta in PLATFORM_META.items():
        saved = versions.get(platform, [])
        now = saved[0] if saved else None
        text = str(now["text"]) if now else ""
        earlier: dict[str, dict[str, Any]] = {}
        for row in saved[1:]:
            if row["text"] and row["text"] != text:
                earlier.setdefault(row["text"], row)
        suggestion = SUGGESTIONS[platform]
        rows.append(
            {
                "platform": platform,
                "label": meta.label,
                "on": platform in switched_on,
                "text": text,
                "saved_at": now["saved_at"] if now and text else None,
                "approach": suggestion.approach,
                "suggestion": suggestion.text,
                "earlier": [
                    {"text": row["text"], "saved_at": row["saved_at"]}
                    for row in list(earlier.values())[:VERSIONS_SHOWN]
                ],
            }
        )
    return {
        "platforms": rows,
        "max_chars": AUDIENCE_MAX_CHARS,
        "model": freellmapi.enabled(),
    }


__all__ = ["SUGGESTIONS", "Suggestion", "active", "overview"]
