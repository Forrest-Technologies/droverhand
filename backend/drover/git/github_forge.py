"""App installation metadata. Requests use the same guarded transport as repository selection."""

import hashlib
import hmac
import json
import os
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from drover.git.forge import Change, Delivery, Installation, Kind, Page, mentioned
from drover.git.github import GitHubHost
from drover.git.hosts import GitHostError


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if not parsed.tzinfo:
        raise ValueError
    return parsed


def _id(value: object) -> str:
    if type(value) is not int or value <= 0:
        raise ValueError
    return str(value)


def _sha(value: str) -> str:
    if not re.fullmatch("[0-9a-f]{40,64}", value):
        raise ValueError
    return value


def _pull(item: dict[str, Any]) -> Change:
    kind: Kind = (
        "merged" if item.get("merged_at") else "open" if item["state"] == "open" else "closed"
    )
    head = item["head"]
    return Change(
        kind,
        _id(item["number"]),
        _sha(head["sha"]),
        _time(item.get("merged_at") or item["updated_at"]),
        mentioned(head["ref"], item["title"], item.get("body")),
        _time(item["created_at"]),
    )


def _commit(item: dict[str, Any]) -> Change:
    if "commit" in item:
        sha = _sha(item["sha"])
        data = item["commit"]
        return Change(
            "commit", sha, sha, _time(data["committer"]["date"]), mentioned(data["message"])
        )
    sha = _sha(item["id"])
    return Change("commit", sha, sha, _time(item["timestamp"]), mentioned(item["message"]))


def _list(value: object) -> list[dict[str, Any]]:
    if (
        not isinstance(value, list)
        or len(value) > 30
        or not all(isinstance(row, dict) for row in value)
    ):
        raise ValueError
    return value


class GitHubForge(GitHubHost):
    managed: Installation | None = None

    async def resolve(self, installation: str, name: str) -> str:
        token = await self._installation_credential(
            installation,
            {"repositories": [name.split("/")[1]], "permissions": {"metadata": "read"}},
        )
        listing = await self._request(
            "GET", self._api("installation/repositories"), token=token.password
        )
        repos = _list(listing.get("repositories"))
        if len(repos) != 1:
            raise GitHostError("Repository unavailable.")
        repo = repos[0]
        if str(repo.get("full_name")).lower() != name.lower():
            raise GitHostError("Repository unavailable.")
        return _id(repo.get("id"))

    async def poll(self, installation: str, name: str, repository: str, cursor: int) -> Page:
        if await self.resolve(installation, name) != repository:
            raise GitHostError("Repository unavailable.")
        token = await self._installation_credential(
            installation,
            {
                "repository_ids": [int(repository)],
                "permissions": {
                    "contents": "read",
                    "pull_requests": "read",
                    "metadata": "read",
                    "checks": "read",
                },
            },
        )
        prefix = "repos/" + name + "/"

        cycle, page_index = divmod(cursor - 1, 10)

        async def page(path: str, index: int = 0) -> list[dict[str, Any]]:
            value = await self._request(
                "GET",
                self._api(prefix + path + f"per_page=20&page={index + 1}"),
                token=token.password,
            )
            rows = value.get("__array__")
            if not isinstance(rows, list) or len(rows) > 20:
                raise ValueError
            return rows

        path = "pulls?state=all&sort=updated&direction=desc&"
        pulls = await page(path)
        commits = await page("commits?")
        changes = [_pull(row) for row in pulls] + [_commit(row) for row in commits]
        if page_index:
            try:
                pulls = await page(path, page_index)
                commits = await page("commits?", page_index)
            except (GitHostError, ValueError):
                return Page(tuple(changes), cursor)
            changes.extend(_pull(row) for row in pulls)
            changes.extend(_commit(row) for row in commits)
        # Reconcile at most two pull requests per pass. Rotate through each page, including
        # closed requests so a check arriving after merge can still produce a follow-up.
        if pulls:
            offset = cycle * 2 % len(pulls)
            for pull in (pulls[offset:] + pulls[:offset])[:2]:
                number = _id(pull["number"])
                sha = _sha(pull["head"]["sha"])
                reviews = await self._request(
                    "GET",
                    self._api(prefix + f"pulls/{number}/reviews?per_page=30"),
                    token=token.password,
                )
                for review in _list(reviews.get("__array__")):
                    if review.get("submitted_at"):
                        changes.append(
                            Change(
                                "review",
                                number + "/" + _id(review["id"]),
                                _sha(review["commit_id"]),
                                _time(review["submitted_at"]),
                            )
                        )
                checks = await self._request(
                    "GET",
                    self._api(prefix + f"commits/{sha}/check-runs?per_page=30"),
                    token=token.password,
                )
                for check in _list(checks.get("check_runs")):
                    if check.get("conclusion") in {
                        "failure",
                        "timed_out",
                        "success",
                        "action_required",
                    }:
                        changes.append(
                            Change(
                                "passed" if check["conclusion"] == "success" else "failed",
                                _id(check["id"]),
                                _sha(check["head_sha"]),
                                _time(check["completed_at"]),
                            )
                        )
        return Page(
            tuple(changes),
            cursor + 1
            if 20 in (len(commits), len(pulls)) and page_index < 9
            else ((cycle + 1) % 10) * 10 + 1,
        )

    def verify(self, headers: Mapping[str, str], body: bytes) -> Delivery:
        secret = os.environ.get("DROVER__GIT__GITHUB__WEBHOOKSECRET", "")
        signature = headers.get("x-hub-signature-256", "")
        if (
            not secret
            or len(body) > 1048576
            or not signature.isascii()
            or not hmac.compare_digest(
                signature, "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex()
            )
        ):
            raise ValueError
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise TypeError
        changes = []
        if "review" in payload:
            review = payload["review"]
            changes.append(
                Change(
                    "review",
                    _id(payload["pull_request"]["number"]) + "/" + _id(review["id"]),
                    _sha(review["commit_id"]),
                    _time(review["submitted_at"]),
                )
            )
        elif "pull_request" in payload:
            changes.append(_pull(payload["pull_request"]))
        elif "check_run" in payload:
            check = payload["check_run"]
            if not isinstance(check, dict):
                raise TypeError
            if check.get("conclusion") not in {
                "failure",
                "timed_out",
                "success",
                "action_required",
            }:
                raise ValueError
            changes.append(
                Change(
                    "passed" if check["conclusion"] == "success" else "failed",
                    _id(check["id"]),
                    _sha(check["head_sha"]),
                    _time(check["completed_at"]),
                )
            )
        else:
            commits = payload["commits"]
            if not isinstance(commits, list) or not commits or len(commits) > 100:
                raise ValueError
            changes.extend(_commit(item) for item in commits)
            if not isinstance(payload["ref"], str):
                raise ValueError
            sha = _sha(payload["after"])
            changes.append(
                Change(
                    "push",
                    hashlib.sha256(payload["ref"].encode()).hexdigest(),
                    sha,
                    _time(payload["head_commit"]["timestamp"]),
                    mentioned(payload["ref"]),
                )
            )
        # The body is signed, the transport's delivery-id header is not.
        return Delivery(
            str(payload["repository"]["full_name"]).lower(),
            _id(payload["installation"]["id"]),
            _id(payload["repository"]["id"]),
            hashlib.sha256(body).hexdigest(),
            tuple(changes),
        )
