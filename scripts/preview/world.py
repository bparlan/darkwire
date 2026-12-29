"""The pretend world: every service Darkwire posts through, in memory.

Each one answers the calls Darkwire's own clients make, in the shape the real
service uses. A post gets a number, likes that grow with time and now and then a
reply, so that Results and the Inbox have something to show.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx

from scripts.preview.chat import Chat
from tests.fake_github import FakeGitHub

ME = "preview"
SITE = "https://preview.example"
#: Buffer's name of each network it posts to.
BUFFERED = {"twitter": "x", "linkedin": "linkedin", "facebook": "facebook_pages"}
REPLIES = (
    ("ada", "This is the clearest take on it I have read this week."),
    ("deniz", "Peki bunu küçük ekipler için de önerir misin?"),
    ("sam", "Curious: what changed your mind?"),
)
#: A post is this old when its first reply comes.
REPLY_AFTER_SECONDS = 60


@dataclass
class Post:
    """One post in the pretend world."""

    number: int
    platform: str
    text: str
    at: float
    language: str | None = None
    picture: str | None = None

    def _seed(self, name: str) -> int:
        return hashlib.sha256(f"{self.number}:{name}".encode()).digest()[0]

    def count(self, name: str, share: float) -> int:
        """A number that grows for a day and is the same whenever it is asked."""
        age = min(1.0, (time.time() - self.at) / 86_400 + 0.05)
        return int(self._seed(name) * share * age)

    @property
    def numbers(self) -> dict[str, int]:
        """What people did with it."""
        return {
            "likes": self.count("likes", 0.4),
            "reposts": self.count("reposts", 0.1),
            "replies": len(self.replies),
            "quotes": self.count("quotes", 0.03),
            "views": self.count("views", 20) + 12,
        }

    @property
    def replies(self) -> list[tuple[str, str]]:
        """Who answered, and what."""
        if time.time() - self.at < REPLY_AFTER_SECONDS or self._seed("r") % 2:
            return []
        return [REPLIES[self._seed("who") % len(REPLIES)]]

    @property
    def when(self) -> str:
        """The time as services write it."""
        return datetime.fromtimestamp(self.at, UTC).isoformat().replace("+00:00", "Z")


def _ok(body: Any) -> httpx.Response:
    return httpx.Response(200, json=body)


@dataclass
class World:
    """All pretend services, behind one transport."""

    address: str
    #: Posts are kept here, so that they are still there after a restart.
    file: Path
    posts: list[Post] = field(default_factory=list)
    telegram: Chat = field(default_factory=Chat)
    github: FakeGitHub = field(default_factory=FakeGitHub)
    waiting: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.file.exists():
            self.posts = [Post(**row) for row in json.loads(self.file.read_text())]

    # --- shared -----------------------------------------------------------------
    def _add(self, platform: str, text: str, **extra: Any) -> Post:
        post = Post(len(self.posts) + 1, platform, text, time.time(), **extra)
        self.posts.append(post)
        self.file.write_text(json.dumps([asdict(row) for row in self.posts]))
        return post

    def _of(self, platform: str) -> list[Post]:
        return [post for post in self.posts if post.platform == platform]

    def _named(self, platform: str, name: str) -> list[Post]:
        """The post with this name (its number comes last), if there is one."""
        number = name.rsplit("-", 1)[-1]
        return [post for post in self._of(platform) if str(post.number) == number]

    def _one(self, platform: str, name: str) -> Post | None:
        return next(iter(self._named(platform, name)), None)

    def link(self, post: Post) -> str:
        """Where to see a post: on the preview's own page."""
        return f"{self.address}/pretend#post-{post.number}"

    def transport(self) -> httpx.MockTransport:
        """The network, for an ``httpx`` client."""
        return httpx.MockTransport(self.answer)

    async def answer(self, request: httpx.Request) -> httpx.Response:
        """One request, answered by the service it was meant for."""
        services: dict[str, Callable[[httpx.Request], httpx.Response]] = {
            "mastodon.social": self._mastodon,
            "bsky.social": self._bluesky,
            "public.api.bsky.app": self._bluesky,
            "graph.threads.net": self._threads,
            "graph.threads.com": self._threads,
            "api.buffer.com": self._buffer,
            "api.neynar.com": self._farcaster,
            "api.github.com": self.github._answer,
            "api.indexnow.org": self.github._answer,
            "api.telegram.org": self.telegram.answer,
        }
        service = services.get(request.url.host)
        if service is None:
            return httpx.Response(
                404, json={"error": f"{request.url.host} is not in the preview"}
            )
        if request.url.path.endswith("/getUpdates") and not self.telegram.updates:
            await asyncio.sleep(0.4)  # Telegram holds the question open too
        return service(request)

    async def page(self, url: str) -> bytes:
        """A page of the pretend website."""
        site = "/".join(url.split("/", 3)[:3])
        if url == f"{SITE}/blog.json":
            return json.dumps(BLOG).encode()
        if (found := self.github.page(site, url)) is not None:
            return found
        for post in BLOG["posts"]:
            if url in (post["url"], post["text_url"]):
                return f"# {post['title']}\n\n{post['description']}\n".encode()
        gone = httpx.Response(404, request=httpx.Request("GET", url))
        raise httpx.HTTPStatusError("404", request=gone.request, response=gone)

    # --- Mastodon ---------------------------------------------------------------
    def _mastodon(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/verify_credentials"):
            return _ok({"id": "1", "acct": ME})
        if path == "/api/v2/instance":
            return _ok({"configuration": {}})
        if path == "/api/v2/media":
            return _ok({"id": "picture", "url": "x"})
        if path == "/api/v1/statuses":
            body = json.loads(request.content)
            post = self._add(
                "mastodon",
                body["status"],
                language=body.get("language"),
                picture="yes" if body.get("media_ids") else None,
            )
            return _ok(self._status(post))
        if path == "/api/v1/notifications":
            return _ok(
                [
                    {
                        "type": "mention",
                        "status": {
                            "id": f"reply-{post.number}",
                            "content": text,
                            "url": self.link(post),
                            "created_at": post.when,
                            "in_reply_to_id": str(post.number),
                            "account": {"acct": who, "display_name": who.title()},
                        },
                    }
                    for post in self._of("mastodon")
                    for who, text in post.replies
                ]
            )
        if path.endswith("/statuses"):  # the account's own, newest first
            if request.url.params.get("max_id"):
                return _ok([])
            return _ok([self._status(p) for p in reversed(self._of("mastodon"))])
        found = self._one("mastodon", path)
        found = found or self._one("mastodon", path.rsplit("/", 1)[-1])
        return _ok(self._status(found)) if found else httpx.Response(404, json={})

    def _status(self, post: Post) -> dict[str, Any]:
        numbers = post.numbers
        return {
            "id": str(post.number),
            "url": self.link(post),
            "content": post.text,
            "created_at": post.when,
            "visibility": "public",
            "account": {"id": "1", "acct": ME},
            "favourites_count": numbers["likes"],
            "reblogs_count": numbers["reposts"],
            "replies_count": numbers["replies"],
            "quotes_count": numbers["quotes"],
        }

    # --- Bluesky ----------------------------------------------------------------
    def _bluesky(self, request: httpx.Request) -> httpx.Response:
        call = request.url.path.rsplit("/", 1)[-1]
        did = "did:plc:preview"
        uri = f"at://{did}/app.bsky.feed.post/post-"
        if call.startswith("com.atproto.server."):  # signing in
            return _ok({"did": did, "handle": f"{ME}.example", "accessJwt": "pretend"})
        if call == "com.atproto.repo.uploadBlob":
            return _ok({"blob": {"$type": "blob", "ref": {"$link": "x"}}})
        if call == "com.atproto.repo.createRecord":
            record = json.loads(request.content)["record"]
            post = self._add(
                "bluesky",
                record["text"],
                language=(record.get("langs") or [None])[0],
                picture="yes" if record.get("embed") else None,
            )
            return _ok({"uri": f"{uri}{post.number}", "cid": "pretend"})
        if call == "com.atproto.repo.getRecord":
            found = self._one("bluesky", request.url.params["rkey"])
            return (
                _ok({"value": {"text": found.text}})
                if found
                else httpx.Response(400, json={"error": "RecordNotFound"})
            )
        if call == "app.bsky.feed.getPosts":
            asked = request.url.params.get_list("uris")
            return _ok(
                {
                    "posts": [
                        {
                            "uri": name,
                            "likeCount": post.numbers["likes"],
                            "repostCount": post.numbers["reposts"],
                            "replyCount": post.numbers["replies"],
                            "quoteCount": post.numbers["quotes"],
                        }
                        for name in asked
                        for post in self._named("bluesky", name)
                    ]
                }
            )
        if call == "app.bsky.notification.listNotifications":
            return _ok(
                {
                    "notifications": [
                        {
                            "reason": "reply",
                            "uri": f"at://{who}/app.bsky.feed.post/reply-{post.number}",
                            "author": {"handle": f"{who}.example", "displayName": who},
                            "record": {
                                "text": text,
                                "createdAt": post.when,
                                "reply": {"parent": {"uri": f"{uri}{post.number}"}},
                            },
                        }
                        for post in self._of("bluesky")
                        for who, text in post.replies
                    ]
                }
            )
        if call == "app.bsky.feed.getAuthorFeed":
            return _ok({"feed": []})
        return httpx.Response(400, json={"error": "NotInPreview"})

    # --- Threads ----------------------------------------------------------------
    def _threads(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/")
        name = path.rsplit("/", 1)[-1]
        if "access_token" in name:
            return _ok({"access_token": "pretend"})
        if name == "me":
            return _ok({"id": "42", "username": ME})
        if name == "threads" and request.method == "POST":
            key = f"box-{len(self.waiting) + 1}"
            self.waiting[key] = parse_qs(request.content.decode())["text"][0]
            return _ok({"id": key})
        if name == "threads_publish":
            key = parse_qs(request.content.decode())["creation_id"][0]
            return _ok({"id": f"t-{self._add('threads', self.waiting[key]).number}"})
        if name in self.waiting:
            return _ok({"id": name, "status": "FINISHED"})
        if name == "threads":
            return _ok({"data": []})
        if name in ("insights", "replies"):
            about = self._one("threads", path.split("/")[-2])
            if about is None:
                return _ok({"data": []})
            if name == "insights":
                return _ok(
                    {
                        "data": [
                            {"name": key, "values": [{"value": value}]}
                            for key, value in about.numbers.items()
                        ]
                    }
                )
            return _ok(
                {
                    "data": [
                        {
                            "id": f"reply-{about.number}",
                            "username": who,
                            "text": text,
                            "permalink": self.link(about),
                            "timestamp": about.when,
                        }
                        for who, text in about.replies
                    ]
                }
            )
        found = self._one("threads", name)
        if found is None:
            return httpx.Response(404, json={"error": {"message": "unknown"}})
        return _ok(
            {
                "id": name,
                "text": found.text,
                "permalink": self.link(found),
                "timestamp": found.when,
            }
        )

    # --- Buffer: X, LinkedIn, Facebook ------------------------------------------
    def _buffer(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        query, given = body["query"], body.get("variables") or {}
        data: dict[str, Any]
        if "organizations" in query:
            data = {"account": {"organizations": [{"id": "org"}]}}
        elif "channels(" in query:
            data = {
                "channels": [
                    {
                        "id": service,
                        "name": ME,
                        "displayName": ME,
                        "service": service,
                        "isDisconnected": False,
                        "isLocked": False,
                        "externalLink": f"{self.address}/pretend",
                        "organizationId": "org",
                    }
                    for service in BUFFERED
                ]
            }
        elif "createPost" in query:
            platform = BUFFERED[given["input"]["channelId"]]
            sent = self._sent(self._add(platform, given["input"]["text"]))
            data = {"createPost": {"__typename": "PostActionSuccess", "post": sent}}
        elif "posts(" in query:
            platform = BUFFERED[given["input"]["filter"]["channelIds"][0]]
            data = {
                "posts": {
                    "edges": [{"node": self._sent(p)} for p in self._of(platform)],
                    "pageInfo": {"hasNextPage": False},
                }
            }
        elif "engagementInbox" in query:
            data = {"engagementInboxByChannelIds": {"edges": []}}
        else:
            number = str(given.get("id")).rsplit("-", 1)[-1]
            found = next((p for p in self.posts if str(p.number) == number), None)
            data = {"post": self._sent(found) if found else None}
        return _ok({"data": data})

    def _sent(self, post: Post) -> dict[str, Any]:
        names = {"likes": "reactions", "replies": "comments"}
        return {
            "id": f"b-{post.number}",
            "status": "sent",
            "text": post.text,
            "externalLink": self.link(post),
            "sentAt": post.when,
            "error": None,
            "metrics": [
                {"type": names.get(key, key), "value": value}
                for key, value in post.numbers.items()
            ],
        }

    # --- Farcaster --------------------------------------------------------------
    def _farcaster(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/")
        if path.endswith("/signer"):
            return _ok({"status": "approved", "fid": 7})
        if path.endswith("/user/bulk"):
            return _ok({"users": [{"fid": 7, "username": ME}]})
        if path.endswith("/cast") and request.method == "POST":
            post = self._add("farcaster", json.loads(request.content)["text"])
            return _ok({"cast": self._cast(post)})
        if path.endswith("/cast"):
            found = self._one("farcaster", request.url.params["identifier"])
            return _ok({"cast": self._cast(found) if found else {}})
        if path.endswith("/casts") and "casts" in request.url.params:
            asked = request.url.params["casts"].split(",")
            casts = [
                self._cast(post)
                for name in asked
                for post in self._named("farcaster", name)
            ]
            return _ok({"result": {"casts": casts}})
        return _ok({"notifications": [], "casts": []})

    def _cast(self, post: Post) -> dict[str, Any]:
        numbers = post.numbers
        return {
            "hash": f"0xpreview-{post.number}",
            "text": post.text,
            "timestamp": post.when,
            "author": {"username": ME, "fid": 7},
            "reactions": {
                "likes_count": numbers["likes"],
                "recasts_count": numbers["reposts"],
            },
            "replies": {"count": numbers["replies"]},
        }


def _blog(name: str, date: str, title: str, about: str, lang: str) -> dict[str, Any]:
    url = f"{SITE}/{date.replace('-', '/')}/{name}"
    return {
        "name": name,
        "title": title,
        "description": about,
        "date": date,
        "lang": lang,
        "section": "essays",
        "tags": ["preview"],
        "categories": ["Notes"],
        "url": url,
        "text_url": f"{url}.md.txt",
        "shareable": True,
    }


BLOG: dict[str, Any] = {
    "version": 1,
    "site": SITE,
    "posts": [
        _blog(
            "small-tools",
            "2026-11-02",
            "Small tools last longer",
            "Why a tool that does one thing is still here ten years later.",
            "en",
        ),
        _blog(
            "yavas-yazi",
            "2026-10-12",
            "Yavaş yazmak üzerine",
            "Acele etmeden yazmanın neden daha hızlı olduğu üzerine bir not.",
            "tr",
        ),
    ],
}


__all__ = ["ME", "SITE", "Post", "World"]
