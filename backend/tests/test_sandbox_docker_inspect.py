"""A container seen running is not asked about before every keystroke, and no change is missed."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from test_sandboxes_docker import FakeEngineGate

from drover.sandboxes import docker_adapter
from drover.sandboxes.docker_adapter import (
    DockerAdapterError,
    DockerSandboxProvider,
    DockerSettings,
    EngineReply,
)
from drover.sandboxes.protocol import Handle, SandboxGoneError, Spec

_UP: dict[str, object] = {"kind": "up", "button": "left"}


class _Engine(FakeEngineGate):
    """An engine that refuses a command in a container that is not there or not running."""

    def __init__(self) -> None:
        super().__init__()
        self.exit_code = 0
        self.held: asyncio.Event | None = None
        self.asked = asyncio.Event()

    async def request(
        self, method: str, path: str, body: Mapping[str, object] | None = None
    ) -> EngineReply:
        if method == "POST" and path.endswith("/exec"):
            state: Any = self.container and self.container["State"]
            if not state or not state["Running"]:
                self.requests.append((method, path, body))
                return EngineReply(409 if state else 404, b"{}")
        if method == "GET" and path.endswith(f"/exec/{self.exec_id}/json"):
            self.requests.append((method, path, body))
            return EngineReply(200, json.dumps({"ExitCode": self.exit_code}).encode())
        reply = await super().request(method, path, body)
        if method == "GET" and "/containers/" in path and self.held is not None:
            # The answer is made, and arrives late.
            held, self.held = self.held, None
            self.asked.set()
            await held.wait()
        return reply

    def inspections(self) -> int:
        return sum(
            method == "GET" and "/containers/" in path and "/exec" not in path
            for method, path, _ in self.requests
        )

    def stopped(self) -> None:
        assert self.container is not None
        self.container["State"] = {"Running": False}


async def _sandbox(now: list[float]) -> tuple[_Engine, DockerSandboxProvider, Handle]:
    engine = _Engine()
    provider = DockerSandboxProvider(engine, DockerSettings(), clock=lambda: now[0])
    handle = await provider.create(
        Spec(uuid4(), uuid4(), uuid4(), "off", (), None, True, 2, 512, 300)
    )
    await provider.input(handle, _UP)
    engine.requests.clear()
    return engine, provider, handle


async def test_a_keystroke_does_not_ask_about_a_container_just_seen_running() -> None:
    now = [0.0]
    engine, provider, handle = await _sandbox(now)
    now[0] = 4.0
    await provider.input(handle, _UP)
    await provider.keep_alive(handle, 300)
    assert engine.inspections() == 0
    now[0] = 5.0
    await provider.input(handle, _UP)
    assert engine.inspections() == 1


async def test_another_token_is_refused_while_the_container_is_remembered() -> None:
    _, provider, handle = await _sandbox([0.0])
    other = replace(handle, access_token="another")  # noqa: S106
    with pytest.raises(DockerAdapterError):
        await provider.input(other, _UP)
    with pytest.raises(DockerAdapterError):
        await provider.keep_alive(other, 300)


@pytest.mark.parametrize("change", ["pause", "restart", "destroy", "network"])
async def test_a_change_to_the_container_is_followed_by_a_fresh_look(change: str) -> None:
    engine, provider, handle = await _sandbox([0.0])
    if change == "pause":
        await provider.pause(handle)
    elif change == "restart":
        await provider.restart(handle, 300)
    elif change == "destroy":
        await provider.destroy(handle)
    else:
        assert engine.container is not None
        engine.container["HostConfig"] = {"NetworkMode": "none"}
        await provider.set_network_policy(handle, "off", ())
    engine.requests.clear()
    if change in {"pause", "destroy"}:
        with pytest.raises(DockerAdapterError) as refused:
            await provider.input(handle, _UP)
        assert isinstance(refused.value, SandboxGoneError) is (change == "destroy")
    else:
        await provider.input(handle, _UP)
    assert engine.inspections() == 1


@pytest.mark.parametrize("by", ["stopped", "removed"])
async def test_a_container_another_process_took_is_reported_as_it_is(by: str) -> None:
    engine, provider, handle = await _sandbox([0.0])
    if by == "stopped":
        engine.stopped()
    else:
        engine.container = None
    with pytest.raises(DockerAdapterError, match="not running|no longer exists") as refused:
        await provider.input(handle, _UP)
    assert isinstance(refused.value, SandboxGoneError) is (by == "removed")
    engine.requests.clear()
    with pytest.raises(DockerAdapterError):
        await provider.keep_alive(handle, 300) if by == "removed" else await provider.input(
            handle, _UP
        )
    assert engine.inspections() == 1


async def test_a_command_that_fails_is_followed_by_a_fresh_look() -> None:
    engine, provider, handle = await _sandbox([0.0])
    engine.exit_code = 1
    with pytest.raises(DockerAdapterError):
        await provider.input(handle, _UP)
    assert engine.inspections() == 0
    engine.exit_code = 0
    await provider.input(handle, _UP)
    assert engine.inspections() == 1


async def test_an_answer_that_a_change_overtook_is_not_remembered() -> None:
    now = [0.0]
    engine, provider, handle = await _sandbox(now)
    now[0] = 10.0
    late = engine.held = asyncio.Event()
    typing = asyncio.create_task(provider.keep_alive(handle, 300))
    await engine.asked.wait()
    await provider.restart(handle, 300)
    late.set()
    await typing
    engine.requests.clear()
    await provider.input(handle, _UP)
    assert engine.inspections() == 1


async def test_what_is_remembered_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docker_adapter, "_SEEN_LIMIT", 1, raising=False)
    engine, provider, handle = await _sandbox([0.0])
    second = replace(handle, provider_id="drover-" + uuid4().hex)
    # The fake engine holds one record, so the other name answers with the same one.
    await provider.input(second, _UP)
    engine.requests.clear()
    await provider.input(handle, _UP)
    assert engine.inspections() == 1
