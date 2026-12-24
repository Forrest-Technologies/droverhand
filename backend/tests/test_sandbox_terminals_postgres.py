"""Interactive sandbox terminals: contract, isolation, origin, bounds and privacy."""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from starlette.types import Message, Scope

from drover.accounts.credentials import Identity, Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.policy import DEFAULT, Policy
from drover.sandboxes.protocol import (
    Capabilities,
    Command,
    Entry,
    Handle,
    LetGo,
    Output,
    Picture,
    SandboxFailure,
    SandboxInfo,
    SandboxProviderError,
    SecretPayload,
    Spec,
    TerminalEvent,
    TerminalRequest,
    TerminalSize,
)
from drover.sandboxes.runtime import SandboxRefusal
from drover.sandboxes.terminals import (
    _LIVE,
    _QUEUE,
    SandboxTerminals,
    TokenScrubber,
    reset_terminals,
)
from drover.vault import Vault

_STATUS_TERMINAL = "terminal"


class TerminalProvider:
    kind = "terminal-synthetic"
    capabilities = Capabilities(
        desktop=False,
        networks=frozenset({"off"}),
        terminal=True,
    )

    def __init__(self) -> None:
        self.token = "sandbox-" + secrets.token_hex(16)
        self.shells: dict[str, _Shell] = {}
        self.paused: set[str] = set()
        self.destroyed: list[str] = []
        self.opened_on_host = False

    async def create(self, spec: Spec) -> Handle:
        return Handle("term-" + spec.idempotency_key.hex, spec.space_id, spec.group_id, self.token)

    async def describe(self, handle: Handle) -> SandboxInfo:
        if handle.provider_id in self.destroyed:
            return SandboxInfo("gone")
        return SandboxInfo("stopped" if handle.provider_id in self.paused else "running")

    async def pause(self, handle: Handle) -> None:
        self.paused.add(handle.provider_id)

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        self.paused.discard(handle.provider_id)
        return handle

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        return handle

    async def destroy(self, handle: Handle) -> None:
        self.destroyed.append(handle.provider_id)
        self.shells = {
            key: shell for key, shell in self.shells.items() if shell.sandbox != handle.provider_id
        }

    async def set_network_policy(
        self, handle: Handle, network: str, allowed_hosts: tuple[str, ...]
    ) -> Handle:
        del network, allowed_hosts
        return handle

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        del handle, command
        yield Output("stdout", b"command-fallback")
        yield Output("exit", exit_code=0)

    async def keep_alive(self, handle: Handle, idle_seconds: int) -> None:
        del handle, idle_seconds

    async def read_file(self, handle: Handle, path: str) -> AsyncIterator[bytes]:
        del handle, path
        raise AssertionError("not used")
        yield b""

    async def write_file(self, handle: Handle, path: str, content: bytes) -> None:
        del handle, path, content
        raise AssertionError("not used")

    async def list_files(self, handle: Handle, path: str) -> list[Entry]:
        del handle, path
        raise AssertionError("not used")

    async def screen(self, handle: Handle) -> Picture:
        del handle
        raise AssertionError("not used")

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo | None:
        del handle, action
        raise AssertionError("not used")

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None:
        del handle, payload
        raise AssertionError("not used")

    def _check(self, handle: Handle) -> None:
        if handle.space_id.int == 0 or handle.group_id.int == 0:
            raise SandboxProviderError("mismatch", SandboxFailure.HANDLE_MISMATCH)
        if handle.access_token != self.token:
            raise SandboxProviderError("token", SandboxFailure.UNAUTHORIZED)

    async def open_terminal(
        self, handle: Handle, request: TerminalRequest
    ) -> AsyncIterator[TerminalEvent]:
        self._check(handle)
        if handle.provider_id in self.paused:
            raise SandboxProviderError("paused", SandboxFailure.NOT_RUNNING)
        terminal_id = secrets.token_hex(16)
        shell = _Shell(handle.provider_id, request.size, self.token)
        self.shells[terminal_id] = shell
        handed = False
        try:
            yield TerminalEvent("started", terminal_id)
            handed = True
            while True:
                piece = await shell.output.get()
                if piece is None:
                    self.shells.pop(terminal_id, None)
                    yield TerminalEvent("exit", terminal_id, exit_code=shell.exit_code)
                    return
                yield TerminalEvent("data", terminal_id, piece)
        finally:
            if not handed:
                self.shells.pop(terminal_id, None)

    async def attach_terminal(
        self, handle: Handle, terminal_id: str
    ) -> AsyncIterator[TerminalEvent]:
        self._check(handle)
        shell = self.shells.get(terminal_id)
        if shell is None or shell.sandbox != handle.provider_id:
            raise SandboxProviderError("gone", SandboxFailure.NOT_FOUND)
        yield TerminalEvent("started", terminal_id)
        while True:
            piece = await shell.output.get()
            if piece is None:
                yield TerminalEvent("exit", terminal_id, exit_code=shell.exit_code)
                return
            yield TerminalEvent("data", terminal_id, piece)

    async def write_terminal(self, handle: Handle, terminal_id: str, data: bytes) -> None:
        self._check(handle)
        shell = self.shells.get(terminal_id)
        if shell is None:
            raise SandboxProviderError("gone", SandboxFailure.NOT_FOUND)
        await shell.feed(data)

    async def resize_terminal(self, handle: Handle, terminal_id: str, size: TerminalSize) -> None:
        self._check(handle)
        shell = self.shells.get(terminal_id)
        if shell is None:
            raise SandboxProviderError("gone", SandboxFailure.NOT_FOUND)
        shell.size = size

    async def close_terminal(self, handle: Handle, terminal_id: str) -> None:
        self._check(handle)
        shell = self.shells.pop(terminal_id, None)
        if shell is not None:
            await shell.output.put(None)

    async def list_terminals(self, handle: Handle) -> list[str]:
        self._check(handle)
        return [
            terminal_id
            for terminal_id, shell in self.shells.items()
            if shell.sandbox == handle.provider_id
        ]


class NoTerminalProvider(TerminalProvider):
    capabilities = Capabilities(desktop=False, networks=frozenset({"off"}), terminal=False)


class _Shell:
    def __init__(self, sandbox: str, size: TerminalSize, token: str) -> None:
        self.sandbox = sandbox
        self.size = size
        self.token = token
        self.cwd = "/home/user"
        self.env: dict[str, str] = {}
        self.buffer = bytearray()
        self.output: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.exit_code = 0
        self.output.put_nowait(b"$ ")

    async def feed(self, data: bytes) -> None:
        self.buffer.extend(data)
        while b"\n" in self.buffer:
            line, _, rest = self.buffer.partition(b"\n")
            self.buffer = bytearray(rest)
            await self._run(line.decode("utf-8", "replace").rstrip("\r"))

    async def _run(self, line: str) -> None:
        if line == "pwd":
            await self.output.put(self.cwd.encode() + b"\n$ ")
            return
        if line.startswith("cd "):
            self.cwd = line[3:].strip() or self.cwd
            await self.output.put(b"$ ")
            return
        if line.startswith("export ") and "=" in line:
            name, _, value = line[7:].partition("=")
            self.env[name] = value
            await self.output.put(b"$ ")
            return
        if line.startswith("echo $"):
            await self.output.put(self.env.get(line[6:], "").encode() + b"\n$ ")
            return
        if line == "stty size":
            await self.output.put(f"{self.size.rows} {self.size.columns}\n".encode() + b"$ ")
            return
        if line == "exit":
            self.exit_code = 0
            await self.output.put(None)
            return
        if line == "print-token":
            token = self.token.encode()
            await self.output.put(token[: len(token) // 2])
            await self.output.put(token[len(token) // 2 :] + b"\n$ ")
            return
        if line.startswith("echo "):
            text = line[5:]
            if text == "drover-$((6*7))":
                text = "drover-42"
            await self.output.put(text.encode() + b"\n$ ")
            return
        await self.output.put(b"$ ")


async def _seed(
    database: asyncpg.Connection[Any], pool: DatabasePool
) -> tuple[Identity, Identity, Identity, UUID, UUID]:
    accounts = Accounts(pool)
    owner = await accounts.create_first(
        f"{uuid4()}@example.test", "Owner", secrets.token_urlsafe(24)
    )
    member = await accounts.register(
        f"{uuid4()}@example.test", "Member", secrets.token_urlsafe(24), None
    )
    outsider = await accounts.register(
        f"{uuid4()}@example.test", "Outsider", secrets.token_urlsafe(24), None
    )
    space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", owner.user_id
    )
    await database.execute(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,'member')",
        uuid4(),
        space,
        member.user_id,
    )
    connection, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections
        (id,space_id,name,kind,auth_kind,credential_scope,status)
        VALUES($1,$2,'Terminal','openai_compatible','none','space','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
        model_connection_id,model,sandbox_policy,sandbox_settings,status,depth,created_by_user_id)
        VALUES($1,$2,'Terminal','terminal','','',$3,'model','private',
        '{"network":"off","desktop":false,"idleTimeoutMinutes":5}'::jsonb,'active',0,$4)""",
        bot,
        space,
        connection,
        owner.user_id,
    )
    return owner, member, outsider, space, bot


def _app(
    pool: DatabasePool,
    tickets: Tickets,
    vault: Vault,
    provider: TerminalProvider | None,
    policy: Policy = DEFAULT,
) -> FastAPI:
    return create_app(pool, tickets, vault=vault, sandbox_provider=provider, policy=policy)


def _client(app: FastAPI, tickets: Tickets, identity: Identity) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost",
        headers={"authorization": "Bearer " + tickets.issue("access", identity)},
    )


@pytest.fixture(autouse=True)
async def _reset() -> Any:
    reset_terminals()
    yield
    reset_terminals()
    await asyncio.sleep(0)


def test_token_scrubber_removes_a_secret_split_across_pieces() -> None:
    scrubber = TokenScrubber("secret-token")
    first = scrubber.take(b"aaa-secret-")
    second = scrubber.take(b"token-bbb")
    rest = scrubber.finish()
    shown = first + second + rest
    assert b"secret-token" not in shown
    assert b"[secret]" in shown
    assert shown.startswith(b"aaa-")
    assert shown.endswith(b"-bbb")


async def test_open_list_stream_and_close_a_terminal(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, member, outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = TerminalProvider()
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as owner_client:
        options = await owner_client.get(path + "/options")
        status = await owner_client.get(path)
        assert options.json()[_STATUS_TERMINAL] is True
        assert status.json()[_STATUS_TERMINAL] is True
        opened = await owner_client.post(path + "/terminals", json={"columns": 80, "rows": 24})
        assert opened.status_code == 201, opened.text
        terminal_id = opened.json()["terminalId"]
        listed = await owner_client.get(path + "/terminals")
        assert listed.status_code == 200
        assert listed.json()[0]["terminalId"] == terminal_id
        await _exchange(app, tickets, owner, space, bot, terminal_id)
        closed = await owner_client.delete(path + "/terminals/" + terminal_id)
        assert closed.status_code == 204
        again = await owner_client.delete(path + "/terminals/" + terminal_id)
        assert again.status_code == 204
        command = await owner_client.post(path + "/commands", json={"command": "true"})
        assert command.status_code == 200
        assert command.json()["stdout"] == "command-fallback"
    async with _client(app, tickets, member) as member_client:
        refused = await member_client.post(path + "/terminals", json={})
        assert refused.status_code == 403
        assert (await member_client.get(path + "/terminals")).status_code == 403
    other_space = await database.fetchval(
        "SELECT space_id FROM memberships WHERE user_id=$1", outsider.user_id
    )
    async with _client(app, tickets, outsider) as outsider_client:
        missing = await outsider_client.post(
            f"/api/spaces/{space}/bots/{bot}/sandbox/terminals", json={}
        )
        assert missing.status_code == 404
        foreign = await outsider_client.post(
            f"/api/spaces/{other_space}/bots/{bot}/sandbox/terminals", json={}
        )
        assert foreign.status_code == 404
        rows = await database.fetch(
            "SELECT action, data FROM audit_log WHERE action LIKE 'sandbox.terminal_%' ORDER BY action"
        )
        actions = [row["action"] for row in rows]
        assert actions.count("sandbox.terminal_opened") == 1
        assert actions.count("sandbox.terminal_closed") == 1
    blob = json.dumps([dict(row) for row in rows])
    assert "pwd" not in blob
    assert provider.token not in blob
    assert provider.opened_on_host is False


async def test_unsupported_provider_keeps_the_command_route(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    app = _app(app_pool, tickets, vault, NoTerminalProvider())
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        assert (await client.get(path + "/options")).json()["terminal"] is False
        refused = await client.post(path + "/terminals", json={})
        assert refused.status_code == 409
        assert refused.json()["title"] == "This server's sandbox provider has no terminals."
        command = await client.post(path + "/commands", json={"command": "true"})
        assert command.status_code == 200


async def test_the_seventeenth_terminal_is_refused_and_a_raised_limit_opens(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = TerminalProvider()
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/terminals"
    app = _app(app_pool, tickets, vault, provider)
    async with _client(app, tickets, owner) as client:
        for _ in range(16):
            opened = await client.post(path, json={})
            assert opened.status_code == 201, opened.text
        refused = await client.post(path, json={})
        assert refused.status_code == 409
        assert refused.json()["title"] == (
            "This sandbox has 16 terminals open. Close one to open another."
        )
    reset_terminals()
    raised = Policy.resolve("self_hosted", {"MaxSandboxTerminalsPerSandbox": "32"})
    app = _app(app_pool, tickets, vault, provider, raised)
    async with _client(app, tickets, owner) as client:
        opened = await client.post(path, json={})
        assert opened.status_code == 201, opened.text


class HoldingTerminalProvider(TerminalProvider):
    """Holds every open until the test releases it, so concurrent starts overlap."""

    def __init__(self) -> None:
        super().__init__()
        self.hold = asyncio.Event()
        self.hold.set()
        self.entered = 0
        self.changed = asyncio.Event()

    async def open_terminal(
        self, handle: Handle, request: TerminalRequest
    ) -> AsyncIterator[TerminalEvent]:
        self.entered += 1
        self.changed.set()
        await self.hold.wait()
        async for event in super().open_terminal(handle, request):
            yield event


class HoldBeforeStartedProvider(TerminalProvider):
    """Creates the shell, then waits before the started event."""

    def __init__(self) -> None:
        super().__init__()
        self.hold = asyncio.Event()
        self.created = asyncio.Event()
        self.abandoned = asyncio.Event()

    async def open_terminal(
        self, handle: Handle, request: TerminalRequest
    ) -> AsyncIterator[TerminalEvent]:
        self._check(handle)
        terminal_id = secrets.token_hex(16)
        shell = _Shell(handle.provider_id, request.size, self.token)
        self.shells[terminal_id] = shell
        self.created.set()
        handed = False
        try:
            await self.hold.wait()
            yield TerminalEvent("started", terminal_id)
            handed = True
            while True:
                piece = await shell.output.get()
                if piece is None:
                    self.shells.pop(terminal_id, None)
                    yield TerminalEvent("exit", terminal_id, exit_code=shell.exit_code)
                    return
                yield TerminalEvent("data", terminal_id, piece)
        finally:
            if not handed:
                self.shells.pop(terminal_id, None)
                self.abandoned.set()


class FailingOpenProvider(TerminalProvider):
    def __init__(self) -> None:
        super().__init__()
        self.fail_open = True

    async def open_terminal(
        self, handle: Handle, request: TerminalRequest
    ) -> AsyncIterator[TerminalEvent]:
        if self.fail_open:
            raise SandboxProviderError("unavailable", SandboxFailure.UNAVAILABLE)
        async for event in super().open_terminal(handle, request):
            yield event


class BadStartProvider(TerminalProvider):
    async def open_terminal(
        self, handle: Handle, request: TerminalRequest
    ) -> AsyncIterator[TerminalEvent]:
        self._check(handle)
        terminal_id = secrets.token_hex(16)
        shell = _Shell(handle.provider_id, request.size, self.token)
        self.shells[terminal_id] = shell
        yield TerminalEvent("data", terminal_id, b"nope")
        while True:
            piece = await shell.output.get()
            if piece is None:
                self.shells.pop(terminal_id, None)
                yield TerminalEvent("exit", terminal_id, exit_code=shell.exit_code)
                return
            yield TerminalEvent("data", terminal_id, piece)


def _limit(value: str) -> Policy:
    return Policy.resolve("self_hosted", {"MaxSandboxTerminalsPerSandbox": value})


def _service(
    pool: DatabasePool,
    vault: Vault,
    provider: TerminalProvider,
    policy: Policy,
    space: UUID,
    user_id: UUID,
) -> SandboxTerminals:
    return SandboxTerminals(pool, vault, provider, policy, space, user_id)


async def _held_opens(provider: HoldingTerminalProvider, count: int) -> None:
    async with asyncio.timeout(5):
        while provider.entered < count:
            provider.changed.clear()
            if provider.entered >= count:
                return
            await provider.changed.wait()


async def test_concurrent_opens_cannot_pass_the_sandbox_limit(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = HoldingTerminalProvider()
    policy = _limit("2")
    app = _app(app_pool, tickets, vault, provider, policy)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/terminals"
    async with _client(app, tickets, owner) as client:
        created = await client.post(path, json={})
        assert created.status_code == 201, created.text
        closed = await client.delete(path + "/" + created.json()["terminalId"])
        assert closed.status_code == 204
        provider.entered = 0
        provider.hold.clear()
        first = asyncio.create_task(client.post(path, json={}))
        second = asyncio.create_task(client.post(path, json={}))
        third = asyncio.create_task(client.post(path, json={}))
        await _held_opens(provider, 2)
        finished, pending = await asyncio.wait(
            {first, second, third}, timeout=2, return_when=asyncio.FIRST_COMPLETED
        )
        assert finished, "a third concurrent open must be refused while two starts are pending"
        refused = finished.pop().result()
        assert refused.status_code == 409
        assert refused.json()["title"] == (
            "This sandbox has 2 terminals open. Close one to open another."
        )
        assert provider.entered == 2
        provider.hold.set()
        opened = await asyncio.gather(*pending)
        assert [response.status_code for response in opened] == [201, 201]
        listed = await client.get(path)
        assert listed.status_code == 200
        assert len(listed.json()) == 2
        assert len(provider.shells) == 2


async def test_a_cancelled_open_releases_its_slot_and_closes_the_shell(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
    provider = HoldBeforeStartedProvider()
    policy = _limit("1")
    service = _service(app_pool, vault, provider, policy, space, owner.user_id)
    opening = asyncio.create_task(service.open(bot, 80, 24))
    async with asyncio.timeout(5):
        await provider.created.wait()
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    async with asyncio.timeout(1):
        await provider.abandoned.wait()
    assert provider.shells == {}
    provider.hold.set()
    opened = await service.open(bot, 80, 24)
    assert opened["terminalId"] in provider.shells
    listed = await service.listed(bot)
    assert [row["terminalId"] for row in listed] == [opened["terminalId"]]


async def test_a_provider_failure_releases_the_pending_slot(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
    failing = FailingOpenProvider()
    policy = _limit("1")
    service = _service(app_pool, vault, failing, policy, space, owner.user_id)
    with pytest.raises(SandboxRefusal) as refused:
        await service.open(bot, 80, 24)
    assert refused.value.status == 409
    failing.fail_open = False
    opened = await service.open(bot, 80, 24)
    assert opened["terminalId"] in failing.shells


async def test_a_bad_start_closes_the_shell_and_releases_the_slot(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
    provider = BadStartProvider()
    policy = _limit("1")
    service = _service(app_pool, vault, provider, policy, space, owner.user_id)
    with pytest.raises(SandboxRefusal) as refused:
        await service.open(bot, 80, 24)
    assert refused.value.status == 409
    assert str(refused.value) == "The sandbox did not start a terminal."
    assert provider.shells == {}
    working = TerminalProvider()
    working.token = provider.token
    recovered = _service(app_pool, vault, working, policy, space, owner.user_id)
    opened = await recovered.open(bot, 80, 24)
    assert opened["terminalId"] in working.shells


async def test_an_exited_terminal_frees_the_slot(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
    provider = TerminalProvider()
    policy = _limit("1")
    service = _service(app_pool, vault, provider, policy, space, owner.user_id)
    first = await service.open(bot, 80, 24)
    _row, _handle, live = await service.attach(bot, first["terminalId"])
    assert live is not None
    exited = asyncio.Event()

    async def wait_for_exit() -> None:
        async for event in service.subscribe(live):
            if event.kind == "exit":
                exited.set()
                return

    waiting = asyncio.create_task(wait_for_exit())
    await service.write(live, b"exit\n")
    async with asyncio.timeout(5):
        await exited.wait()
    await waiting
    assert live.closed
    assert first["terminalId"] not in provider.shells
    second = await service.open(bot, 80, 24)
    assert second["terminalId"] != first["terminalId"]
    listed = await service.listed(bot)
    assert [row["terminalId"] for row in listed] == [second["terminalId"]]


async def test_cross_origin_cookie_upgrade_is_refused(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = TerminalProvider()
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        opened = await client.post(path + "/terminals", json={})
        terminal_id = opened.json()["terminalId"]
    token = tickets.issue("session", owner)
    sent = await _upgrade(
        app,
        f"{path}/terminals/{terminal_id}/stream",
        [
            (b"host", b"localhost"),
            (b"cookie", f"__Host-Drover.Session={token}".encode()),
            (b"origin", b"https://evil.example"),
        ],
    )
    assert sent[0]["type"] == "websocket.close"
    assert sent[0]["code"] in {403, 4403, 1008}
    assert provider.shells[terminal_id].buffer == b""


async def test_unauthenticated_upgrade_is_refused(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = TerminalProvider()
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        opened = await client.post(path + "/terminals", json={})
        terminal_id = opened.json()["terminalId"]
    sent = await _upgrade(
        app,
        f"{path}/terminals/{terminal_id}/stream",
        [(b"host", b"localhost")],
    )
    assert sent[0]["type"] == "websocket.close"


async def _exchange(
    app: FastAPI,
    tickets: Tickets,
    owner: Identity,
    space: UUID,
    bot: UUID,
    terminal_id: str,
) -> None:
    token = tickets.issue("access", owner)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/terminals/{terminal_id}/stream"
    incoming: asyncio.Queue[Message] = asyncio.Queue()
    sent: list[Message] = []
    incoming.put_nowait({"type": "websocket.connect"})

    async def receive() -> Message:
        return await incoming.get()

    scope: Scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "scheme": "wss",
        "headers": [
            (b"host", b"localhost"),
            (b"authorization", f"Bearer {token}".encode()),
        ],
        "subprotocols": [],
        "client": ("127.0.0.1", 123),
        "server": ("localhost", 443),
    }
    changed = asyncio.Event()

    async def send_and_signal(message: Message) -> None:
        sent.append(message)
        changed.set()

    task = asyncio.create_task(app(scope, receive, send_and_signal))
    try:
        await _until(changed, lambda: any(item["type"] == "websocket.accept" for item in sent))
        incoming.put_nowait({"type": "websocket.receive", "bytes": b"cd /tmp\n"})
        incoming.put_nowait({"type": "websocket.receive", "bytes": b"pwd\n"})
        incoming.put_nowait({"type": "websocket.receive", "bytes": b"print-token\n"})
        incoming.put_nowait(
            {
                "type": "websocket.receive",
                "text": json.dumps({"type": "resize", "columns": 100, "rows": 40}),
            }
        )
        incoming.put_nowait({"type": "websocket.receive", "bytes": b"stty size\n"})
        await _until(changed, lambda: b"/tmp" in _output(sent) and b"40 100" in _output(sent))
        shown = _output(sent)
        assert b"/tmp" in shown
        assert b"[secret]" in shown
    finally:
        incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(task, timeout=5)


async def _upgrade(app: FastAPI, path: str, headers: list[tuple[bytes, bytes]]) -> list[Message]:
    incoming: asyncio.Queue[Message] = asyncio.Queue()
    sent: list[Message] = []
    incoming.put_nowait({"type": "websocket.connect"})

    async def receive() -> Message:
        return await incoming.get()

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "scheme": "wss",
        "headers": headers,
        "subprotocols": [],
        "client": ("127.0.0.1", 123),
        "server": ("localhost", 443),
    }
    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    return sent


def _output(sent: list[Message]) -> bytes:
    pieces = []
    for item in sent:
        if item["type"] == "websocket.send" and item.get("bytes"):
            pieces.append(item["bytes"])
    return b"".join(pieces)


async def _until(changed: asyncio.Event, predicate: Any) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            changed.clear()
            if predicate():
                return
            await changed.wait()


async def _reading(events: AsyncIterator[TerminalEvent], listening: asyncio.Event) -> bytes:
    read = b""
    async for event in events:
        if event.kind == "ready":
            listening.set()
        read += event.data if event.kind == "data" else b""
        if event.kind == "exit" or read.endswith(b"mark"):
            break
    return read


async def test_a_reader_that_falls_behind_is_let_go_and_the_terminal_carries_on(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = TerminalProvider()
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/terminals"
    async with _client(app, tickets, owner) as client:
        opened = await client.post(path, json={"columns": 80, "rows": 24})
        assert opened.status_code == 201, opened.text
        [live] = _LIVE.values()
        [shell] = provider.shells.values()
        terminals = SandboxTerminals(app_pool, vault, provider, DEFAULT, space, owner.user_id)
        slow = terminals.subscribe(live)
        while (await anext(slow)).kind != "ready":
            pass
        listening = asyncio.Event()
        quick = asyncio.create_task(_reading(terminals.subscribe(live), listening))
        await asyncio.wait_for(listening.wait(), 10)
        # All at once, as output arrives that piled up while the terminal waited for the database.
        lines = [f"line {number}\n".encode() for number in range(_QUEUE + 1)]
        for piece in (*lines, b"mark"):
            shell.output.put_nowait(piece)
        async with asyncio.timeout(10):
            assert (await quick).endswith(b"".join(lines) + b"mark")
            behind = [event async for event in slow]
        assert [event.data for event in behind] == lines[1:_QUEUE]
        assert len((await client.get(path)).json()) == 1


async def test_output_that_arrives_all_at_once_reaches_a_reader_whole_when_the_shell_exits(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _, _, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    vault = Vault([secrets.token_bytes(32)])
    provider = TerminalProvider()
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/terminals"
    async with _client(app, tickets, owner) as client:
        opened = await client.post(path, json={"columns": 80, "rows": 24})
        assert opened.status_code == 201, opened.text
        [live] = _LIVE.values()
        [shell] = provider.shells.values()
        terminals = SandboxTerminals(app_pool, vault, provider, DEFAULT, space, owner.user_id)
        listening = asyncio.Event()
        reader = asyncio.create_task(_reading(terminals.subscribe(live), listening))
        await asyncio.wait_for(listening.wait(), 10)
        # With the exit, exactly as many events as a reader's queue holds.
        lines = [f"line {number}\n".encode() for number in range(_QUEUE - 1)]
        for piece in (*lines, None):
            shell.output.put_nowait(piece)
        async with asyncio.timeout(10):
            assert (await reader).endswith(b"".join(lines))


class _Stream:
    """A terminal's WebSocket as the app sees it, with output that can be held back."""

    def __init__(self, app: FastAPI, path: str, token: str) -> None:
        self.incoming: asyncio.Queue[Message] = asyncio.Queue()
        self.sent: list[Message] = []
        self.flowing = asyncio.Event()
        self.flowing.set()
        self._changed = asyncio.Event()
        self.incoming.put_nowait({"type": "websocket.connect"})
        scope: Scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "scheme": "wss",
            "headers": [(b"host", b"localhost"), (b"authorization", f"Bearer {token}".encode())],
            "subprotocols": [],
            "client": ("127.0.0.1", 123),
            "server": ("localhost", 443),
        }
        self.task = asyncio.create_task(app(scope, self.incoming.get, self._send))

    async def _send(self, message: Message) -> None:
        if message.get("bytes"):
            await self.flowing.wait()
        self.sent.append(message)
        self._changed.set()

    def type_in(self, data: bytes) -> None:
        self.incoming.put_nowait({"type": "websocket.receive", "bytes": data})

    async def ready(self) -> None:
        await _until(self._changed, lambda: any("text" in item for item in self.sent))

    async def closed_with(self) -> list[int]:
        """The close codes sent by the time the server has finished with the socket."""
        await asyncio.wait_for(self.task, timeout=10)
        return [item["code"] for item in self.sent if item["type"] == "websocket.close"]

    def messages(self) -> list[str]:
        return [json.loads(item["text"])["type"] for item in self.sent if item.get("text")]


@dataclass
class _Opened:
    stream: _Stream
    provider: TerminalProvider
    shell: _Shell


async def _opened(database: asyncpg.Connection[Any], pool: DatabasePool) -> _Opened:
    owner, _member, _outsider, space, bot = await _seed(database, pool)
    tickets = Tickets([Fernet.generate_key()])
    provider = TerminalProvider()
    app = _app(pool, tickets, Vault([secrets.token_bytes(32)]), provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/terminals"
    async with _client(app, tickets, owner) as client:
        opened = await client.post(path, json={})
    terminal_id = opened.json()["terminalId"]
    stream = _Stream(app, f"{path}/{terminal_id}/stream", tickets.issue("access", owner))
    await stream.ready()
    return _Opened(stream, provider, provider.shells[terminal_id])


def _fail_writes(
    provider: TerminalProvider, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def write_terminal(*_: object) -> None:
        raise error

    monkeypatch.setattr(provider, "write_terminal", write_terminal)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (SandboxProviderError("down", SandboxFailure.UNAVAILABLE), 1008),
        (SandboxProviderError("gone", SandboxFailure.NOT_FOUND), 4410),
        (SandboxProviderError("other", SandboxFailure.HANDLE_MISMATCH), 4403),
        (RuntimeError("unexpected"), 1011),
    ],
)
async def test_a_write_that_fails_closes_the_socket_with_a_code(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    code: int,
) -> None:
    opened = await _opened(database, app_pool)
    _fail_writes(opened.provider, monkeypatch, error)

    opened.stream.type_in(b"ls\n")

    assert await opened.stream.closed_with() == [code]


async def test_a_size_no_terminal_has_closes_the_socket_with_a_code(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    opened = await _opened(database, app_pool)
    resize = json.dumps({"type": "resize", "columns": 1, "rows": 1})

    opened.stream.incoming.put_nowait({"type": "websocket.receive", "text": resize})

    assert await opened.stream.closed_with() == [1003]


async def _flood(opened: _Opened) -> None:
    """More output than the socket, held back, has room to queue."""
    opened.stream.flowing.clear()
    for _ in range(_QUEUE * 2):
        opened.shell.output.put_nowait(b"line\n")
    async with asyncio.timeout(10):
        while not opened.shell.output.empty():  # noqa: ASYNC110 - the queue has no empty event.
            await asyncio.sleep(0.01)


async def test_a_socket_that_falls_behind_is_closed_with_a_code(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    opened = await _opened(database, app_pool)
    await _flood(opened)

    opened.stream.flowing.set()

    assert await opened.stream.closed_with() == [1013]
    [live] = _LIVE.values()
    assert not live.closed


async def test_a_shell_that_ended_while_the_socket_was_behind_still_says_so(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    opened = await _opened(database, app_pool)
    await _flood(opened)
    opened.shell.output.put_nowait(None)
    async with asyncio.timeout(10):
        while _LIVE:  # noqa: ASYNC110 - the session table has no event.
            await asyncio.sleep(0.01)

    # Keys typed after the end do not take the ending away from the reader of the output.
    opened.stream.type_in(b"ls\n")
    await asyncio.sleep(0.1)
    opened.stream.flowing.set()

    assert await opened.stream.closed_with() == [1000]
    assert opened.stream.messages() == ["ready", "exit"]


async def test_a_provider_failure_while_attaching_closes_the_socket_with_a_code(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    tickets = Tickets([Fernet.generate_key()])
    provider = TerminalProvider()
    app = _app(app_pool, tickets, Vault([secrets.token_bytes(32)]), provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/terminals"
    async with _client(app, tickets, owner) as client:
        terminal_id = (await client.post(path, json={})).json()["terminalId"]
    reset_terminals()

    async def list_terminals(*_: object) -> list[str]:
        raise SandboxProviderError("down", SandboxFailure.UNAVAILABLE)

    monkeypatch.setattr(provider, "list_terminals", list_terminals)
    stream = _Stream(app, f"{path}/{terminal_id}/stream", tickets.issue("access", owner))

    assert await stream.closed_with() == [4410]


async def test_reading_a_terminal_that_has_ended_gives_what_it_said_and_returns(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    owner, _member, _outsider, space, bot = await _seed(database, app_pool)
    vault = Vault([secrets.token_bytes(32)])
    provider = TerminalProvider()
    service = _service(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    terminal_id = (await service.open(bot, 80, 24))["terminalId"]
    _row, _handle, live = await service.attach(bot, terminal_id)
    assert live is not None
    await service.write(live, b"exit\n")
    async with asyncio.timeout(5):
        while _LIVE:  # noqa: ASYNC110 - the session table has no event.
            await asyncio.sleep(0.01)

    async with asyncio.timeout(5):
        kinds = [event.kind async for event in service.subscribe(live)]

    assert kinds == ["data", "ready"]
