"""Publish an approved article through the website's repository (M43S3).

Branch, one new file, pull request, the site's own check, merge, live page. Each
step is stored when it is reached, and each looks at GitHub before it writes, so
one that was cut off goes on where it was and nothing is made twice. What cannot
be proven is parked for the operator, never tried again blindly.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from autonomedia import apis
from autonomedia.apis import ApiError, AuthError
from autonomedia.apis.github import Repository, blob_sha
from autonomedia.articles import approval, file
from autonomedia.core import database, jobs
from autonomedia.core.config import settings
from autonomedia.core.database import runtime_flag
from autonomedia.core.database.article_posts import PUBLISHED, PUBLISHING, STUCK
from autonomedia.core.timeutil import parse_utc
from autonomedia.research import fetch

logger = logging.getLogger("autonomedia.articles")

JOB_KIND = "article"
#: The workflow in the site's repository that must pass before a merge.
CHECK_FILE = ".github/workflows/check.yml"
#: How long a step may take before the operator is asked.
STEP_LIMIT = timedelta(minutes=30)
LIVE_LIMIT = timedelta(minutes=15)
INDEXNOW = "https://api.indexnow.org/indexnow"
#: The site's IndexNow key is public: a file at its root is named after it.
KEY_FOLDER = "public"
_KEY_FILE = re.compile(r"([0-9a-f]{32})\.txt")
_PULL_TEXT = (
    "One new post, approved by the operator and sent with Darkwire. It is merged "
    "once the check passes."
)

#: One article step, stop or removal at a time in this process.
_lock = asyncio.Lock()


class _Wait(Exception):
    """Not yet; look again in the next cycle."""


class _Held(Exception):
    """The operator's switches stop it; no time limit runs meanwhile."""


class _Stuck(Exception):
    """The operator has to look."""


class _Over(Exception):
    """It cannot be published this way, and nothing is live."""


class NotPublishable(ValueError):
    """Refused; nothing was sent."""


# --- may it start ---------------------------------------------------------------
def held() -> str | None:
    """What stops every article now, in one sentence, or ``None``."""
    missing = [
        name
        for name, value in (
            ("your website's address (Settings)", settings.site_url),
            ("your website's repository (Settings)", settings.site_repository),
            ("SITE_GITHUB_TOKEN (.env)", settings.site_github_token),
        )
        if not value
    ]
    if missing:
        return f"Darkwire needs {', '.join(missing)} first."
    return _switched_off()


def _switched_off() -> str | None:
    if not settings.publish_enabled:
        return "Publishing is switched off in Settings."
    if halt := runtime_flag("halt"):
        return f"Publishing is halted: {halt}"
    return None


def start(article_id: str, version: int) -> dict[str, Any]:
    """Put an approved version on its way; the worker does the steps.

    Raises:
        UnknownArticle, ArticleChanged: there is none, or a newer version.
        ArticleRefused: it is not approved, or already on its way.
        NotPublishable: something needed is missing or switched off.
    """
    article = approval.approved(article_id)
    if article["version"] != version:
        raise database.ArticleChanged(f"version {article['version']} is approved")
    if reason := held():
        raise NotPublishable(reason)
    report = approval.report(article_id)
    if not report["ready"]:
        needed = [found["text"] for found in report["problems"] if found["must"]]
        raise NotPublishable(" ".join(needed))
    day = approval.today()
    post = database.start_article_post(
        article_id,
        version,
        repository=settings.site_repository,
        branch=f"post/{article['name']}",
        path=approval.site_path(article, day),
        file_sha=blob_sha(file.write(article, day).encode()),
        url=settings.site_url + approval.site_address(article, day),
    )
    jobs.enqueue(JOB_KIND, article_id)
    return post


# --- the steps ------------------------------------------------------------------
def _repository(client: httpx.AsyncClient, name: str) -> Repository:
    token = settings.site_github_token
    if not token:
        raise _Stuck("SITE_GITHUB_TOKEN is not set in .env")
    return Repository(client, name, token)


def _approved_file(post: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    """The article and its file, once more proven to be the approved one."""
    try:
        article = approval.approved(post["article_id"])
    except database.ArticleRefused as exc:
        raise _Stuck(str(exc)) from None
    day = date.fromisoformat(post["path"].rsplit("/", 1)[1][:10])
    data = file.write(article, day).encode()
    if article["version"] != post["version"] or blob_sha(data) != post["file_sha"]:
        raise _Stuck("the file is no longer the one you approved")
    return article, data


async def _commit(repo: Repository, post: dict[str, Any]) -> dict[str, Any]:
    """The branch with exactly one new file."""
    article, data = await asyncio.to_thread(_approved_file, post)
    branch, path = post["branch"], post["path"]
    main = await repo.main_branch()
    base = await repo.head(main)
    if base is None:
        raise _Stuck(f"the repository has no branch {main}")
    names = await repo.files(approval.SITE_FOLDER, base)
    if any(name[11:] == f"{article['name']}.md" for name in names):
        raise _Over(f"your site already has a post called {article['name']}")
    if await repo.head(branch) is None:
        await repo.make_branch(branch, base)
    there = await repo.file_sha(path, branch)
    if there is None:
        await repo.add_file(path, data, branch, f"post: {article['title']}")
    commit = await repo.head(branch)
    if commit is None:
        raise _Wait("GitHub does not show the new branch yet")
    # Whatever the branch was before: only this file, with these bytes, goes on.
    if await repo.changed(main, commit) != [(path, "added", post["file_sha"])]:
        raise _Stuck(
            f"the branch {branch} on GitHub holds something else than this "
            "article. Delete it there, then look again"
        )
    return {"commit_sha": commit}


async def _pull(repo: Repository, post: dict[str, Any]) -> dict[str, Any]:
    """The branch's pull request: the one that is there, or a new one."""
    pulls = await repo.pulls(post["branch"])
    pull = next((p for p in pulls if p["head"]["sha"] == post["commit_sha"]), None)
    if pull is None:
        article, _ = await asyncio.to_thread(_approved_file, post)
        main = await repo.main_branch()
        pull = await repo.open_pull(post["branch"], main, article["title"], _PULL_TEXT)
    return {"pull_number": pull["number"], "pull_url": pull["html_url"]}


async def _merge(repo: Repository, post: dict[str, Any]) -> dict[str, Any]:
    """Merge the exact commit, once the site's check passed on it."""
    number, commit = post["pull_number"], post["commit_sha"]
    pull = await repo.pull(number)
    if pull["merged"]:
        return {"merged_at": _now()}
    if pull["state"] != "open":
        raise _Over("the pull request was closed on GitHub")
    if pull["head"]["sha"] != commit:
        raise _Stuck("the pull request was changed on GitHub since your approval")
    run = await repo.run(CHECK_FILE, commit)
    if run is None or run["status"] != "completed":
        raise _Wait("waiting for your site's check")
    if run["conclusion"] != "success":
        raise _Over(f"your site's check did not pass: {run['html_url']}")
    article, _ = await asyncio.to_thread(_approved_file, post)
    if reason := await asyncio.to_thread(_switched_off):
        raise _Held(reason)
    await repo.merge(number, commit, f"post: {article['title']} (#{number})")
    if not (await repo.pull(number))["merged"]:
        raise _Wait("GitHub does not show the merge yet")
    return {"merged_at": _now()}


def _on_the_page(body: str, site: str) -> str:
    """The article's text as the site's plain copy has it."""
    return body.strip().replace("](/", f"]({site}/")


async def _live(
    repo: Repository, get: fetch.Getter, post: dict[str, Any]
) -> dict[str, Any]:
    """The proof: the file is in the repository, the page opens with the text."""
    left = await _clean_up(repo, post)  # the merged branch; tried until it is live
    main = await repo.main_branch()
    if await repo.file_sha(post["path"], main) != post["file_sha"]:
        raise _Wait("the merged file is not in the repository")
    article = await asyncio.to_thread(
        database.article_version, post["article_id"], post["version"]
    )
    url = post["url"]
    try:
        await get(url)
        copy = (await get(f"{url.rstrip('/')}.md.txt")).decode("utf-8")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise _Wait(f"your site is still building; the page answers {status}") from None
    site = url.split("/", 3)
    if _on_the_page(article["body"], "/".join(site[:3])) not in copy:
        raise _Wait("the page is there, but not with this text")
    return {"published_at": _now(), "note": left.strip() or None}


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def _step(
    repo: Repository, get: fetch.Getter, post: dict[str, Any]
) -> dict[str, Any]:
    if post["merged_at"]:
        return await _live(repo, get, post)
    # Before the merge every write can still be held back.
    if reason := await asyncio.to_thread(_switched_off):
        raise _Held(reason)
    if not post["commit_sha"]:
        return await _commit(repo, post)
    if not post["pull_number"]:
        return await _pull(repo, post)
    return await _merge(repo, post)


async def advance(article_id: str, *, get: fetch.Getter | None = None) -> str:
    """Do every step that is possible now; returns the state it is in."""
    async with (
        _lock,
        apis.http_client() as client,
        fetch.reader_client() as reader,
    ):
        getter = get or fetch.http_getter(reader, cached=False)
        post = await asyncio.to_thread(database.get_article_post, article_id)
        while post is not None and post["state"] == PUBLISHING:
            moved, post = await _try(client, getter, post)
            if not moved:
                break
        return str(post["state"]) if post else "gone"


async def _try(
    client: httpx.AsyncClient, get: fetch.Getter, post: dict[str, Any]
) -> tuple[bool, dict[str, Any]]:
    """One step; whether it was done, and the row after it."""
    article_id = post["article_id"]

    def note(text: str, **more: object) -> dict[str, Any]:
        return database.record_article_step(article_id, note=text, **more)

    try:
        repo = _repository(client, post["repository"])
        reached = await _step(repo, get, post)
    except _Held as exc:
        return False, await asyncio.to_thread(note, str(exc), step_at=_now())
    except _Over as exc:
        logger.warning("an article was not published", extra={"article": article_id})
        left = await _clean_up(repo, post)
        reason = f"{exc}.{left}"
        return False, await asyncio.to_thread(
            database.end_article_post, article_id, reason
        )
    except (_Stuck, AuthError) as exc:
        return False, await asyncio.to_thread(
            database.park_article_post, article_id, str(exc)
        )
    except (_Wait, ApiError, httpx.HTTPError, OSError, ValueError) as exc:
        reason = str(exc) or type(exc).__name__
        limit = LIVE_LIMIT if post["merged_at"] else STEP_LIMIT
        since = parse_utc(post["step_at"]) or datetime.now(UTC)
        if datetime.now(UTC) - since < limit:
            return False, await asyncio.to_thread(note, reason)
        return False, await asyncio.to_thread(
            database.park_article_post,
            article_id,
            f"no progress for too long: {reason}",
        )
    after = await asyncio.to_thread(
        lambda: database.record_article_step(
            article_id, **{"note": None, **reached}, step_at=_now()
        )
    )
    if reached.get("published_at"):
        after = await _tell(client, repo, after)
    return True, after


async def _is_ours(repo: Repository, post: dict[str, Any]) -> bool:
    """Whether the branch is there and holds nothing but this article.

    It asks GitHub, not the row: a step that was cut off may have made it.
    """
    commit = await repo.head(post["branch"])
    if commit is None:
        return False
    changes = await repo.changed(await repo.main_branch(), commit)
    return changes in ([], [(post["path"], "added", post["file_sha"])])


async def _clean_up(repo: Repository, post: dict[str, Any]) -> str:
    """Close the pull request, drop the branch; what is left over, as a sentence."""
    branch = post["branch"]
    try:
        if await _is_ours(repo, post):
            for pull in await repo.pulls(branch):
                if pull["state"] == "open":
                    await repo.close(pull["number"])
            await repo.drop_branch(branch)
        elif await repo.head(branch) is not None:
            return f" The branch {branch} on GitHub was left alone: it holds more"
    except (ApiError, httpx.HTTPError):
        logger.warning("a branch for an article may still be on GitHub")
        return f" Check GitHub: the branch {branch} may still be there"
    return ""


async def _tell(
    client: httpx.AsyncClient, repo: Repository, post: dict[str, Any]
) -> dict[str, Any]:
    """Tell search engines, and read the site's list; a failure is only a note."""
    await asyncio.to_thread(jobs.enqueue, "site", "list", {})
    url = httpx.URL(post["url"])
    try:
        names = await repo.files(KEY_FOLDER, await repo.main_branch())
        key = next((m[1] for name in names if (m := _KEY_FILE.fullmatch(name))), None)
        if key is None:
            raise ApiError("your site has no IndexNow key file")
        answer = await client.post(
            INDEXNOW,
            json={
                "host": url.host,
                "key": key,
                "keyLocation": f"https://{url.host}/{key}.txt",
                "urlList": [post["url"]],
            },
        )
        if answer.status_code >= 300:
            raise ApiError(f"IndexNow answered {answer.status_code}")
    except (ApiError, httpx.HTTPError) as exc:
        text = f"{post['note'] or ''} Search engines were not told: {exc}".strip()
        return await asyncio.to_thread(
            lambda: database.record_article_step(post["article_id"], note=text)
        )
    return post


# --- the operator's buttons -----------------------------------------------------
def look_again(article_id: str) -> dict[str, Any]:
    """Go on with a parked article, from the step it stopped at.

    Raises:
        NotPublishable: it is not parked.
    """
    post = database.get_article_post(article_id)
    if post is None or post["state"] != STUCK:
        raise NotPublishable("there is nothing to look at again")
    post = database.resume_article_post(article_id)
    jobs.enqueue(JOB_KIND, article_id)
    return post


async def _with_repository(
    post: dict[str, Any], work: Callable[[Repository], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    try:
        async with apis.http_client() as client:
            return await work(_repository(client, post["repository"]))
    except (_Stuck, ApiError, httpx.HTTPError) as exc:
        reason = str(exc) or type(exc).__name__
        raise NotPublishable(f"GitHub was not changed as asked: {reason}") from None


async def stop(article_id: str) -> dict[str, Any]:
    """Take an article back before it is merged; the branch was public until now.

    Raises:
        NotPublishable: it is not on its way, or merged already.
    """
    async with _lock:
        post = await asyncio.to_thread(database.get_article_post, article_id)
        if post is None or post["state"] not in (PUBLISHING, STUCK):
            raise NotPublishable("this article is not on its way")

        async def work(repo: Repository) -> dict[str, Any]:
            pulls = await repo.pulls(post["branch"])
            if post["merged_at"] or any(pull["merged_at"] for pull in pulls):
                raise NotPublishable(
                    "it is merged, so it goes live. Take it back after that"
                )
            left = await _clean_up(repo, post)
            return await asyncio.to_thread(
                database.end_article_post, article_id, f"you stopped it.{left}"
            )

        return await _with_repository(post, work)


async def take_back(article_id: str) -> dict[str, Any]:
    """Open a pull request that removes the published file; the operator merges it.

    Raises:
        NotPublishable: it is not published, or GitHub refused.
    """
    async with _lock:
        post = await asyncio.to_thread(database.get_article_post, article_id)
        if post is None or post["state"] != PUBLISHED:
            raise NotPublishable("this article is not published")

        async def work(repo: Repository) -> dict[str, Any]:
            path = post["path"]
            branch = post["branch"].replace("post/", "remove/", 1)
            pull = next(
                (p for p in await repo.pulls(branch) if p["state"] == "open"), None
            )
            if pull is None:
                main = await repo.main_branch()
                base = await repo.head(main)
                there = base and await repo.file_sha(path, base)
                if not base or not there:
                    raise NotPublishable("the file is no longer in the repository")
                if await repo.head(branch) is None:
                    await repo.make_branch(branch, base)
                if sha := await repo.file_sha(path, branch):
                    await repo.remove_file(path, sha, branch, f"remove: {path}")
                commit = await repo.head(branch)
                changes = await repo.changed(main, commit) if commit else []
                if [change[:2] for change in changes] != [(path, "removed")]:
                    raise NotPublishable(
                        f"the branch {branch} holds something else; delete it on GitHub"
                    )
                pull = await repo.open_pull(
                    branch, main, f"Remove {path}", "Taken back by the operator."
                )
            return await asyncio.to_thread(
                lambda: database.record_article_step(
                    article_id, removal_url=pull["html_url"]
                )
            )

        return await _with_repository(post, work)


# --- the job --------------------------------------------------------------------
def plan() -> dict[str, Any]:
    """Queue the next look at every article on its way, also after a restart."""
    waiting = database.articles_on_their_way()
    return {"queued": sum(jobs.enqueue(JOB_KIND, key) is not None for key in waiting)}


def ready() -> bool:
    return True


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Do what is possible now; the next cycle goes on."""
    return {"state": await advance(job["key"])}


__all__ = [
    "CHECK_FILE",
    "JOB_KIND",
    "NotPublishable",
    "advance",
    "handle",
    "held",
    "look_again",
    "plan",
    "ready",
    "start",
    "stop",
    "take_back",
]
