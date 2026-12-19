"""P2.3 with a real browser: what a site actually sees from ``BrowserProvider``.

A local HTTP server records the request headers; the page reports its own
``navigator`` values. Headless and headed launches must present the same
browser, and the user agent's Chrome major must equal the engine's
(``Sec-CH-UA``). Only the headless launch is exercised here, since a headed
one would open a visible window; both use the same full Chromium binary.
"""

from __future__ import annotations

import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from autonomedia.browser.provider import BrowserProvider
from autonomedia.browser.session import chromium_major

pytestmark = pytest.mark.e2e


@pytest.fixture
def site():
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            seen.append({k.lower(): v for k, v in self.headers.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><body>ok</body></html>")

        def log_message(self, *_args: Any) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/", seen
    finally:
        server.shutdown()
        server.server_close()


async def _visit(profile: str, url: str, *, headless: bool) -> dict[str, Any]:
    async with BrowserProvider(profile, task_id=None, headless=headless) as context:
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(url)
        return await page.evaluate(
            """() => ({
                ua: navigator.userAgent,
                webdriver: navigator.webdriver,
                brands: navigator.userAgentData
                    ? navigator.userAgentData.brands.map(b => b.brand)
                    : null,
                width: window.innerWidth,
            })"""
        )


async def test_headless_presents_the_same_browser_as_a_person_would_see(tmp_path, site):
    url, seen = site

    page = await _visit(str(tmp_path / "profile"), url, headless=True)

    headers = seen[0]
    hints = headers["sec-ch-ua"]
    assert "HeadlessChrome" not in hints
    assert "HeadlessChrome" not in headers["user-agent"]
    assert "HeadlessChrome" not in (page["brands"] or [])
    engine = re.search(r'"Chromium";v="(\d+)"', hints)
    agent = re.search(r"Chrome/(\d+)\.0\.0\.0", headers["user-agent"])
    assert engine and agent
    assert agent.group(1) == engine.group(1) == str(chromium_major())
    assert page["webdriver"] is False
    assert page["width"] == 1440
