"""When two posts say the same: the words count, not spacing, case or ``#ad``."""

from __future__ import annotations

import re
from functools import lru_cache

_AD = re.compile(r"(?<![\w#])#ad(?![\w-])", re.IGNORECASE)
_CACHED_TEXTS = 2048


@lru_cache(maxsize=_CACHED_TEXTS)
def same_words_key(text: str | None) -> str:
    """Equal for two texts that a reader would call the same post.

    SQL calls it as ``same_words_key(body)`` (``database/connection.py``).
    """
    return "".join(_AD.sub(" ", text or "").casefold().split())


__all__ = ["same_words_key"]
