"""An action on a computer that answers with the screen it left."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from io import BytesIO
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from cryptography.fernet import Fernet
from PIL import Image
from test_connectors_postgres import Seed, _paired, _seed

from drover.accounts.credentials import Tickets
from drover.agents import ApprovalRequested, ToolCallRequest, ToolOutcome
from drover.catalog import builtins
from drover.connectors import ConnectorBroker, ScreenPreviews
from drover.connectors.contracts import ConnectorJobResultRequest
from drover.connectors.execution import ConnectorCall, ConnectorExecution, _more_than_a_click
from drover.connectors.service import PairedConnector
from drover.data import DatabasePool
from drover.desktop_screen.sentences import FAILED_SENTENCE
from drover.worker.ledger import Claim
from drover.worker.tools import Governor

Answer = Callable[[str, dict[str, Any]], tuple[object, bool]]
_TREE = 'e1 Button "Reply" at 20,40\ne2 Button "Archive" at 60,40'
_DONE = ({"ran": 1, "stop": "done", "tree": _TREE, "truncated": False}, False)
_SEEN = ({"ran": 1, "stop": "done", "tree": None, "width": 64, "height": 32}, False)


def _jpeg(width: int = 64, height: int = 32) -> bytes:
    out = BytesIO()
    Image.new("RGB", (width, height), "teal").save(out, "JPEG", quality=85)
    return out.getvalue()


@dataclass(frozen=True, slots=True)
class Phone:
    """One paired computer that answers its jobs by hand."""

    seed: Seed
    pool: DatabasePool
    broker: ConnectorBroker
    paired: PairedConnector

    def call(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        shows_screen: bool = True,
        shows_picture: bool = False,
    ) -> ConnectorCall:
        seed = self.seed
        return ConnectorCall(
            seed.space,
            seed.owner,
            seed.owner,
            seed.run,
            seed.thread,
            seed.bot,
            seed.call,
            name,
            arguments,
            wait_seconds=5,
            shows_screen=shows_screen,
            shows_picture=shows_picture,
        )

    async def answer(
        self, work: asyncio.Task[ToolOutcome], reply: Answer, picture: bytes | None = None
    ) -> list[Any]:
        jobs = []
        while not work.done():
            job = await self.broker.claim(self.paired.identity, wait_seconds=0.2)
            if job is None:
                continue
            jobs.append((job.kind, job.request))
            assert isinstance(job.request, dict)
            result, is_error = reply(job.kind, job.request)
            await self.broker.result(
                self.paired.identity,
                job.id,
                ConnectorJobResultRequest(
                    claimId=job.claimId, result=result, isError=is_error, picture=picture
                ),
            )
            await asyncio.sleep(0)
        return jobs

    async def run(
        self, call: ConnectorCall, reply: Answer, picture: bytes | None = None
    ) -> tuple[ToolOutcome, list[Any]]:
        work = asyncio.create_task(ConnectorExecution(self.pool, self.broker).execute(call))
        jobs = await self.answer(work, reply, picture)
        return await work, jobs


async def _phone(
    database: asyncpg.Connection[Any],
    pool: DatabasePool,
    name: str,
    *,
    platform: str = "android",
) -> Phone:
    seed = await _seed(database)
    paired, _ = await _paired(pool, Tickets([Fernet.generate_key()]), seed)
    connector = paired.identity.connector_id
    await database.execute("UPDATE connectors SET platform=$2 WHERE id=$1", connector, platform)
    await database.execute(
        """UPDATE runs SET status='running',status_reason=NULL,attempt=1,lease_owner='worker',
             lease_expires_at=now()+interval '5 minutes' WHERE id=$1""",
        seed.run,
    )
    await database.execute(
        "UPDATE tools SET name=$2,definition_hash=$3 WHERE id=$1",
        seed.tool,
        name,
        _definition(name),
    )
    await database.execute(
        "UPDATE tool_calls SET status='running',tool_name=$2 WHERE id=$1",
        seed.call,
        name.replace(".", "_"),
    )
    await database.execute(
        """INSERT INTO connector_thread_approvals(space_id,connector_id,thread_id,bot_id,
           audience_user_id,approved_by,scope) VALUES($1,$2,$3,$4,$5,$5,'screen')""",
        seed.space,
        connector,
        seed.thread,
        seed.bot,
        seed.owner,
    )
    return Phone(seed, pool, ConnectorBroker(pool, ScreenPreviews()), paired)


def _definition(name: str) -> str:
    return next(tool.definitionHash for tool in builtins() if tool.name == name)


def _unsent(name: str, arguments: dict[str, object], *, shows_screen: bool = True) -> ConnectorCall:
    some = uuid4()
    return ConnectorCall(
        some, some, some, some, some, some, some, name, arguments, shows_screen=shows_screen
    )


def _value(outcome: ToolOutcome) -> dict[str, Any]:
    assert isinstance(outcome.result, dict)
    return outcome.result


async def test_an_action_on_an_element_answers_with_the_window_it_left(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    outcome, jobs = await phone.run(
        phone.call("local.click", {"window": "7", "element": "e4", "double": True}),
        lambda kind, request: _DONE,
    )

    assert not outcome.is_error
    value = _value(outcome)
    assert value["done"] is True
    assert value["screen"]["window"] == "7" and value["screen"]["tree"] == _TREE
    assert "replace" in value["screen"]["ids"] and "truncated" not in value["screen"]
    ((kind, request),) = jobs
    assert kind == "screen_queue"
    assert request["steps"] == [{"do": "click", "element": "e4", "twice": True}]
    assert request["picture"] is False and request["settleMs"] == 800
    assert request["conversation"] == phone.seed.thread.hex and request["bot"] == "Helper"


@pytest.mark.parametrize(
    ("name", "arguments", "step"),
    [
        (
            "local.type",
            {"window": "7", "element": "e2", "text": "Hi"},
            {"do": "type", "element": "e2", "text": "Hi"},
        ),
        ("local.key", {"window": "7", "keys": ["enter"]}, {"do": "key", "keys": ["enter"]}),
        (
            "local.scroll",
            {"window": "7", "direction": "down"},
            {"do": "scroll", "direction": "down", "amount": 3},
        ),
        # A picture's points stay good only while nothing reads the window again.
        ("local.click", {"window": "7", "x": 10, "y": 20}, None),
        ("local.scroll", {"window": "7", "direction": "up", "x": 10, "y": 20}, None),
        ("local.type", {"window": "7", "text": "Hi"}, None),
        ("local.key", {"window": "7", "keys": ["page_down"], "repeat": 3}, None),
        ("local.key", {"window": "7", "keys": ["Home"]}, None),
        ("local.key", {"keys": ["home"]}, None),
    ],
)
def test_only_an_action_that_needs_no_picture_reads_the_window(
    name: str, arguments: dict[str, object], step: dict[str, object] | None
) -> None:
    assert ConnectorExecution._step(_unsent(name, arguments), "macos") == step


def test_typing_that_may_follow_a_picture_never_replaces_it() -> None:
    call = _unsent("local.type", {"window": "7", "text": "Hi"})
    assert ConnectorExecution._step(replace(call, shows_picture=True), "android") is None


def test_the_home_key_of_a_phone_leaves_the_window_unread() -> None:
    call = _unsent("local.key", {"window": "7", "keys": ["super"]})
    assert ConnectorExecution._step(call, "android") is None
    assert ConnectorExecution._step(call, "linux") == {"do": "key", "keys": ["super"]}


async def test_a_bot_cannot_put_a_queue_or_another_conversation_into_an_ordinary_action(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """The tool gate was asked about one click, never about these keys."""
    phone = await _phone(database, app_pool, "local.click")
    smuggled: dict[str, object] = {
        "window": "7",
        "element": "e4",
        "steps": [{"do": "type", "element": "e2", "text": "Hi"}],
        "run": uuid4().hex,
        "conversation": uuid4().hex,
        "bot": "Someone else",
    }
    for shows_screen in (False, True):
        call = phone.call("local.click", smuggled, shows_screen=shows_screen)
        computer: Any = type("Computer", (), {"bot_name": "Helper"})()
        assert ConnectorExecution._request(call, computer) == {
            "window": "7",
            "element": "e4",
            "run": phone.seed.run.hex,
            "conversation": phone.seed.thread.hex,
            "bot": "Helper",
            # Asks for the picture that only the person sees.
            "frame": True,
        }
    _, jobs = await phone.run(
        phone.call("local.click", smuggled, shows_screen=False),
        lambda kind, request: ({"done": True}, False),
    )
    assert [kind for kind, _ in jobs] == ["screen_click"]


async def test_a_window_without_words_answers_with_its_picture(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.key")
    picture = _jpeg()

    def reply(kind: str, request: dict[str, Any]) -> tuple[object, bool]:
        if kind == "screen_queue":
            return {"ran": 1, "stop": "done", "note": "No accessibility tree."}, False
        return {"width": 64, "height": 32, "tree": None}, False

    arguments: dict[str, object] = {"window": "7", "keys": ["down"]}
    outcome, jobs = await phone.run(
        phone.call("local.key", arguments, shows_picture=True), reply, picture
    )
    assert [kind for kind, _ in jobs] == ["screen_queue", "screen_look"]
    assert jobs[1][1]["quality"] == 85
    assert outcome.picture == (picture, "image/jpeg")
    assert _value(outcome) == {
        "computer": "Mac mini",
        "done": True,
        "screen": {"window": "7", "picture": {"width": 64, "height": 32}},
    }


async def test_words_that_come_with_the_picture_replace_the_element_ids(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")

    def reply(kind: str, request: dict[str, Any]) -> tuple[object, bool]:
        if kind == "screen_queue":
            return {"ran": 1, "stop": "done", "note": "No accessibility tree."}, False
        return {"width": 64, "height": 32, "tree": "[e1] button Pay"}, False

    outcome, _ = await phone.run(
        phone.call("local.click", {"window": "7", "element": "e4"}, shows_picture=True),
        reply,
        _jpeg(),
    )
    screen = _value(outcome)["screen"]
    assert screen["tree"] == "[e1] button Pay" and "replace all earlier" in screen["ids"]
    assert screen["picture"] == {"width": 64, "height": 32} and outcome.picture is not None


async def test_an_action_that_broke_off_is_not_called_undone(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    assert FAILED_SENTENCE == "The screen could not do that."
    phone = await _phone(database, app_pool, "local.click")
    outcome, jobs = await phone.run(
        phone.call("local.click", {"window": "7", "element": "e4"}),
        lambda kind, request: ({"ran": 0, "stop": "refused", "note": FAILED_SENTENCE}, False),
    )
    assert outcome.is_error and len(jobs) == 1
    assert "did not confirm the action" in _value(outcome)["error"]


async def test_a_reading_that_failed_does_not_sound_as_if_the_action_had(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    outcome, _ = await phone.run(
        phone.call("local.click", {"window": "7", "element": "e4"}),
        lambda kind, request: ({"ran": 1, "stop": "done", "note": "That did not work."}, False),
    )
    value = _value(outcome)
    assert value["done"] is True and not outcome.is_error
    assert "The action was done" in value["note"] and "Do not repeat" in value["note"]
    assert value["note"].endswith("That did not work.")


async def test_an_action_at_a_point_answers_with_the_next_picture(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    picture = _jpeg()
    outcome, jobs = await phone.run(
        phone.call("local.click", {"window": "7", "x": 10, "y": 20}, shows_picture=True),
        lambda kind, request: _SEEN,
        picture,
    )

    assert outcome.picture == (picture, "image/jpeg")
    assert _value(outcome) == {
        "computer": "Mac mini",
        "done": True,
        "screen": {"window": "7", "picture": {"width": 64, "height": 32}},
    }
    ((kind, request),) = jobs
    assert kind == "screen_queue"
    assert request["steps"] == [{"do": "click", "x": 10, "y": 20}]
    # A game has no words to show that it changed, and a PNG of it takes far longer to arrive.
    assert (request["picture"], request["quality"], request["settleMs"]) == (True, 85, 400)


@pytest.mark.parametrize("picture", [None, _jpeg(20, 20)])
async def test_a_missing_or_misfit_picture_never_makes_a_done_action_a_failure(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, picture: bytes | None
) -> None:
    phone = await _phone(database, app_pool, "local.scroll")
    outcome, jobs = await phone.run(
        phone.call(
            "local.scroll",
            {"window": "7", "direction": "down", "x": 10, "y": 20},
            shows_picture=True,
        ),
        lambda kind, request: _SEEN,
        picture,
    )
    assert not outcome.is_error and outcome.picture is None
    value = _value(outcome)
    assert value["done"] is True and "screen" not in value
    assert "Do not repeat" in value["note"]
    assert len(jobs) == 1


async def test_an_action_without_leave_to_read_stays_an_ordinary_job(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    outcome, jobs = await phone.run(
        phone.call("local.click", {"window": "7", "element": "e4"}, shows_screen=False),
        lambda kind, request: ({"done": True}, False),
    )
    assert [kind for kind, _ in jobs] == ["screen_click"]
    assert _value(outcome) == {"computer": "Mac mini", "done": True}


@pytest.mark.parametrize(
    ("platform", "sentence"),
    [
        ("android", "This phone does not support job kind 'screen_queue'."),
        (
            "macos",
            "This connector does not do screen_queue jobs. Update the connector on this computer.",
        ),
        ("windows", "Unknown job kind."),
    ],
)
async def test_an_older_computer_is_asked_the_ordinary_way(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, platform: str, sentence: str
) -> None:
    phone = await _phone(database, app_pool, "local.click", platform=platform)

    def reply(kind: str, request: dict[str, Any]) -> tuple[object, bool]:
        return ({"error": sentence}, True) if kind == "screen_queue" else ({"done": True}, False)

    outcome, jobs = await phone.run(
        phone.call("local.click", {"window": "7", "element": "e4"}), reply
    )
    assert [kind for kind, _ in jobs] == ["screen_queue", "screen_click"]
    assert _value(outcome) == {"computer": "Mac mini", "done": True}


_DRAG = {"element": "t3", "toX": 5, "toY": 6}
_DRAG_STEP: dict[str, object] = {
    "do": "touch",
    "strokes": [{"points": [{"element": "t3"}, {"x": 5, "y": 6}], "ms": 500}],
}


@pytest.mark.parametrize(
    ("platform", "given", "step"),
    [
        ("macos", _DRAG, _DRAG_STEP),
        (
            "android",
            {"x": 1, "y": 2, "toElement": "9"},
            {
                "do": "touch",
                "strokes": [
                    {"points": [{"x": 1, "y": 2}, {"element": "9"}], "ms": 500, "holdMs": 650}
                ],
            },
        ),
        (
            "macos",
            {"element": "4", "holding": ["super"]},
            {"do": "click_holding", "element": "4", "keys": ["super"]},
        ),
        ("macos", {"menu": ["File", "Save"]}, {"do": "menu", "path": ["File", "Save"]}),
    ],
)
async def test_more_than_a_click_is_a_step_of_its_own(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    platform: str,
    given: dict[str, object],
    step: dict[str, object],
) -> None:
    phone = await _phone(database, app_pool, "local.click", platform=platform)
    outcome, jobs = await phone.run(
        phone.call("local.click", {"window": "7", **given}), lambda kind, request: _DONE
    )
    ((kind, request),) = jobs
    assert kind == "screen_queue" and request["steps"] == [step]
    assert _value(outcome)["done"] is True and _value(outcome)["screen"]["tree"] == _TREE


async def test_more_than_a_click_without_leave_to_read_keeps_the_screen_back(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click", platform="macos")
    call = phone.call(
        "local.click", {"window": "7", **_DRAG}, shows_screen=False, shows_picture=True
    )
    outcome, jobs = await phone.run(call, lambda kind, request: _DONE)
    ((kind, request),) = jobs
    assert kind == "screen_queue" and request["picture"] is False
    # Another call of the same reply may name an element by the numbers of the last look.
    assert request["read"] is False and "settleMs" not in request
    assert _value(outcome)["done"] is True
    # This computer read the window all the same.
    assert "Look at it again" in _value(outcome)["note"]
    unread = {"ran": 1, "stop": "done", "note": "The screen could not do that."}
    outcome, _ = await phone.run(call, lambda kind, request: (unread, False))
    assert _value(outcome)["done"] is True and "could not" not in _value(outcome)["note"]
    kept, _ = await phone.run(call, lambda kind, request: ({"ran": 1, "stop": "done"}, False))
    assert _value(kept) == {"computer": "Mac mini", "done": True}
    assert outcome.picture is None and _TREE not in str(outcome.result)


@pytest.mark.parametrize("may_read", [True, False])
async def test_names_of_an_app_go_only_to_a_bot_that_may_read_the_screen(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, may_read: bool
) -> None:
    missed = {"note": "No menu item has that name.", "names": ["Secret plan.txt"]}
    phone = await _phone(database, app_pool, "local.click", platform="macos")
    call = phone.call("local.click", {"window": "7", "menu": ["File", "x"]}, shows_screen=may_read)
    outcome, _ = await phone.run(
        call, lambda kind, request: ({"ran": 0, "stop": "refused", **missed}, False)
    )
    assert _value(outcome)["note"] == missed["note"]
    assert ("names" in _value(outcome)) is may_read


async def test_names_of_choices_stay_back_from_a_bot_that_only_types(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.type", platform="macos")
    missed = {"done": False, "note": "That is not one of the choices.", "names": ["Secret"]}
    outcome, jobs = await phone.run(
        phone.call("local.type", {"window": "7", "element": "4", "text": "x"}, shows_screen=False),
        lambda kind, request: (missed, False),
    )
    assert [kind for kind, _ in jobs] == ["screen_type"]
    assert _value(outcome) == {
        "computer": "Mac mini",
        "done": False,
        "note": "That is not one of the choices.",
    }


async def test_extras_that_are_null_leave_a_plain_click(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click", platform="macos")
    given: dict[str, object] = {"window": "7", "element": "4", "toElement": None, "menu": None}
    given |= {"x": None, "y": None, "toX": None}
    _, jobs = await phone.run(phone.call("local.click", given), lambda kind, request: _DONE)
    ((_, request),) = jobs
    assert request["steps"] == [{"do": "click", "element": "4"}]
    assert request["picture"] is False


async def test_a_computer_that_does_not_know_the_step_says_to_update(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click", platform="macos")
    note = {"ran": 0, "stop": "refused", "note": "The job came without what it needs."}
    outcome, _ = await phone.run(
        phone.call("local.click", {"window": "7", "menu": ["File", "Save"]}),
        lambda kind, request: (note, False),
    )
    assert outcome.is_error and "Update DroverHand on this computer" in str(outcome.result)


async def test_an_older_computer_never_does_a_plain_click_instead(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click", platform="windows")
    outcome, jobs = await phone.run(
        phone.call("local.click", {"window": "7", **_DRAG}),
        lambda kind, request: ({"error": "Unknown job kind."}, True),
    )
    assert [kind for kind, _ in jobs] == ["screen_queue"]
    assert outcome.is_error and "Update DroverHand on this computer" in str(outcome.result)


@pytest.mark.parametrize(
    ("platform", "given"),
    [
        ("macos", {"element": "4", "toElement": "5", "holding": ["super"]}),
        ("macos", {"element": "4", "menu": ["File", "Save"]}),
        ("macos", {"menu": ["File", "Save"], "double": True}),
        ("macos", {"toElement": "5"}),
        ("macos", {"element": "", "toElement": "5"}),
        ("macos", {"element": "4", "toElement": " "}),
        ("macos", {"element": "4", "toElement": "5", "button": "right"}),
        ("macos", {"element": "4", "holding": ["super"], "button": "right"}),
        ("android", {"element": "4", "holding": ["super"]}),
        ("android", {"menu": ["File", "Save"]}),
    ],
)
def test_a_click_that_asks_for_two_things_is_not_sent(
    platform: str, given: dict[str, object]
) -> None:
    assert isinstance(_more_than_a_click(given, platform), str)


@pytest.mark.parametrize(
    ("result", "is_error", "expected"),
    [
        (
            {"ran": 0, "stop": "refused", "note": "That element is gone.", "tree": _TREE},
            False,
            {"done": False, "note": "That element is gone."},
        ),
        # The phone was paused right after the action, so it ran and nothing was read.
        (
            {"ran": 1, "stop": "refused", "note": "Paused.", "reason": "paused"},
            False,
            {"done": True, "note": "Paused.", "reason": "paused"},
        ),
        ({"error": "The phone is locked."}, True, {"error": "The phone is locked."}),
        # A paused or busy computer refuses the whole job, as it refuses an ordinary one.
        (
            {"done": False, "note": "Paused.", "reason": "paused"},
            False,
            {"done": False, "note": "Paused.", "reason": "paused"},
        ),
        ({"ran": 0, "stop": "done"}, False, None),
        ({"stop": "done"}, False, None),
        ({"ran": 2, "stop": "done"}, False, None),
    ],
)
async def test_an_action_is_never_sent_twice_and_never_called_done_without_proof(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    result: dict[str, object],
    is_error: bool,
    expected: dict[str, object] | None,
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    outcome, jobs = await phone.run(
        phone.call("local.click", {"window": "7", "element": "e4"}),
        lambda kind, request: (result, is_error),
    )
    assert len(jobs) == 1
    value = _value(outcome)
    if expected is None:
        assert outcome.is_error and "Read the window before trying again" in value["error"]
        return
    assert outcome.is_error is is_error
    assert ("screen" in value) is ("tree" in result)
    assert {k: v for k, v in value.items() if k not in ("computer", "screen")} == expected


async def test_a_long_screen_is_cut_at_a_line(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.click")
    lines = [f'e{number} Button "Message {number}" at 20,40' for number in range(1, 600)]
    outcome, _ = await phone.run(
        phone.call("local.click", {"window": "7", "element": "e4"}),
        lambda kind, request: ({"ran": 1, "stop": "done", "tree": "\n".join(lines)}, False),
    )
    screen = _value(outcome)["screen"]
    kept = screen["tree"].split("\n")
    assert screen["truncated"] is True and len(screen["tree"]) <= 8_000
    assert kept == lines[: len(kept)] and len(kept) > 100


async def test_an_app_opened_on_a_phone_answers_with_its_window(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.open")

    def reply(kind: str, request: dict[str, Any]) -> tuple[object, bool]:
        if kind == "screen_open":
            return {"done": True, "note": "Opened Messages."}, False
        if kind == "screen_windows":
            return {
                "platform": "android",
                "windows": [
                    {"id": "3", "app": None, "usable": False},
                    {"id": "9", "app": "Messages", "packageName": "org.example.sms"},
                ],
            }, False
        return {"window": request["window"], "tree": _TREE}, False

    outcome, jobs = await phone.run(phone.call("local.open", {"app": "messages"}), reply)
    assert [kind for kind, _ in jobs] == ["screen_open", "screen_windows", "screen_tree"]
    value = _value(outcome)
    assert value["done"] is True and value["window"] == "9"
    assert value["screen"]["tree"] == _TREE and jobs[2][1]["window"] == "9"


@pytest.mark.parametrize("failing", ["screen_windows", "screen_tree"])
async def test_a_failed_reading_never_makes_an_opened_app_a_failure(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, failing: str
) -> None:
    phone = await _phone(database, app_pool, "local.open")

    def reply(kind: str, request: dict[str, Any]) -> tuple[object, bool]:
        if kind == failing:
            return {"error": "No."}, True
        if kind == "screen_windows":
            return {"windows": [{"id": "9", "app": "Messages"}]}, False
        return {"done": True}, False

    outcome, jobs = await phone.run(phone.call("local.open", {"app": "Messages"}), reply)
    assert jobs[-1][0] == failing and not outcome.is_error
    value = _value(outcome)
    assert value["done"] is True and "screen" not in value
    assert value.get("window") == ("9" if failing == "screen_tree" else None)


@pytest.mark.parametrize(
    ("arguments", "opened"),
    [
        ({"link": "https://example.test"}, {"done": True}),
        ({"app": "Messages"}, {"done": False, "note": "No such app."}),
    ],
)
async def test_nothing_is_read_after_a_link_or_an_app_that_did_not_open(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    arguments: dict[str, object],
    opened: dict[str, object],
) -> None:
    phone = await _phone(database, app_pool, "local.open")
    outcome, jobs = await phone.run(
        phone.call("local.open", arguments), lambda kind, request: (opened, False)
    )
    assert len(jobs) == 1 and _value(outcome) == {"computer": "Mac mini", **opened}


@pytest.mark.parametrize(
    ("action", "shows_screen", "read"),
    [("click", True, True), ("click", False, None), ("read", True, None), ("tabs", True, None)],
)
def test_a_browser_is_asked_for_the_page_an_action_left(
    action: str, shows_screen: bool, read: bool | None
) -> None:
    call = _unsent("local.browser", {"action": action}, shows_screen=shows_screen)
    computer: Any = type("Computer", (), {"bot_name": "Helper"})()
    assert ConnectorExecution._request(call, computer).get("read") is read


def test_a_look_asks_for_a_small_picture_and_a_tree_for_none() -> None:
    computer: Any = type("Computer", (), {"bot_name": "Helper"})()

    def quality(**arguments: object) -> object:
        call = _unsent("local.look", {"window": "7", **arguments})
        return ConnectorExecution._request(call, computer).get("quality")

    assert quality() == 85
    assert quality(treeOnly=True) is None


@pytest.mark.parametrize("sees", [True, False])
async def test_a_tab_used_by_its_picture_brings_the_next_one_back(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, sees: bool
) -> None:
    phone = await _phone(database, app_pool, "local.browser", platform="browser")
    size = {"width": 64, "height": 32, "cssWidth": 64, "cssHeight": 32}
    page = {"title": "Game", "url": "https://example.test/", "tree": "", "picture": dict(size)}
    call = phone.call(
        "local.browser", {"action": "click", "tab": 3, "x": 10, "y": 20}, shows_picture=sees
    )
    outcome, jobs = await phone.run(
        call, lambda kind, request: ({"done": True, "page": page}, False), _jpeg()
    )
    assert not outcome.is_error, outcome.result
    ((_, request),) = jobs
    assert request["read"] is True and request.get("picture") is (True if sees else None)
    # A picture nobody asked for never reaches the model, nor does a word of it.
    assert (outcome.picture is not None) is sees
    assert _value(outcome)["result"]["page"].get("picture") == (size if sees else None)


async def test_a_page_does_not_speak_of_a_picture_that_never_came(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    phone = await _phone(database, app_pool, "local.browser", platform="browser")
    page = {"title": "Game", "url": "https://example.test/", "tree": "", "picture": {"width": 64}}
    outcome, _ = await phone.run(
        phone.call(
            "local.browser", {"action": "click", "tab": 3, "x": 1, "y": 2}, shows_picture=True
        ),
        lambda kind, request: ({"done": True, "page": page}, False),
    )
    shown = _value(outcome)["result"]
    assert outcome.picture is None and shown["done"] is True and "picture" not in shown["page"]


async def _gated(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, look: str | None
) -> tuple[Phone, Governor, ToolCallRequest]:
    """A bot that may click, and may look as `look` says, about to click in a run."""
    phone = await _phone(database, app_pool, "local.click")
    seed = phone.seed
    await database.execute("DELETE FROM tool_calls WHERE id=$1", seed.call)
    if look is not None:
        reads = uuid4()
        await database.execute(
            """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
                 definition_hash,sensitivity,state,first_seen_at,last_seen_at)
               VALUES($1,$2,'builtin','local.look','Look','Looks.','{}',$3,'read','available',
                 now(),now())""",
            reads,
            seed.space,
            _definition("local.look"),
        )
        await database.execute(
            """INSERT INTO tool_grants(space_id,bot_id,tool_id,effect,review_state,
                 granted_by_user_id,is_direct) VALUES($1,$2,$3,$4,'current',$5,true)""",
            seed.space,
            seed.bot,
            reads,
            look,
            seed.owner,
        )
    claim = Claim(seed.run, seed.space, seed.owner, "worker", 1, seed.thread, seed.bot, seed.owner)
    claim.calls.stored.update({"click": uuid4(), "earlier": uuid4()})
    request = ToolCallRequest(
        str(seed.run),
        "click",
        str(seed.tool),
        "local_click",
        {"computer": "Mac mini", "window": "7", "element": "e4"},
        False,
    )
    return phone, Governor(app_pool, claim), request


async def _rule(database: asyncpg.Connection[Any], seed: Seed) -> None:
    await database.execute(
        """INSERT INTO bot_rules(id,space_id,bot_id,name,enabled,position,checkpoint,effect,
             conditions)
           VALUES($1,$2,$3,'Codes',true,0,'after_tool','redact',
             '[{"kind":"text_contains","entries":["launch codes"]}]')""",
        uuid4(),
        seed.space,
        seed.bot,
    )


@pytest.mark.parametrize(
    ("look", "together", "rule", "shown"),
    [
        ("allow", False, False, True),
        # A grant to click is not a grant to read.
        ("ask", False, False, False),
        (None, False, False, False),
        # A second action of the same reply names its element by the numbers of the last reading.
        ("allow", True, False, False),
        # A rule judges the results of one tool, so the reading stays a call of its own.
        ("allow", False, True, False),
    ],
)
async def test_the_gate_decides_whether_an_action_may_answer_with_the_screen(
    database: asyncpg.Connection[Any],
    app_pool: DatabasePool,
    look: str | None,
    together: bool,
    rule: bool,
    shown: bool,
) -> None:
    phone, governor, request = await _gated(database, app_pool, look)
    seed = phone.seed
    if rule:
        await _rule(database, seed)
    if together:
        stored = governor.claim.calls.stored
        stored["beside"] = stored["click"]
    work = asyncio.create_task(governor.invoke(request))
    jobs = await phone.answer(
        work, lambda kind, _: _DONE if kind == "screen_queue" else ({"done": True}, False)
    )
    outcome = await work
    assert not outcome.is_error, outcome.result
    assert [kind for kind, _ in jobs] == ["screen_queue" if shown else "screen_click"]
    assert ("screen" in _value(outcome)) is shown


@pytest.mark.parametrize("change", ["ask", "rule"])
async def test_leave_to_read_that_was_taken_back_meanwhile_keeps_the_screen_from_the_model(
    database: asyncpg.Connection[Any], app_pool: DatabasePool, change: str
) -> None:
    phone, governor, request = await _gated(database, app_pool, "allow")
    seed = phone.seed
    work = asyncio.create_task(governor.invoke(request))
    job = None
    while job is None:
        job = await phone.broker.claim(phone.paired.identity, wait_seconds=0.2)
    assert job.kind == "screen_queue"
    if change == "ask":
        await database.execute(
            """UPDATE tool_grants SET effect='ask' WHERE bot_id=$1 AND tool_id IN(
                 SELECT id FROM tools WHERE space_id=$2 AND name='local.look')""",
            seed.bot,
            seed.space,
        )
    else:
        await _rule(database, seed)
    await phone.broker.result(
        phone.paired.identity,
        job.id,
        ConnectorJobResultRequest(claimId=job.claimId, result=_DONE[0]),
    )
    outcome = await work
    assert not outcome.is_error, outcome.result
    assert _value(outcome) == {"computer": "Mac mini", "done": True}


async def test_a_run_tainted_while_a_click_is_answered_keeps_the_answer(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    """The offer of a longer approval follows what the run has read. The grant is the same."""
    phone, governor, request = await _gated(database, app_pool, None)
    await database.execute("UPDATE tool_grants SET effect='ask' WHERE tool_id=$1", phone.seed.tool)
    asked = ApprovalRequested(
        "approval", request.call_id, request.tool_name, json.dumps(request.arguments)
    )
    await governor.wait(asked)
    await database.execute(
        "UPDATE tool_calls SET status='approved',decided_by_user_id=$1", phone.seed.owner
    )
    work = asyncio.create_task(governor.invoke(replace(request, approved=True)))
    job = None
    while job is None:
        job = await phone.broker.claim(phone.paired.identity, wait_seconds=0.2)
    # A call beside it brought a web page back.
    await database.execute("UPDATE runs SET tainted=true WHERE id=$1", phone.seed.run)
    await phone.broker.result(
        phone.paired.identity,
        job.id,
        ConnectorJobResultRequest(claimId=job.claimId, result={"done": True}),
    )
    outcome = await work
    assert not outcome.is_error, outcome.result
