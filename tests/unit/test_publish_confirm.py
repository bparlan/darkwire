"""``_confirm_publish``: which errors mean "the page is still loading" (audit B10).

A fake page stands in for Playwright: nothing launches a browser.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from playwright.async_api import Error as PlaywrightError

from autonomedia.core.status import NEEDS_REVIEW
from autonomedia.publish import browser_flow


@pytest.fixture
def page(monkeypatch, tmp_path):
    async def no_toast(_page: Any, _platform: str) -> None:
        return None

    async def screenshot(_page: Any, _platform: str, kind: str = "evidence") -> str:
        return f"{kind}.png"

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(browser_flow, "_toast_permalink", no_toast)
    monkeypatch.setattr(browser_flow, "_screenshot", screenshot)
    monkeypatch.setattr(browser_flow, "TOAST_WAIT_SECONDS", 0.0)
    monkeypatch.setattr(browser_flow.asyncio, "sleep", no_sleep)
    return SimpleNamespace(url="https://social.example/home")


async def test_a_playwright_error_while_polling_means_poll_again(
    page, monkeypatch, tmp_path
):
    calls = 0

    async def navigating_then_gone(_page: Any, _handler: Any) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PlaywrightError("Execution context was destroyed")
        return False

    monkeypatch.setattr(browser_flow, "_composer_present", navigating_then_gone)

    result = await browser_flow._confirm_publish(
        page, object(), "Body.", str(tmp_path), "mastodon"
    )

    assert calls == 2
    assert result["status"] == NEEDS_REVIEW


async def test_any_other_error_is_not_read_as_composer_present(
    page, monkeypatch, tmp_path
):
    async def broken(_page: Any, _handler: Any) -> bool:
        raise AttributeError("handler has no COMPOSER_PLACEHOLDERS")

    monkeypatch.setattr(browser_flow, "_composer_present", broken)

    with pytest.raises(AttributeError):
        await browser_flow._confirm_publish(
            page, object(), "Body.", str(tmp_path), "mastodon"
        )
