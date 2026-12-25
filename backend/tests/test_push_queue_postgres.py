"""The worker's push queue: devices do not wait for each other, and a stop drops nothing."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec
from isolation_harness import server_dsn
from test_push import AUTH, PUBLIC

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.ids import uuid7
from drover.policy import Policy
from drover.push import jobs
from drover.push.channel import Channel
from drover.push.expo_channel import ExpoPushReceipt, ExpoPushSendResult, PushOutcome
from drover.push.jobs import PushQueue
from drover.push.service import Devices
from drover.worker.ledger import Claim

_WAIT = 30.0


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(_WAIT):
        while not condition():  # noqa: ASYNC110 - the fakes record; nothing to await.
            await asyncio.sleep(0.01)


@dataclass
class _Record:
    sent: list[tuple[str, str]] = field(default_factory=list)
    held: dict[str, asyncio.Event] = field(default_factory=dict)
    answers: dict[str, list[int]] = field(default_factory=dict)
    active: list[str] = field(default_factory=list)
    peaks: list[int] = field(default_factory=lambda: [0])


class _Sends(Channel):
    """A channel whose devices answer, wait or fail as a test says."""

    record: _Record

    def __init__(self) -> None:
        super().__init__(ec.generate_private_key(ec.SECP256R1()), "https://public.example.test")
        object.__setattr__(self, "record", _Record())

    def hold(self, device: str) -> asyncio.Event:
        self.record.held[device] = asyncio.Event()
        return self.record.held[device]

    def of(self, device: str) -> list[str]:
        return [kind for name, kind in self.record.sent if name == device]

    async def send(
        self, endpoint: str, key: str, secret: str, user: UUID, kind: str, thread: UUID
    ) -> int:
        device = endpoint.rsplit("/", 1)[1]
        self.record.active.append(device)
        self.record.peaks.append(len(self.record.active))
        try:
            if gate := self.record.held.get(device):
                await gate.wait()
            self.record.sent.append((device, kind))
            answers = self.record.answers.get(device)
            return answers.pop(0) if answers else 201
        finally:
            self.record.active.remove(device)


@dataclass
class _Person:
    pool: DatabasePool
    database: asyncpg.Connection[Any]
    user: UUID
    space: UUID
    bot: UUID
    thread: UUID

    async def devices(self, *names: str) -> None:
        devices = Devices(self.pool, self.user)
        for name in names:
            await devices.set_device(f"https://notify.example.test/{name}", PUBLIC, AUTH)

    def claim(self) -> Claim:
        return Claim(
            run=uuid4(),
            space=self.space,
            thread=self.thread,
            bot=self.bot,
            user=self.user,
            audience=self.user,
            owner="worker",
            attempt=1,
        )

    async def mute(self) -> None:
        await self.database.execute(
            """INSERT INTO bot_push_mutes(space_id,bot_id,audience_user_id,muted_at)
               VALUES($1,$2,$3,now())""",
            self.space,
            self.bot,
            self.user,
        )

    async def leave(self) -> None:
        await self.database.execute(
            "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", self.space, self.user
        )


@pytest.fixture
async def person(database: asyncpg.Connection[Any], app_pool: DatabasePool) -> _Person:
    user = await Accounts(app_pool).create_first(
        f"{uuid4()}@example.test", "Test", secrets.token_urlsafe(24)
    )
    space = await database.fetchval("SELECT id FROM spaces")
    model, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,status)
           VALUES ($1,$2,'Model','openai_compatible','none','space','ready')""",
        model,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,
               model_connection_id,model,sandbox_policy,status,depth,created_by_user_id)
           VALUES ($1,$2,'Test','test','','',$3,'example','none','active',0,$4)""",
        bot,
        space,
        model,
        user.user_id,
    )
    tickets = Tickets([Fernet.generate_key()])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(app_pool, tickets)),
        base_url="https://localhost",
        headers={"Authorization": "Bearer " + tickets.issue("access", user)},
    ) as client:
        thread = await client.put(f"/api/spaces/{space}/bots/{bot}/main-thread")
    return _Person(app_pool, database, user.user_id, space, bot, UUID(thread.json()["id"]))


@pytest.fixture
async def running() -> AsyncIterator[Callable[[PushQueue], asyncio.Task[None]]]:
    started: list[asyncio.Task[None]] = []

    def start(queue: PushQueue) -> asyncio.Task[None]:
        started.append(asyncio.create_task(queue.serve()))
        return started[-1]

    yield start
    for task in started:
        task.cancel()
    # A task that ignores the first cancel to send what it has is cancelled again.
    if started and (await asyncio.wait(started, timeout=2))[1]:
        for task in started:
            task.cancel()
    for task in started:
        with suppress(asyncio.CancelledError):
            await task


async def test_a_device_that_does_not_answer_delays_no_other(
    person: _Person, running: Callable[[PushQueue], asyncio.Task[None]]
) -> None:
    await person.devices("stuck", "quick")
    channel = _Sends()
    gate = channel.hold("stuck")
    queue = PushQueue(person.pool, channel)
    running(queue)
    queue.submit(person.claim(), "completed")
    queue.submit(person.claim(), "failed")
    await _until(lambda: len(channel.of("quick")) == 2)
    assert channel.of("stuck") == []
    gate.set()
    # One device still gets its pushes one at a time and in the order they were made.
    await _until(lambda: len(channel.of("stuck")) == 2)
    assert channel.of("stuck") == ["run.finished", "run.failed"]
    assert channel.of("quick") == ["run.finished", "run.failed"]


async def test_a_retry_wait_delays_no_other_device(
    person: _Person,
    running: Callable[[PushQueue], asyncio.Task[None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs, "_DELAYS", (0.0, 60.0, 60.0))
    await person.devices("away", "quick")
    channel = _Sends()
    channel.record.answers["away"] = [503, 503, 503]
    queue = PushQueue(person.pool, channel)
    running(queue)
    queue.submit(person.claim(), "completed")
    queue.submit(person.claim(), "failed")
    await _until(lambda: len(channel.of("quick")) == 2)
    assert channel.of("away") == ["run.finished"]


async def test_sends_at_once_are_bounded(
    person: _Person,
    running: Callable[[PushQueue], asyncio.Task[None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs, "_SENDS", 2)
    names = [f"device{number}" for number in range(5)]
    await person.devices(*names)
    channel = _Sends()
    gates = [channel.hold(name) for name in names]
    queue = PushQueue(person.pool, channel)
    running(queue)
    queue.submit(person.claim(), "completed")
    await _until(lambda: len(channel.record.active) >= 2)
    for gate in gates:
        gate.set()
    await _until(lambda: len(channel.record.sent) == 5)
    assert max(channel.record.peaks) == 2


async def test_a_stop_sends_what_was_taken_on_once(
    person: _Person, running: Callable[[PushQueue], asyncio.Task[None]]
) -> None:
    await person.devices("stuck", "quick")
    channel = _Sends()
    gate = channel.hold("stuck")
    queue = PushQueue(person.pool, channel)
    task = running(queue)
    queue.submit(person.claim(), "completed")
    queue.submit(person.claim(), "failed")
    await _until(lambda: bool(channel.record.active))
    task.cancel()
    await asyncio.sleep(0)
    # A run that ends while the queue drains still wakes its person.
    await _until(lambda: queue.pending.empty())
    queue.submit(person.claim(), "completed")
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(_WAIT):
            await task
    assert channel.of("stuck") == ["run.finished", "run.failed", "run.finished"]
    assert channel.of("quick") == ["run.finished", "run.failed", "run.finished"]
    assert queue.pending.empty()


async def test_a_stop_does_not_wait_for_ever(
    person: _Person,
    running: Callable[[PushQueue], asyncio.Task[None]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(jobs, "_DRAIN_SECONDS", 0.2)
    await person.devices("stuck")
    channel = _Sends()
    channel.hold("stuck")
    queue = PushQueue(person.pool, channel)
    task = running(queue)
    queue.submit(person.claim(), "completed")
    await _until(lambda: len(channel.record.active) == 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(_WAIT):
            await task
    assert not channel.record.active and "were not sent" in caplog.text


async def test_a_stop_ends_when_the_database_fails_as_the_queue_drains(
    person: _Person,
    running: Callable[[PushQueue], asyncio.Task[None]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    dsn = server_dsn(str(await person.database.fetchval("SELECT current_database()")))
    role = f"{'&' if '?' in dsn else '?'}role=drover_app"
    pool = await DatabasePool.open(dsn + role, max_size=1)
    await person.devices("stuck")
    channel = _Sends()
    gate = channel.hold("stuck")
    queue = PushQueue(pool, channel)
    task = running(queue)
    queue.submit(person.claim(), "completed")
    await _until(lambda: bool(channel.record.active))
    task.cancel()
    await asyncio.sleep(0)
    # asyncpg raises InterfaceError for every call on a closed pool.
    await pool.close()
    queue.submit(person.claim(), "failed")
    queue.submit(person.claim(), "failed")
    await _until(lambda: queue.pending.empty())
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(_WAIT):
            await task
    # The push under way was sent, and each one that could not be read is in the log.
    assert channel.of("stuck") == ["run.finished"]
    assert caplog.text.count("Push delivery failed (InterfaceError)") >= 2


async def test_a_device_that_does_not_answer_keeps_its_newest_pushes(
    person: _Person, running: Callable[[PushQueue], asyncio.Task[None]]
) -> None:
    await person.devices("stuck")
    channel = _Sends()
    gate = channel.hold("stuck")
    queue = PushQueue(person.pool, channel)
    running(queue)
    # One is under way, so seven more may wait.
    for status in ["completed"] * 3 + ["failed"] * 7:
        queue.submit(person.claim(), status)
    await _until(lambda: queue.pending.empty() and bool(channel.record.active))
    # One more goes to a second device too, which shows that all before it have been taken on.
    await person.devices("last")
    queue.submit(person.claim(), "failed")
    await _until(lambda: bool(channel.of("last")))
    gate.set()
    await _until(lambda: len(channel.of("stuck")) >= 8)
    await asyncio.sleep(0.5)
    # Of the ten that waited, the three oldest were dropped.
    assert channel.of("stuck") == ["run.finished"] + ["run.failed"] * 7


async def test_unsent_pushes_in_all_are_bounded(
    person: _Person,
    running: Callable[[PushQueue], asyncio.Task[None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs, "_OUTSTANDING", 2)
    await person.devices("one", "two")
    channel = _Sends()
    gates = [channel.hold("one"), channel.hold("two")]
    queue = PushQueue(person.pool, channel)
    running(queue)
    for _ in range(3):
        queue.submit(person.claim(), "completed")
    await _until(lambda: len(channel.record.active) == 2)
    await asyncio.sleep(0.5)
    # Two are unsent, so the others wait in the queue, and are sent once there is room.
    assert queue.pending.qsize() == 2
    for gate in gates:
        gate.set()
    await _until(lambda: len(channel.record.sent) == 6)


async def test_one_person_cannot_take_every_send(
    person: _Person, running: Callable[[PushQueue], asyncio.Task[None]]
) -> None:
    names = [f"device{number}" for number in range(6)]
    await person.devices(*names)
    channel = _Sends()
    gates = [channel.hold(name) for name in names]
    queue = PushQueue(person.pool, channel)
    running(queue)
    queue.submit(person.claim(), "completed")
    await _until(lambda: len(channel.record.active) >= 4)
    await asyncio.sleep(0.5)
    assert len(channel.record.active) == 4
    for gate in gates:
        gate.set()
    await _until(lambda: len(channel.record.sent) == 6)
    assert max(channel.record.peaks) == 4


@pytest.mark.parametrize("change", ["muted the bot", "left the space"])
@pytest.mark.parametrize("waiting", ["for a retry", "behind another push"])
async def test_a_push_that_waited_is_not_sent_to_a_person_it_is_no_longer_for(
    person: _Person,
    running: Callable[[PushQueue], asyncio.Task[None]],
    monkeypatch: pytest.MonkeyPatch,
    waiting: str,
    change: str,
) -> None:
    monkeypatch.setattr(jobs, "_DELAYS", (0.0, 0.2, 0.2))
    await person.devices("device", "other")
    channel = _Sends()
    queue = PushQueue(person.pool, channel)
    if waiting == "for a retry":
        gate = channel.hold("device")
        channel.record.answers["device"] = [503]
        running(queue)
        queue.submit(person.claim(), "completed")
    else:
        gate = channel.hold("device")
        running(queue)
        queue.submit(person.claim(), "completed")
        queue.submit(person.claim(), "failed")
    await _until(lambda: bool(channel.record.active) and queue.pending.empty())
    await _until(lambda: len(channel.of("other")) == (1 if waiting == "for a retry" else 2))
    if change == "muted the bot":
        await person.mute()
    else:
        await person.leave()
    gate.set()
    await _until(lambda: not channel.record.active)
    await asyncio.sleep(1)
    assert channel.of("device") == ["run.finished"]


class _Expo:
    kind = "expo-fake"

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.gate = asyncio.Event()

    async def send(self, token: str, reference: str | None = None) -> ExpoPushSendResult:
        if token.endswith("[stuck]"):
            await self.gate.wait()
        self.sent.append(token)
        return ExpoPushSendResult(PushOutcome.DELIVERED, f"ticket-{len(self.sent)}")

    async def read_receipts(self, ticket_ids: object) -> list[ExpoPushReceipt]:
        return []


async def test_an_expo_installation_that_does_not_answer_delays_no_other(
    person: _Person, running: Callable[[PushQueue], asyncio.Task[None]]
) -> None:
    stuck, quick = "ExponentPushToken[stuck]", "ExponentPushToken[quick]"
    for token in (stuck, quick):
        await person.database.execute(
            """INSERT INTO expo_push_registrations
                 (id,user_id,installation_id,token,created_at,updated_at)
               VALUES($1,$2,$3,$4,clock_timestamp(),now())""",
            uuid7(),
            person.user,
            uuid7(),
            token,
        )
    expo = _Expo()
    policy = Policy.resolve("self_hosted", {"AllowExpoPush": "true"})
    queue = PushQueue(person.pool, None, expo=expo, policy=policy)
    running(queue)
    queue.submit(person.claim(), "completed")
    queue.submit(person.claim(), "failed")
    await _until(lambda: expo.sent == [quick, quick])
    expo.gate.set()
    await _until(lambda: expo.sent == [quick, quick, stuck, stuck])
