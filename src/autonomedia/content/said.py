"""What a draft says and the operator did not: numbers, links, brands (M41S3).

Plain rules, no model. They cannot find every invented claim; they find the kind
that does the most harm when it is wrong and is easy to miss when reading.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from decimal import Decimal
from urllib.parse import urlsplit

from autonomedia.content.brand_usage import MENTION
from autonomedia.content.brands import BRAND_TOKEN
from autonomedia.content.language import ENGLISH, TURKISH, language_of
from autonomedia.content.mentions import Ledger

#: A brand's plain name counts from this length: shorter ones are common words.
NAME_MIN_CHARS = 4

_ENDINGS = "com|net|org|io|co|app|xyz|ai|dev|me|fi|finance|tech|gg|tv|tr|eu|news|link"
_LINK = re.compile(
    rf"https?://[^\s<>\"]+|(?<![@\w./-])(?:[a-z0-9-]+\.)+(?:{_ENDINGS})(?!\w)(?:/\S*)?",
    re.IGNORECASE,
)
_LINK_TAIL = ".,;:!?)]}»”’'"
_HASHTAG = re.compile(r"#(\w+)")
#: "1. First" at the start of a line numbers a list; it is no claim.
_LIST_NUMBER = re.compile(r"(?m)^\s*\d{1,2}[.)]\s+")

_TOKEN = re.compile(r"(?<!\w)(\d+(?:[.,:]\d+)*)([kKM](?!\w))?|[^\W\d_]+")
_SUFFIX = {"k": 1_000, "K": 1_000, "M": 1_000_000}
_UNITS = {
    ENGLISH: (
        "one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen"
    ).split(),
    TURKISH: "bir iki üç dört beş altı yedi sekiz dokuz on".split(),
}
_TENS = {
    ENGLISH: "twenty thirty forty fifty sixty seventy eighty ninety".split(),
    TURKISH: "yirmi otuz kırk elli altmış yetmiş seksen doksan".split(),
}
_MULTIPLIERS = {
    ENGLISH: {
        "hundred": 100,
        "thousand": 1_000,
        "million": 1_000_000,
        "billion": 1_000_000_000,
    },
    TURKISH: {
        "yüz": 100,
        "bin": 1_000,
        "milyon": 1_000_000,
        "milyar": 1_000_000_000,
    },
}
_OTHERS = {ENGLISH: {"twice": 2, "dozen": 12}, TURKISH: {}}
#: "One thing", "bir şey": an article more often than a number.
_ARTICLES = frozenset({"one", "bir"})


def _values(language: str) -> dict[str, int]:
    return {
        **{word: n for n, word in enumerate(_UNITS[language], 1)},
        **{word: n * 10 for n, word in enumerate(_TENS[language], 2)},
        **_OTHERS[language],
    }


_VALUES = {language: _values(language) for language in (ENGLISH, TURKISH)}


def _plain(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _digits(text: str) -> list[Decimal] | str:
    """The numbers written ``text``; a time of day stays text."""
    if ":" in text:
        return text
    parts = re.split(r"[.,]", text)
    if len(parts) == 1:
        return [Decimal(text)]
    if len(parts[0]) <= 3 and all(len(part) == 3 for part in parts[1:]):
        return [Decimal("".join(parts))]  # 1.000 and 1,000
    if len(parts) == 2:
        return [Decimal(".".join(parts))]
    return [Decimal(part) for part in parts]  # a date: 24.12.2026


def _numbers(text: str, language: str) -> Iterator[tuple[str, str]]:
    """Every number in ``text`` as ``(value, as written)``."""
    values, multipliers = _VALUES[language], _MULTIPLIERS[language]
    total = current = Decimal(0)
    start = end = -1  # the run of number words being read
    last = Decimal(0)

    def closed() -> Iterator[tuple[str, str]]:
        if start >= 0:
            yield _plain(total + current), text[start:end]

    for match in _TOKEN.finditer(text):
        word = match.group(0)
        if language == TURKISH:
            word = word.replace("İ", "i").replace("I", "ı")
        word = word.casefold()
        joined = start >= 0 and not text[end : match.start()].strip(" -\u00a0")
        if match.group(1):
            yield from closed()
            start = -1
            found = _digits(match.group(1))
            if isinstance(found, str):
                yield found, match.group(0)
                continue
            if len(found) > 1:
                for value in found:
                    yield _plain(value), match.group(0)
                continue
            total = Decimal(0)
            current = found[0] * _SUFFIX.get(match.group(2) or "", 1)
            start, end, last = match.start(), match.end(), Decimal(1)
        elif word in multipliers:
            size = Decimal(multipliers[word])
            if not joined:
                yield from closed()
                total = current = Decimal(0)
                start = match.start()
            if size == 100:
                current = (current or 1) * size
            else:
                total, current = total + (current or 1) * size, Decimal(0)
            end, last = match.end(), size
        elif word in values:
            value = Decimal(values[word])
            # "twenty five" is one number, "two three" is two.
            if not joined or last <= value or last < 10:
                yield from closed()
                total = current = Decimal(0)
                start = match.start()
            current += value
            end, last = match.end(), value
        else:
            yield from closed()
            start = -1
    yield from closed()


def link_address(link: str | None) -> str:
    """A link's address for comparing: no scheme, ``www.`` or closing slash."""
    if not link:
        return ""
    text = link.strip()
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.netloc.casefold().removeprefix("www.")
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{parts.path.rstrip('/')}{query}".rstrip("/")


def _links(text: str) -> list[str]:
    return [match.group(0).rstrip(_LINK_TAIL) for match in _LINK.finditer(text)]


def _words_only(text: str) -> str:
    """The text without links, handles, tags, tokens and list numbers."""
    for pattern in (_LINK, MENTION, BRAND_TOKEN, _HASHTAG):
        text = pattern.sub(" ", text)
    return _LIST_NUMBER.sub("", text)


def _brands(text: str, ledger: Ledger) -> dict[str, str]:
    """``{brand key: as written}`` for every brand of the ledger in ``text``."""
    found: dict[str, str] = {}
    for match in BRAND_TOKEN.finditer(text):
        found.setdefault(match.group(1).strip().casefold(), match.group(0))
    text = _LINK.sub(" ", text)
    for match in MENTION.finditer(text):
        if key := ledger.brand_for(match.group(0)):
            found.setdefault(key.casefold(), match.group(0))
    tags = {tag.casefold(): f"#{tag}" for tag in _HASHTAG.findall(text)}
    plain = _HASHTAG.sub(" ", MENTION.sub(" ", text))
    for key, brand in ledger.by_key.items():
        tag = ledger.hashtag(key).lstrip("#").casefold()
        name = str(brand.get("display_name") or "")
        if tag in tags:
            found.setdefault(key, tags[tag])
        elif len(name) >= NAME_MIN_CHARS and re.search(
            rf"(?<!\w){re.escape(name)}(?!\w)", plain
        ):
            found.setdefault(key, name)
    return found


def unsaid(
    draft: str, said: Iterable[str], *, ledger: Ledger, fallback: str = ENGLISH
) -> list[str]:
    """Numbers, links and brands of ``draft`` that ``said`` lacks, as written.

    Args:
        draft: the finished post.
        said: everything the operator wrote for it, its link included.
        ledger: the Brand Ledger.
        fallback: the language of a text too short to tell.
    """
    own = [text for text in said if text]
    numbers = {
        value
        for text in own
        for value, _ in _numbers(_words_only(text), language_of(text, fallback))
    }
    addresses = {link_address(link) for text in own for link in _links(text)}
    hosts = {address.split("/")[0].split("?")[0] for address in addresses}
    brands = {key for text in own for key in _brands(text, ledger)}

    found = [
        written
        for value, written in _numbers(_words_only(draft), language_of(draft, fallback))
        if value not in numbers and written.casefold() not in _ARTICLES
    ]
    found += [
        link
        for link in _links(draft)
        if (address := link_address(link)) not in addresses and address not in hosts
    ]
    found += [
        written
        for key, written in _brands(draft, ledger).items()
        if key not in brands and not any(key in address for address in addresses)
    ]
    return list(dict.fromkeys(found))


__all__ = ["NAME_MIN_CHARS", "link_address", "unsaid"]
