"""The app with a pretend GitHub and website, for a browser (M43S3).

``uvicorn tests.fake_site_app:app`` publishes articles into memory: no request
leaves the machine. The site's check takes ``CHECK_SECONDS``.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from typing import Any

import httpx

from autonomedia import apis, worker
from autonomedia.articles import publish
from autonomedia.core.config import registry
from autonomedia.research import fetch
from autonomedia.web.app import app
from tests.fake_github import REPOSITORY, FakeGitHub

SITE = "https://example.com"
CHECK_SECONDS = float(os.environ.get("FAKE_CHECK_SECONDS", "4"))
CYCLE_SECONDS = 0.5


class SlowCheck(FakeGitHub):
    """Its check is running until some time after the pull request opened."""

    opened = 0.0

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.conclusion = (
            "success" if time.monotonic() - self.opened > CHECK_SECONDS else None
        )
        answer = super()._answer(request)
        if request.method == "POST" and request.url.path.endswith("/pulls"):
            self.opened = time.monotonic()
        return answer


GITHUB = SlowCheck()


def _getter(*_: Any, **__: Any) -> fetch.Getter:
    async def get(url: str) -> bytes:
        site = "/".join(url.split("/", 3)[:3])
        if (found := GITHUB.page(site, url)) is not None:
            return found
        answer = httpx.Response(404, request=httpx.Request("GET", url))
        raise httpx.HTTPStatusError("404", request=answer.request, response=answer)

    return get


def _work() -> None:
    while True:
        time.sleep(CYCLE_SECONDS)
        publish.plan()
        asyncio.run(worker.run_one(publish.JOB_KIND))


if not os.environ.get("AUTONOMEDIA_DB_PATH"):
    raise SystemExit("set AUTONOMEDIA_DB_PATH: this writes settings into it")
os.environ["SITE_GITHUB_TOKEN"] = "site-token"
apis.http_client = lambda transport=None: httpx.AsyncClient(  # type: ignore[assignment]
    transport=GITHUB.transport()
)
fetch.http_getter = _getter  # type: ignore[assignment]
worker.running = lambda: True
worker.wake = lambda: None
registry.save(
    {
        "site_url": os.environ.get("FAKE_SITE", SITE),
        "site_repository": REPOSITORY,
        "publish_enabled": True,
    }
)
threading.Thread(target=_work, daemon=True).start()

__all__ = ["GITHUB", "app"]
