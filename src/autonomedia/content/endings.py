"""Texts that stop in the middle of a sentence. Plain rules, no model.

Only sure signs count, because many good posts end without a full stop: three
dots, a comma or dash, or a word that needs another one ("subscribe to the").
Tags, handles and the link after the words are left out, except where they may
finish the sentence ("welcome to #Audius").
"""

from __future__ import annotations

import re

#: Words no English or Turkish sentence ends with. "with", "for" or "için" are
#: missing on purpose: "the people I work with" is complete. Small letters only:
#: "Plan A" is complete too.
_NEEDS_MORE = frozenset(
    "a an the and or but nor of to your my our their its because than if whose "
    "ve veya ya ama fakat çünkü".split()
)
_ADDED = r"(?:https?://\S+|[#@][\w.@-]+|⟨unresolved:[^⟩]*⟩)"
#: Everything added after the words, and only what stands on lines of its own.
_TAIL = re.compile(rf"(?:[\s,]*{_ADDED})+\s*$")
_TAIL_LINES = re.compile(rf"(?:\n[\s,]*{_ADDED}(?:[\s,]+{_ADDED})*)+\s*$")
_OPEN_END = re.compile(r"(?:\.\.+|…|[,;–—]|\s-)$")
_LAST_WORD = re.compile(r"([^\W\d_]+)$")
#: How many of the last words a warning shows.
SHOWN_WORDS = 4


def cut_off(text: str | None) -> str | None:
    """The last words of a text that stops in mid-sentence, else ``None``."""
    body = (text or "").strip()
    words = _TAIL.sub("", body).rstrip()
    if not _OPEN_END.search(words):
        words = _TAIL_LINES.sub("", body).rstrip()
        last = _LAST_WORD.search(words)
        if last is None or last.group(1) not in _NEEDS_MORE:
            return None
    return " ".join(words.split()[-SHOWN_WORDS:])


__all__ = ["cut_off"]
