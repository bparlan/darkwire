"""What an article still needs before it is approved; plain rules, pure (M43S2).

A problem either stops the approval (``must``), because the website would refuse
or break the post, or is something for the operator to look at. No model is asked.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from autonomedia.content.mentions import Ledger
from autonomedia.content.said import unsaid
from autonomedia.site.feed import host_of

#: What search engines show of a description.
DESCRIPTION_CHARS = (50, 160)
#: Named in one problem; the rest is counted.
NAMED_MAX = 8

_FENCE = re.compile(r"(?ms)^ {0,3}(```+|~~~+).*?(?:^ {0,3}\1[`~]*[^\S\n]*$|\Z)")
_CODE = re.compile(r"(`+)(?!`)[^\n]*?(?<!`)\1(?!`)")
_TARGET = r"\(\s*<?((?:[^()\s<>]|\([^()\s<>]*\))*)"
_IMAGE = re.compile(r"!\[([^\[\]]*)\]" + _TARGET)
_LINK = re.compile(r"\[[^\[\]]*\]" + _TARGET)
_DEFINITION = re.compile(r"(?m)^ {0,3}\[[^\[\]]+\]:[^\S\n]*<?([^\s>]+)")
_HTML = re.compile(r"</?[a-zA-Z][a-zA-Z0-9]*(?:\s[^<>]*)?/?>")
#: The links the site keeps; the words of any other one stay, without the link.
_KEPT = ("https://", "http://", "mailto:", "/", "#")


@dataclass(frozen=True)
class Problem:
    """One thing to do or to look at."""

    field: str
    text: str
    #: It stops the approval.
    must: bool = False


@dataclass(frozen=True)
class Site:
    """What the site's public list tells; it lacks personal and hidden posts."""

    host: str
    names: frozenset[str]
    #: The language of each listed post, by name.
    languages: Mapping[str, str]
    #: The listed posts that have a translation, or are one.
    translated: frozenset[str]
    paths: frozenset[str]
    sections: frozenset[str]
    series: frozenset[str]
    #: Empty while the site's list does not name them.
    categories: frozenset[str] = field(default_factory=frozenset)


def site_facts(posts: Sequence[Mapping[str, Any]], site: str) -> Site | None:
    """The facts of ``site``; ``None`` when nothing is known about it."""
    host = host_of(site)
    ours = [post for post in posts if host and host_of(post["url"]) == host]
    live = [post for post in ours if post["gone_at"] is None]
    if not live:
        return None
    return Site(
        host=host,
        # A post that left the list may still be at its address.
        names=frozenset(post["name"] for post in ours),
        languages={post["name"]: post["lang"] for post in live},
        translated=frozenset(post["name"] for post in live if post["translation"]),
        paths=frozenset(_path(post["url"]) for post in live),
        sections=frozenset(post["section"] for post in live if post["section"]),
        series=frozenset(post["series"] for post in live if post["series"]),
        categories=frozenset(name for post in live for name in post["categories"]),
    )


def _path(link: str) -> str:
    return urlsplit(link).path.strip("/")


def _some(items: Iterable[str]) -> str:
    found = list(dict.fromkeys(items))
    more = len(found) - NAMED_MAX
    return ", ".join(found[:NAMED_MAX]) + (f" and {more} more" if more > 0 else "")


def _prose(body: str) -> str:
    """The text without code, where nothing is a link, a picture or a claim."""
    return _CODE.sub(" ", _FENCE.sub(" ", body))


def _required(article: Mapping[str, Any]) -> list[Problem]:
    needed = {
        "body": "The article has no text.",
        "name": "It needs an address name.",
        "description": "It needs a description: one or two sentences for lists "
        "and search.",
        "section": "It needs a section.",
        "categories": "It needs at least one category.",
    }
    return [
        Problem(name, text, must=True)
        for name, text in needed.items()
        if not article[name]
    ]


def _description(article: Mapping[str, Any]) -> list[Problem]:
    low, high = DESCRIPTION_CHARS
    length = len(article["description"])
    if not length or low <= length <= high:
        return []
    return [
        Problem(
            "description",
            f"The description has {length} characters; {low} to {high} read best "
            "in search results.",
        )
    ]


def _on_site(
    article: Mapping[str, Any], site: Site | None, other_names: Iterable[str]
) -> list[Problem]:
    found = []
    name = article["name"]
    if name and name in other_names:
        found.append(
            Problem("name", f"Another article here is called {name}.", must=True)
        )
    if site is None:
        return [
            *found,
            Problem(
                "name",
                "The list of your site's posts was not read yet (Library → Site "
                "posts), so the address name, section, series and links are not "
                "compared with it.",
            ),
        ]
    if name in site.names:
        found.append(
            Problem("name", f"Your site already has a post called {name}.", must=True)
        )
    if article["section"] and article["section"] not in site.sections:
        found.append(
            Problem(
                "section",
                f"Your site has no section {article['section']}. It has: "
                f"{', '.join(sorted(site.sections))}.",
                must=True,
            )
        )
    if article["series"] and article["series"] not in site.series:
        found.append(
            Problem(
                "series",
                f"No post on your site is in the series {article['series']}; the "
                "site must know it first.",
            )
        )
    if article["categories"] and not site.categories:
        found.append(
            Problem(
                "categories",
                "Your site's list does not name its categories, so these are not "
                f"compared: {_some(article['categories'])}.",
            )
        )
    elif unknown := [c for c in article["categories"] if c not in site.categories]:
        found.append(
            Problem(
                "categories",
                f"No post on your site has the category {_some(unknown)}; the site "
                "must know it first.",
            )
        )
    return found + _translation(article, site)


def _translation(article: Mapping[str, Any], site: Site) -> list[Problem]:
    """The site pairs a post with one other, in the other language."""
    original = article["translation_of"]
    if not original:
        return []
    if original not in site.languages:
        text, must = f"Your site's list has no post called {original}.", False
    elif original in site.translated:
        text, must = f"{original} already has a translation on your site.", True
    elif site.languages[original] == article["lang"]:
        text, must = f"{original} is in the same language as this article.", True
    else:
        return []
    return [Problem("translation_of", text, must)]


def _links_and_pictures(
    article: Mapping[str, Any], prose: str, site: Site | None
) -> list[Problem]:
    images = _IMAGE.findall(prose)
    without = _IMAGE.sub("picture", prose)
    links = _LINK.findall(without) + _DEFINITION.findall(without)
    found = []
    if broken := [link or "(empty)" for link in links if not link.startswith(_KEPT)]:
        found.append(
            Problem(
                "body",
                f"Links must start with https:// or /: {_some(broken)}.",
                must=True,
            )
        )
    if site is not None:
        own = [
            link
            for link in links
            if link.startswith("/")
            or (link.startswith("http") and host_of(link) == site.host)
        ]
        unknown = [link for link in own if _path(link) not in site.paths | {""}]
        if unknown:
            found.append(
                Problem(
                    "body",
                    "These links go to your site, but not to a post in its list. "
                    f"Open them once: {_some(unknown)}.",
                )
            )
    if bare := [src or "(empty)" for alt, src in images if not alt.strip()]:
        found.append(
            Problem(
                "body",
                "Describe each picture for people who cannot see it, as in "
                f"![what it shows](address): {_some(bare)}.",
                must=True,
            )
        )
    if lost := [
        src or "(empty)"
        for _, src in images
        if not src.startswith(("https://", "http://", "/"))
    ]:
        found.append(
            Problem(
                "body",
                f"Pictures need an address that starts with / or https://: "
                f"{_some(lost)}.",
                must=True,
            )
        )
    here = [src for _, src in images if src.startswith("/")]
    if article["image"]:
        here.insert(0, article["image"])
    if here:
        found.append(
            Problem(
                "image",
                "Darkwire does not upload pictures. These must be on your site "
                f"already: {_some(here)}.",
            )
        )
    return found


def _added(
    article: Mapping[str, Any], prose: str, said: Sequence[str], ledger: Ledger
) -> list[Problem]:
    """What an agent's text says and the operator's own did not (M41S3)."""
    if not any(text.strip() for text in said):
        return [
            Problem(
                "body",
                "An agent wrote this, and there is no text of yours to compare it "
                "with. Check every fact, number and name.",
            )
        ]
    # A path on the site holds a date; it is an address, not a claim.
    plain = re.sub(r"\]\(\s*<?/[^)\s]*", "](", prose)
    whole = "\n\n".join([article["title"], article["description"], plain])
    extra = unsaid(whole, said, ledger=ledger, fallback=article["lang"])
    if not extra:
        return []
    return [Problem("body", f"An agent added what you did not say: {_some(extra)}.")]


def problems(
    article: Mapping[str, Any],
    *,
    site: Site | None,
    other_names: Iterable[str] = (),
    said: Sequence[str] | None = None,
    ledger: Ledger | None = None,
) -> list[Problem]:
    """Everything to do or to look at, what stops the approval first.

    Args:
        article: all its fields.
        site: what is known about the site.
        other_names: address names of the other articles in Darkwire.
        said: the operator's own words, when an agent worked on the article.
        ledger: the Brand Ledger, needed with ``said``.
    """
    prose = _prose(article["body"])
    found = [
        *_required(article),
        *_on_site(article, site, frozenset(other_names)),
        *_links_and_pictures(article, prose, site),
        *_description(article),
    ]
    if tags := _HTML.findall(prose):
        found.append(
            Problem("body", f"Your site shows HTML as plain text: {_some(tags)}.")
        )
    if said is not None and ledger is not None and article["body"]:
        found += _added(article, prose, said, ledger)
    return sorted(found, key=lambda problem: not problem.must)


__all__ = ["DESCRIPTION_CHARS", "Problem", "Site", "problems", "site_facts"]
