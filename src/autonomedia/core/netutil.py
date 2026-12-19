"""Host and URL checks for outbound reads (research feeds): public hosts only.

``public_hostname`` validates an operator-typed host such as the research
Mastodon instance; ``check_public_url`` vets a URL before it is fetched (and
each redirect target); ``is_public_address`` vets the addresses a host
resolves to; ``is_web_url`` keeps only http(s) links from fetched feeds.
"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

WEB_SCHEMES = frozenset({"http", "https"})
HOSTNAME_MAX_CHARS = 253
# Names that only resolve on the operator's own machine or network.
LOCAL_NAMES = frozenset({"localhost", "localhost.localdomain"})
LOCAL_SUFFIXES = (
    ".localhost",
    ".local",
    ".localdomain",
    ".internal",
    ".lan",
    ".home.arpa",
)
_LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
_HOSTNAME = re.compile(rf"^{_LABEL}(?:\.{_LABEL})+$")


def is_public_address(text: str) -> bool:
    """True when ``text`` is an IP address on the public internet.

    Private, loopback, link-local, shared (CGNAT), reserved, multicast and
    unspecified addresses are not public; an IPv4-mapped IPv6 address is
    judged by its IPv4 part.
    """
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def public_hostname(raw: str) -> str:
    """Return ``raw`` as a bare, lower-case public host name.

    A leading ``https://`` (or ``http://``) and trailing slashes are dropped,
    as the Settings page has always accepted them.

    Raises:
        ValueError: ``raw`` is not a bare host name (it has a port, path,
            user or bad characters), or it names a private, loopback or
            link-local address or a local-only name such as ``localhost``.
    """
    host = str(raw).strip().lower()
    for prefix in ("https://", "http://"):
        host = host.removeprefix(prefix)
    host = host.rstrip("/")
    if not host:
        raise ValueError("must be a host name such as mastodon.social")
    if _is_ip(host):
        if not is_public_address(host):
            raise ValueError(f"'{host}' is a private or local address")
        return host
    if len(host) > HOSTNAME_MAX_CHARS or not _HOSTNAME.match(host):
        raise ValueError(
            f"'{raw}' is not a bare host name such as mastodon.social "
            "(no port, path or spaces)"
        )
    if host.rsplit(".", 1)[-1].isdigit():
        raise ValueError(f"'{host}' is not a valid host name")
    if host in LOCAL_NAMES or host.endswith(LOCAL_SUFFIXES):
        raise ValueError(f"'{host}' is a local name, not a public host")
    return host


def is_web_url(url: str) -> bool:
    """True when ``url`` is an absolute http(s) URL with a host."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    return parts.scheme.lower() in WEB_SCHEMES and bool(parts.hostname)


def check_public_url(url: str) -> str:
    """Return the host of ``url`` when it may be fetched; raise otherwise.

    Raises:
        ValueError: The URL is not http(s), or its host is not public by
            ``public_hostname`` (an explicit port is allowed here).
    """
    if not is_web_url(url):
        raise ValueError(f"refusing a non-http(s) URL: {url[:200]}")
    host = urlsplit(url.strip()).hostname or ""
    return public_hostname(host)


__all__ = [
    "check_public_url",
    "is_public_address",
    "is_web_url",
    "public_hostname",
]
