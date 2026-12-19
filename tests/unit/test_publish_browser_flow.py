"""``browser_flow``: failures before the click (audit B4) and the timeline
fallback's matching (audit A9).

Fakes stand in for Playwright and the browser provider: nothing launches.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from autonomedia.core import sessions
from autonomedia.core.platform import proof
from autonomedia.core.status import FAILED
from autonomedia.publish import browser_flow

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


# --- fakes ---------------------------------------------------------------------------
class _Attr:
    def __init__(self, value: str) -> None:
        self.value = value

    async def get_attribute(self, _name: str) -> str:
        return self.value


class _List:
    def __init__(self, items: list[Any]) -> None:
        self.items = items

    async def count(self) -> int:
        return len(self.items)

    def nth(self, index: int) -> Any:
        return self.items[index]


class _Article:
    def __init__(self, text: str, href: str, posted: datetime | None = None) -> None:
        self.text = text
        self.href = href
        self.posted = posted

    async def inner_text(self) -> str:
        return self.text

    def locator(self, selector: str) -> _List:
        if selector == "time[datetime]":
            return _List([_Attr(self.posted.isoformat())] if self.posted else [])
        return _List([_Attr(self.href)])


class _TimelinePage:
    def __init__(self, articles: list[_Article]) -> None:
        self.articles = articles

    async def goto(self, _url: str) -> None:
        return None

    async def wait_for_timeout(self, _ms: float) -> None:
        return None

    def locator(self, _selector: str) -> _List:
        return _List(self.articles)


async def _timeline(articles: list[_Article], body: str, **kwargs: Any) -> str | None:
    return await browser_flow._status_from_profile(
        _TimelinePage(articles),
        "https://mastodon.test",
        "@operator@mastodon.test",
        body,
        "mastodon",
        **kwargs,
    )


# --- A9: the timeline fallback matches the whole post ------------------------------
BODY = "Launch day is here. Read the notes at https://example.com/notes and tell us."


def test_post_texts_are_the_parts_between_links():
    assert proof.post_texts(BODY) == [
        "Launch day is here. Read the notes at",
        "and tell us.",
    ]
    assert proof.post_texts("  only   words\n\nhere ") == ["only words here"]


async def test_an_older_post_that_only_opens_the_same_way_is_not_credited():
    older = _Article(
        "Launch day is here. Read the notes at example.com/old… and say hi.",
        "/@operator/41",
    )

    assert await _timeline([older], BODY) is None


async def test_the_whole_post_is_found_with_its_link_shortened():
    ours = _Article(
        "Launch day is here. Read the notes at example.com/notes… and tell us.",
        "/@operator/42",
    )

    assert await _timeline([ours], BODY) == "https://mastodon.test/@operator/42"


async def test_a_post_shown_as_older_than_the_click_is_skipped():
    text = "Launch day is here. Read the notes at example.com/n and tell us."
    repeat = _Article(text, "/@operator/40", posted=NOW - timedelta(days=3))
    ours = _Article(text, "/@operator/43", posted=NOW + timedelta(seconds=5))

    found = await _timeline([repeat, ours], BODY, not_before=NOW)

    assert found == "https://mastodon.test/@operator/43"


async def test_a_small_clock_skew_still_counts_as_this_post():
    text = "Launch day is here. Read the notes at example.com/n and tell us."
    ours = _Article(text, "/@operator/44", posted=NOW - timedelta(seconds=20))

    found = await _timeline([ours], BODY, not_before=NOW)

    assert found == "https://mastodon.test/@operator/44"


def test_the_page_scripts_match_every_part_and_check_the_time():
    assert "needles.every" in proof.FIND_LINK_JS
    assert "time[datetime]" in proof.FIND_LINK_JS
    assert "needles.every" in proof.MARK_LINKS_JS
    assert proof.not_before_ms(None) is None
    assert proof.not_before_ms(NOW) == (NOW - proof.POST_TIME_SKEW).timestamp() * 1000


# --- B4: a browser failure before the click is a plain failure ---------------------
class _Handler:
    COMPOSER_PLACEHOLDERS: tuple[str, ...] = ()

    def __init__(self, *, fail_typing: bool = False) -> None:
        self.fail_typing = fail_typing

    def start_url(self, _handle: str | None) -> str:
        return "https://mastodon.test/statuses/new"

    async def find_composer(self, _page: Any) -> object:
        return object()

    async def type_like_human(self, _composer: Any, _body: str) -> None:
        if self.fail_typing:
            raise RuntimeError("Target page, context or browser has been closed")

    async def read_composer_text(self, _composer: Any) -> str:
        return "Body."


class _Page:
    def __init__(self, *, fail_goto: bool = False) -> None:
        self.fail_goto = fail_goto
        self.url = "https://mastodon.test/home"

    async def goto(self, _url: str) -> None:
        if self.fail_goto:
            raise RuntimeError("net::ERR_CONNECTION_REFUSED")

    async def wait_for_timeout(self, _ms: float) -> None:
        return None


class _Context:
    def __init__(self, page: _Page) -> None:
        self.pages = [page]


def _provider(page: _Page | None, *, fail_launch: bool = False) -> Any:
    class _Provider:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _Context:
            if fail_launch:
                raise RuntimeError("profile already in use")
            assert page is not None
            return _Context(page)

        async def __aexit__(self, *_exc: Any) -> None:
            return None

    return _Provider


@pytest.fixture
def flow(monkeypatch, tmp_path):
    async def screenshot(_page: Any, _platform: str, kind: str = "evidence") -> str:
        return f"{kind}.png"

    monkeypatch.setattr(browser_flow, "_screenshot", screenshot)
    monkeypatch.setattr(
        sessions, "session_state", lambda _platform, **_: {"status": "green"}
    )
    monkeypatch.setattr(sessions, "usable", lambda _state: True)
    return str(tmp_path)


async def _publish(profile: str, handler: Any) -> dict[str, Any]:
    return await browser_flow._publish_one(
        handler, profile, "content-1234", "Body.", "mastodon"
    )


async def test_a_browser_that_will_not_launch_clicked_nothing(flow, monkeypatch):
    monkeypatch.setattr(
        browser_flow, "BrowserProvider", _provider(None, fail_launch=True)
    )

    result = await _publish(flow, _Handler())

    assert result["status"] == FAILED
    assert "nothing was clicked" in result["error"]
    assert "profile already in use" in result["error"]


async def test_a_page_that_will_not_load_clicked_nothing(flow, monkeypatch):
    monkeypatch.setattr(
        browser_flow, "BrowserProvider", _provider(_Page(fail_goto=True))
    )

    result = await _publish(flow, _Handler())

    assert result["status"] == FAILED
    assert "nothing was clicked" in result["error"]
    assert result["evidence_path"] == "before_click.png"


async def test_an_error_while_typing_clicked_nothing(flow, monkeypatch):
    monkeypatch.setattr(browser_flow, "BrowserProvider", _provider(_Page()))

    result = await _publish(flow, _Handler(fail_typing=True))

    assert result["status"] == FAILED
    assert "nothing was clicked" in result["error"]


async def test_an_error_after_the_click_escapes_for_review(flow, monkeypatch):
    monkeypatch.setattr(browser_flow, "BrowserProvider", _provider(_Page()))
    clicks: list[str] = []

    class _Button:
        async def click(self) -> None:
            clicks.append("click")
            raise RuntimeError("navigation interrupted")

    async def button(*_args: Any) -> _Button:
        return _Button()

    monkeypatch.setattr(browser_flow, "_publish_button", button)

    with pytest.raises(RuntimeError, match="navigation interrupted"):
        await _publish(flow, _Handler())
    assert clicks == ["click"]
