"""Publish to local copies of Threads, X, LinkedIn and Facebook Pages.

Each fake copies what the live site showed a signed-in profile (Dec 2026):

* Threads: no editor on the feed; **New thread** opens a dialog with a
  Lexical editor and a **Post** button, while the feed has a decoy **Post**
  of its own. Profile posts link to ``/@<handle>/post/<code>``.
* X: an inline editor (``tweetTextarea_0``) whose submit is
  ``tweetButtonInline``, next to a decoy **Schedule post**. Profile posts are
  articles linking ``/<handle>/status/<id>``.
* LinkedIn: **Start a post** opens a ProseMirror editor and a **Post**
  button. Own posts on ``/in/<slug>/recent-activity/all/`` carry only an
  analytics link with the activity URN, and a brand-new post has none yet;
  the "Post successful" notice links it as **View post**.
* Facebook Pages: on the Page, a person sees **Switch Now** and must not post;
  acting as the Page, "What's on your mind?" opens a dialog with **Next**
  then **Post**. Posts sit below the Page header; a post's timestamp links
  ``/<page>/posts/pfbid…`` only once hovered (a ``?__cft__`` placeholder
  before).

The real Chromium runs the real publish path; nothing touches the internet.
"""

from __future__ import annotations

import html
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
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
from autonomedia.core.status import NEEDS_AUTH, NEEDS_REVIEW, PUBLISHED
from autonomedia.publish import browser_flow
from autonomedia.publish import run as publish_mod

pytestmark = pytest.mark.e2e

DRAFT = "Shipping the field notes today.\n\nhttps://start.example.com"

RECORD_JS = """
async function record(kind, text) {
  await fetch('/record', {method: 'POST', body: JSON.stringify({kind, text})});
}
"""


@dataclass
class Site:
    platform: str
    posts: list[str] = field(default_factory=list)
    decoys: list[str] = field(default_factory=list)
    acting_as_page: bool = True
    linkless_new: bool = False  # LinkedIn: new posts have no link yet
    toast: bool = False  # LinkedIn: show "Post successful · View post"
    base: str = ""

    def items(self, render) -> str:
        pinned = render("An older pinned post", "old")
        return pinned + "".join(
            render(html.escape(text), f"n{index}")
            for index, text in reversed(list(enumerate(self.posts)))
        )

    def page_for(self, path: str) -> str | None:
        if self.platform == "threads":
            if path == "/":
                return THREADS_HOME
            if path == "/@me":
                return self.items(
                    lambda t, k: (
                        f"<div><div><span>{t}</span></div>"
                        f'<a href="/@me/post/C{k}">1m</a></div>'
                    )
                )
        if self.platform == "x":
            if path == "/":
                return X_HOME
            if path == "/me":
                return self.items(
                    lambda t, k: (
                        f"<article><div>{t}</div>"
                        f'<a href="/me/status/9{k[1:] or 0}0">1m</a></article>'
                    )
                )
        if self.platform == "linkedin":
            if path == "/":
                flag = "<script>window.TOAST = true;</script>" if self.toast else ""
                return flag + LINKEDIN_HOME
            if path == "/in/me/recent-activity/all/":
                return self.items(
                    lambda t, k: (
                        '<div role="listitem">'
                        f'<div data-testid="expandable-text-box">{t}</div>'
                        + (
                            ""
                            if self.linkless_new and k != "old"
                            else '<a href="/analytics/post-summary/urn:li:activity:'
                            f'7{k[1:] or 0}7/">views</a>'
                        )
                        + "</div>"
                    )
                )
        if self.platform == "facebook_pages" and path == "/me-page":
            head = (
                '<button aria-label="Switch Now">Switch Now</button>'
                if not self.acting_as_page
                else FACEBOOK_PAGE_COMPOSER
            )
            posts = self.items(
                lambda t, k: (
                    '<div><a href="?__cft__=1" onmouseover="this.href='
                    f"'/me-page/posts/pfbid0{k}xyz?__cft__=1'\">2m</a>"
                    f'<div>{t}</div><a href="/hashtag/notes">#notes</a></div>'
                )
            )
            return head + '<div style="height: 2400px">Page header</div>' + posts
        return None


THREADS_HOME = (
    "<script>"
    + RECORD_JS
    + """
function openThread() {
  const d = document.createElement('div');
  d.setAttribute('role', 'dialog');
  d.innerHTML = '<button>Cancel</button>' +
    '<div contenteditable="true" role="textbox" data-lexical-editor="true" ' +
    'aria-placeholder="What\\'s new?"></div><button>Post</button>';
  document.body.appendChild(d);
  d.querySelectorAll('button')[1].onclick = async () => {
    await record('post', d.querySelector('[role=textbox]').innerText); d.remove(); };
}
</script>
<button onclick="record('decoy', 'feed Post')">Post</button>
<button aria-label="New thread" onclick="openThread()">New thread</button>
"""
)

X_HOME = (
    "<script>"
    + RECORD_JS
    + "</script>"
    + """
<div contenteditable="true" role="textbox" data-testid="tweetTextarea_0"
     aria-label="Post text"></div>
<button data-testid="scheduleOption" aria-label="Schedule post"
        onclick="record('decoy', 'schedule')">Schedule</button>
<button data-testid="tweetButtonInline"
        onclick="const e = document.querySelector('[data-testid=tweetTextarea_0]');
                 record('post', e.innerText); e.innerHTML = '';">Post</button>
"""
)

LINKEDIN_HOME = (
    "<script>"
    + RECORD_JS
    + """
function startPost() {
  const box = document.createElement('div');
  box.innerHTML = '<div class="tiptap ProseMirror" contenteditable="true" ' +
    'role="textbox"></div><button>Post</button>';
  document.body.appendChild(box);
  box.querySelector('button').onclick = async () => {
    await record('post', box.querySelector('[role=textbox]').innerText);
    box.remove();
    if (window.TOAST) {
      const t = document.createElement('div');
      t.setAttribute('role', 'alert');
      t.innerHTML = 'Post successful. ' +
        '<a href="/feed/update/urn:li:activity:7555/">View post</a>';
      document.body.appendChild(t);
    }
  };
}
</script>
<button aria-label="Start a post" onclick="startPost()">Start a post</button>
"""
)

FACEBOOK_PAGE_COMPOSER = (
    "<script>"
    + RECORD_JS
    + """
function openPost() {
  const d = document.createElement('div');
  d.setAttribute('role', 'dialog');
  d.innerHTML = '<div contenteditable="true" role="textbox"></div>' +
    '<button>Next</button>';
  document.body.appendChild(d);
  d.querySelector('button').onclick = () => {
    const post = document.createElement('button');
    post.textContent = 'Post';
    post.onclick = async () => {
      await record('post', d.querySelector('[role=textbox]').innerText); d.remove(); };
    d.appendChild(post);
  };
}
</script>
<button onclick="openPost()">What's on your mind?</button>
"""
)


def _serve(site: Site) -> tuple[ThreadingHTTPServer, threading.Thread]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib hook name
            body = site.page_for(urlsplit(self.path).path)
            status = 200 if body is not None else 404
            payload = (
                f"<!doctype html><html><body>{body or 'Not found'}</body></html>"
            ).encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self) -> None:  # noqa: N802 - stdlib hook name
            length = int(self.headers.get("Content-Length", "0"))
            event = json.loads(self.rfile.read(length))
            (site.posts if event["kind"] == "post" else site.decoys).append(
                event["text"]
            )
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args: Any) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread


HANDLES = {
    "threads": "@me",
    "x": "@me",
    "linkedin": "{base}/in/me/",
    "facebook_pages": "{base}/me-page",
}


@pytest.fixture
def site(request, tmp_path, monkeypatch) -> Iterator[Site]:
    platform = request.param
    close_connection()
    fake = Site(platform)
    httpd, thread = _serve(fake)
    fake.base = f"http://127.0.0.1:{httpd.server_address[1]}"
    screenshots = tmp_path / "screenshots"
    screenshots.mkdir()
    upper = platform.upper()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / f"{platform}.db"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", platform)
    monkeypatch.setenv("PUBLISH_MIN_INTERVAL_SECONDS", "0")
    monkeypatch.setenv(f"{upper}_URL", fake.base)
    monkeypatch.setenv("LINKEDIN_URL", fake.base)
    monkeypatch.setenv(f"{upper}_BROWSER_DATA_DIR", str(tmp_path / "profile"))
    monkeypatch.setattr(browser_flow, "SCREENSHOT_DIR", screenshots)
    monkeypatch.setattr(browser_flow, "CONFIRM_TIMEOUT_SECONDS", 3)
    monkeypatch.setattr(browser_flow, "TOAST_WAIT_SECONDS", 1.5)
    init_db()
    write_session(tmp_path / "profile", HANDLES[platform].format(base=fake.base))
    try:
        yield fake
    finally:
        close_connection()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _approved(platform: str) -> tuple[str, str]:
    idea_id = store_idea("Spike", "Base content.", [platform])
    content_id = save_content(idea_id, platform, DRAFT)["id"]
    approve_content(content_id)
    return idea_id, content_id


EXPECTED_LINK = {
    "threads": "/@me/post/Cn0",
    "x": "/me/status/900",
    "linkedin": "/feed/update/urn:li:activity:707/",
    "facebook_pages": "/me-page/posts/pfbid0n0xyz",
}


@pytest.mark.parametrize(
    "site", ["threads", "x", "linkedin", "facebook_pages"], indirect=True
)
async def test_publish_posts_once_and_finds_the_post(site: Site):
    idea_id, content_id = _approved(site.platform)

    result = await publish_mod.run_publish(content_id, "manual")

    assert result["outcome"] == PUBLISHED, result.get("error")
    assert result["url"].endswith(EXPECTED_LINK[site.platform]), result["url"]
    assert len(site.posts) == 1
    assert " ".join(site.posts[0].split()) == " ".join(DRAFT.split())
    assert site.decoys == []  # the feed's own Post / Schedule were never clicked
    (row,) = get_post_history(idea_id)
    assert (row["status"], row["published_url"]) == (PUBLISHED, result["url"])
    assert Path(result["evidence_path"]).is_file()  # noqa: ASYNC240


@pytest.mark.parametrize("site", ["facebook_pages"], indirect=True)
async def test_facebook_refuses_to_post_while_acting_as_the_person(site: Site):
    site.acting_as_page = False
    _idea_id, content_id = _approved("facebook_pages")

    result = await publish_mod.run_publish(content_id, "manual")

    assert result["outcome"] == NEEDS_AUTH
    assert "Switch Now" in result["error"]
    assert site.posts == []


@pytest.mark.parametrize("site", ["linkedin"], indirect=True)
async def test_linkedin_reads_the_new_post_from_its_posted_notice(site: Site):
    site.linkless_new = True
    site.toast = True
    idea_id, content_id = _approved("linkedin")

    result = await publish_mod.run_publish(content_id, "manual")

    assert result["outcome"] == PUBLISHED, result.get("error")
    assert result["url"].endswith("/feed/update/urn:li:activity:7555/")
    assert len(site.posts) == 1


@pytest.mark.parametrize("site", ["linkedin"], indirect=True)
async def test_linkedin_never_credits_an_older_post_to_a_linkless_new_one(
    site: Site,
):
    """Live, Dec 2026: the new post had no link yet, and the older post's
    analytics link was recorded as its proof. No link means review."""
    site.linkless_new = True
    idea_id, content_id = _approved("linkedin")

    result = await publish_mod.run_publish(content_id, "manual")

    assert result["outcome"] == NEEDS_REVIEW
    assert len(site.posts) == 1  # it was posted once; only the proof is open
    (row,) = get_post_history(idea_id)
    assert row["published_url"] is None
