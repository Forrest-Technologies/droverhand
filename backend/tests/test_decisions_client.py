from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, ClassVar, Self

import pytest

from drover.decisions import client as decisions_client
from drover.decisions.client import Client, Failure, box
from drover.decisions.service import Decisions


class FakeTransport:
    reply: ClassVar[object] = {"answers": {"q1": {"type": "noul", "noul": 1.0}}}
    requests: ClassVar[list[tuple[dict[str, str], object]]] = []

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        pass

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    @asynccontextmanager
    async def stream(
        self,
        _method: str,
        _path: str,
        *,
        headers: dict[str, str] | None = None,
        body: object | None = None,
    ) -> AsyncIterator[_Response]:
        self.requests.append((headers or {}, body))
        yield _Response(json.dumps(self.reply).encode())


class _Content:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def iter_chunked(self, _size: int) -> AsyncIterator[bytes]:
        yield self._body


class _Response:
    status = 200
    content_length = None

    def __init__(self, body: bytes) -> None:
        self.content = _Content(body)


@pytest.fixture(autouse=True)
def fake_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeTransport.requests = []
    FakeTransport.reply = {"answers": {"q1": {"type": "noul", "noul": 1.0}}}
    monkeypatch.setattr(decisions_client, "SecureTransport", FakeTransport)


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        (17, 17),
        (0, 0),
        (-5, 0),
        (None, 0),
        (True, 0),
        ("17", 0),
        (1.5, 0),
        (9_223_372_036_854_775_808, 0),
    ],
)
async def test_metered_answer_reads_only_valid_int64_usage(reported: object, expected: int) -> None:
    FakeTransport.reply = {
        "answers": {"q1": {"type": "noul", "noul": 1.0}},
        "usage": {"input_tokens": reported},
    }
    client = Client("systemone_compatible", "https://decisions.example.test/", None, "m", None)

    metered = await client.ask_metered({}, [{"type": "noul"}])
    plain = await client.ask({}, [{"type": "noul"}])

    assert metered.input_tokens == expected
    assert plain == metered.answers


async def test_cloudflare_usage_is_read_from_result_envelope() -> None:
    FakeTransport.reply = {
        "result": {
            "answers": {"q1": {"type": "noul", "noul": 0.8}},
            "usage": {"input_tokens": 23},
        }
    }
    client = Client("cloudflare_workers_ai", None, "account", "clef", "secret")

    answer = await client.ask_metered({}, [{"type": "noul"}])

    assert answer.input_tokens == 23


@pytest.mark.parametrize("usage", [None, [], "bad", {"input_tokens": []}])
async def test_metered_answer_treats_malformed_usage_as_zero(usage: object) -> None:
    FakeTransport.reply = {
        "answers": {"q1": {"type": "noul", "noul": 1.0}},
        "usage": usage,
    }
    client = Client("systemone_compatible", "https://decisions.example.test/", None, "m", None)

    answer = await client.ask_metered({}, [{"type": "noul"}])

    assert answer.input_tokens == 0


async def test_picture_uses_compatible_images_wire_without_mutating_state() -> None:
    state = {"screen": "current"}
    client = Client("systemone_compatible", "https://decisions.example.test/", None, "m", None)

    await client.ask(state, [{"type": "noul"}], picture=b"\x89PNG\r\n\x1a\ncontent")

    headers, raw_body = FakeTransport.requests[-1]
    assert headers == {}
    assert isinstance(raw_body, Mapping)
    body = dict(raw_body)
    assert body["images"] == ["iVBORw0KGgpjb250ZW50"]
    assert body["state"] == {"screen": "current", "picture": "picture 1"}
    assert state == {"screen": "current"}


async def test_picture_uses_typesafe_asset_wire() -> None:
    client = Client("typesafe", None, None, "jev-latest", "secret")

    await client.ask({}, [{"type": "noul"}], picture=b"\xff\xd8\xffcontent")

    headers, raw_body = FakeTransport.requests[-1]
    assert headers["TypeSafe-Danger-Zone-Images"] == "true"
    assert isinstance(raw_body, Mapping)
    body: dict[str, Any] = dict(raw_body)
    state = body["state"]
    assets = body["assets"]
    assert isinstance(state, Mapping) and isinstance(assets, Mapping)
    reference = state["picture"]
    assert isinstance(reference, str) and reference.startswith("drv-")
    assert assets[reference] == {
        "type": "image",
        "format": "jpg",
        "data_base64": "/9j/Y29udGVudA==",
    }


async def test_picture_is_rejected_before_transport_for_text_only_kind() -> None:
    client = Client("openrouter", None, None, "m", "secret")

    with pytest.raises(Failure, match="rejected"):
        await client.ask({}, [{"type": "noul"}], picture=b"\x89PNG\r\n\x1a\ncontent")

    assert FakeTransport.requests == []


async def test_unknown_picture_format_is_rejected_before_transport() -> None:
    client = Client("systemone_compatible", "https://decisions.example.test/", None, "m", None)

    with pytest.raises(Failure, match="rejected"):
        await client.ask({}, [{"type": "noul"}], picture=b"not-an-image")

    assert FakeTransport.requests == []


@pytest.mark.parametrize(
    "answer",
    [
        None,
        {"type": "noul", "noul": 1.0},
        {"type": "box", "box": []},
        {
            "type": "box",
            "box": {"left": 0.4, "top": 0.2, "right": 0.3, "bottom": 0.8},
        },
        {
            "type": "box",
            "box": {"left": 0.1, "top": 0.2, "right": float("nan"), "bottom": 0.8},
        },
    ],
)
def test_box_rejects_malformed_or_empty_locations(answer: object) -> None:
    assert box(answer) is None


def test_box_reads_bounded_edges_and_optional_confidence() -> None:
    assert box(
        {
            "type": "box",
            "box": {"left": 0.1, "top": 0.2, "right": 0.5, "bottom": 0.8},
            "confidence": 0.9,
        }
    ) == (0.1, 0.2, 0.5, 0.8, 0.9)
    assert box(
        {
            "type": "box",
            "box": {"left": 0.1, "top": 0.2, "right": 0.5, "bottom": 0.8},
            "confidence": "high",
        }
    ) == (0.1, 0.2, 0.5, 0.8, None)


async def test_more_questions_than_one_request_takes_go_out_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = 0
    both = asyncio.Event()

    class Together(FakeTransport):
        @asynccontextmanager
        async def stream(
            self,
            _method: str,
            _path: str,
            *,
            headers: dict[str, str] | None = None,
            body: object | None = None,
        ) -> AsyncIterator[_Response]:
            nonlocal sent
            sent += 1
            if sent == 2:
                both.set()
            # Neither is answered until both were sent.
            await both.wait()
            assert isinstance(body, dict)
            answers = {name: {"type": "noul", "noul": 1.0} for name in body["questions"]}
            yield _Response(json.dumps({"answers": answers, "usage": {"input_tokens": 5}}).encode())

    monkeypatch.setattr(decisions_client, "SecureTransport", Together)
    client = Client("systemone_compatible", "https://decisions.example.test/", None, "m", None)
    answer = await asyncio.wait_for(client.ask_metered({}, [{"type": "noul"}] * 70), 5)
    assert list(answer.answers) == [f"q{n}" for n in range(1, 71)]
    # Each request is reserved and settled by itself.
    assert (Client.requests(70), Client.requests(64), answer.metered) == (2, 1, 2)


async def test_a_plan_keeps_one_connection_and_closes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []

    class Kept(FakeTransport):
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            opened.append("open")

        async def aclose(self) -> None:
            opened.append("closed")

    monkeypatch.setattr(decisions_client, "SecureTransport", Kept)
    decisions = object.__new__(Decisions)
    decisions._open, decisions._recording = {}, set()
    client = Client("systemone_compatible", "https://decisions.example.test/", None, "m", None)
    for _ in range(3):
        await client.ask_metered({}, [{"type": "noul"}], transport=decisions._transport(client))
    # Another endpoint never shares the connection of the first.
    decisions._transport(
        Client("systemone_compatible", "https://other.example.test/", None, "m", None)
    )
    assert opened == ["open", "open"]
    await decisions.close()
    assert opened == ["open", "open", "closed", "closed"]


async def test_usage_is_written_even_when_the_wait_for_it_is_cancelled() -> None:
    decisions = object.__new__(Decisions)
    release, written = asyncio.Event(), []

    async def write() -> None:
        await release.wait()
        written.append("usage")

    decisions._open, decisions._recording = {}, {asyncio.create_task(write())}
    first = asyncio.create_task(decisions._recorded())
    second = asyncio.create_task(decisions._recorded())
    await asyncio.sleep(0)
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    # The other request still waits for it, and so does the end of the plan.
    assert first.cancelled() and not second.done()
    closing = asyncio.create_task(decisions.close())
    await asyncio.sleep(0)
    assert not closing.done()
    release.set()
    await asyncio.gather(second, closing)
    assert written == ["usage"]
