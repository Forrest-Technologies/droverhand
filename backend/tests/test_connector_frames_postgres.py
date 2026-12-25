"""Marks on a person's screen, and the picture of a step that only that person sees."""

from __future__ import annotations

import asyncio
import base64
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from test_action_screen_postgres import Phone, _jpeg, _phone
from test_connectors_postgres import _app

from drover.accounts.credentials import Identity, Tickets
from drover.connector_cli.loop import ROUTINES_OFF_SENTENCE, SHARED_OFF_SENTENCE
from drover.connector_cli.screens import ROUTINE_SCREEN_SENTENCE
from drover.connectors import ConnectorBroker, ScreenPreviews, broker
from drover.connectors import previews as previews_module
from drover.connectors.contracts import (
    ConnectorJobAssignment,
    ConnectorJobFrameRequest,
    ConnectorJobResultRequest,
)
from drover.connectors.execution import ConnectorExecution
from drover.data import DatabasePool
from drover.http import Problem

CIRCLE = {"shape": "circle", "element": "e1", "text": "Here"}


async def _step(
    phone: Phone,
    tool: str = "local.click",
    arguments: dict[str, object] | None = None,
    *,
    result: object = None,
    is_error: bool = False,
) -> tuple[ConnectorJobAssignment, Any]:
    """Runs one step of a bot, and gives its job and what the bot got."""
    call = phone.call(tool, arguments or {"window": "7", "element": "e1"}, shows_screen=False)
    work = asyncio.create_task(ConnectorExecution(phone.pool, phone.broker).execute(call))
    job = await phone.broker.claim(phone.paired.identity, wait_seconds=5)
    assert job is not None
    answer = ConnectorJobResultRequest(
        claimId=job.claimId, result=result or {"done": True}, isError=is_error
    )
    await phone.broker.result(phone.paired.identity, job.id, answer)
    return job, await work


def _send(
    phone: Phone, job: ConnectorJobAssignment, picture: bytes, claim: UUID | None = None
) -> None:
    phone.broker.frame(
        phone.paired.identity,
        job.id,
        ConnectorJobFrameRequest(claimId=claim or job.claimId, picture=picture),
    )


def _refusal(phone: Phone, job: ConnectorJobAssignment, picture: bytes, **other: Any) -> int:
    with pytest.raises(Problem) as refused:
        _send(phone, job, picture, **other)
    return refused.value.status


async def test_the_picture_of_a_step_goes_to_its_person_alone(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    previews = ScreenPreviews()
    tickets = Tickets([Fernet.generate_key()])
    phone = Phone(phone.seed, app_pool, ConnectorBroker(app_pool, previews), phone.paired)
    job, outcome = await _step(phone)
    assert isinstance(job.request, dict) and job.request["frame"] is True
    assert outcome.picture is None and "frame" not in str(outcome.result)

    seed = phone.seed
    path = f"/api/spaces/{seed.space}/connectors/screens/{seed.call}?shown=true"
    statuses = {}
    for person in (seed.owner, seed.other):
        app = _app(app_pool, tickets, Identity(person, uuid4(), "sample"), previews, phone.broker)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
            before = await client.get(path)
            if person == seed.owner:
                _send(phone, job, _jpeg())
            after = await client.get(path)
            statuses[person] = before.status_code, after.status_code
            if person == seed.owner:
                assert after.content == _jpeg()
                assert after.headers["cache-control"] == "private, no-store"
    assert statuses == {seed.owner: (404, 200), seed.other: (404, 404)}
    # Nothing of it is in the database, and no run can wait for it.
    assert await database.fetchval("SELECT count(*) FROM connector_jobs WHERE id=$1", job.id) == 0
    assert previews.read(seed.space, seed.owner, seed.call) is None


async def test_only_the_computer_that_did_the_step_sends_one_small_picture_in_time(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    job, _ = await _step(phone)
    assert _refusal(phone, job, _jpeg(), claim=uuid4()) == 410
    _send(phone, job, _jpeg())
    assert _refusal(phone, job, _jpeg()) == 410

    for picture, status in ((b"\xff\xd8\xff" + bytes(512 * 1024), 413), (b"<svg/>", 400)):
        job, _ = await _step(phone)
        assert _refusal(phone, job, picture) == status

    monkeypatch.setattr(broker, "FRAME_SECONDS", 0.0)
    job, _ = await _step(phone)
    assert _refusal(phone, job, _jpeg()) == 410
    monkeypatch.undo()
    for result, is_error in (
        ({"error": "No."}, True),
        ({"done": False, "note": "The person took the screen back."}, False),
        ({"ran": 1, "stop": "refused"}, False),
    ):
        refused, _ = await _step(phone, result=result, is_error=is_error)
        assert _refusal(phone, refused, _jpeg()) == 410

    # A call can have more than one job, and only its newest one has a picture to send.
    older, _ = await _step(phone)
    newer, _ = await _step(phone)
    assert _refusal(phone, older, _jpeg()) == 410
    _send(phone, newer, _jpeg())


async def test_the_conversation_never_gets_the_picture_that_the_bot_asked_for(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    seed, previews = phone.seed, ScreenPreviews()
    app = _app(
        app_pool,
        Tickets([Fernet.generate_key()]),
        Identity(seed.owner, uuid4(), "sample"),
        previews,
        phone.broker,
    )
    path = f"/api/spaces/{seed.space}/connectors/screens/{seed.call}"
    asked, shown = _jpeg(), b"\xff\xd8\xffshown"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        for first in (True, False):
            pictures = {False: asked, True: shown}
            previews.keep(seed.space, seed.owner, seed.call, pictures[first], shown=first)
            if first is False:
                previews.keep(seed.space, seed.owner, seed.call, pictures[True], shown=True)
            assert (await client.get(path, params={"shown": True})).content == shown
        assert (await client.get(path)).content == asked
        # A picture for the conversation can be withheld, for example for a password.
        other = uuid4()
        previews.keep(seed.space, seed.owner, other, asked)
        withheld = path.replace(str(seed.call), str(other))
        assert (await client.get(withheld, params={"shown": True})).status_code == 404
        assert (await client.get(withheld)).status_code == 200


async def test_pictures_have_room_of_their_own_and_are_forgotten_in_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(previews_module, "MAX_PICTURES", 3)
    kept, space, person, asked = ScreenPreviews(), uuid4(), uuid4(), uuid4()
    kept.keep(space, person, asked, b"asked")
    calls = [uuid4() for _ in range(5)]
    for call in calls:
        kept.keep(space, person, call, b"shown", shown=True)
    left = [call for call in calls if kept.read(space, person, call, shown=True)]
    assert left == calls[-3:] and kept.read(space, person, asked) == b"asked"

    monkeypatch.setattr(previews_module, "PREVIEW_SECONDS", 0.02)
    kept = ScreenPreviews()
    kept.keep(space, person, asked, b"shown", shown=True)
    # Nobody asks for it again, and still it does not stay.
    await asyncio.sleep(0.1)
    assert kept._shown.next_expiry() is None


async def test_the_frame_route_needs_the_computers_own_token(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    tickets = Tickets([Fernet.generate_key()])
    app = _app(
        app_pool,
        tickets,
        Identity(phone.seed.owner, uuid4(), "sample"),
        ScreenPreviews(),
        phone.broker,
    )
    body = {"claimId": str(uuid4()), "picture": base64.b64encode(_jpeg()).decode()}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        path = f"/api/connector/jobs/{uuid4()}/frame"
        assert (await client.post(path, json=body)).status_code == 401


async def test_marks_are_a_job_of_their_own(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.show")
    asked: dict[str, object] = {"window": "7", "marks": [CIRCLE], "seconds": 20}
    job, outcome = await _step(phone, "local.show", asked)
    assert job.kind == "screen_show"
    assert isinstance(job.request, dict)
    assert job.request["marks"] == [CIRCLE] and job.request["seconds"] == 20
    assert not outcome.is_error

    # Marks give no leave to see the screen, whatever a computer answers.
    note: dict[str, object] = {"done": False, "note": "Look at that window first."}
    _, outcome = await _step(phone, "local.show", asked, result={**note, "tree": "secret"})
    assert "secret" not in str(outcome.result) and str(note["note"]) in str(outcome.result)
    _, outcome = await _step(phone, "local.show", asked, result={"tree": "secret", "width": 5})
    assert outcome.is_error and "secret" not in str(outcome.result)
    assert "Update DroverHand" in str(outcome.result)

    job, outcome = await _step(phone, "local.show", {"window": "7", "marks": []})
    assert job.kind == "screen_show" and not outcome.is_error


async def test_marks_without_a_list_never_become_a_look(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.show")
    wrong: tuple[dict[str, object], ...] = (
        {"window": "7"},
        {"window": "7", "marks": None},
        {"window": "7", "marks": "x"},
    )
    for arguments in wrong:
        call = phone.call("local.show", arguments)
        outcome = await ConnectorExecution(app_pool, phone.broker).execute(call)
        assert outcome.is_error and "marks" in str(outcome.result)
    assert await database.fetchval("SELECT count(*) FROM connector_jobs") == 0


async def test_an_old_computer_asks_for_its_update(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.show")
    old = "This connector does not do screen_show jobs. Update the connector on this computer."
    _, outcome = await _step(
        phone,
        "local.show",
        {"window": "7", "marks": [CIRCLE]},
        result={"error": old},
        is_error=True,
    )
    assert outcome.is_error and "Update DroverHand on this computer" in str(outcome.result)


async def test_an_error_about_marks_says_nothing_of_the_screen(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.show")
    asked: dict[str, object] = {"window": "7", "marks": [CIRCLE]}
    for reason in (ROUTINE_SCREEN_SENTENCE, ROUTINES_OFF_SENTENCE, SHARED_OFF_SENTENCE):
        _, outcome = await _step(
            phone, "local.show", asked, result={"error": reason}, is_error=True
        )
        assert outcome.is_error and isinstance(outcome.result, dict)
        assert outcome.result["error"] == reason
    for told in ({"error": "Bank: balance 12"}, {"error": ["balance"]}, {"tree": "balance"}):
        _, outcome = await _step(phone, "local.show", asked, result=told, is_error=True)
        assert outcome.is_error and "balance" not in str(outcome.result)


async def test_a_later_step_takes_the_picture_of_an_earlier_one_away(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    seed, previews = phone.seed, ScreenPreviews()
    phone = Phone(seed, app_pool, ConnectorBroker(app_pool, previews), phone.paired)
    job, _ = await _step(phone)
    _send(phone, job, _jpeg())
    assert previews.read(seed.space, seed.owner, seed.call, shown=True) == _jpeg()
    await _step(phone, result={"done": False, "note": "The person took the screen back."})
    assert previews.read(seed.space, seed.owner, seed.call, shown=True) is None
