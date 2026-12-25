"""GitHub as far as publishing an article needs it, in memory (M43S3).

It keeps GitHub's refusals: a branch, a file or an open pull request that exists
is never made again, and a merge names the commit it is for. ``fail`` breaks one
write, after or before it took effect.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

import httpx

from autonomedia.apis.github import blob_sha

REPOSITORY = "someone/site"
CHECK = ".github/workflows/check.yml"
KEY = "0123456789abcdef0123456789abcdef"


class Cut(BaseException):
    """The process died here."""


class FakeGitHub:
    """One repository, its pull requests, and IndexNow."""

    def __init__(self) -> None:
        self.main = {
            "content/blog/2026-05-01-old.md": b"old",
            f"public/{KEY}.txt": KEY.encode(),
        }
        self.commits: dict[str, dict[str, bytes]] = {}
        self.branches = {"main": self._commit(self.main)}
        self.bases: dict[str, dict[str, bytes]] = {}
        self.pulls: list[dict[str, Any]] = []
        self.conclusion: str | None = "success"
        self.requests: list[tuple[str, str]] = []
        self.writes: list[str] = []
        self.told: list[dict[str, Any]] = []
        self.token_ok = True
        #: Called with each write's number, before and after it took effect.
        self.fail: Callable[[int, str], None] = lambda number, when: None

    def page(self, site: str, url: str) -> bytes | None:
        """What the website built from the main branch has at ``url``."""
        wanted = url.removeprefix(site).strip("/")
        for name, data in self.files("main").items():
            slug = name.removeprefix("content/blog/").removesuffix(".md")
            address = f"{slug[:10].replace('-', '/')}/{slug[11:]}"
            if wanted in (address, f"{address}.md.txt"):
                return data.replace(b"](/", f"]({site}/".encode())
        return None

    def _commit(self, files: dict[str, bytes]) -> str:
        text = repr((len(self.commits), sorted(files.items())))
        sha = hashlib.sha1(text.encode()).hexdigest()
        self.commits[sha] = dict(files)
        return sha

    def files(self, branch: str) -> dict[str, bytes]:
        """The files of a branch."""
        return self.commits[self.branches[branch]]

    def push(self, branch: str, path: str, data: bytes) -> None:
        """Somebody else changes a branch."""
        self.branches[branch] = self._commit({**self.files(branch), path: data})
        self._heads(branch)

    def _heads(self, branch: str) -> None:
        for pull in self.pulls:
            if pull["head"]["ref"] == branch and pull["state"] == "open":
                pull["head"]["sha"] = self.branches[branch]

    def transport(self) -> httpx.MockTransport:
        """The network, for an ``httpx`` client."""
        return httpx.MockTransport(self._answer)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, str(request.url)))
        body = json.loads(request.content or b"{}")
        if request.url.host == "api.indexnow.org":
            self.told.append(body)
            return httpx.Response(200)
        assert request.url.host == "api.github.com", request.url
        assert request.headers["authorization"] == "Bearer site-token"
        if not self.token_ok:
            return self._say(401, "Bad credentials")
        path = unquote(request.url.path).removeprefix(f"/repos/{REPOSITORY}")
        if request.method == "GET":
            return self._read(path, dict(request.url.params))
        number = len(self.writes)
        self.fail(number, "before")
        self.writes.append(f"{request.method} {path}")
        answer = self._write(request.method, path, body)
        self.fail(number, "after")
        return answer

    @staticmethod
    def _say(status: int, message: str) -> httpx.Response:
        return httpx.Response(status, json={"message": message})

    def _at(self, ref: str) -> dict[str, bytes] | None:
        return self.commits.get(self.branches.get(ref, ref))

    def _changes(self, base: str, commit: str) -> list[dict[str, str]]:
        # Three dots: against where the branch left the main one.
        name = next((n for n, sha in self.branches.items() if sha == commit), "")
        old = self.bases.get(name) or self._at(base) or {}
        new = self.commits[commit]
        rows = []
        for path in sorted(old.keys() | new.keys()):
            if old.get(path) == new.get(path):
                continue
            status = "modified"
            if path not in old:
                status = "added"
            elif path not in new:
                status = "removed"
            data = new.get(path, old.get(path, b""))
            rows.append({"filename": path, "status": status, "sha": blob_sha(data)})
        return rows

    def _read(self, path: str, params: dict[str, str]) -> httpx.Response:
        if not path:
            return httpx.Response(200, json={"default_branch": "main"})
        if path.startswith("/git/ref/heads/"):
            sha = self.branches.get(path.removeprefix("/git/ref/heads/"))
            if sha is None:
                return self._say(404, "Not Found")
            return httpx.Response(200, json={"object": {"sha": sha}})
        if path.startswith("/contents/"):
            wanted, files = path.removeprefix("/contents/"), self._at(params["ref"])
            if files is not None and wanted in files:
                return httpx.Response(200, json={"sha": blob_sha(files[wanted])})
            inside = [
                {"name": name.removeprefix(f"{wanted}/")}
                for name in files or {}
                if name.startswith(f"{wanted}/")
            ]
            return httpx.Response(200, json=inside) if inside else self._say(404, "")
        if path.startswith("/compare/"):
            base, commit = path.removeprefix("/compare/").split("...")
            return httpx.Response(200, json={"files": self._changes(base, commit)})
        if path == "/pulls":
            branch = params["head"].split(":")[1]
            found = [pull for pull in self.pulls if pull["head"]["ref"] == branch]
            return httpx.Response(200, json=found)
        if path.startswith("/pulls/"):
            return httpx.Response(200, json=self.pulls[int(path.split("/")[2]) - 1])
        assert path == "/actions/runs", path
        other = {"path": ".github/workflows/other.yml", "conclusion": "success"}
        runs = [other, {"path": CHECK, "conclusion": self.conclusion}]
        rows = [
            {
                **run,
                "head_sha": params["head_sha"],
                "status": "completed" if run["conclusion"] else "in_progress",
                "run_number": number,
                "html_url": "https://github.com/run/1",
            }
            for number, run in enumerate(runs)
        ]
        return httpx.Response(200, json={"workflow_runs": rows})

    def _write(self, method: str, path: str, body: dict[str, Any]) -> httpx.Response:
        if path == "/git/refs":
            branch = body["ref"].removeprefix("refs/heads/")
            if branch in self.branches:
                return self._say(422, "Reference already exists")
            self.branches[branch] = body["sha"]
            self.bases[branch] = self.commits[body["sha"]]
            return httpx.Response(201, json={})
        if path.startswith("/contents/"):
            name, branch = path.removeprefix("/contents/"), body["branch"]
            files = dict(self.files(branch))
            if method == "PUT":
                if name in files:
                    return self._say(422, "sha wasn't supplied")
                files[name] = base64.b64decode(body["content"])
            else:
                assert blob_sha(files.pop(name)) == body["sha"]
            self.branches[branch] = self._commit(files)
            self._heads(branch)
            return httpx.Response(201, json={})
        if path == "/pulls":
            branch, number = body["head"], len(self.pulls) + 1
            if any(
                p["head"]["ref"] == branch and p["state"] == "open" for p in self.pulls
            ):
                return self._say(422, "A pull request already exists")
            pull = {
                "number": number,
                "html_url": f"https://github.com/{REPOSITORY}/pull/{number}",
                "state": "open",
                "merged": False,
                "merged_at": None,
                "title": body["title"],
                "head": {"ref": branch, "sha": self.branches[branch]},
            }
            self.pulls.append(pull)
            return httpx.Response(201, json=pull)
        if path.startswith("/pulls/"):
            pull = self.pulls[int(path.split("/")[2]) - 1]
            if method == "PATCH":
                pull["state"] = body["state"]
                return httpx.Response(200, json=pull)
            if pull["state"] != "open":
                return self._say(405, "Pull Request is not mergeable")
            if pull["head"]["sha"] != body["sha"]:
                return self._say(409, "Head branch was modified")
            branch = pull["head"]["ref"]
            before, after = self.bases[branch], self.files(branch)
            main = {
                k: v
                for k, v in self.files("main").items()
                if k in after or k not in before
            }
            main |= {k: v for k, v in after.items() if before.get(k) != v}
            self.branches["main"] = self._commit(main)
            pull |= {
                "state": "closed",
                "merged": True,
                "merged_at": "2026-12-25T10:00:00Z",
            }
            return httpx.Response(200, json={"merged": True})
        assert method == "DELETE" and path.startswith("/git/refs/heads/"), path
        self.branches.pop(path.removeprefix("/git/refs/heads/"), None)
        return httpx.Response(204)


__all__ = ["CHECK", "KEY", "REPOSITORY", "Cut", "FakeGitHub"]
