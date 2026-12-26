"""A private database for each test, and a stand-in for DroverHand's model address."""

import asyncio
import hashlib
import json
import os
import threading
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import uuid4

import asyncpg
import pytest

from memory_server.app import Service
from memory_server.engine import Engine
from memory_server.models import Models
from memory_server.store import Store

KEY = "k" * 32
MODELS_KEY = "m" * 32


@dataclass
class Relay:
    """Answers as drover.memory.relay does. Each line somebody says becomes one fact."""

    url: str = ""
    model: str = "model-one"
    size: int = 512
    chat_status: int = 200
    embed_status: int = 200
    answer: str | None = None
    prompts: list[str] = field(default_factory=list)
    embedded: list[str] = field(default_factory=list)
    gate: threading.Event = field(default_factory=threading.Event)
    reached: threading.Event = field(default_factory=threading.Event)

    def vector(self, text: str) -> list[float]:
        """Texts that share words are near each other."""
        made = [0.001] * self.size
        for word in text.lower().replace(".", " ").replace("?", " ").split():
            digest = hashlib.sha256((self.model + word).encode()).digest()
            made[int.from_bytes(digest[:4]) % self.size] += 1
        return made

    def reply(self, path: str, body: dict[str, Any]) -> tuple[int, object]:
        if path == "/v1/embeddings":
            self.embedded += body["input"]
            data = [
                {"index": at, "embedding": self.vector(text)}
                for at, text in enumerate(body["input"])
            ]
            return self.embed_status, {"model": self.model, "data": data}
        prompt = body["messages"][-1]["content"]
        self.prompts.append(prompt)
        self.reached.set()
        self.gate.wait(20)
        said = prompt.split("## New Messages\n", 1)[1].split("\n\n## Observation Date", 1)[0]
        facts = [
            {"id": str(at), "text": line.split(": ", 1)[-1]}
            for at, line in enumerate(said.splitlines())
            if line.strip()
        ]
        text = json.dumps({"memory": facts}) if self.answer is None else self.answer
        choice = {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
        return self.chat_status, {"model": "memory", "choices": [choice]}


@pytest.fixture
def relay() -> Iterator[Relay]:
    state = Relay()
    state.gate.set()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status, answer = (
                state.reply(self.path, body)
                if self.headers["Authorization"] == f"Bearer {MODELS_KEY}"
                else (401, {})
            )
            raw = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None: ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{server.server_port}/v1"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield state
    state.gate.set()
    server.shutdown()
    server.server_close()


@pytest.fixture
async def store() -> AsyncIterator[Store]:
    raw = os.environ.get("DROVER_TEST_POSTGRES")
    if not raw:
        pytest.fail("DROVER_TEST_POSTGRES is required for database tests")
    given = {k.strip().lower(): v for part in raw.split(";") for k, _, v in [part.partition("=")]}
    server: dict[str, Any] = {
        "host": given["host"],
        "port": int(given.get("port", "5432")),
        "user": given["username"],
        "password": given.get("password", ""),
    }
    name = "memory_" + uuid4().hex
    admin = await asyncpg.connect(**server, database="postgres")
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            inside = await asyncpg.connect(**server, database=name)
            await inside.execute("CREATE EXTENSION vector")
            await inside.close()
            async with Store.open(**server, database=name) as opened:
                yield opened
        finally:
            await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await admin.close()


@pytest.fixture
def service(store: Store, relay: Relay) -> Service:
    return Service(store, Engine(store, Models(relay.url, MODELS_KEY, timeout=10)), KEY)


async def until(event: threading.Event) -> None:
    assert await asyncio.to_thread(event.wait, 10)
