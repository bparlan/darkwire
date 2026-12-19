"""The hot-topic sources (plan Phase 7): free, keyless, read-only public feeds.

Each ``Source`` turns the Research settings into feed URLs and parses one
response into ``Item`` rows (title, link, snippet, time, the source's own
signal). Parsers never follow links and keep no article text: a snippet is the
feed's own short description, tags stripped, capped at ``SNIPPET_CHARS``.
Only http(s) item links are kept (``web_items``); settings placed into a URL
are percent-encoded, and the Mastodon host must be a public host name.

Adding a source is one entry in ``SOURCES`` plus its key and label in
``core/config/registry.RESEARCH_SOURCES`` (a unit test keeps them in step).
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, quote_plus

from defusedxml import ElementTree

from autonomedia.core.config.platforms import DEFAULT_MASTODON_INSTANCE
from autonomedia.core.netutil import is_web_url, public_hostname

SNIPPET_CHARS = 280
GOOGLE_NEWS_TERMS_PER_FEED = 8

ATOM = "{http://www.w3.org/2005/Atom}"
TRENDS = "{https://trends.google.com/trending/rss}"


@dataclass(frozen=True)
class Params:
    """What a run asks for; built from the Research settings and the ledger."""

    terms: tuple[str, ...] = ()
    subreddits: tuple[str, ...] = ()
    region: str = "US"
    language: str = "en"
    mastodon_instance: str = DEFAULT_MASTODON_INSTANCE


@dataclass
class Item:
    """One fetched entry: a headline, trend or tag with its link and signal.

    ``extra`` carries parser scratch data (the raw feed node or body) and is
    left out of ``as_dict``.
    """

    source: str
    url: str
    title: str
    snippet: str = ""
    published_at: str | None = None
    signal: float | None = None
    rank: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Return the item's fields without ``extra``, ready to store."""
        return {
            "source": self.source,
            "url": self.url,
            "title": self.title,
            "snippet": self.snippet,
            "published_at": self.published_at,
            "signal": self.signal,
            "rank": self.rank,
        }


@dataclass(frozen=True)
class Source:
    """A feed: its key and label, what its signal counts, URLs and parser."""

    key: str
    label: str
    signal: str  # what ``Item.signal`` counts, for the Topics page
    urls: Callable[[Params], list[str]]
    parse: Callable[[bytes, str], list[Item]]


# --- text helpers -------------------------------------------------------------
_TAG = re.compile(r"<[^>]+>")


def clean(text: str | None, limit: int = SNIPPET_CHARS) -> str:
    """Plain text: tags stripped, entities decoded, whitespace folded, capped."""
    plain = html.unescape(_TAG.sub(" ", html.unescape(text or "")))
    plain = " ".join(plain.split())
    return plain if len(plain) <= limit else plain[: limit - 1].rstrip() + "…"


def _rfc822(text: str | None) -> str | None:
    if not text:
        return None
    try:
        stamp = parsedate_to_datetime(text.strip())
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC).isoformat()


def _iso(text: str | None) -> str | None:
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC).isoformat()


def _number(text: str | None) -> float | None:
    digits = re.sub(r"[^\d.]", "", text or "")
    try:
        return float(digits) if digits else None
    except ValueError:
        return None


def _text(node: Any, tag: str) -> str:
    child = node.find(tag)
    return (child.text or "").strip() if child is not None and child.text else ""


def web_items(items: list[Item]) -> list[Item]:
    """Keep the items whose link is an absolute http(s) URL."""
    return [item for item in items if item.url and is_web_url(item.url)]


# --- generic feeds ------------------------------------------------------------
def parse_feed(data: bytes, source: str) -> list[Item]:
    """RSS 2.0 or Atom entries as items, in feed order."""
    root = ElementTree.fromstring(data)
    items: list[Item] = []
    if root.tag == f"{ATOM}feed":
        for rank, entry in enumerate(root.iter(f"{ATOM}entry"), start=1):
            link = entry.find(f"{ATOM}link")
            url = (link.get("href") if link is not None else "") or ""
            body = _text(entry, f"{ATOM}content") or _text(entry, f"{ATOM}summary")
            items.append(
                Item(
                    source=source,
                    url=url.strip(),
                    title=clean(_text(entry, f"{ATOM}title"), 300),
                    snippet=clean(body),
                    published_at=_iso(
                        _text(entry, f"{ATOM}published")
                        or _text(entry, f"{ATOM}updated")
                    ),
                    rank=rank,
                    extra={"content": body},
                )
            )
        return [item for item in web_items(items) if item.title]
    for rank, node in enumerate(root.iter("item"), start=1):
        description = _text(node, "description")
        items.append(
            Item(
                source=source,
                url=_text(node, "link"),
                title=clean(_text(node, "title"), 300),
                snippet=clean(description),
                published_at=_rfc822(_text(node, "pubDate")),
                rank=rank,
                extra={"node": node, "description": description},
            )
        )
    return [item for item in web_items(items) if item.title]


# --- Google News --------------------------------------------------------------
def google_news_urls(params: Params) -> list[str]:
    """One search feed per batch of watch terms, last day only."""
    terms = list(params.terms)
    urls = []
    for start in range(0, len(terms), GOOGLE_NEWS_TERMS_PER_FEED):
        batch = terms[start : start + GOOGLE_NEWS_TERMS_PER_FEED]
        query = " OR ".join(f'"{term}"' for term in batch) + " when:1d"
        region = quote(params.region, safe="")
        language = quote(params.language, safe="")
        urls.append(
            "https://news.google.com/rss/search?q="
            f"{quote_plus(query)}&hl={language}-{region}&gl={region}"
            f"&ceid={region}:{language}"
        )
    return urls


def parse_google_news(data: bytes, url: str) -> list[Item]:
    """Parse a Google News feed, using the publisher name as the snippet."""
    items = parse_feed(data, "google_news")
    for item in items:
        # The description repeats the title and the publisher; the publisher
        # is the useful part.
        node = item.extra.get("node")
        publisher = _text(node, "source") if node is not None else ""
        item.snippet = publisher
    return items


# --- Google Trends ------------------------------------------------------------
def google_trends_urls(params: Params) -> list[str]:
    """Return the daily trending-searches feed for the configured region."""
    return [
        f"https://trends.google.com/trending/rss?geo={quote(params.region, safe='')}"
    ]


def parse_google_trends(data: bytes, url: str) -> list[Item]:
    """Parse a Google Trends feed into one item per trending search term.

    The item links to the term's first news story, or to a Trends explore page
    when there is none; ``signal`` is the approximate search traffic.
    """
    root = ElementTree.fromstring(data)
    items: list[Item] = []
    geo = url.rsplit("geo=", 1)[-1] if "geo=" in url else ""
    for rank, node in enumerate(root.iter("item"), start=1):
        term = clean(_text(node, "title"), 200)
        if not term:
            continue
        news = node.find(f"{TRENDS}news_item")
        headline = (
            clean(_text(news, f"{TRENDS}news_item_title")) if news is not None else ""
        )
        link = _text(news, f"{TRENDS}news_item_url") if news is not None else ""
        items.append(
            Item(
                source="google_trends",
                url=(link if is_web_url(link) else "")
                or f"https://trends.google.com/trends/explore?q={quote_plus(term)}"
                f"&geo={quote(geo, safe='%')}",
                title=term,
                snippet=headline,
                published_at=_rfc822(_text(node, "pubDate")),
                signal=_number(_text(node, f"{TRENDS}approx_traffic")),
                rank=rank,
            )
        )
    return items


# --- Hacker News --------------------------------------------------------------
def hacker_news_urls(params: Params) -> list[str]:
    """Return the Hacker News front-page feed (``params`` is not used)."""
    return ["https://hnrss.org/frontpage"]


_POINTS = re.compile(r"Points:\s*(\d+)")
_COMMENTS = re.compile(r"#\s*Comments:\s*(\d+)")


def parse_hacker_news(data: bytes, url: str) -> list[Item]:
    """Parse the front page; ``signal`` is points, the snippet the comment count."""
    items = parse_feed(data, "hacker_news")
    for item in items:
        description = str(item.extra.get("description") or "")
        points = _POINTS.search(description)
        comments = _COMMENTS.search(description)
        item.signal = float(points.group(1)) if points else None
        item.snippet = f"{comments.group(1)} comments" if comments else ""
    return items


# --- Reddit -------------------------------------------------------------------
def reddit_urls(params: Params) -> list[str]:
    """Return the top-of-the-day feed for each configured subreddit."""
    return [
        f"https://www.reddit.com/r/{quote(sub.removeprefix('r/'))}/top/.rss?t=day"
        for sub in params.subreddits
    ]


_LINK = re.compile(r'<a href="([^"]+)">\[link\]</a>')
_BOILERPLATE = re.compile(r"submitted by\s+/u/\S+.*$", re.S)


def parse_reddit(data: bytes, url: str) -> list[Item]:
    """Parse a subreddit feed, preferring a post's outside link to Reddit's own.

    The snippet is the post text without the "submitted by" footer.
    """
    items = parse_feed(data, "reddit")
    for item in items:
        content = html.unescape(str(item.extra.get("content") or ""))
        link = _LINK.search(content)
        if link and "reddit.com" not in link.group(1) and is_web_url(link.group(1)):
            item.url = link.group(1)
        item.snippet = clean(_BOILERPLATE.sub("", clean(content, 2000)))
    return items


# --- Mastodon -----------------------------------------------------------------
def mastodon_urls(params: Params) -> list[str]:
    """Return the trending tags and trending links endpoints of the instance.

    Raises:
        ValueError: The instance is not a bare public host name; the source
            then reports the error and the other sources still run.
    """
    host = public_hostname(params.mastodon_instance)
    return [
        f"https://{host}/api/v1/trends/tags",
        f"https://{host}/api/v1/trends/links",
    ]


def _today(history: Any) -> tuple[float | None, float | None]:
    if isinstance(history, list) and history and isinstance(history[0], dict):
        return _number(str(history[0].get("uses"))), _number(
            str(history[0].get("accounts"))
        )
    return None, None


def parse_mastodon(data: bytes, url: str) -> list[Item]:
    """Parse a Mastodon trends response: tags or links, chosen by the URL.

    ``signal`` is the first day in the entry's history (uses), and a tag's
    snippet counts the accounts using it that day.

    Raises:
        ValueError: The response is not a JSON list.
    """
    rows = json.loads(data)
    if not isinstance(rows, list):
        raise ValueError("expected a JSON list")
    items: list[Item] = []
    for rank, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            continue
        uses, accounts = _today(row.get("history"))
        if url.endswith("/tags"):
            name = str(row.get("name") or "").strip()
            if not name:
                continue
            items.append(
                Item(
                    source="mastodon",
                    url=str(row.get("url") or ""),
                    title=f"#{name}",
                    snippet=f"{int(accounts)} accounts today" if accounts else "",
                    signal=uses,
                    rank=rank,
                )
            )
        else:
            title = clean(str(row.get("title") or ""), 300)
            if not title or not row.get("url"):
                continue
            provider = clean(str(row.get("provider_name") or ""), 80)
            description = clean(str(row.get("description") or ""))
            items.append(
                Item(
                    source="mastodon",
                    url=str(row["url"]),
                    title=title,
                    snippet=" · ".join(
                        part for part in (provider, description) if part
                    ),
                    published_at=_iso(row.get("published_at")),
                    signal=uses,
                    rank=rank,
                )
            )
    return web_items(items)


# --- Bluesky ------------------------------------------------------------------
def bluesky_urls(params: Params) -> list[str]:
    """Return Bluesky's trending-topics endpoint (``params`` is not used)."""
    return [
        "https://public.api.bsky.app/xrpc/app.bsky.unspecced.getTrendingTopics?limit=25"
    ]


def parse_bluesky(data: bytes, url: str) -> list[Item]:
    """Parse Bluesky trending topics; relative links are made absolute.

    Raises:
        ValueError: The response is not a JSON object.
    """
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object")
    items: list[Item] = []
    for rank, row in enumerate(payload.get("topics") or [], start=1):
        if not isinstance(row, dict):
            continue
        topic = clean(str(row.get("topic") or row.get("displayName") or ""), 200)
        link = str(row.get("link") or "")
        if not topic or not link:
            continue
        if link.startswith("/"):
            link = f"https://bsky.app{link}"
        items.append(
            Item(
                source="bluesky",
                url=link,
                title=topic,
                snippet=clean(str(row.get("description") or "")),
                rank=rank,
            )
        )
    return web_items(items)


SOURCES: dict[str, Source] = {
    source.key: source
    for source in (
        Source(
            "google_news",
            "Google News",
            "rank",
            google_news_urls,
            parse_google_news,
        ),
        Source(
            "google_trends",
            "Google Trends",
            "searches",
            google_trends_urls,
            parse_google_trends,
        ),
        Source(
            "hacker_news",
            "Hacker News",
            "points",
            hacker_news_urls,
            parse_hacker_news,
        ),
        Source("reddit", "Reddit", "rank", reddit_urls, parse_reddit),
        Source(
            "mastodon", "Mastodon trends", "uses today", mastodon_urls, parse_mastodon
        ),
        Source("bluesky", "Bluesky trending", "rank", bluesky_urls, parse_bluesky),
    )
}


__all__ = ["SOURCES", "Item", "Params", "Source", "clean", "parse_feed"]
