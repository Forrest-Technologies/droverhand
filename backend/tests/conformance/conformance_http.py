"""Recorded answers served offline, as tests/Drover.Adapters.Tests/Support/RecordedHandler.cs serves
them to the .NET adapters.

A fixture under tests/Drover.Adapters.Tests/Fixtures is a list of exchanges. A local HTTP server
answers each request with the first unused exchange whose method and path suffix match; when every
match has been used, the last one repeats, which is how a failing endpoint behaves. The suites read
the same files the .NET suites read, so both ports are held to the same recorded service.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from ssl import SSLContext
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

FIXTURES = Path(__file__).resolve().parents[3] / "tests/Drover.Adapters.Tests/Fixtures"
_CLOCK = re.compile(r"\{now_ms\+(\d+)\}")


@dataclass(frozen=True, slots=True)
class Sent:
    """A request as the adapter sent it, kept so a test can look at the wire."""

    method: str
    path: str
    query: str
    headers: dict[str, str]
    body: bytes

    @property
    def changes(self) -> bool:
        """For an HTTP adapter every method but GET could change something (SandboxCallOf)."""
        return self.method != "GET"


@dataclass(frozen=True, slots=True)
class Exchange:
    method: str
    path: str
    status: int
    headers: dict[str, str]
    content_type: str
    body: bytes
    ends: bool = True
    """False for a Connect stream recorded without its end frame: a stream still open."""

    def matches(self, method: str, path: str) -> bool:
        return self.method in ("*", method) and (self.path == "*" or path.endswith(self.path))


def _compact(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _connect(stream: dict[str, Any]) -> tuple[bytes, bool]:
    """Connect framing: a flag byte (2 marks the end of the stream), a big-endian length, the JSON."""
    frames = bytearray()
    for message in stream.get("messages", []):
        encoded = _compact(message).encode()
        frames += struct.pack(">BI", 0, len(encoded)) + encoded
    if "end" not in stream:
        return bytes(frames), False
    encoded = _compact(stream["end"]).encode()
    return bytes(frames + struct.pack(">BI", 2, len(encoded)) + encoded), True


def exchange(item: dict[str, Any]) -> Exchange:
    """RecordedExchange.Parse: body (JSON), sse (data lines), events (named server events),
    connect (Connect frames) or bytes_base64 (an octet stream)."""
    ends = True
    if "sse" in item:
        content_type = "text/event-stream"
        body = "".join(
            f"data: {event if isinstance(event, str) else _compact(event)}\n\n"
            for event in item["sse"]
        ).encode()
    elif "events" in item:
        content_type = "text/event-stream"
        body = "".join(
            f"event: {event['event']}\ndata: {_compact(event['data'])}\n\n"
            for event in item["events"]
        ).encode()
    elif "connect" in item:
        content_type = "application/connect+json"
        body, ends = _connect(item["connect"])
    elif "bytes_base64" in item:
        content_type = "application/octet-stream"
        body = base64.b64decode(item["bytes_base64"])
    else:
        content_type = "application/json"
        body = _compact(item["body"]).encode() if "body" in item else b""
    return Exchange(
        item.get("method", "*"),
        item["path"],
        int(item.get("status", 200)),
        dict(item.get("headers", {})),
        content_type,
        body,
        ends,
    )


def load(folder: str, name: str, replacements: dict[str, str] | None = None) -> list[Exchange]:
    """RecordedFixture.Load: the exchanges of one fixture, each placeholder swapped for its value."""
    text = (FIXTURES / folder / f"{name}.json").read_text(encoding="utf-8")
    for placeholder, value in (replacements or {}).items():
        text = text.replace(placeholder, value)
    loaded = json.loads(text)
    if loaded["provenance"] not in ("captured", "hand-written"):
        raise ValueError(f"The fixture {folder}/{name} does not say where it came from.")
    return [exchange(item) for item in loaded["exchanges"]]


def _resolve_clock(value: str) -> str:
    """Header values may use {now_ms+N}: the Unix time in milliseconds, N from now."""
    now = time.time() * 1000
    return _CLOCK.sub(lambda match: str(int(now + float(match.group(1)))), value)


@dataclass
class RecordedServer:
    """Serves a fixture on a local port. ``hold_open`` keeps a stream recorded without its end
    open until ``release`` is set, as a running command's stream stays open; ``holding`` is set
    once such a stream has been sent."""

    exchanges: list[Exchange]
    hold_open: bool = False
    sent: list[Sent] = field(default_factory=list)
    holding: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    ssl: SSLContext | None = None
    _server: TestServer | None = None

    def _take(self, method: str, path: str, unused: list[Exchange]) -> Exchange:
        chosen = next((item for item in unused if item.matches(method, path)), None)
        if chosen is not None:
            unused.remove(chosen)
            return chosen
        last = next((item for item in reversed(self.exchanges) if item.matches(method, path)), None)
        if last is None:
            raise AssertionError(f"The fixture has no response for {method} {path}.")
        return last

    async def start(self) -> str:
        unused = list(self.exchanges)

        async def answer(request: web.Request) -> web.StreamResponse:
            body = await request.read()
            self.sent.append(
                Sent(
                    request.method, request.path, request.query_string, dict(request.headers), body
                )
            )
            chosen = self._take(request.method, request.path, unused)
            headers = {name: _resolve_clock(value) for name, value in chosen.headers.items()}
            if chosen.status in (204, 304):
                return web.Response(status=chosen.status, headers=headers)
            if chosen.ends or not self.hold_open:
                return web.Response(
                    status=chosen.status,
                    body=chosen.body,
                    headers={**headers, "Content-Type": chosen.content_type},
                )
            response = web.StreamResponse(status=chosen.status, headers=headers)
            response.content_type = chosen.content_type
            await response.prepare(request)
            await response.write(chosen.body)
            self.holding.set()
            await self.release.wait()
            return response

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", answer)
        self._server = TestServer(app)
        await self._server.start_server(ssl=self.ssl)
        return str(self._server.make_url("/"))

    async def close(self) -> None:
        self.release.set()
        if self._server is not None:
            await self._server.close()
