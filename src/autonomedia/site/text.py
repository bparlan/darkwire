"""A post's Markdown as plain passages and questions to share (M42S2); pure.

Left out: the header, headings, code, images, tables, lists, and quotes, which
are other people's words.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass

PASSAGE_MIN_CHARS = 60
PASSAGE_MAX_CHARS = 1_500
QUESTION_MIN_CHARS = 10
QUESTION_MAX_CHARS = 300
QUESTIONS_MAX = 12

_FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.MULTILINE | re.DOTALL)
#: Blocks that are no prose: heading, quote, list, table, image, HTML, rule.
_NOT_PROSE = re.compile(
    r"#{1,6}\s|>|[-*+]\s|\d+[.)]\s|\||!\[|<|(?:[-*_]\s*){3,}$|\[\^?[^\]]+\]:"
)
_HEADER = re.compile(r"Source:\s")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINKED = re.compile(r"\[([^\]]+)\]\((?:[^()\s]|\([^()]*\))*(?:\s+\"[^\"]*\")?\)")
_FOOTNOTE = re.compile(r"\[\^[^\]]+\]")
_HTML = re.compile(r"</?[a-zA-Z][^>]*>")
_STRONG = re.compile(r"(\*\*|__|~~)(?=\S)(.+?)(?<=\S)\1")
_EMPHASIS = re.compile(r"(?<![\w*_])([*_`])(?=\S)(.+?)(?<=\S)\1(?![\w*_])")
_ESCAPED = re.compile(r"\\([\\`*_{}\[\]()#+.!~>-])")
_URL_ALONE = re.compile(r"<?https?://\S+>?")
_SENTENCE = re.compile(r"(?<=[.!?…])[\"”’)]*\s+")


@dataclass(frozen=True)
class Prose:
    """The parts of a post its writer may share."""

    passages: list[str]
    questions: list[str]
    #: All prose, also what is too short or long to offer, for :func:`holds`.
    whole: str = ""


def folded(text: str) -> str:
    """``text`` on one line with single spaces."""
    return " ".join(text.split())


def _plain(block: str) -> str:
    text = _IMAGE.sub("", block)
    text = _LINKED.sub(r"\1", text)
    text = _HTML.sub("", _FOOTNOTE.sub("", text))
    for _ in range(2):  # bold inside italics
        text = _EMPHASIS.sub(r"\2", _STRONG.sub(r"\2", text))
    return folded(html.unescape(_ESCAPED.sub(r"\1", text)))


def _cut(paragraph: str) -> list[str]:
    """A long paragraph in parts of whole sentences; any other as it is."""
    if len(paragraph) <= PASSAGE_MAX_CHARS:
        return [paragraph]
    parts: list[str] = []
    start = end = 0
    for stop in [*(found.end() for found in _SENTENCE.finditer(paragraph)), None]:
        if len(paragraph[start:stop].rstrip()) > PASSAGE_MAX_CHARS and end > start:
            parts.append(paragraph[start:end].rstrip())
            start = end
        end = len(paragraph) if stop is None else stop
    last = paragraph[start:]
    return [part for part in [*parts, last] if len(part) <= PASSAGE_MAX_CHARS]


def questions_in(texts: Sequence[str]) -> list[str]:
    """The sentences that ask something, once each, in order."""
    found = [
        sentence.strip()
        for text in texts
        for sentence in _SENTENCE.split(text)
        if sentence.strip().endswith("?")
        and QUESTION_MIN_CHARS <= len(sentence.strip()) <= QUESTION_MAX_CHARS
    ]
    return list(dict.fromkeys(found))[:QUESTIONS_MAX]


def read(markdown: str, description: str = "") -> Prose:
    """The passages and questions of a post; the description's questions first."""
    body = _FENCE.sub("", markdown.replace("\r\n", "\n"))
    blocks = [block.strip() for block in re.split(r"\n\s*\n", body)]
    prose = [
        plain
        for block in blocks
        if block
        and not _NOT_PROSE.match(block)
        and not _HEADER.match(block)
        and not _URL_ALONE.fullmatch(block)
        and (plain := _plain(block))
    ]
    parts = [part for text in prose for part in _cut(text)]
    return Prose(
        passages=[part for part in parts if len(part) >= PASSAGE_MIN_CHARS],
        questions=questions_in([description, *prose]),
        whole=" ".join(prose),
    )


def holds(prose: Prose, passage: str) -> bool:
    """Whether ``passage`` stands in the post word for word."""
    return bool(passage.strip()) and folded(passage) in prose.whole


__all__ = [
    "PASSAGE_MAX_CHARS",
    "QUESTION_MAX_CHARS",
    "Prose",
    "folded",
    "holds",
    "questions_in",
    "read",
]
