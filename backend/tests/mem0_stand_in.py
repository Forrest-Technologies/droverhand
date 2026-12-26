"""The HTTP form of backend/mem0 (memory_server/app.py) with a dictionary behind it, for tests with
no container. It refuses what the real one refuses, and keeps the words themselves as the facts."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

from drover.memory.mem0 import Mem0
from drover.memory.provider import MemoryLimits
from drover.providers.transport import SecureTransport

_ID = re.compile(r"[0-9a-f]{32}")
_FIELDS = {
    "/v1/turns": {"user_id", "agent_id", "run_id", "messages"},
    "/v1/recall": {"user_id", "agent_ids", "run_ids", "query", "limit"},
    "/v1/forget": {"user_id", "run_id"},
}


@dataclass(frozen=True, slots=True)
class Kept:
    user: str
    agent: str
    run: str
    text: str
    at: str


@dataclass
class Mem0StandIn:
    key: str
    status: int | None = None
    """What every call is answered with, while set."""

    models: object = True
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)
    turns: set[str] = field(default_factory=set)
    kept: list[Kept] = field(default_factory=list)

    async def answer(self, request: web.Request) -> web.Response:
        given = request.headers.get("Authorization", "")
        if self.status is not None:
            # A careless service would echo the key.
            return web.json_response({"detail": given}, status=self.status)
        if given != f"Bearer {self.key}":
            return web.Response(status=401)
        if (request.method, request.path) == ("GET", "/v1/status"):
            return web.json_response({"models": self.models})
        body = await request.json()
        self.requests.append((request.path, body))
        if request.method != "POST" or set(body) != _FIELDS.get(request.path):
            return web.Response(status=400)
        ids = [body["user_id"], body.get("agent_id"), body.get("run_id")]
        ids += [*body.get("agent_ids", []), *body.get("run_ids", [])]
        ids = [item for item in ids if item is not None]
        if not all(_ID.fullmatch(item) for item in ids):
            return web.Response(status=400)
        self.identifiers.extend(ids)
        if request.path == "/v1/turns":
            return self._turns(body)
        if request.path == "/v1/forget":
            self.kept = [
                item
                for item in self.kept
                if item.user != body["user_id"] or body["run_id"] not in (None, item.run)
            ]
            return web.Response(status=204)
        return self._recall(body)

    def _turns(self, body: dict[str, Any]) -> web.Response:
        messages = body["messages"]
        if not 1 <= len(messages) <= 1000 or any(
            set(item) != {"role", "content", "at"}
            or item["role"] not in ("user", "assistant")
            or datetime.fromisoformat(item["at"]).tzinfo is None
            for item in messages
        ):
            return web.Response(status=400)
        turn = json.dumps(body, sort_keys=True)
        if turn not in self.turns:
            self.turns.add(turn)
            self.kept += [
                Kept(body["user_id"], body["agent_id"], body["run_id"], item["content"], item["at"])
                for item in messages
            ]
        return web.Response(status=202)

    def _recall(self, body: dict[str, Any]) -> web.Response:
        if not body["agent_ids"] or not 1 <= body["limit"] <= 100:
            return web.Response(status=400)
        found = [
            item
            for item in self.kept
            if item.user == body["user_id"]
            and item.agent in body["agent_ids"]
            and item.run in body["run_ids"]
        ]
        found.sort(key=lambda item: datetime.fromisoformat(item.at), reverse=True)
        return web.json_response(
            {
                "facts": [
                    {"text": item.text, "learned_at": item.at} for item in found[: body["limit"]]
                ]
            }
        )


@asynccontextmanager
async def mem0_service(
    key: str, limits: MemoryLimits | None = None
) -> AsyncIterator[tuple[Mem0, Mem0StandIn]]:
    stand_in = Mem0StandIn(key)
    app = web.Application(client_max_size=8 * 1024 * 1024)
    app.router.add_route("*", "/{tail:.*}", stand_in.answer)
    async with (
        TestServer(app) as server,
        SecureTransport(
            str(server.make_url("/")).rstrip("/"),
            allow_private_network=True,
            timeout_seconds=10,
            reuse=False,
        ) as transport,
    ):
        yield Mem0(transport, key, limits or MemoryLimits()), stand_in
