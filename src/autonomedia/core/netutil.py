"""Host and URL checks for outbound reads (research feeds): public hosts only.

``public_hostname`` validates an operator-typed host such as the research
Mastodon instance; ``check_public_url`` vets a URL before it is fetched (and
each redirect target); ``is_public_address`` vets the addresses a host
resolves to; ``is_web_url`` keeps only http(s) links from fetched feeds.
``port_is_free`` is about this machine: whether a server could listen there.
"""

from __future__ import annotations

import ipaddress
import re
import socket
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
# IPv6 forms that carry an IPv4 address in their low 32 bits: judged by it.
# NAT64 (RFC 6052), IPv4-compatible (deprecated) and SIIT IPv4-translated.
EMBEDDED_IPV4_V6 = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("::/96"),
    ipaddress.IPv6Network("::ffff:0:0:0/96"),
)
IPV4_MASK = 0xFFFFFFFF
# Deprecated site-local addresses (RFC 3879): never public.
SITE_LOCAL_V6 = ipaddress.IPv6Network("fec0::/10")
_LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
_HOSTNAME = re.compile(rf"^{_LABEL}(?:\.{_LABEL})+$")


def is_public_address(text: str) -> bool:
    """True when ``text`` is an IP address on the public internet.

    Private, loopback, link-local, shared (CGNAT), reserved, multicast and
    unspecified addresses are not public, nor are IPv6 site-local ones
    (``fec0::/10``). An IPv6 address that embeds an IPv4 one (IPv4-mapped,
    NAT64 ``64:ff9b::/96``, IPv4-compatible ``::/96``, SIIT
    ``::ffff:0:0:0/96``) is judged by its IPv4 part.
    """
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address in SITE_LOCAL_V6:
            return False
        embedded = _embedded_ipv4(address)
        if embedded is not None:
            address = embedded
    return address.is_global and not address.is_multicast


def _embedded_ipv4(address: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address an IPv6 form carries in its low 32 bits, if it is one."""
    if address.ipv4_mapped:
        return address.ipv4_mapped
    if any(address in net for net in EMBEDDED_IPV4_V6):
        return ipaddress.IPv4Address(int(address) & IPV4_MASK)
    return None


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


def repository_name(raw: str) -> str:
    """``raw`` as ``owner/name``; a pasted GitHub address is fine.

    Raises:
        ValueError: it is no repository on GitHub.
    """
    text = str(raw).strip().removeprefix("https://github.com/")
    text = text.rstrip("/").removesuffix(".git")
    name = r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}"
    if not re.fullmatch(f"{name}/{name}", text):
        raise ValueError("must be a GitHub repository such as owner/name")
    return text


__all__ = [
    "check_public_url",
    "is_public_address",
    "is_web_url",
    "port_is_free",
    "public_hostname",
    "repository_name",
]


def port_is_free(port: int, host: str = "127.0.0.1") -> bool:
    """Whether a server could listen on ``port`` without taking it from anyone.

    Binding alone does not tell: macOS lets a program take 127.0.0.1 from one that
    listens on every address. So nobody may answer there either.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        # As the server will: a port just given back is free.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    for address in ("127.0.0.1", "::1"):
        try:
            socket.create_connection((address, port), timeout=1).close()
        except OSError:
            continue
        return False
    return True
