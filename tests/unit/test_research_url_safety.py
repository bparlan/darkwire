"""A5: research only reads public http(s) URLs; nothing here reaches the network.

Every fetch goes to an ``httpx.MockTransport`` and a fake resolver.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from autonomedia.core.config import registry
from autonomedia.core.netutil import (
    check_public_url,
    is_public_address,
    is_web_url,
    public_hostname,
)
from autonomedia.research import fetch
from autonomedia.research.sources import SOURCES, Params, parse_feed

PUBLIC_IP = "93.184.216.34"


async def _public(host: str) -> list[str]:
    return [PUBLIC_IP]


async def _private(host: str) -> list[str]:
    return ["10.0.0.5"]


def _get(handler, resolve=_public):
    async def run(url: str) -> bytes:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await fetch.http_getter(client, resolve=resolve)(url)

    return lambda url: asyncio.run(run(url))


@pytest.mark.parametrize(
    "raw",
    [
        "localhost",
        "127.0.0.1",
        "10.1.2.3",
        "192.168.1.1",
        "169.254.169.254",
        "::1",
        "fe80::1",
        "printer.local",
        "box.internal",
        "mastodon.social:8080",
        "mastodon.social/path",
        "user@mastodon.social",
        "mastodon social",
        "",
    ],
)
def test_a_private_or_malformed_instance_is_refused(raw):
    with pytest.raises(ValueError):
        public_hostname(raw)
    with pytest.raises(registry.SettingsError):
        registry.validate({"research_mastodon_instance": raw})


def test_a_public_instance_is_cleaned_to_a_bare_host():
    assert public_hostname(" https://Mastodon.Social/ ") == "mastodon.social"
    assert registry.validate({"research_mastodon_instance": "fosstodon.org"}) == {
        "research_mastodon_instance": "fosstodon.org"
    }


def test_the_instance_is_checked_again_where_it_is_used():
    with pytest.raises(ValueError):
        SOURCES["mastodon"].urls(Params(mastodon_instance="127.0.0.1"))
    assert SOURCES["mastodon"].urls(Params(mastodon_instance="https://m.example/")) == [
        "https://m.example/api/v1/trends/tags",
        "https://m.example/api/v1/trends/links",
    ]


def test_address_and_url_checks():
    assert is_public_address(PUBLIC_IP)
    assert not is_public_address("100.64.0.1")
    assert not is_public_address("::ffff:127.0.0.1")
    assert is_web_url("https://example.com/a")
    assert not is_web_url("javascript:alert(1)")
    assert not is_web_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        check_public_url("http://169.254.169.254/latest/meta-data")


def test_region_and_language_are_url_encoded():
    [url] = SOURCES["google_news"].urls(
        Params(terms=("x",), region="US&evil=1", language="en#")
    )
    assert "&evil=1" not in url and "#" not in url
    assert "US%26evil%3D1" in url
    [trends] = SOURCES["google_trends"].urls(Params(region="US&x=1"))
    assert trends.endswith("geo=US%26x%3D1")


def test_only_http_feed_links_are_kept():
    feed = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>bad</title><link>javascript:alert(1)</link></item>
<item><title>file</title><link>file:///etc/passwd</link></item>
<item><title>good</title><link>https://example.com/ok</link></item>
</channel></rss>"""
    assert [item.title for item in parse_feed(feed, "hacker_news")] == ["good"]
    rows = json.dumps(
        [
            {"url": "data:text/html,x", "title": "Bad"},
            {"url": "https://example.com/a", "title": "Good"},
        ]
    ).encode()
    links = SOURCES["mastodon"].parse(rows, "https://m.example/api/v1/trends/links")
    assert [item.title for item in links] == ["Good"]


def test_a_redirect_to_a_private_host_is_refused():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})

    with pytest.raises(ValueError, match="private or local"):
        _get(handler)("https://feed.example.com/rss")


def test_a_host_resolving_to_a_private_address_is_refused():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=b"x")

    with pytest.raises(ValueError, match="non-public"):
        _get(handler, resolve=_private)("https://intranet.example.com/rss")
    assert seen == []


def test_a_public_redirect_is_followed_and_vetted():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "a.example.com":
            return httpx.Response(301, headers={"location": "https://b.example.com/x"})
        return httpx.Response(200, content=b"<rss/>")

    assert _get(handler)("https://a.example.com/feed") == b"<rss/>"


def test_endless_redirects_stop():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/again"})

    with pytest.raises(ValueError, match="redirects"):
        _get(handler)("https://loop.example.com/start")


def test_an_oversized_body_is_cut_off_while_streaming(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 10)

    class Endless(httpx.AsyncByteStream):
        sent = 0

        async def __aiter__(self):
            for _ in range(1000):
                Endless.sent += 1
                yield b"0123456789"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=Endless())

    with pytest.raises(ValueError, match="over 10 bytes"):
        _get(handler)("https://big.example.com/feed")
    assert Endless.sent < 1000


def test_a_declared_oversized_body_is_refused_before_reading(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 10)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": "999"}, content=b"x")

    with pytest.raises(ValueError, match="over 10 bytes"):
        _get(handler)("https://big.example.com/declared")


@pytest.mark.parametrize(
    "address",
    [
        "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
        "64:ff9b::a00:1",  # NAT64 of 10.0.0.1
        "::7f00:1",  # IPv4-compatible 127.0.0.1
        "::ffff:0:7f00:1",  # SIIT 127.0.0.1
        "fec0::1",  # site-local
    ],
)
def test_ipv6_forms_of_local_addresses_are_not_public(address):
    """Audit v2.0 C4: an embedded IPv4 is judged by itself; fec0::/10 is local."""
    assert not is_public_address(address)


@pytest.mark.parametrize("address", ["64:ff9b::808:808", "::ffff:0:808:808"])
def test_ipv6_forms_of_public_ipv4_stay_public(address):
    assert is_public_address(address)


def test_a_source_error_with_no_message_does_not_end_the_run():
    """Audit v2.0 B2: httpx timeouts have empty messages; the run goes on."""

    async def get(url: str) -> bytes:
        raise httpx.ReadTimeout("")

    items, stats = asyncio.run(
        fetch.fetch_all(["hacker_news"], Params(terms=("x",)), get=get)
    )
    assert items == []
    assert stats["hacker_news"] == {"ok": False, "items": 0, "error": "ReadTimeout: "}
