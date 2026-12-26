"""What every memory provider must do, ported from
tests/Drover.Adapters.Conformance/Memory/MemoryProviderConformance.cs.

The suite proves isolation per bot, per person and per space, bounded recall, conversation and
person forgetting, GUID-only identifiers, and secret-free errors. An adapter joins by giving a rig
that starts its provider with a key, offline.

Differences from the .NET protocol, so a reader can map one to the other:

- A ``MemoryScope`` is the four ids the Python calls take: ``remember(space, person, bot, thread,
  turns)``, ``recall(space, person, bot, sources, query, maximum)`` and ``forget(space, person,
  thread)``, where ``thread=None`` is ``ForgetPerson``.
- ``recall`` is always given its source threads. .NET reads the current thread's active state from
  the provider when ``SourceThreadIds`` is null; the Python feed reads the source threads from
  DroverHand's own database (``drover.worker.feed.sources``), so the suite passes the scope's
  thread, which is what that null means.
- ``recall`` answers text, not ``MemoryRecall``; ``CombinedText`` is that text, and the bound is on
  its length.
- ``MemoryProviderException.Failure`` is ``drover.worker.feed.unavailable_reason`` of the error the
  provider raised: the one place Python names the failure it reports.
- A cancellation token is asyncio cancellation of the task that calls.
"""

from __future__ import annotations

import asyncio
import secrets
import traceback
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from drover.ids import uuid7
from drover.memory.provider import MemoryProvider
from drover.worker.feed import unavailable_reason


class MemoryFailure(StrEnum):
    """MemoryFailure; the value is what ``unavailable_reason`` names it."""

    INVALID_KEY = "invalid_key"
    RETRY_LATER = "retry_later"
    OUT_OF_CREDIT = "out_of_credit"
    UNREACHABLE = "unreachable"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class MemoryUnderTest:
    """MemoryProviderUnderTest: the provider, its key, the identifiers it sent, and a switch that
    makes the provider fail as the given failure (None to answer normally)."""

    provider: MemoryProvider
    api_key: str
    sent_identifiers: Callable[[], Sequence[str]]
    fail_with: Callable[[MemoryFailure | None], None]
    clean_up: Callable[[], None] = lambda: None
    """What the service does by itself some time after it took a request to forget. Nothing, for one
    whose answer means that the text is gone."""


type Rig = Callable[[str], AbstractAsyncContextManager[MemoryUnderTest]]


@dataclass(frozen=True, slots=True)
class Scope:
    space: UUID
    bot: UUID
    person: UUID
    thread: UUID


def _scope(space: UUID | None = None, bot: UUID | None = None, person: UUID | None = None) -> Scope:
    return Scope(space or uuid7(), bot or uuid7(), person or uuid7(), uuid7())


_NOW = datetime.now(UTC)


def _at(seconds: int) -> str:
    return (_NOW + timedelta(seconds=seconds)).isoformat()


async def _remember(subject: MemoryUnderTest, scope: Scope, *turns: tuple[str, str, int]) -> None:
    """Each turn is (speaker, text, seconds after now): "person" or "bot" as MemorySpeaker."""
    await subject.provider.remember(
        scope.space,
        scope.person,
        scope.bot,
        scope.thread,
        [
            (scope.person if speaker == "person" else scope.bot, text, _at(seconds))
            for speaker, text, seconds in turns
        ],
    )


async def _recall(subject: MemoryUnderTest, scope: Scope, query: str, maximum: int = 4000) -> str:
    return (
        await subject.provider.recall(
            scope.space, scope.person, scope.bot, [scope.thread], query, maximum
        )
    ).strip()


async def _forget_conversation(subject: MemoryUnderTest, scope: Scope) -> None:
    await subject.provider.forget(scope.space, scope.person, scope.thread)


async def _forget_person(subject: MemoryUnderTest, space: UUID, person: UUID) -> None:
    await subject.provider.forget(space, person, None)


def new_api_key() -> str:
    return f"mem-test-{secrets.token_hex(20).upper()}"


async def the_provider_has_a_kind_and_a_name(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        kind = subject.provider.kind
        assert kind and kind == kind.strip().lower(), "the setting is read in lower case"
        assert subject.provider.name.strip()


# Isolation


async def what_bot_a_was_told_is_not_recalled_for_bot_b(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        space, person = uuid7(), uuid7()
        bot_a, bot_b = _scope(space, person=person), _scope(space, person=person)
        await _remember(
            subject,
            bot_a,
            ("person", "I prefer oolong tea in the morning.", 0),
            ("bot", "I will keep oolong tea in mind.", 1),
        )

        assert "oolong" in await _recall(subject, bot_a, "What do I drink?")
        assert "oolong" not in await _recall(subject, bot_b, "What do I drink?")


async def what_person_1_said_is_never_recalled_for_person_2(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        space, bot = uuid7(), uuid7()
        person_1, person_2 = _scope(space, bot), _scope(space, bot)
        await _remember(
            subject,
            person_1,
            ("person", "My favorite trail is Cascade Ridge.", 0),
            ("bot", "Cascade Ridge sounds great.", 1),
        )

        assert "Cascade Ridge" in await _recall(subject, person_1, "Where do I hike?")
        assert "Cascade Ridge" not in await _recall(subject, person_2, "Where do I hike?")


async def what_was_said_in_space_1_is_never_recalled_in_space_2(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        bot, person = uuid7(), uuid7()
        space_1, space_2 = _scope(bot=bot, person=person), _scope(bot=bot, person=person)
        await _remember(
            subject,
            space_1,
            ("person", "Our office is in Bergen.", 0),
            ("bot", "Noted Bergen.", 1),
        )

        assert "Bergen" in await _recall(subject, space_1, "Where is the office?")
        assert "Bergen" not in await _recall(subject, space_2, "Where is the office?")


# Bounds and forgetting


async def recall_respects_max_characters(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        scope = _scope()
        for index in range(8):
            await _remember(
                subject,
                scope,
                (
                    "person",
                    (
                        f"Fact number {index}: prefers detail level {index} with extra context"
                        " for length."
                    ),
                    index * 2,
                ),
                ("bot", f"Acknowledged detail level {index}.", index * 2 + 1),
            )

        limit = 120
        recalled = await subject.provider.recall(
            scope.space, scope.person, scope.bot, [scope.thread], "What do you know?", limit
        )

        assert recalled, "eight remembered facts recall something"
        assert len(recalled) <= limit


async def a_forgotten_conversation_contributes_nothing_afterwards(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        space, bot, person = uuid7(), uuid7(), uuid7()
        forgotten, kept = _scope(space, bot, person), _scope(space, bot, person)
        await _remember(
            subject,
            forgotten,
            ("person", "I am planning a surprise party on Elm Street.", 0),
            ("bot", "I will keep that in mind.", 1),
        )
        await _remember(
            subject,
            kept,
            ("person", "I build wooden kayaks on weekends.", 2),
            ("bot", "That is a great craft.", 3),
        )

        await _forget_conversation(subject, forgotten)
        recalled = await _recall(subject, kept, "What do you know?")

        assert "Elm Street" not in recalled
        assert "kayaks" in recalled


async def forgotten_text_is_gone(rig: Rig) -> None:
    """Asked for by name, which DroverHand never does: it asks only about conversations it has."""
    async with rig(new_api_key()) as subject:
        space, bot, person = uuid7(), uuid7(), uuid7()
        forgotten, kept = _scope(space, bot, person), _scope(space, bot, person)
        await _remember(subject, forgotten, ("person", "The safe code is 7741.", 0))
        await _remember(subject, kept, ("person", "I keep bees.", 1))
        assert "7741" in await _recall(subject, forgotten, "What is the safe code?")

        await _forget_conversation(subject, forgotten)
        subject.clean_up()

        async def of_both(query: str) -> str:
            return await subject.provider.recall(
                space, person, bot, [forgotten.thread, kept.thread], query, 4000
            )

        assert await _recall(subject, forgotten, "What is the safe code?") == ""
        assert "7741" not in await of_both("What is the safe code?")
        assert "bees" in await of_both("What do I keep?")

        await _forget_person(subject, space, person)
        subject.clean_up()
        assert await of_both("What do I keep?") == ""


async def a_forgotten_person_gets_nothing_back(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        space, bot_a, bot_b, person_1, person_2 = uuid7(), uuid7(), uuid7(), uuid7(), uuid7()
        person_1_bot_a = _scope(space, bot_a, person_1)
        person_1_bot_b = _scope(space, bot_b, person_1)
        person_2_bot_a = _scope(space, bot_a, person_2)
        await _remember(subject, person_1_bot_a, ("person", "I play cello in a quartet.", 0))
        await _remember(subject, person_1_bot_b, ("person", "I live near Harbor Point.", 1))
        await _remember(subject, person_2_bot_a, ("person", "I collect vintage maps.", 2))

        await _forget_person(subject, space, person_1)

        assert await _recall(subject, person_1_bot_a, "Anything?") == ""
        assert await _recall(subject, person_1_bot_b, "Anything?") == ""
        assert "vintage maps" in await _recall(subject, person_2_bot_a, "Anything?")


async def forgetting_twice_or_forgetting_what_was_never_remembered_succeeds(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        space, bot, person = uuid7(), uuid7(), uuid7()
        remembered, unknown = _scope(space, bot, person), _scope(space, bot, person)
        await _remember(subject, remembered, ("person", "I bake sourdough on Sundays.", 0))

        await _forget_conversation(subject, remembered)
        await _forget_conversation(subject, remembered)
        await _forget_conversation(subject, unknown)
        await _forget_person(subject, space, person)
        await _forget_person(subject, space, person)
        await _forget_person(subject, space, uuid7())

        assert await _recall(subject, remembered, "Anything?") == ""


async def forgetting_a_person_in_one_space_keeps_what_they_said_in_another(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        bot, person = uuid7(), uuid7()
        space_1, space_2 = _scope(bot=bot, person=person), _scope(bot=bot, person=person)
        await _remember(subject, space_1, ("person", "In space one I prefer dark roast coffee.", 0))
        await _remember(subject, space_2, ("person", "In space two I prefer green tea.", 1))

        await _forget_person(subject, space_1.space, person)

        assert await _recall(subject, space_1, "Drinks?") == ""
        assert "green tea" in await _recall(subject, space_2, "Drinks?")


# Identifiers and secrets


def _is_guid_identifier(value: str) -> bool:
    """A bare GUID, or a colon-delimited composite of GUIDs: never a name, email or bot name."""
    if not value.strip():
        return False
    try:
        for segment in value.split(":"):
            UUID(segment)
    except ValueError:
        return False
    return True


async def ids_sent_to_the_provider_are_guids_only(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        scope = _scope()
        await _remember(subject, scope, ("person", "Hello there.", 0), ("bot", "Hello back.", 1))
        await _recall(subject, scope, "Hello?")
        await _forget_conversation(subject, scope)
        await _forget_person(subject, scope.space, scope.person)

        sent = list(subject.sent_identifiers())
        assert sent, "the test harness must record the identifiers sent to the provider"
        assert all(_is_guid_identifier(item) for item in sent), sent


def the_key_is_in_no_exception_message(
    failure: MemoryFailure,
) -> Callable[[Rig], Awaitable[None]]:
    async def check(rig: Rig) -> None:
        api_key = new_api_key()
        async with rig(api_key) as subject:
            subject.fail_with(failure)
            scope = _scope()
            calls: list[Callable[[], Awaitable[object]]] = [
                lambda: _remember(subject, scope, ("person", "Secret turn.", 0)),
                lambda: _recall(subject, scope, "Question?"),
                lambda: _forget_conversation(subject, scope),
                lambda: _forget_person(subject, scope.space, scope.person),
            ]
            for call in calls:
                try:
                    await call()
                except Exception as error:  # noqa: BLE001 - any error is checked below
                    thrown: Exception = error
                else:
                    raise AssertionError(f"{failure} did not fail the call")
                assert unavailable_reason(thrown) == failure.value
                assert str(thrown).strip()
                assert api_key not in str(thrown)
                assert api_key not in repr(thrown)
                assert api_key not in "".join(traceback.format_exception(thrown))

    return check


async def cancellation_throws_and_is_never_reported_as_a_provider_failure(rig: Rig) -> None:
    async with rig(new_api_key()) as subject:
        scope = _scope()
        call = asyncio.ensure_future(_recall(subject, scope, "Hello?"))
        call.cancel()

        try:
            await call
        except asyncio.CancelledError as error:
            # The feed reports only Exception subclasses as a provider failure.
            assert not isinstance(error, Exception)
        else:
            raise AssertionError("a cancelled recall answered")


CHECKS: dict[str, Callable[[Rig], Awaitable[None]]] = {
    "The_provider_has_a_kind": the_provider_has_a_kind_and_a_name,
    "What_bot_A_was_told_by_a_person_is_not_recalled_for_bot_B_with_the_same_person": (
        what_bot_a_was_told_is_not_recalled_for_bot_b
    ),
    "What_person_1_said_is_never_recalled_for_person_2": (
        what_person_1_said_is_never_recalled_for_person_2
    ),
    "What_was_said_in_space_1_is_never_recalled_in_space_2": (
        what_was_said_in_space_1_is_never_recalled_in_space_2
    ),
    "Recall_respects_MaxCharacters": recall_respects_max_characters,
    "A_forgotten_conversation_contributes_nothing_afterwards": (
        a_forgotten_conversation_contributes_nothing_afterwards
    ),
    "Forgotten_text_is_gone": forgotten_text_is_gone,
    "A_forgotten_person_gets_nothing_back": a_forgotten_person_gets_nothing_back,
    "Forgetting_twice_or_forgetting_what_was_never_remembered_succeeds": (
        forgetting_twice_or_forgetting_what_was_never_remembered_succeeds
    ),
    "Forgetting_a_person_in_one_space_keeps_what_they_said_in_another": (
        forgetting_a_person_in_one_space_keeps_what_they_said_in_another
    ),
    "Ids_sent_to_the_provider_are_GUIDs_only": ids_sent_to_the_provider_are_guids_only,
    **{
        f"The_key_is_in_no_exception_message[{failure.name}]": (
            the_key_is_in_no_exception_message(failure)
        )
        for failure in MemoryFailure
    },
    "Cancellation_throws_and_is_never_reported_as_a_provider_failure": (
        cancellation_throws_and_is_never_reported_as_a_provider_failure
    ),
}
