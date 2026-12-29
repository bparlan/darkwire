"""Put the pretend world around Darkwire and start it."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from autonomedia import apis
from autonomedia.browser import provider
from autonomedia.core import first_post, retention, sessions
from autonomedia.core.config import registry
from autonomedia.core.config import settings as config
from autonomedia.core.database import (
    get_ideas_by_status,
    init_db,
    runtime_flag,
    set_runtime_flag,
)
from autonomedia.core.platform import base
from autonomedia.publish import browser_flow
from autonomedia.research import fetch
from autonomedia.telegram import bot
from autonomedia.web import main as web
from autonomedia.web.app import FRONTEND_DIR, app
from scripts.preview import sample
from scripts.preview.world import World
from tests.fake_github import REPOSITORY

PAGE = Path(__file__).with_name("pretend.html")
BANNER = (
    '<a href="/pretend" target="_blank" style="position:fixed;bottom:3rem;right:1rem;'
    "z-index:99;background:#ffd400;color:#000;padding:.4rem .7rem;font:bold 13px "
    'monospace;text-decoration:none">PREVIEW: nothing here is real. See the pretend '
    "world ↗</a>"
)


class Said(BaseModel):
    """What the person does in the pretend Telegram."""

    text: str = ""
    forwarded: bool = False
    reply_to: int | None = None
    press: str | None = None


def routes(world: World) -> APIRouter:
    """The page that shows the pretend world, and the marked dashboard."""
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse)
    def dashboard() -> str:
        page = (FRONTEND_DIR / "public" / "index.html").read_text(encoding="utf-8")
        return page.replace("</body>", f"{BANNER}</body>")

    @router.get("/pretend", response_class=HTMLResponse)
    def pretend() -> str:
        return PAGE.read_text(encoding="utf-8")

    @router.get("/pretend/state")
    def state() -> dict[str, Any]:
        posts = [
            {
                "number": post.number,
                "platform": post.platform,
                "text": post.text,
                "at": post.when,
                "language": post.language,
                "picture": post.picture is not None,
                **post.numbers,
            }
            for post in reversed(world.posts)
        ]
        found = bot.owner()
        return {
            "posts": posts,
            "chat": world.telegram.log,
            "connected": found is not None,
        }

    @router.post("/pretend/telegram")
    def telegram(said: Said) -> None:
        if said.press and said.reply_to is not None:
            world.telegram.tap(said.reply_to, said.press)
        elif said.text.strip():
            world.telegram.say(
                said.text, forwarded=said.forwarded, reply_to=said.reply_to
            )

    return router


def _own_folders(folder: Path) -> None:
    """Pictures of attempts and old events stay with the preview's data."""
    pictures = folder / "screenshots"
    pictures.mkdir(exist_ok=True)
    apis.EVIDENCE_DIR = pictures
    base.EVIDENCE_DIR = pictures
    provider.FAILURE_DIR = pictures
    browser_flow.SCREENSHOT_DIR = pictures
    retention.SCREENSHOT_DIR = pictures
    retention.ARCHIVE_DIR = folder / "events"


def surround(world: World) -> None:
    """Every way out of Darkwire leads into the pretend world."""

    def client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=transport or world.transport())

    apis.http_client = client
    fetch.http_getter = lambda *_, **__: world.page
    real_link = bot.connect_link

    async def link() -> str:
        code = (await real_link()).split("?start=")[1]
        return f"{world.address}/pretend?start={code}"

    bot.connect_link = link


async def _check_in() -> None:
    """The pretend accounts count as checked, and as watched once."""
    results = await apis.probe_all(list(sample.PLATFORMS))
    sessions.record_probes(results)
    for result in results:
        name = f"{first_post.FLAG}{result['platform']}"
        if runtime_flag(name) is None:
            proof = {"confirmed_at": result["checked_at"], "url": None}
            set_runtime_flag(name, json.dumps(proof))


def run(folder: Path, address: str) -> None:
    """Fill an empty database, then serve until Ctrl-C."""
    # ``.env`` holds real keys: tell Darkwire it was read already.
    sys.modules[type(config).__module__]._loaded = True  # type: ignore[attr-defined]
    world = World(address, folder / "world.json")
    _own_folders(folder)
    surround(world)
    init_db()
    if not get_ideas_by_status():
        sample.fill()
    else:
        registry.save({"site_repository": REPOSITORY})
    asyncio.run(_check_in())
    app.router.routes[:0] = routes(world).routes
    sys.stdout.write(f"\nThe preview opens at {address} (Ctrl-C ends it)\n\n")
    web.main()


__all__ = ["routes", "run", "surround"]
