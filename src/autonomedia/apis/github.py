"""The few GitHub calls that publish an article to the website's repository (M43S3).

The token is a fine-grained one for that repository alone: contents and pull
requests (write), actions (read). GitHub does not let such a token read *check
runs*, so the workflow's run is asked for instead. Nothing here forces, updates
or overwrites: a branch, a file and a pull request are only ever new.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from autonomedia.apis import ApiError, AuthError
from autonomedia.apis._http import bearer

API = "https://api.github.com"
API_VERSION = "2026-03-10"
#: GitHub lists at most this many files of a folder.
FOLDER_MAX = 1_000


def blob_sha(data: bytes) -> str:
    """The name Git gives a file with these bytes."""
    head = f"blob {len(data)}\0".encode()
    return hashlib.sha1(head + data, usedforsecurity=False).hexdigest()


def _path(path: str) -> str:
    return quote(path, safe="/")


@dataclass(frozen=True)
class Repository:
    """One repository, through a client and a token."""

    client: httpx.AsyncClient
    name: str  # owner/name
    token: str

    @property
    def owner(self) -> str:
        """The account the repository belongs to."""
        return self.name.split("/")[0]

    async def _ask(
        self,
        method: str,
        path: str,
        *,
        missing_ok: bool = False,
        body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        response = await self.client.request(
            method,
            f"{API}/repos/{self.name}{path}",
            json=body,
            params=params,
            headers={
                **bearer(self.token),
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
            },
        )
        status = response.status_code
        if status == 404 and missing_ok:
            return None
        if status == 204:
            return {}
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if status < 300 and answer is not None:
            return answer
        said = (
            str(answer.get("message") or "")[:200] if isinstance(answer, dict) else ""
        )
        limited = status == 429 or response.headers.get("x-ratelimit-remaining") == "0"
        if status in (401, 403) and not limited:
            raise AuthError(
                f"GitHub refused the token ({said or status}). It needs this "
                "repository, with contents and pull requests (write) and actions "
                "(read), and it may have expired",
                status,
            )
        raise ApiError(f"GitHub answered {status}{f': {said}' if said else ''}", status)

    async def main_branch(self) -> str:
        """The branch the website is built from."""
        return str((await self._ask("GET", ""))["default_branch"])

    async def head(self, branch: str) -> str | None:
        """The newest commit of a branch, or ``None`` without that branch."""
        found = await self._ask(
            "GET", f"/git/ref/heads/{_path(branch)}", missing_ok=True
        )
        return None if found is None else str(found["object"]["sha"])

    async def files(self, folder: str, ref: str) -> list[str]:
        """The names in a folder.

        Raises:
            ApiError: there are more than GitHub lists.
        """
        found = await self._ask(
            "GET", f"/contents/{_path(folder)}", params={"ref": ref}
        )
        if len(found) >= FOLDER_MAX:
            raise ApiError(f"{folder} has too many files to be listed")
        return [str(entry["name"]) for entry in found]

    async def file_sha(self, path: str, ref: str) -> str | None:
        """The blob name of a file, or ``None`` when it is not there."""
        found = await self._ask(
            "GET", f"/contents/{_path(path)}", params={"ref": ref}, missing_ok=True
        )
        return None if found is None else str(found["sha"])

    async def make_branch(self, branch: str, commit: str) -> None:
        """Start a branch; GitHub refuses one that exists."""
        await self._ask(
            "POST", "/git/refs", body={"ref": f"refs/heads/{branch}", "sha": commit}
        )

    async def add_file(self, path: str, data: bytes, branch: str, message: str) -> None:
        """Commit a new file; without a ``sha`` GitHub never replaces one."""
        await self._ask(
            "PUT",
            f"/contents/{_path(path)}",
            body={
                "message": message,
                "content": base64.b64encode(data).decode(),
                "branch": branch,
            },
        )

    async def remove_file(self, path: str, sha: str, branch: str, message: str) -> None:
        """Commit the removal of a file that still has the content ``sha``."""
        await self._ask(
            "DELETE",
            f"/contents/{_path(path)}",
            body={"message": message, "sha": sha, "branch": branch},
        )

    async def changed(self, base: str, commit: str) -> list[tuple[str, str, str]]:
        """``(path, status, blob)`` of each file ``commit`` changes from ``base``."""
        found = await self._ask("GET", f"/compare/{_path(base)}...{commit}")
        return [
            (str(entry["filename"]), str(entry["status"]), str(entry["sha"]))
            for entry in found.get("files") or []
        ]

    async def pulls(self, branch: str) -> list[dict[str, Any]]:
        """Every pull request from ``branch``, open or not."""
        found = await self._ask(
            "GET",
            "/pulls",
            params={"head": f"{self.owner}:{branch}", "state": "all"},
        )
        return [pull for pull in found if pull["head"]["ref"] == branch]

    async def pull(self, number: int) -> dict[str, Any]:
        """One pull request."""
        return dict(await self._ask("GET", f"/pulls/{number}"))

    async def open_pull(
        self, branch: str, base: str, title: str, body: str
    ) -> dict[str, Any]:
        """Open a pull request; GitHub refuses a second one for the branch."""
        fields = {"title": title, "body": body, "head": branch, "base": base}
        return dict(await self._ask("POST", "/pulls", body=fields))

    async def run(self, workflow: str, commit: str) -> dict[str, Any] | None:
        """The newest run of a workflow file for the pull request at ``commit``."""
        found = await self._ask(
            "GET",
            "/actions/runs",
            params={"head_sha": commit, "event": "pull_request"},
        )
        runs = [
            run
            for run in found["workflow_runs"]
            if run["head_sha"] == commit and run["path"].split("@")[0] == workflow
        ]
        return max(runs, key=lambda run: run["run_number"], default=None)

    async def merge(self, number: int, commit: str, title: str) -> None:
        """Merge exactly ``commit``; GitHub refuses when the branch moved on."""
        await self._ask(
            "PUT",
            f"/pulls/{number}/merge",
            body={"sha": commit, "merge_method": "squash", "commit_title": title},
        )

    async def close(self, number: int) -> None:
        """Close a pull request without merging it."""
        await self._ask("PATCH", f"/pulls/{number}", body={"state": "closed"})

    async def drop_branch(self, branch: str) -> None:
        """Delete a branch; one that is gone is fine."""
        await self._ask("DELETE", f"/git/refs/heads/{_path(branch)}", missing_ok=True)


__all__ = ["API", "FOLDER_MAX", "Repository", "blob_sha"]
