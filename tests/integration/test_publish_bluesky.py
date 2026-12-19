"""Publish to a local "Bluesky" that copies the real page structure (Dec 2026).

Read from bsky.app with a signed-in profile:

* the home feed has no composer: "What's up?" is a prompt and **New post** is
  a button; either opens a dialog holding a ProseMirror editor
  (``div.ProseMirror[contenteditable=true]``);
* the dialog's submit is ``aria-label="Publish post"``,
  ``data-testid="composerPublishBtn"``;
* after posting the app stays on the feed; the proof is the profile page,
  where each post is ``[data-testid="feedItem-by-<handle>"]`` with a link to
  ``/profile/<handle>/post/<rkey>``.

The real Chromium runs the real publish path against this site.
"""

from __future__ import annotations

import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from autonomedia.browser.session import write_session
from autonomedia.core.database import (
    approve_content,
    close_connection,
    get_post_history,
    init_db,
    save_content,
    store_idea,
)
from autonomedia.core.status import FAILED, NEEDS_AUTH, PUBLISHED
from autonomedia.publish import browser_flow
from autonomedia.publish import run as publish_mod

pytestmark = pytest.mark.e2e

HANDLE = "me.bsky.social"
DRAFT = (
    "I teach #DigitalLiteracy and #AIPrompting from real use.\n\n⬇\n\n"
    "https://start.example.com"
)

HOME = """
<nav><a href="/">Home</a></nav>
<div class="prompt">What's up?</div>
<button aria-label="New post" onclick="openComposer()">New post</button>
<div id="feed"></div>
<script>
function openComposer() {
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog');
  dialog.innerHTML =
    '<button aria-label="Cancel">Cancel</button>' +
    '<div class="tiptap ProseMirror" contenteditable="true"></div>' +
    '<button aria-label="Publish post" data-testid="composerPublishBtn">Post</button>';
  document.body.appendChild(dialog);
  dialog.querySelector('[data-testid=composerPublishBtn]').onclick = async () => {
    const text = dialog.querySelector('.ProseMirror').innerText;
    await fetch('/xrpc/post', {method: 'POST', body: JSON.stringify({text})});
    dialog.remove();
  };
}
</script>
"""


class FakeBluesky:
    def __init__(self) -> None:
        self.posts: list[str] = []
        self.with_new_post_button = True

    def page(
        self, handler: BaseHTTPRequestHandler, body: str, status: int = 200
    ) -> None:
        payload = f"<!doctype html><html><body>{body}</body></html>".encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    def get(self, handler: BaseHTTPRequestHandler) -> None:
        path = urlsplit(handler.path).path
        if path == "/":
            home = HOME if self.with_new_post_button else "<div>What's up?</div>"
            self.page(handler, home)
        elif path == f"/profile/{HANDLE}":
            items = "".join(
                f'<div data-testid="feedItem-by-{HANDLE}"><div>{html.escape(text)}'
                f'</div><a href="/profile/{HANDLE}/post/3post{index}">1m</a></div>'
                for index, text in reversed(list(enumerate(self.posts)))
            )
            pinned = (
                f'<div data-testid="feedItem-by-{HANDLE}"><div>An older pinned post'
                f'</div><a href="/profile/{HANDLE}/post/3pinned">12d</a></div>'
            )
            self.page(handler, pinned + items)
        else:
            self.page(handler, "<h1>Not found</h1>", status=404)

    def post(self, handler: BaseHTTPRequestHandler) -> None:
        length = int(handler.headers.get("Content-Length", "0"))
        self.posts.append(json.loads(handler.rfile.read(length))["text"])
        handler.send_response(200)
        handler.send_header("Content-Length", "0")
        handler.end_headers()


@pytest.fixture
def bluesky(tmp_path, monkeypatch):
    close_connection()
    site = FakeBluesky()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib hook name
            site.get(self)

        def do_POST(self) -> None:  # noqa: N802 - stdlib hook name
            site.post(self)

        def log_message(self, *args: Any) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    screenshots = tmp_path / "screenshots"
    screenshots.mkdir()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "bluesky.db"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "bluesky")
    monkeypatch.setenv("PUBLISH_MIN_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("BLUESKY_URL", f"http://127.0.0.1:{httpd.server_address[1]}")
    monkeypatch.setenv("BLUESKY_BROWSER_DATA_DIR", str(tmp_path / "profile"))
    monkeypatch.setattr(browser_flow, "SCREENSHOT_DIR", screenshots)
    monkeypatch.setattr(browser_flow, "CONFIRM_TIMEOUT_SECONDS", 5)
    init_db()
    write_session(tmp_path / "profile", HANDLE)
    try:
        yield site
    finally:
        close_connection()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _approved() -> tuple[str, str]:
    idea_id = store_idea("Bluesky spike", "Base content.", ["bluesky"])
    content_id = save_content(idea_id, "bluesky", DRAFT)["id"]
    approve_content(content_id)
    return idea_id, content_id


async def test_publish_opens_the_dialog_posts_once_and_proves_it(bluesky):
    idea_id, content_id = _approved()

    result = await publish_mod.run_publish(content_id, "manual")

    assert result["outcome"] == PUBLISHED, result.get("error")
    assert result["url"].endswith(f"/profile/{HANDLE}/post/3post0")
    assert len(bluesky.posts) == 1
    assert " ".join(bluesky.posts[0].split()) == " ".join(DRAFT.split())
    (row,) = get_post_history(idea_id)
    assert (row["status"], row["published_url"]) == (PUBLISHED, result["url"])
    assert Path(result["evidence_path"]).is_file()  # noqa: ASYNC240


async def test_a_missing_composer_on_a_live_session_is_a_failure_not_a_sign_out(
    bluesky,
):
    bluesky.with_new_post_button = False
    _idea_id, content_id = _approved()

    result = await publish_mod.run_publish(content_id, "manual")

    assert result["outcome"] == FAILED
    assert result["outcome"] != NEEDS_AUTH
    assert "composer not found" in result["error"]
    assert bluesky.posts == []
