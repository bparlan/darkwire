"""English or Turkish: told in code from letters and common words (M41S2)."""

from __future__ import annotations

import re

ENGLISH, TURKISH = "en", "tr"
LANGUAGES = {ENGLISH: "English", TURKISH: "Turkish"}

#: Letters English has not. A hint like a common word, no proof: an English text
#: may name Ayşe or İstanbul (M42S2).
_LETTERS = re.compile("[çğıöşüÇĞİÖŞÜ]")
_WORD = re.compile(r"[^\W\d_]+")
_NOT_PROSE = re.compile(r"https?://\S+|[@#]\S+")
_COMMON = {
    TURKISH: frozenset(
        "ve bir bu için çok ama ne neden nasıl değil gibi daha her ben sen biz "
        "var yok mi mu olarak kadar sonra bana biri mesela örneğin yani zaten bence "
        "hep hiç şey çünkü kişi gün hafta ay yıl bugün önce".split()
    ),
    ENGLISH: frozenset(
        "the and a an is are was to of in for that this it we you i not with why "
        "how what when".split()
    ),
}


def language_of(text: str, fallback: str) -> str:
    """English or Turkish, told from letters and common words, else ``fallback``."""
    words = _WORD.findall(text)
    english = sum(word.casefold() in _COMMON[ENGLISH] for word in words)
    turkish = sum(
        bool(_LETTERS.search(word)) or word.casefold() in _COMMON[TURKISH]
        for word in words
    )
    if turkish == english:
        return fallback
    return TURKISH if turkish > english else ENGLISH


def post_language(text: str) -> str | None:
    """The language to tell a platform a post is in; ``None`` when unsure.

    Links, mentions and hashtags are left out: they say nothing about it.
    """
    return language_of(_NOT_PROSE.sub(" ", text), "") or None


__all__ = ["ENGLISH", "LANGUAGES", "TURKISH", "language_of", "post_language"]
