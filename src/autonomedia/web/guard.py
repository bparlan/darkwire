"""Request guard: only this machine, and only this page, may drive the API.

The process holds signed-in social sessions and a publish button, with no
login of its own. Two checks close the doors a browser leaves open:

* Host allowlist — a DNS-rebinding page resolves its own name to 127.0.0.1;
  its requests still carry that name in ``Host`` and are refused (400).
* Cross-site requests — any page the operator opens can point an ``<img>``,
  form or ``fetch`` at localhost, and some GETs launch signed-in Chromium
  (connection probes). Browsers label such requests with ``Sec-Fetch-Site``
  and ``Origin``; every cross-site request is refused (403), whatever its
  method (resource isolation). The one exception: a cross-site link may open
  the dashboard page itself, never an ``/api`` route, and never inside another
  site's frame (clickjacking; the page also sends ``X-Frame-Options``).
  Requests without either header (CLI, curl, tests) are not browser-driven
  and pass.
"""

from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

from autonomedia.core.config import settings

SAFE_METHODS = frozenset({"GET", "HEAD"})
TRUSTED_FETCH_SITES = frozenset({"same-origin", "none"})
# A cross-site navigation into one of these is another site framing the page.
FRAMED_FETCH_DESTS = frozenset({"iframe", "frame", "embed", "object"})


def _hostname(host_header: str) -> str:
    """``127.0.0.1:8000`` -> ``127.0.0.1``; ``[::1]:8000`` -> ``::1``."""
    return (urlsplit(f"//{host_header}").hostname or "").lower()


def _cross_site(headers: dict[str, str], host_header: str) -> bool:
    fetch_site = headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in TRUSTED_FETCH_SITES:
        return True
    origin = headers.get("origin")
    return origin is not None and urlsplit(origin).netloc != host_header


def _page_navigation(scope: Scope, headers: dict[str, str]) -> bool:
    """A link from another site opening the dashboard, not an API call."""
    return (
        scope["method"] in SAFE_METHODS
        and headers.get("sec-fetch-mode") == "navigate"
        and headers.get("sec-fetch-dest") not in FRAMED_FETCH_DESTS
        and not scope["path"].startswith("/api")
    )


class RequestGuard:
    """Pure ASGI middleware; refuses before any route or body is read."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]
        }
        host_header = headers.get("host", "")
        if _hostname(host_header) not in settings.allowed_hosts:
            await _refuse(send, 400, b'{"detail":"host not allowed"}')
            return
        if _cross_site(headers, host_header) and not _page_navigation(scope, headers):
            await _refuse(send, 403, b'{"detail":"cross-site request refused"}')
            return
        await self.app(scope, receive, send)


async def _refuse(send: Send, status: int, body: bytes) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
