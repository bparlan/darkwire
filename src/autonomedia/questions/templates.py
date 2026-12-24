"""The words of the questions, in English and Turkish (M41S2)."""

from __future__ import annotations

import re
from datetime import date

ENGLISH, TURKISH = "en", "tr"

#: Letters only Turkish has among the languages the operator writes.
_TURKISH_LETTERS = re.compile("[ğşıİĞŞ]")
_WORD = re.compile(r"[^\W\d_]+")
_COMMON = {
    TURKISH: frozenset(
        "ve bir bu için çok ama ne neden nasıl değil gibi daha her ben sen biz "
        "var yok mi mu olarak kadar sonra bana".split()
    ),
    ENGLISH: frozenset(
        "the and a an is are was to of in for that this it we you i not with why "
        "how what when".split()
    ),
}
_MONTHS_TR = (
    "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık"
).split()
_MONTHS_EN = (
    "January February March April May June July August September October November "
    "December"
).split()

_NOTE = {
    ENGLISH: "You wrote this on {day}. What made you think it?",
    TURKISH: "Bunu {day} tarihinde yazdın. Sana bunu düşündüren neydi?",
}
_GAP = {
    ENGLISH: "What changed in {name} since you last wrote about it?",
    TURKISH: "{name} hakkında son yazdığından beri ne değişti?",
}

#: Asked when nothing else fits and the operator has no list of their own.
OPINIONS: dict[str, tuple[str, ...]] = {
    ENGLISH: (
        "What does everyone in your field get wrong?",
        "What did you change your mind about this year?",
        "What do people ask you again and again?",
        "Which advice do you hear often and never follow?",
        "What took you years to learn and one minute to explain?",
        "What would you do first if you had to start over today?",
        "Which mistake was worth making?",
        "What do beginners worry about that does not matter?",
        "What do experts ignore that does matter?",
        "Which tool could you not work without, and why?",
        "What did you stop doing, and what happened?",
        "What is more difficult than it looks from outside?",
        "What is easier than people think?",
        "Which question do you wish clients asked you?",
        "What surprised you in the last month?",
        "What do you do differently from others in your field?",
        "Which trend are you ignoring on purpose?",
        "What would you tell yourself five years ago?",
        "What small habit made a big difference?",
        "What are you still not sure about?",
    ),
    TURKISH: (
        "Alanındaki herkes neyi yanlış biliyor?",
        "Bu yıl hangi konuda fikrini değiştirdin?",
        "İnsanlar sana tekrar tekrar ne soruyor?",
        "Hangi tavsiyeyi sık duyuyor ama hiç uygulamıyorsun?",
        "Öğrenmen yıllar süren ama bir dakikada anlatabildiğin şey ne?",
        "Bugün sıfırdan başlasan ilk ne yapardın?",
        "Hangi hatayı yapmaya değdi?",
        "Yeni başlayanlar önemsiz olan neyi dert ediyor?",
        "Uzmanlar önemli olan neyi görmezden geliyor?",
        "Hangi araç olmadan çalışamazsın, neden?",
        "Neyi yapmayı bıraktın ve sonra ne oldu?",
        "Dışarıdan göründüğünden daha zor olan ne?",
        "İnsanların sandığından daha kolay olan ne?",
        "Müşterilerin sana hangi soruyu sormasını isterdin?",
        "Son bir ayda seni ne şaşırttı?",
        "Alanındaki diğerlerinden farklı olarak ne yapıyorsun?",
        "Hangi akımı bilerek görmezden geliyorsun?",
        "Beş yıl önceki kendine ne söylerdin?",
        "Hangi küçük alışkanlık büyük fark yarattı?",
        "Hâlâ emin olamadığın şey ne?",
    ),
}


def language_of(text: str, fallback: str) -> str:
    """English or Turkish, told from letters and common words, else ``fallback``."""
    if _TURKISH_LETTERS.search(text):
        return TURKISH
    words = [word.casefold() for word in _WORD.findall(text)]
    turkish, english = (
        sum(word in _COMMON[name] for word in words) for name in (TURKISH, ENGLISH)
    )
    if turkish == english:
        return fallback
    return TURKISH if turkish > english else ENGLISH


def about_note(written: date, language: str) -> str:
    """Ask what is behind a note; its words are shown beside the question."""
    months = _MONTHS_TR if language == TURKISH else _MONTHS_EN
    return _NOTE[language].format(day=f"{written.day} {months[written.month - 1]}")


def about_campaign(name: str, language: str) -> str:
    """Ask for something new on a topic."""
    return _GAP[language].format(name=name)


__all__ = [
    "ENGLISH",
    "OPINIONS",
    "TURKISH",
    "about_campaign",
    "about_note",
    "language_of",
]
