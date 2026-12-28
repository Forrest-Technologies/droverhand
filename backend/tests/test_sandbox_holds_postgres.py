"""Held mouse buttons against SandboxPointerHolds.cs and SandboxControlService.cs.

Every provider here is the synthetic one: no desktop is touched.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Mapping
from dataclasses import replace
from typing import Any, cast
from uuid import UUID, uuid4

import asyncpg
import pytest
from cryptography.fernet import Fernet
from test_sandboxes_postgres import SyntheticProvider, _app, _client, _seed

from drover.accounts.credentials import Identity, Tickets
from drover.data import DatabasePool
from drover.policy import DEFAULT
from drover.sandboxes.contracts import SandboxInput
from drover.sandboxes.holds import Outcome, PointerHolds, PointerOwner, Press
from drover.sandboxes.protocol import (
    Button,
    Command,
    Handle,
    HeldButtonsError,
    LetGo,
    Output,
    Picture,
    SandboxGoneError,
    SandboxInfo,
)
from drover.sandboxes.runtime import (
    _NO_SESSION,
    HeldForBot,
    SandboxRefusal,
    SandboxRuntime,
    _release_press,
    sandbox_lock,
)
from drover.vault import Vault

_TAKEN = "Another person is holding that mouse button on this screen."
_ADMINS = "Owners and admins of this space use its bots' sandboxes."
_NOT_PAUSED = (
    "A mouse button on this screen could not be let go of, so it was not paused. "
    "Try again or rebuild it."
)
_NOT_RESTARTED = (
    "A mouse button on this screen could not be let go of, so nothing was stopped. "
    "Try again or rebuild it."
)
# What a release sends for a press the server records: a lift, whatever the sandbox says.
_FORCED = {"kind": "up", "button": "left"}
# And for one a bot's call let go of since: a lift only if the sandbox still records it.
_LIFT = {"kind": "up", "button": "left", "recorded": True}


class RecordingProvider(SyntheticProvider):
    """Keeps the order of power controls and inputs, and can refuse to let go."""

    def __init__(self) -> None:
        super().__init__()
        self.log: list[str] = []
        self.fail_lift = False
        self.fail_down = False

    async def pause(self, handle: Handle) -> None:
        self.log.append("pause")
        await super().pause(handle)

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        self.log.append("resume")
        return await super().resume(handle, idle_seconds)

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        self.log.append("restart")
        return await super().restart(handle, idle_seconds)

    async def destroy(self, handle: Handle) -> None:
        self.log.append("destroy")
        await super().destroy(handle)

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo | None:
        kind = str(action["kind"])
        if (kind == "up" and self.fail_lift) or (kind == "down" and self.fail_down):
            self.log.append(kind + "!")
            raise OSError("Synthetic desktop failure")
        self.log.append(kind)
        return await super().input(handle, action)


@pytest.fixture(autouse=True)
async def clean_holds() -> AsyncIterator[None]:
    from drover.sandboxes.holds import HOLDS

    # The registry is the process's own: an app that stopped earlier in this run closed it.
    await HOLDS.reset()
    yield
    await HOLDS.reset()


async def _second_session(database: asyncpg.Connection[Any], identity: Identity) -> Identity:
    session = uuid4()
    await database.execute(
        "INSERT INTO user_sessions(id,user_id,created_at,last_seen_at) VALUES($1,$2,now(),now())",
        session,
        identity.user_id,
    )
    return Identity(identity.user_id, session, identity.stamp)


async def _started(
    database: asyncpg.Connection[Any], pool: DatabasePool, provider: SyntheticProvider
) -> tuple[Identity, Identity, UUID, UUID, Vault, UUID]:
    owner, member, space, bot = await _seed(database, pool)
    vault = Vault([os.urandom(32)])
    await SandboxRuntime(pool, vault, provider, DEFAULT, space, owner.user_id).run(bot, "true")
    sandbox = await database.fetchval(
        "SELECT id FROM sandboxes WHERE owner_bot_id=$1 AND state='running'", bot
    )
    return owner, member, space, bot, vault, sandbox


async def test_a_held_button_belongs_to_the_session_that_pressed_it(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = RecordingProvider()
    owner, _, space, bot, vault, _ = await _started(database, app_pool, provider)
    other = await _second_session(database, owner)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/input"
    down = {"kind": "down", "x": 4, "y": 5}
    async with _client(app, tickets, owner) as first, _client(app, tickets, other) as second:
        assert (await first.post(path, json=down)).status_code == 204
        taken = await second.post(path, json=down)
        assert taken.status_code == 409 and taken.json()["title"] == _TAKEN
        assert provider.log == ["down"]
        # Another button is free, the pressing session may press again, and anyone lets go.
        assert (await second.post(path, json=down | {"button": "right"})).status_code == 204
        assert (await first.post(path, json=down)).status_code == 204
        assert (await second.post(path, json={"kind": "up"})).status_code == 204
        assert (await second.post(path, json=down)).status_code == 204
        blocked = await first.post(path, json=down)
        assert blocked.status_code == 409 and blocked.json()["title"] == _TAKEN
    assert provider.log == ["down", "down", "down", "up", "down"]


async def test_only_the_pressing_session_keeps_its_button_by_moving(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = RecordingProvider()
    owner, _, space, bot, vault, _ = await _started(database, app_pool, provider)
    other = await _second_session(database, owner)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/input"
    move = {"kind": "move", "x": 6, "y": 7}
    async with _client(app, tickets, owner) as first, _client(app, tickets, other) as second:
        assert (await first.post(path, json={"kind": "down", "x": 4, "y": 5})).status_code == 204
        assert (await second.post(path, json=move)).status_code == 204
        assert (await first.post(path, json=move)).status_code == 204
    # The provider is told which buttons a move keeps, so its own fallback timer follows.
    assert provider.inputs[1] == {"kind": "move", "x": 6, "y": 7, "twice": False}
    assert provider.inputs[2] == {
        "kind": "move",
        "x": 6,
        "y": 7,
        "twice": False,
        "held": ["left"],
    }


@pytest.mark.parametrize("lost", ["demoted", "removed"])
async def test_losing_the_role_lets_go_at_the_next_input(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, lost: str
) -> None:
    provider = RecordingProvider()
    _, admin, space, bot, vault, _ = await _started(database, app_pool, provider)
    await database.execute(
        "UPDATE memberships SET role='admin' WHERE user_id=$1 AND space_id=$2",
        admin.user_id,
        space,
    )
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/input"
    async with _client(app, tickets, admin) as client:
        assert (await client.post(path, json={"kind": "down", "x": 4, "y": 5})).status_code == 204
        if lost == "demoted":
            await database.execute(
                "UPDATE memberships SET role='member' WHERE user_id=$1 AND space_id=$2",
                admin.user_id,
                space,
            )
        else:
            await database.execute(
                "DELETE FROM memberships WHERE user_id=$1 AND space_id=$2", admin.user_id, space
            )
        refused = await client.post(path, json={"kind": "move", "x": 6, "y": 7})
        if lost == "demoted":
            # The role check ahead of the route answers as the reference server's does.
            assert refused.status_code == 403 and refused.json()["title"] == "Forbidden"
        else:
            assert refused.status_code == 404 and refused.content == b""
    assert provider.log == ["down", "up"]
    assert provider.inputs[-1] == _FORCED


@pytest.mark.parametrize("lost", ["demoted", "removed"])
async def test_losing_the_role_while_an_input_waits_lets_go_under_the_gate(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, lost: str
) -> None:
    provider = RecordingProvider()
    _, admin, space, bot, vault, _ = await _started(database, app_pool, provider)
    await database.execute(
        "UPDATE memberships SET role='admin' WHERE user_id=$1 AND space_id=$2",
        admin.user_id,
        space,
    )
    checked, release = asyncio.Event(), asyncio.Event()

    class DelayedRuntime(SandboxRuntime):
        async def _acquire(
            self, bot_id: UUID, *, create: bool, wake: bool = False, end_action: str | None = None
        ) -> tuple[asyncpg.Record | None, Handle | None]:
            acquired = await super()._acquire(
                bot_id, create=create, wake=wake, end_action=end_action
            )
            checked.set()
            await release.wait()
            return acquired

    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, admin.user_id)
    waiting = DelayedRuntime(app_pool, vault, provider, DEFAULT, space, admin.user_id)
    await runtime.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    async with asyncio.timeout(10):
        pending = asyncio.create_task(
            waiting.input(bot, SandboxInput(kind="click", x=2, y=4), operator=True)
        )
        await checked.wait()
        if lost == "demoted":
            await database.execute(
                "UPDATE memberships SET role='member' WHERE user_id=$1 AND space_id=$2",
                admin.user_id,
                space,
            )
        else:
            await database.execute(
                "DELETE FROM memberships WHERE user_id=$1 AND space_id=$2", admin.user_id, space
            )
        release.set()
        with pytest.raises(SandboxRefusal) as refused:
            await pending
    assert (refused.value.status, str(refused.value)) == (
        (403, _ADMINS) if lost == "demoted" else (404, "This bot is not here.")
    )
    assert provider.log == ["down", "up"]
    assert provider.inputs[-1] == _FORCED


@pytest.mark.parametrize(
    ("operation", "sentence"), [("pause", _NOT_PAUSED), ("restart", _NOT_RESTARTED)]
)
async def test_pause_and_restart_let_go_first_and_refuse_when_they_cannot(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, operation: str, sentence: str
) -> None:
    provider = RecordingProvider()
    owner, _, space, bot, vault, _ = await _started(database, app_pool, provider)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        down = await client.post(path + "/input", json={"kind": "down", "x": 4, "y": 5})
        assert down.status_code == 204
        provider.fail_lift = True
        refused = await client.post(f"{path}/{operation}")
        assert refused.status_code == 409 and refused.json()["title"] == sentence
        assert provider.log == ["down", "up!"]
        assert (await client.get(path)).json()["state"] == "running"
        provider.fail_lift = False
        done = await client.post(f"{path}/{operation}")
        assert done.status_code == 200
        assert done.json()["state"] == ("paused" if operation == "pause" else "running")
        assert provider.log == ["down", "up!", "up", operation]
        assert provider.inputs[-1] == _FORCED
        # Nothing is held any more, so the next control lets go of nothing.
        assert (await client.post(f"{path}/{operation}")).status_code == 200
        assert provider.log[4:] == [operation]


async def test_resume_lets_go_of_what_a_pause_kept(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = RecordingProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        down = await client.post(path + "/input", json={"kind": "down", "x": 4, "y": 5})
        assert down.status_code == 204
        # The provider paused the sandbox by itself, as the sweep records it, with the button down.
        await database.execute(
            "UPDATE sandboxes SET state='paused',expires_at=NULL WHERE id=$1", sandbox
        )
        resumed = await client.post(path + "/resume")
        assert resumed.status_code == 200 and resumed.json()["state"] == "running"
    assert provider.log == ["down", "resume", "up"]
    assert provider.inputs[-1] == _FORCED


@pytest.mark.parametrize("operation", ["turn-off", "rebuild"])
async def test_destroying_the_display_forgets_what_was_held(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, operation: str
) -> None:
    from drover.sandboxes.holds import HOLDS

    provider = RecordingProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        down = await client.post(path + "/input", json={"kind": "down", "x": 4, "y": 5})
        assert down.status_code == 204
        assert HOLDS.is_held_on(space, sandbox)
        # A display that is about to go is still asked to let go, and its failure refuses nothing.
        provider.fail_lift = True
        assert (await client.post(f"{path}/{operation}")).status_code == 200
    assert provider.log == ["down", "up!", "destroy"]
    assert not HOLDS.is_held_on(space, sandbox)


async def test_a_press_that_fails_is_let_go_of_before_it_answers(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from drover.sandboxes.holds import HOLDS

    provider = RecordingProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/input"
    async with _client(app, tickets, owner) as client:
        provider.fail_down = True
        failed = await client.post(path, json={"kind": "down", "x": 4, "y": 5})
        assert failed.status_code == 409
    assert provider.log == ["down!", "up"]
    assert not HOLDS.is_held_on(space, sandbox)


async def test_a_bot_call_lets_go_of_a_persons_button_first(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = RecordingProvider()
    owner, _, space, bot, vault, _ = await _started(database, app_pool, provider)
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await runtime.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    provider.fail_lift = True
    with pytest.raises(SandboxRefusal, match="a person pressed"):
        await runtime.input(bot, SandboxInput(kind="click", x=2, y=4))
    assert provider.log == ["down", "up!"]
    provider.fail_lift = False
    await runtime.input(bot, SandboxInput(kind="click", x=2, y=4))
    assert provider.log == ["down", "up!", "up", "click"]


async def test_the_server_lets_go_of_everything_as_it_stops(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from drover.sandboxes.holds import HOLDS

    provider = RecordingProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/input"
    down = {"kind": "down", "x": 4, "y": 5}
    async with app.router.lifespan_context(app), _client(app, tickets, owner) as client:
        assert (await client.post(path, json=down)).status_code == 204
        assert HOLDS.is_held_on(space, sandbox)
    assert provider.log == ["down", "up"] and not HOLDS.is_held_on(space, sandbox)
    async with _client(app, tickets, owner) as client:
        stopped = await client.post(path, json=down)
        assert stopped.status_code == 409
        assert stopped.json()["title"] == (
            "This server is stopping, so nothing was pressed. Try again soon."
        )
    assert provider.log == ["down", "up"]


class WaitingRuntime(SandboxRuntime):
    """Stops after it has looked for the sandbox and before it waits for the gate."""

    def __init__(self, *arguments: Any) -> None:
        super().__init__(*arguments)
        self.looked, self.go = asyncio.Event(), asyncio.Event()

    async def _acquire(
        self, bot_id: UUID, *, create: bool, wake: bool = False, end_action: str | None = None
    ) -> tuple[asyncpg.Record | None, Handle | None]:
        acquired = await super()._acquire(bot_id, create=create, wake=wake, end_action=end_action)
        self.looked.set()
        await self.go.wait()
        return acquired


@pytest.mark.parametrize("operation", ["pause", "resume", "restart", "turn_off"])
@pytest.mark.parametrize("lost", ["demoted", "removed"])
async def test_a_power_control_reads_the_role_again_before_it_lets_go_of_anything(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, operation: str, lost: str
) -> None:
    from drover.sandboxes.holds import HOLDS

    provider = RecordingProvider()
    owner, admin, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    await database.execute(
        "UPDATE memberships SET role='admin' WHERE user_id=$1 AND space_id=$2",
        admin.user_id,
        space,
    )
    holder = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await holder.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    waiting = WaitingRuntime(app_pool, vault, provider, DEFAULT, space, admin.user_id)
    async with asyncio.timeout(10):
        pending = asyncio.create_task(getattr(waiting, operation)(bot))
        await waiting.looked.wait()
        if lost == "demoted":
            await database.execute(
                "UPDATE memberships SET role='member' WHERE user_id=$1 AND space_id=$2",
                admin.user_id,
                space,
            )
        else:
            await database.execute(
                "DELETE FROM memberships WHERE user_id=$1 AND space_id=$2", admin.user_id, space
            )
        waiting.go.set()
        with pytest.raises(SandboxRefusal) as refused:
            await pending
    assert (refused.value.status, str(refused.value)) == (
        (403, _ADMINS) if lost == "demoted" else (404, "This bot is not here.")
    )
    # A control refused at the gate changes nothing: the other person's button stays with its
    # record, whose deadlines still let go of it.
    assert provider.log == ["down"]
    assert HOLDS.is_held_on(space, sandbox)
    assert await database.fetchval("SELECT state FROM sandboxes WHERE id=$1", sandbox) == "running"


@pytest.mark.parametrize("operation", ["pause", "resume", "restart", "turn_off"])
async def test_a_power_control_does_nothing_to_a_sandbox_replaced_while_it_waited(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, operation: str
) -> None:
    provider = RecordingProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    waiting = WaitingRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    async with asyncio.timeout(10):
        pending = asyncio.create_task(getattr(waiting, operation)(bot))
        await waiting.looked.wait()
        await SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id).turn_off(bot)
        waiting.go.set()
        with pytest.raises(SandboxRefusal) as refused:
            await pending
    assert (refused.value.status, str(refused.value)) == (
        409,
        "The bot's sandbox changed while this was under way, so nothing was done. Try again.",
    )
    assert provider.log == ["destroy"]
    assert (
        await database.fetchval("SELECT state FROM sandboxes WHERE id=$1", sandbox) == "destroyed"
    )


@pytest.mark.parametrize("lost", ["demoted", "removed"])
async def test_losing_the_role_while_the_sandbox_wakes_sends_nothing(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, lost: str
) -> None:
    waking, wake = asyncio.Event(), asyncio.Event()

    class SlowWake(RecordingProvider):
        async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
            waking.set()
            await wake.wait()
            return await super().resume(handle, idle_seconds)

    provider = SlowWake()
    _, admin, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    await database.execute(
        "UPDATE memberships SET role='admin' WHERE user_id=$1 AND space_id=$2",
        admin.user_id,
        space,
    )
    await database.execute(
        "UPDATE sandboxes SET state='paused',expires_at=NULL WHERE id=$1", sandbox
    )
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, admin.user_id)
    async with asyncio.timeout(10):
        pending = asyncio.create_task(
            runtime.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
        )
        await waking.wait()
        if lost == "demoted":
            await database.execute(
                "UPDATE memberships SET role='member' WHERE user_id=$1 AND space_id=$2",
                admin.user_id,
                space,
            )
        else:
            await database.execute(
                "DELETE FROM memberships WHERE user_id=$1 AND space_id=$2", admin.user_id, space
            )
        wake.set()
        with pytest.raises(SandboxRefusal) as refused:
            await pending
    assert (refused.value.status, str(refused.value)) == (
        (403, _ADMINS) if lost == "demoted" else (404, "This bot is not here.")
    )
    assert provider.log == ["resume"]


async def test_a_press_under_way_as_the_server_stops_is_let_go_of_when_it_ends(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from drover.sandboxes import holds as rules
    from drover.sandboxes.holds import HOLDS

    pressing, press = asyncio.Event(), asyncio.Event()

    class SlowPress(RecordingProvider):
        async def input(self, handle: Handle, action: Mapping[str, object]) -> None:
            if action["kind"] == "down":
                pressing.set()
                await press.wait()
            await super().input(handle, action)

    provider = SlowPress()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    runtime = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    monkeypatch.setattr(rules, "LIMIT", 0.2)
    async with asyncio.timeout(10):
        pending = asyncio.create_task(
            runtime.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
        )
        await pressing.wait()
        # The stop cannot take the busy screen's gate within its bound.
        await HOLDS.stop()
        assert HOLDS.is_held_on(space, sandbox) and provider.log == []
        press.set()
        await pending
    assert provider.log == ["down", "up"]
    assert not HOLDS.is_held_on(space, sandbox)


_HELD_FOR_BOT = (
    "A mouse button a person pressed on this sandbox's screen could not be let go of, "
    "so nothing was done. Try again in a moment; an owner or admin can let go of it or "
    "rebuild the sandbox from the bot's sandbox page."
)


class GuestProvider(RecordingProvider):
    """A sandbox that keeps its own record of the buttons that are down (``down``), which
    every process reaches. A call made for a bot lets go of them inside that same call, as
    the Docker adapter's command wrapper does, so ``calls`` counts provider round trips."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0
        self.acted_while_down: list[str] = []
        self.let_go_for_bot = 0

    def _enter(self, handle: Handle, what: str) -> LetGo:
        """What a bot's call let go of, as the call reports it."""
        self.calls += 1
        let_go: LetGo = ()
        if handle.for_bot and self.down:
            if self.fail_lift:
                raise HeldButtonsError
            let_go = tuple(cast("Button", button) for button in sorted(self.down))
            self.down.clear()
            self.let_go_for_bot += 1
        if self.down and what not in {"down", "up", "move", "release_held"}:
            self.acted_while_down.append(what)
        return let_go

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        let_go = self._enter(handle, "run")
        if let_go:
            yield Output("let_go", buttons=let_go)
        async for output in super().run(handle, command):
            yield output

    async def screen(self, handle: Handle) -> Picture:
        let_go = self._enter(handle, "screen")
        return replace(await super().screen(handle), let_go=let_go)

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo | None:
        let_go = self._enter(handle, str(action["kind"]))
        lifted = await super().input(handle, action)
        return (*let_go, *(lifted or ())) or None


async def _bot_call(worker: SandboxRuntime, bot: UUID, call: str) -> None:
    if call == "input":
        await worker.input(bot, SandboxInput(kind="click", x=2, y=4))
    elif call == "screen":
        await worker.screen(bot, wake=True)
    else:
        await worker.execute(bot, Command("/bin/true", (), 5))


def _worker(
    pool: DatabasePool, vault: Vault, provider: SyntheticProvider, space: UUID, user: UUID
) -> SandboxRuntime:
    """A run's runtime as the worker process has it: its own registry, which noted nothing."""
    return SandboxRuntime(
        pool, vault, provider, DEFAULT, space, user, PointerHolds(), of_a_run=True
    )


@pytest.mark.parametrize("call", ["input", "screen", "command"])
async def test_a_bot_in_another_process_never_acts_with_a_persons_button_down(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, call: str
) -> None:
    from drover.sandboxes.holds import HOLDS

    provider = GuestProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    worker = _worker(app_pool, vault, provider, space, owner.user_id)
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    assert provider.down == {"left"} and HOLDS.is_held_on(space, sandbox)
    before = provider.calls
    await _bot_call(worker, bot, call)
    assert provider.acted_while_down == [] and not provider.down
    # Letting go rode on the bot's own call: one provider round trip, as with nothing held.
    assert provider.calls - before == 1 and provider.let_go_for_bot == 1
    await _bot_call(worker, bot, call)
    assert provider.calls - before == 2 and provider.let_go_for_bot == 1
    # No audit row is written for the forced release, as on the reference server.
    actions = await database.fetch(
        "SELECT action FROM audit_log WHERE space_id=$1 ORDER BY id", space
    )
    assert not any("release" in row["action"] for row in actions)


@pytest.mark.parametrize("call", ["input", "screen", "command"])
async def test_a_bot_is_refused_when_a_persons_button_cannot_be_let_go_of(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, call: str
) -> None:
    provider = GuestProvider()
    owner, _, space, bot, vault, _ = await _started(database, app_pool, provider)
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    worker = _worker(app_pool, vault, provider, space, owner.user_id)
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    audited = await database.fetchval("SELECT count(*) FROM audit_log WHERE space_id=$1", space)
    provider.fail_lift = True
    inputs, commands = len(provider.inputs), len(provider.commands)
    with pytest.raises(HeldForBot) as refused:
        await _bot_call(worker, bot, call)
    assert (refused.value.status, str(refused.value)) == (409, _HELD_FOR_BOT)
    # Nothing was done, and nothing was recorded as done.
    assert provider.acted_while_down == [] and provider.down == {"left"}
    assert (len(provider.inputs), len(provider.commands)) == (inputs, commands)
    assert audited == await database.fetchval(
        "SELECT count(*) FROM audit_log WHERE space_id=$1", space
    )


async def test_a_persons_own_use_is_not_held_up_by_their_button(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = GuestProvider()
    owner, _, space, bot, vault, _ = await _started(database, app_pool, provider)
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    # The terminal and the screen a person looks at are not a run's work: the button stays.
    await person.run(bot, "true")
    await person.screen(bot, wake=True)
    assert provider.down == {"left"} and provider.let_go_for_bot == 0


async def test_after_a_bot_took_the_screen_the_persons_inputs_answer_as_before(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from drover.sandboxes.holds import HOLDS

    provider = GuestProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    other = await _second_session(database, owner)
    worker = _worker(app_pool, vault, provider, space, owner.user_id)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox/input"
    down = {"kind": "down", "x": 4, "y": 5}
    async with _client(app, tickets, owner) as first, _client(app, tickets, other) as second:
        assert (await first.post(path, json=down)).status_code == 204
        # While the button is really down, another session is refused it, having asked.
        taken = await second.post(path, json=down)
        assert taken.status_code == 409 and taken.json()["title"] == _TAKEN
        await worker.input(bot, SandboxInput(kind="click", x=2, y=4))
        assert not provider.down and HOLDS.is_held_on(space, sandbox)
        # The reference server forgot the press when the bot took the screen, so the pressing
        # session's next move and lift are a plain 204 with no body. So are they here.
        moved = await first.post(path, json={"kind": "move", "x": 6, "y": 7})
        assert (moved.status_code, moved.content) == (204, b"")
        # Another session is no longer told the button is taken: the server recorded that the
        # bot's call let go of it, and the sandbox is not asked.
        assert (await second.post(path, json=down)).status_code == 204
        assert provider.down == {"left"}
        assert HOLDS.held_by(space, sandbox, PointerOwner(other.user_id, other.session_id)) == (
            "left",
        )
        lifted = await first.post(path, json={"kind": "up"})
        assert (lifted.status_code, lifted.content) == (204, b"")
    assert not HOLDS.is_held_on(space, sandbox) and not provider.down


async def test_a_press_a_bot_let_go_of_leaves_this_process_at_its_own_deadline(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = GuestProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    now = [0.0]
    timers: list[tuple[float, Any]] = []

    class Timer:
        def cancel(self) -> None:
            return None

    def schedule(delay: float, callback: Any) -> Timer:
        timers.append((now[0] + delay, callback))
        return Timer()

    api = PointerHolds(lambda: now[0], schedule)
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id, api)
    worker = _worker(app_pool, vault, provider, space, owner.user_id)
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    await worker.execute(bot, Command("/bin/true", (), 5))
    assert api.is_held_on(space, sandbox) and not provider.down
    # Ten idle seconds after the press, the record's own timer lets go, which the sandbox
    # answers as done, and the record is gone: it never outlives its ordinary deadline.
    now[0] = 10.0
    due, callback = timers[-1]
    assert due == 10.0
    callback()
    await api.quiet()
    assert not api.is_held_on(space, sandbox)
    assert provider.inputs[-1] == _LIFT


async def test_a_sandbox_gone_at_the_provider_holds_nothing_any_more(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    from drover.sandboxes.holds import HOLDS

    class VanishedProvider(RecordingProvider):
        gone = False

        async def input(self, handle: Handle, action: Mapping[str, object]) -> None:
            if self.gone:
                self.log.append("gone")
                raise SandboxGoneError
            await super().input(handle, action)

    provider = VanishedProvider()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    tickets = Tickets([Fernet.generate_key()])
    app = _app(app_pool, tickets, vault, provider)
    path = f"/api/spaces/{space}/bots/{bot}/sandbox"
    async with _client(app, tickets, owner) as client:
        down = await client.post(path + "/input", json={"kind": "down", "x": 4, "y": 5})
        assert down.status_code == 204
        # The provider lost the sandbox while its row still reads as running. The reference
        # server asks the provider and drops the hold; here the release itself is the asking.
        provider.gone = True
        assert await HOLDS.release_each(space, sandbox)
    assert provider.log == ["down", "gone"] and not HOLDS.is_held_on(space, sandbox)


def _fake_timers() -> tuple[list[float], list[tuple[float, Any]], PointerHolds]:
    now = [0.0]
    timers: list[tuple[float, Any]] = []

    class Timer:
        def cancel(self) -> None:
            return None

    def schedule(delay: float, callback: Any) -> Timer:
        timers.append((now[0] + delay, callback))
        return Timer()

    return now, timers, PointerHolds(lambda: now[0], schedule)


def _press(space: UUID, sandbox: UUID, user: UUID, provider_id: str) -> Press:
    async def release(press: Press) -> Outcome:
        raise AssertionError(press)

    return Press(
        space,
        sandbox,
        "left",
        PointerOwner(user, uuid4()),
        provider_id,
        release,
        lambda: sandbox_lock(space, sandbox),
        0,
        0,
    )


async def test_a_buttons_deadline_does_not_wait_behind_a_running_command(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    finish = asyncio.Event()

    class SlowProvider(RecordingProvider):
        async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
            self.run_started.set()
            await finish.wait()
            yield Output("exit", exit_code=0)

    provider = SlowProvider()
    finish.set()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    finish.clear()
    provider.run_started.clear()
    now, timers, api = _fake_timers()
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id, api)
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    command = asyncio.create_task(person.execute(bot, Command("/bin/sleep", ("300",), 300)))
    await provider.run_started.wait()
    now[0] = 10.0
    _, callback = timers[-1]
    callback()
    async with asyncio.timeout(5):
        await api.quiet()
    # The command still runs and holds the command lock; the button is up all the same. With
    # a command running, the release lifts the button the sandbox still records, and the
    # server's record of it goes with that.
    try:
        assert not command.done()
        assert not api.is_held_on(space, sandbox) and not provider.down
        assert provider.inputs[-1] == _LIFT
        assert await _rows(database, sandbox) == []
    finally:
        finish.set()
    assert (await command).exit_code == 0


@pytest.mark.parametrize(
    ("state", "at_provider", "outcome", "lifted"),
    [
        ("paused", "running", "released", True),
        ("creating", "running", "released", True),
        ("retiring", "running", "released", True),
        ("paused", "stopped", "unreachable", False),
        ("paused", "gone", "gone", False),
        ("retiring", "gone", "gone", False),
        ("paused", "unknown", "unreachable", False),
        ("running", "never asked", "released", True),
    ],
)
async def test_a_row_that_is_not_running_is_asked_about_at_the_provider(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    state: str,
    at_provider: str,
    outcome: str,
    lifted: bool,
) -> None:
    class Described(RecordingProvider):
        async def describe(self, handle: Handle) -> SandboxInfo:
            self.log.append("describe")
            if at_provider == "unknown":
                raise OSError("Synthetic: the provider did not answer")
            if at_provider == "gone":
                return SandboxInfo("gone")
            return SandboxInfo("running" if at_provider == "running" else "stopped")

    provider = Described()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    _, _, api = _fake_timers()
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id, api)
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    provider_id = await database.fetchval(
        "SELECT provider_sandbox_id FROM sandboxes WHERE id=$1", sandbox
    )
    await database.execute("UPDATE sandboxes SET state=$2 WHERE id=$1", sandbox, state)
    provider.log.clear()
    press = _press(space, sandbox, owner.user_id, provider_id)
    assert await _release_press(app_pool, vault, provider, press) == outcome
    asked = [] if state == "running" else ["describe"]
    assert provider.log == asked + (["up"] if lifted else [])
    # Asking woke nothing: no resume, restart or pause was sent to find out.
    assert not {"resume", "restart", "pause"} & set(provider.log)


async def test_an_expired_running_row_is_asked_about_too(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = RecordingProvider()
    owner, _, space, _, vault, sandbox = await _started(database, app_pool, provider)
    row = await database.fetchrow("SELECT * FROM sandboxes WHERE id=$1", sandbox)
    assert row is not None
    await database.execute(
        "UPDATE sandboxes SET expires_at=now()-interval '1 minute' WHERE id=$1", sandbox
    )
    press = _press(space, sandbox, owner.user_id, row["provider_sandbox_id"])
    assert await _release_press(app_pool, vault, provider, press) == "released"
    assert provider.described == [row["provider_sandbox_id"]]


class MarkerGuest(GuestProvider):
    """Keeps what the display has down (``pressed``) apart from the sandbox's own markers
    (``down``), which code running in the sandbox can remove, forge or wedge (``wedged``: its
    marker answers every check as held and cannot be cleared)."""

    def __init__(self) -> None:
        super().__init__()
        self.pressed: set[str] = set()
        self.wedged = False

    def _enter(self, handle: Handle, what: str) -> LetGo:
        if handle.for_bot and not self.fail_lift:
            # The wrapper lifts only what the markers name.
            self.pressed -= self.down
        try:
            return super()._enter(handle, what)
        finally:
            self._wedge()

    async def input(self, handle: Handle, action: Mapping[str, object]) -> LetGo | None:
        kind, button = action["kind"], str(action.get("button") or "left")
        self._wedge()
        lifted = await super().input(handle, action)
        self._wedge()
        if kind == "down":
            self.pressed.add(button)
        elif kind == "up" and (not action.get("recorded") or lifted):
            self.pressed.discard(button)
        return lifted

    def _wedge(self) -> None:
        if self.wedged:
            self.down.add("left")


async def _rows(database: asyncpg.Connection[Any], sandbox: UUID) -> list[tuple[str, UUID]]:
    found = await database.fetch(
        "SELECT button,session_id FROM sandbox_pointer_holds WHERE sandbox_id=$1", sandbox
    )
    return [(row["button"], row["session_id"]) for row in found]


async def test_the_server_records_each_held_button_and_forgets_it_when_lifted(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = MarkerGuest()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    session = uuid4()
    down = SandboxInput(kind="down", x=4, y=5)
    await person.input(bot, down, operator=True, session=session)
    assert await _rows(database, sandbox) == [("left", session)]
    # A move and a drag write nothing; a lift by anyone strikes the record out.
    await person.input(bot, SandboxInput(kind="move", x=6, y=7), operator=True, session=session)
    drag = SandboxInput(kind="drag", x=1, y=1, x2=2, y2=2, button="right")
    await person.input(bot, drag, operator=True, session=session)
    assert await _rows(database, sandbox) == [("left", session)]
    await person.input(bot, SandboxInput(kind="up"), operator=True, session=uuid4())
    assert await _rows(database, sandbox) == [] and not provider.pressed


async def test_a_removed_marker_neither_hands_a_button_over_nor_keeps_it_down(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = MarkerGuest()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    now, timers, api = _fake_timers()
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id, api)
    down = SandboxInput(kind="down", x=4, y=5)
    await person.input(bot, down, operator=True, session=uuid4())
    # Code in the sandbox removes the marker without letting go of the button.
    provider.down.clear()
    with pytest.raises(SandboxRefusal) as refused:
        await person.input(bot, down, operator=True, session=uuid4())
    assert (refused.value.status, str(refused.value)) == (409, _TAKEN)
    assert provider.pressed == {"left"} and provider.log == ["down"]
    # The deadline lifts the button the server records, whatever the sandbox says.
    now[0] = 10.0
    _, callback = timers[-1]
    callback()
    await api.quiet()
    assert provider.inputs[-1] == _FORCED
    assert not provider.pressed and not api.is_held_on(space, sandbox)


@pytest.mark.parametrize("marker", ["forged", "wedged"])
async def test_a_forged_or_wedged_marker_keeps_no_button_from_the_next_session(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, marker: str
) -> None:
    from drover.sandboxes.holds import HOLDS

    provider = MarkerGuest()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    worker = _worker(app_pool, vault, provider, space, owner.user_id)
    first, second = uuid4(), uuid4()
    down = SandboxInput(kind="down", x=4, y=5)
    await person.input(bot, down, operator=True, session=first)
    await worker.input(bot, SandboxInput(kind="click", x=2, y=4))
    assert not provider.pressed and HOLDS.is_held_on(space, sandbox)
    # The bot let go of the button; code in the sandbox then claims it is still down.
    if marker == "forged":
        provider.down.add("left")
    else:
        provider.wedged = True
    await person.input(bot, down, operator=True, session=second)
    assert HOLDS.held_by(space, sandbox, PointerOwner(owner.user_id, second)) == ("left",)
    assert provider.pressed == {"left"} and await _rows(database, sandbox) == [("left", second)]
    if marker == "wedged":
        # The marker outlives every lift. The person's own lift and the bot's next call, which
        # reports letting go of what the marker names, still leave no button to anyone.
        await person.input(bot, SandboxInput(kind="up"), operator=True, session=second)
        assert provider.down == {"left"} and not provider.pressed
        assert await _rows(database, sandbox) == [] and not HOLDS.is_held_on(space, sandbox)
        reported = provider.let_go_for_bot
        await worker.input(bot, SandboxInput(kind="click", x=2, y=4))
        assert provider.let_go_for_bot == reported + 1
        assert provider.down == {"left"} and not HOLDS.is_held_on(space, sandbox)
        second = uuid4()
        await person.input(bot, down, operator=True, session=second)
        assert HOLDS.held_by(space, sandbox, PointerOwner(owner.user_id, second)) == ("left",)
        assert await _rows(database, sandbox) == [("left", second)]
    # A press made after the bot let go counts as before, whatever the sandbox says.
    provider.down.clear()
    provider.wedged = False
    with pytest.raises(SandboxRefusal) as refused:
        await person.input(bot, down, operator=True, session=uuid4())
    assert str(refused.value) == _TAKEN


class DraggingGuest(MarkerGuest):
    """A bot's command that drags with the left button itself once its call has let go of a
    person's press, and runs until ``finish`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.finish = asyncio.Event()

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        let_go = self._enter(handle, "run")
        if let_go:
            yield Output("let_go", buttons=let_go)
        if command.program == "/bin/drag":
            # The bot's own drag: xdotool inside its command, with no marker.
            self.pressed.add("left")
            self.run_started.set()
            await self.finish.wait()
            self.pressed.discard("left")
        yield Output("exit", exit_code=0)


async def test_a_deadline_during_a_bots_long_command_never_lifts_the_button_it_drags(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = DraggingGuest()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    now, timers, api = _fake_timers()
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id, api)
    worker = _worker(app_pool, vault, provider, space, owner.user_id)
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True)
    provider.run_started.clear()
    command = asyncio.create_task(worker.execute(bot, Command("/bin/drag", (), 300)))
    try:
        await provider.run_started.wait()
        # The bot's call let go of the person's button, then pressed it for its own drag.
        assert provider.pressed == {"left"} and not provider.down
        lifts = len(provider.inputs)
        now[0] = 10.0
        _, callback = timers[-1]
        callback()
        async with asyncio.timeout(5):
            await api.quiet()
        # The deadline did not wait for the command and did not break its drag: it lifted
        # only what the sandbox still records, which was nothing, and asks again later
        # without counting a failure.
        assert provider.inputs[lifts:] == [_LIFT]
        assert provider.pressed == {"left"} and not command.done()
        assert api.is_held_on(space, sandbox)
        assert api.held_by(space, sandbox, PointerOwner(owner.user_id, _NO_SESSION)) == ("left",)
    finally:
        provider.finish.set()
    await command
    # The command reported letting go of the person's press, so the server's record went
    # with the statement the call makes anyway. The next try finds nothing to force.
    assert await _rows(database, sandbox) == []
    now[0] = 20.0
    _, callback = timers[-1]
    callback()
    await api.quiet()
    assert provider.inputs[-1] == _LIFT and not api.is_held_on(space, sandbox)


async def test_a_bot_call_that_reports_nothing_let_go_leaves_the_record_standing(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = MarkerGuest()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    now, timers, api = _fake_timers()
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id, api)
    worker = _worker(app_pool, vault, provider, space, owner.user_id)
    first = uuid4()
    down = SandboxInput(kind="down", x=4, y=5)
    await person.input(bot, down, operator=True, session=first)
    # An earlier command of a hostile bot removed the marker without letting go of the
    # button, so its next call lifts nothing and reports nothing.
    provider.down.clear()
    await worker.input(bot, SandboxInput(kind="click", x=2, y=4))
    assert provider.pressed == {"left"}
    assert await _rows(database, sandbox) == [("left", first)]
    # Another session is still told the button is taken, and its deadline lifts it.
    with pytest.raises(SandboxRefusal) as refused:
        await person.input(bot, down, operator=True, session=uuid4())
    assert str(refused.value) == _TAKEN
    now[0] = 10.0
    _, callback = timers[-1]
    callback()
    await api.quiet()
    assert provider.inputs[-1] == _FORCED
    assert not provider.pressed and not api.is_held_on(space, sandbox)
    assert await _rows(database, sandbox) == []


async def test_a_bot_call_strikes_out_only_the_buttons_it_let_go_of(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = MarkerGuest()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id)
    worker = _worker(app_pool, vault, provider, space, owner.user_id)
    session = uuid4()
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True, session=session)
    right = SandboxInput(kind="down", x=4, y=5, button="right")
    await person.input(bot, right, operator=True, session=session)
    provider.down.discard("right")
    await worker.screen(bot, wake=True)
    assert provider.pressed == {"right"}
    assert await _rows(database, sandbox) == [("right", session)]


async def test_a_deadline_and_the_sandboxs_end_take_the_record_with_them(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = MarkerGuest()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    now, timers, api = _fake_timers()
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id, api)
    down = SandboxInput(kind="down", x=4, y=5)
    await person.input(bot, down, operator=True, session=uuid4())
    now[0] = 10.0
    _, callback = timers[-1]
    callback()
    await api.quiet()
    assert provider.inputs[-1] == _FORCED and await _rows(database, sandbox) == []
    await person.input(bot, down, operator=True, session=uuid4())
    assert len(await _rows(database, sandbox)) == 1
    await person.turn_off(bot)
    assert await _rows(database, sandbox) == []


async def test_a_release_that_took_the_record_and_failed_lifts_alike_when_tried_again(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    provider = MarkerGuest()
    owner, _, space, bot, vault, sandbox = await _started(database, app_pool, provider)
    now, timers, api = _fake_timers()
    person = SandboxRuntime(app_pool, vault, provider, DEFAULT, space, owner.user_id, api)
    await person.input(bot, SandboxInput(kind="down", x=4, y=5), operator=True, session=uuid4())
    provider.down.clear()
    provider.fail_lift = True
    now[0] = 10.0
    _, callback = timers[-1]
    callback()
    await api.quiet()
    assert await _rows(database, sandbox) == [] and provider.pressed == {"left"}
    provider.fail_lift = False
    now[0] = 20.0
    _, callback = timers[-1]
    callback()
    await api.quiet()
    assert provider.inputs[-1] == _FORCED
    assert not provider.pressed and not api.is_held_on(space, sandbox)
