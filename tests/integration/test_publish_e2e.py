"""End-to-end publish spike against a throwaway HTTP "Mastodon".

These tests launch the real headless Chromium through ``BrowserProvider`` and
run the real click path against a tiny local server. They defend the three
outcomes the operator can observe: a confirmed permalink, a timeline fallback
when the redirect lands somewhere useless, and ``needs_review`` when the status
cannot be proven either way -- with exactly one submit and the draft untouched.
"""

import html
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from autonomedia.browser.session import write_session
from autonomedia.core.database import (
    approve_content,
    close_connection,
    get_idea,
    get_post_history,
    init_db,
    latest_content,
    save_content,
    store_idea,
)
from autonomedia.core.status import NEEDS_REVIEW, PUBLISHED
from autonomedia.publish import browser_flow
from autonomedia.publish import run as publish_mod

pytestmark = pytest.mark.e2e

DRAFT = "Publish spike draft."


class SpikeServer:
    """One in-process Mastodon-shaped site with configurable redirects."""

    def __init__(self) -> None:
        self.redirect_to = "/@operator/42"
        self.form_action = ""
        self.draft = ""
        self.submit_count = 0
        self.compose_views = 0
        self.submitted_texts: list[str] = []

    def send_html(
        self, handler: BaseHTTPRequestHandler, body: str, status: int = 200
    ) -> None:
        payload = f"<!doctype html><html><body>{body}</body></html>".encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    def handle_get(self, handler: BaseHTTPRequestHandler) -> None:
        path = urlsplit(handler.path).path
        if path == "/":
            self.send_html(handler, "<h1>Home</h1>")
        elif path == "/statuses/new":
            self.compose_views += 1
            self.send_html(
                handler,
                '<form method="post" action="' + self.form_action + '">'
                '<textarea name="text" placeholder="What\'s on your mind?">'
                "</textarea>"
                '<button type="submit">Publish</button>'
                "</form>",
            )
        elif path == "/home":
            self.send_html(handler, "<h1>Home</h1>")
        elif path == "/@operator":
            self.send_html(
                handler,
                "<article><p>"
                + html.escape(self.draft)
                + '</p><a href="/@operator/43">permalink</a></article>',
            )
        elif path == "/@operator/42":
            self.send_html(handler, "<h1>Status</h1>")
        else:
            self.send_html(handler, "<h1>Not found</h1>", status=404)

    def handle_post(self, handler: BaseHTTPRequestHandler) -> None:
        path = urlsplit(handler.path).path
        length = int(handler.headers.get("Content-Length", "0"))
        body = handler.rfile.read(length).decode("utf-8")
        if path != "/statuses/new":
            self.send_html(handler, "<h1>Not found</h1>", status=404)
            return
        self.submit_count += 1
        self.submitted_texts.append(parse_qs(body).get("text", [""])[0])
        handler.send_response(303)
        handler.send_header("Location", self.redirect_to)
        handler.send_header("Content-Length", "0")
        handler.end_headers()


def _handler_class(server: SpikeServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib hook name
            server.handle_get(self)

        def do_POST(self) -> None:  # noqa: N802 - stdlib hook name
            server.handle_post(self)

        def log_message(self, *args: Any) -> None:
            pass

    return Handler


@pytest.fixture
def spike(tmp_path, monkeypatch):
    """Run the real publish path against a local server and throwaway state."""
    close_connection()
    server = SpikeServer()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler_class(server))
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    screenshots = tmp_path / "screenshots"
    screenshots.mkdir()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "publish-e2e.db"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_MIN_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("MASTODON_URL", f"http://127.0.0.1:{httpd.server_address[1]}")
    monkeypatch.setenv("MASTODON_BROWSER_DATA_DIR", str(tmp_path / "profile"))
    monkeypatch.setattr(browser_flow, "SCREENSHOT_DIR", screenshots)
    init_db()

    try:
        yield server
    finally:
        close_connection()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def seed_publishable_idea(draft: str) -> tuple[str, str]:
    idea_id = store_idea("Publish spike", "Base content.", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", draft)["id"]
    approve_content(content_id)
    return idea_id, content_id


def seed_green_session(profile: Path) -> None:
    write_session(profile, "@operator@localhost")


async def test_permalink_confirms_publish_for_the_content(
    spike: SpikeServer, tmp_path: Path
) -> None:
    idea_id, content_id = seed_publishable_idea(DRAFT)
    spike.draft = DRAFT
    seed_green_session(tmp_path / "profile")

    result = await publish_mod.run_publish(content_id, "mastodon")

    assert result["outcome"] == PUBLISHED
    assert result["url"].endswith("/@operator/42")
    history = get_post_history(idea_id)
    assert len(history) == 1
    assert history[0]["status"] == PUBLISHED
    assert history[0]["content_id"] == content_id
    assert history[0]["published_url"] == result["url"]
    # Publishing one content row no longer closes the idea itself.
    assert get_idea(idea_id)["status"] == "ready_to_post"
    evidence = Path(result["evidence_path"])
    assert evidence.is_file()  # noqa: ASYNC240
    assert evidence.stat().st_size > 0  # noqa: ASYNC240
    assert spike.submit_count == 1
    assert spike.compose_views == 1
    assert spike.submitted_texts == [DRAFT]


async def test_timeline_fallback_finds_the_status_when_redirect_is_useless(
    spike: SpikeServer, tmp_path: Path
) -> None:
    idea_id, content_id = seed_publishable_idea(DRAFT)
    spike.draft = DRAFT
    spike.redirect_to = "/home"
    seed_green_session(tmp_path / "profile")

    result = await publish_mod.run_publish(content_id, "mastodon")

    assert result["outcome"] == PUBLISHED
    assert result["url"].endswith("/@operator/43")
    assert DRAFT in result["observed_text"]
    history = get_post_history(idea_id)
    assert len(history) == 1
    assert history[0]["status"] == PUBLISHED
    assert history[0]["content_id"] == content_id
    assert history[0]["published_url"] == result["url"]
    assert get_idea(idea_id)["status"] == "ready_to_post"
    assert spike.submit_count == 1
    assert spike.compose_views == 1
    assert spike.submitted_texts == [DRAFT]


async def test_unprovable_publish_parks_the_idea_for_review(
    spike: SpikeServer, tmp_path: Path, monkeypatch
) -> None:
    idea_id, content_id = seed_publishable_idea(DRAFT)
    draft_before = latest_content(idea_id, "mastodon")
    spike.draft = DRAFT
    spike.redirect_to = "/home"
    seed_green_session(tmp_path / "profile")

    async def no_status(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(browser_flow, "_status_from_profile", no_status)
    monkeypatch.setattr(browser_flow, "CONFIRM_TIMEOUT_SECONDS", 0.2)

    result = await publish_mod.run_publish(content_id, "mastodon")

    assert result["outcome"] == NEEDS_REVIEW
    assert "neither a status permalink" in result["error"]
    assert get_idea(idea_id)["status"] == "ready_to_post"
    history = get_post_history(idea_id)
    assert len(history) == 1
    assert history[0]["status"] == NEEDS_REVIEW
    assert history[0]["content_id"] == content_id
    assert history[0]["published_url"] is None
    assert [row for row in history if row["status"] == PUBLISHED] == []
    # The click happened, so the attempt is recorded even without confirmation.
    assert spike.submit_count == 1
    assert Path(result["evidence_path"]).is_file()  # noqa: ASYNC240
    # A review request must leave the approved draft exactly as it was.
    assert latest_content(idea_id, "mastodon") == draft_before
    assert latest_content(idea_id, "mastodon")["body"] == DRAFT
