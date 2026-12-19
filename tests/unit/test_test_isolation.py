"""Audit v2.0 F1/F2: the fast suites never touch real profiles, network or browsers."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from autonomedia.core.config import PROJECT_ROOT, settings


def test_browser_profiles_live_in_the_tests_tmp_dir(tmp_path):
    assert settings.browser_data_dir == tmp_path / "browser_profiles"
    assert not settings.profile_dir("mastodon").is_relative_to(PROJECT_ROOT)


def test_a_real_network_request_fails_the_test():
    async def fetch():
        async with httpx.AsyncClient() as client:
            await client.get("https://example.invalid/")

    with pytest.raises(RuntimeError, match="must not reach the network"):
        asyncio.run(fetch())


def test_a_supplied_transport_still_works():
    async def fetch():
        transport = httpx.MockTransport(lambda request: httpx.Response(204))
        async with httpx.AsyncClient(transport=transport) as client:
            return (await client.get("https://example.invalid/")).status_code

    assert asyncio.run(fetch()) == 204


def test_a_browser_launch_fails_the_test():
    from playwright.async_api import async_playwright

    async def launch():
        async with async_playwright() as playwright:
            await playwright.chromium.launch()

    with pytest.raises(RuntimeError, match="must not launch a real browser"):
        asyncio.run(launch())
