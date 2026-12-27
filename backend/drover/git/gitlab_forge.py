"""One public project on the hosted service, installed by the operator for one space."""

import base64
import hashlib
import hmac
import json
import os
import re
import time
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Self
from uuid import UUID, uuid5

import aiohttp

from drover.git.forge import Change, Delivery, Installation, Kind, Page, mentioned
from drover.git.hosts import GitHostError
from drover.providers.transport import SecureTransport


def _id(raw: object) -> str:
    if type(raw) is not int or raw <= 0:
        raise ValueError
    return str(raw)


def _time(raw: object) -> datetime:
    if not isinstance(raw, str):
        raise TypeError
    parsed = datetime.fromisoformat(
        raw.removesuffix(" UTC") + ("+00:00" if raw.endswith(" UTC") else "")
    )
    if parsed.tzinfo is None:
        raise ValueError
    return parsed


def _sha(raw: str) -> str:
    if not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", raw):
        raise ValueError
    return raw


def _request_event(row: dict[str, Any]) -> Change:
    state = row["state"]
    kind: Kind = "merged" if state == "merged" else "closed" if state == "closed" else "open"
    if state not in {"opened", "reopened", "closed", "merged"}:
        raise ValueError
    return Change(
        kind,
        _id(row["iid"]),
        _sha(row.get("sha") or row["last_commit"]["id"]),
        _time(row["merged_at"] if kind == "merged" else row["updated_at"]),
        mentioned(row["source_branch"], row["title"], row.get("description")),
        _time(row["created_at"]),
    )


def _commit(row: dict[str, Any]) -> Change:
    sha = _sha(row["id"])
    return Change(
        "commit",
        sha,
        sha,
        _time(row.get("committed_date") or row["timestamp"]),
        mentioned(row["message"]),
    )


def _rows(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > 20 or not all(isinstance(row, dict) for row in raw):
        raise ValueError
    return raw


class GitLabForge:
    kind = "gitlab"
    managed: Installation | None

    def __init__(self, project: Installation, key: bytes) -> None:
        self.managed = self._project = project
        self._key = key

    @classmethod
    def configured(cls) -> Self | None:
        prefix = "DROVER__GIT__GITLAB__"
        try:
            space = UUID(os.environ[prefix + "SPACEID"])
            repo = os.environ[prefix + "PROJECTID"]
            name = os.environ[prefix + "PROJECTPATH"].lower()
            token = os.environ[prefix + "SIGNINGTOKEN"]
            if not token.startswith("whsec_") or not re.fullmatch("[1-9][0-9]{0,18}", repo):
                return None
            key = base64.b64decode(token[6:], validate=True)
            if (
                len(key) != 32
                or len(name) > 200
                or not re.fullmatch(
                    r"(?:[a-z0-9_][a-z0-9_.-]{0,99}/)+[a-z0-9_][a-z0-9_.-]{0,99}", name
                )
            ):
                return None
        except (KeyError, ValueError):
            return None
        return cls(Installation(space, uuid5(space, f"{cls.kind}/{repo}/{name}"), name, repo), key)

    async def _get(self, path: str) -> object:
        try:
            async with SecureTransport(
                "https://gitlab.com/api/v4", allow_private_network=False, timeout_seconds=20
            ) as client:
                reply = await client.request_json(
                    "GET", "/projects/" + self._project.repository + path
                )
                if reply.status == 200:
                    return reply.body
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError):
            pass
        raise GitHostError("Repository unavailable.")

    async def resolve(self, installation: str, name: str) -> str:
        if installation != str(self._project.id) or name != self._project.name:
            raise ValueError
        data = await self._get("")
        if (
            not isinstance(data, dict)
            or data.get("visibility") != "public"
            or str(data.get("path_with_namespace")).lower() != name
            or _id(data["id"]) != self._project.repository
        ):
            raise ValueError
        return self._project.repository

    async def poll(self, installation: str, name: str, repository: str, cursor: int) -> Page:
        if repository != await self.resolve(installation, name):
            raise ValueError
        path = "/merge_requests?scope=all&order_by=updated_at&sort=desc&per_page=20&page="
        commits_path = "/repository/commits?per_page=20&page="
        latest = _rows(await self._get(path + "1"))
        latest_commits = _rows(await self._get(commits_path + "1"))
        changes = [_request_event(row) for row in latest if row.get("sha")]
        changes.extend(_commit(row) for row in latest_commits)
        if cursor == 1:
            return Page(tuple(changes), 2 if 20 in (len(latest), len(latest_commits)) else 1)
        try:
            requests = _rows(await self._get(path + str(cursor)))
            commits = _rows(await self._get(commits_path + str(cursor)))
        except (GitHostError, ValueError):
            return Page(tuple(changes), cursor)
        changes.extend(_request_event(row) for row in requests if row.get("sha"))
        changes.extend(_commit(row) for row in commits)
        return Page(
            tuple(changes), cursor + 1 if cursor < 10 and 20 in (len(requests), len(commits)) else 1
        )

    def verify(self, headers: Mapping[str, str], body: bytes) -> Delivery:
        identifier = headers.get("webhook-id", "")
        stamp = headers.get("webhook-timestamp", "")
        signatures = headers.get("webhook-signature", "")
        if (
            len(body) > 1048576
            or not re.fullmatch("[a-zA-Z0-9_-]{1,128}", identifier)
            or not re.fullmatch("[0-9]{1,12}", stamp)
            or abs(time.time() - int(stamp)) > 300
            or not signatures.isascii()
            or len(signatures) > 512
        ):
            raise ValueError
        signed = f"{identifier}.{stamp}.".encode() + body
        expected = "v1," + base64.b64encode(hmac.digest(self._key, signed, "sha256")).decode()
        if not any(hmac.compare_digest(expected, sig) for sig in signatures.split()):
            raise ValueError
        data = json.loads(body)
        if not isinstance(data, dict):
            raise TypeError
        project = data["project"]
        if (
            _id(project["id"]) != self._project.repository
            or project["visibility_level"] != 20
            or str(project["path_with_namespace"]).lower() != self._project.name
        ):
            raise ValueError
        changes = []
        if data["object_kind"] == "merge_request":
            row = data["object_attributes"]
            if _id(row["target_project_id"]) != self._project.repository:
                raise ValueError
            # Some deliveries omit the actual merge time. Only the REST record can
            # establish when that merge occurred relative to a member's edit.
            if row["state"] != "merged" or row.get("merged_at"):
                changes.append(_request_event(row))
        elif data["object_kind"] == "push":
            if not isinstance(data["ref"], str):
                raise ValueError
            changes.extend(_commit(c) for c in _rows(data["commits"]))
            if changes and changes[-1].head == data["after"]:
                changes.append(
                    Change(
                        "push",
                        hashlib.sha256(data["ref"].encode()).hexdigest(),
                        changes[-1].head,
                        changes[-1].at,
                        mentioned(data["ref"]),
                    )
                )
        elif data["object_kind"] == "pipeline":
            pipeline = data["object_attributes"]
            if pipeline["status"] in {"success", "failed"}:
                changes.append(
                    Change(
                        "passed" if pipeline["status"] == "success" else "failed",
                        _id(pipeline["id"]),
                        _sha(pipeline["sha"]),
                        _time(pipeline["finished_at"]),
                    )
                )
        elif data["object_kind"] == "note" and data.get("merge_request"):
            request = data["merge_request"]
            if _id(request["target_project_id"]) != self._project.repository:
                raise ValueError
            note = data["object_attributes"]
            changes.append(
                Change(
                    "review",
                    _id(request["iid"]) + "/" + _id(note["id"]),
                    _sha(request["last_commit"]["id"]),
                    _time(note["created_at"]),
                )
            )
        elif data["object_kind"] != "note":
            raise ValueError
        return Delivery(
            self._project.name,
            str(self._project.id),
            self._project.repository,
            identifier,
            tuple(changes),
        )
