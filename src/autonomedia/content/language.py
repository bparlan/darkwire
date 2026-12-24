"""English or Turkish: told in code from letters and common words (M41S2)."""

from __future__ import annotations

import re

ENGLISH, TURKISH = "en", "tr"
LANGUAGES = {ENGLISH: "English", TURKISH: "Turkish"}

#: Letters only Turkish has among the languages the operator writes.
_TURKISH_LETTERS = re.compile("[ğşıİĞŞ]")
#: Letters Turkish shares with others: a hint that common words can outweigh.
_SHARED_LETTERS = re.compile("[çöüÇÖÜ]")
_WORD = re.compile(r"[^\W\d_]+")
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
    if _TURKISH_LETTERS.search(text):
        return TURKISH
    words = [word.casefold() for word in _WORD.findall(text)]
    english = sum(word in _COMMON[ENGLISH] for word in words)
    turkish = sum(
        word in _COMMON[TURKISH] or bool(_SHARED_LETTERS.search(word)) for word in words
    )
    if turkish == english:
        return fallback
    return TURKISH if turkish > english else ENGLISH


__all__ = ["ENGLISH", "LANGUAGES", "TURKISH", "language_of"]
