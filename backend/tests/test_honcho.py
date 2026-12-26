"""What the memory service is asked, and how its answer reads to a bot. Offline."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest

from drover.memory.facts import bounded
from drover.memory.honcho import Honcho, observations
from drover.memory.provider import MemoryRefused
from drover.policy import DEFAULT, Policy
from drover.providers.transport import SecureTransport

SPACE, PERSON, BOT, THREAD = (uuid4() for _ in range(4))
AT = "2026-12-01T09:00:00+00:00"


@dataclass(frozen=True, slots=True)
class Recording(Honcho):
    """The adapter with its network replaced: each request is kept and answered at once."""

    representation: str = ""
    requests: list[tuple[str, object]] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)

    async def send(
        self, path: str, body: object | None = None, *, missing_ok: bool = False
    ) -> object:
        self.requests.append((path, body))
        if any(path.endswith(end) for end in self.refused):
            raise MemoryRefused(503)
        return {"representation": self.representation}

    def paths(self) -> list[str]:
        return [path.rsplit("/", 1)[1] for path, _ in self.requests]


@asynccontextmanager
async def _service(representation: str = "") -> AsyncIterator[Recording]:
    async with SecureTransport("https://example.invalid", allow_private_network=False) as transport:
        yield Recording(transport, representation=representation)


async def _asked(service: Recording, query: str, maximum: int = 4000) -> dict[str, object]:
    await service.recall(SPACE, PERSON, BOT, [THREAD], query, maximum)
    body = service.requests[-1][1]
    assert isinstance(body, dict)
    return body


def test_each_fact_is_one_text_newest_first_without_the_services_own_layout() -> None:
    representation = (
        "## Explicit Observations\n"
        "\n"
        "[2026-01-05 08:00:00] Likes tea.\n"
        "[2026-03-09 10:11:12] Moved to Lyon,\n"
        "and works from home.\n"
        "\n"
        "## Deductive Observations\n"
        "\n"
        "[2026-02-01 00:00:00] Speaks French.\n"
        "    - Moved to Lyon\n"
        "## Inductive Observations\n"
        "\n"
        "**Pattern** [preference]: Writes in the morning.\n"
    )
    assert observations(representation) == [
        "[2026-03-09] Moved to Lyon, and works from home.",
        "[2026-02-01] Speaks French. - Moved to Lyon",
        "[2026-01-05] Likes tea.",
        "**Pattern** [preference]: Writes in the morning.",
    ]
    assert observations("Likes tea.\n\n  Likes figs.  ") == ["Likes tea.", "Likes figs."]
    assert observations("## Explicit Observations\n\n") == []


def test_facts_are_quoted_told_once_and_those_that_do_not_fit_are_counted() -> None:
    assert bounded(["Likes tea.", "Likes\n tea.", 'Says "hi"\\'], 100) == (
        '- "Likes tea."\n- "Says \\"hi\\"\\\\"'
    )
    facts = [f"Fact number {n} is about this long." for n in range(20)]
    for maximum in range(0, 900, 7):
        text = bounded(facts, maximum)
        assert len(text) <= maximum
        shown = text.count("- ")
        left = 20 - shown
        notice = f"{left} recalled {'fact' if left == 1 else 'facts'} did not fit."
        assert not text or text.endswith(notice) == bool(left)
    # A long fact does not keep a shorter one behind it from being told.
    assert "Likes tea." in bounded(["x" * 500, "Likes tea."], 80)
    assert bounded([], 100) == ""


async def test_facts_name_nobody_by_an_identifier() -> None:
    said = f"## Explicit Observations\n\n[2026-01-05 08:00:00] {PERSON.hex} asked {BOT.hex} for tea"
    async with _service(said) as service:
        text = await service.recall(SPACE, PERSON, BOT, [THREAD], "Tea?", 4000)
    assert text == '- "[2026-01-05] the person asked you for tea"'


async def test_a_long_message_is_searched_by_its_opening() -> None:
    async with _service() as service:
        body = await _asked(service, "word " * 20_000)
        assert body["search_query"] == ("word " * 20_000)[:4000]
        assert body["max_conclusions"] == 25
        assert body["search_top_k"] == 8
        # Room for one fact leaves none for a search beside the newest.
        body = await _asked(service, "Tea?", 100)
        assert body["search_query"] is None and body["search_top_k"] is None
        assert body["max_conclusions"] == 1
        assert await service.recall(SPACE, PERSON, BOT, [], "Tea?", 4000) == ""
        assert len(service.requests) == 2


async def test_a_conversation_is_set_up_once_and_again_after_a_failure_or_a_deletion() -> None:
    async with _service() as service:

        async def remember(thread: UUID = THREAD) -> list[str]:
            service.requests.clear()
            await service.remember(SPACE, PERSON, BOT, thread, [(PERSON, "Hello", AT)])
            return service.paths()

        assert await remember() == ["sessions", "messages"]
        assert await remember() == ["messages"]
        assert await remember(uuid4()) == ["sessions", "messages"]

        service.refused.append("/messages")
        with pytest.raises(MemoryRefused):
            await remember()
        service.refused.clear()
        assert await remember() == ["sessions", "messages"]

        await service.forget(SPACE, PERSON, THREAD)
        assert await remember() == ["sessions", "messages"]


async def test_a_message_longer_than_the_service_takes_is_sent_in_parts() -> None:
    text = "".join(chr(97 + n % 26) for n in range(60_001))
    async with _service() as service:
        await service.remember(SPACE, PERSON, BOT, THREAD, [(PERSON, text, AT)])
    sent = json.loads(json.dumps(service.requests[-1][1]))["messages"]
    assert [len(message["content"]) for message in sent] == [25_000, 25_000, 10_001]
    assert "".join(message["content"] for message in sent) == text


async def test_an_empty_key_means_none_and_a_missing_address_names_its_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prefix = "Drover__Memory__Honcho__"
    monkeypatch.setenv("Drover__Memory__Provider", "honcho")
    monkeypatch.setenv(prefix + "ApiKey", "")
    monkeypatch.setenv(prefix + "BaseUrl", " ")
    with pytest.raises(ValueError, match=prefix + "BaseUrl"):
        Honcho.load(DEFAULT)
    monkeypatch.setenv(prefix + "BaseUrl", "https://memory.example.invalid")
    service = Honcho.load(DEFAULT)
    assert service is not None and service.key is None
    await service.transport.aclose()


async def test_no_call_is_sent_on_a_connection_another_persons_call_was_sent_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One transport serves every space. An answer that comes late on a connection lying idle would
    be read by the next call on it, and give one person's facts to another's bot."""
    accepted = 0

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal accepted
        accepted += 1
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).lower()
                await reader.readexactly(int(head.split(b"content-length:")[1].split(b"\r\n")[0]))
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 22\r\n\r\n{"representation": ""}')
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server, asyncio.timeout(30):
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("Drover__Memory__Provider", "honcho")
        monkeypatch.setenv("Drover__Memory__Honcho__BaseUrl", f"http://127.0.0.1:{port}")
        service = Honcho.load(Policy.resolve(overrides={"AllowPrivateAddresses": "true"}))
        assert service is not None
        try:
            for person in (uuid4(), uuid4()):
                await service.recall(SPACE, person, BOT, [THREAD], "", 4000)
        finally:
            await service.transport.aclose()
    assert accepted == 2
