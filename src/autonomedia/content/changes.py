"""Which words differ between two texts, for review's *old | new* view."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

_WORD = re.compile(r"\S+\s*|\s+")

#: A run of text and whether it differs from the other text.
Run = tuple[str, bool]


def _runs(words: list[str], changed: list[bool]) -> list[Run]:
    found: list[Run] = []
    for word, differs in zip(words, changed, strict=True):
        if found and found[-1][1] == differs:
            found[-1] = (found[-1][0] + word, differs)
        else:
            found.append((word, differs))
    return found


def changed_words(old: str, new: str) -> dict[str, list[Run]]:
    """Both texts as runs of same and changed words; joined, each is unchanged."""
    before, after = _WORD.findall(old), _WORD.findall(new)
    old_changed, new_changed = [True] * len(before), [True] * len(after)
    matcher = SequenceMatcher(
        None, [w.strip() for w in before], [w.strip() for w in after], autojunk=False
    )
    for block in matcher.get_matching_blocks():
        for step in range(block.size):
            old_changed[block.a + step] = new_changed[block.b + step] = False
    return {"old": _runs(before, old_changed), "new": _runs(after, new_changed)}


__all__ = ["changed_words"]
