import asyncio
from collections.abc import Awaitable, Callable

import pytest
from starlette.types import Message, Receive, Scope, Send

import drover.http
from drover.http import Boundary


def _scope(path: str) -> Scope:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [],
        "client": ("198.51.100.8", 4000),
        "server": ("drover.example.test", 80),
        "state": {},
    }


async def _run(
    path: str,
    inner: Callable[[Scope, Receive, Send], Awaitable[None]],
    receive: Receive,
) -> list[Message]:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    await Boundary(inner)(_scope(path), receive, send)
    return sent


@pytest.mark.parametrize("public", [False, True])
async def test_body_timeout_is_one_deadline_for_the_whole_request(
    monkeypatch: pytest.MonkeyPatch, public: bool
) -> None:
    monkeypatch.setattr(drover.http, "_BODY_TIMEOUT_SECONDS", 0.05)
    path = "/api/calls/routine" if public else "/api/anything"

    async def receive() -> Message:
        await asyncio.sleep(0.03)
        return {"type": "http.request", "body": b"x", "more_body": True}

    async def unexpected(scope: Scope, receive: Receive, send: Send) -> None:
        raise AssertionError("An incomplete request must not reach routing")

    sent = await _run(path, unexpected, receive)
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == (404 if public else 408)


async def test_upload_timeout_is_one_deadline_across_streamed_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(drover.http, "_UPLOAD_TIMEOUT_SECONDS", 0.05)
    path = (
        "/api/spaces/00000000-0000-0000-0000-000000000001/threads/"
        "00000000-0000-0000-0000-000000000002/files"
    )

    async def receive() -> Message:
        await asyncio.sleep(0.03)
        return {"type": "http.request", "body": b"x", "more_body": True}

    async def drain(scope: Scope, receive: Receive, send: Send) -> None:
        while (await receive()).get("more_body"):
            pass

    with pytest.raises(drover.http.Problem) as refused:
        await _run(path, drain, receive)
    assert refused.value.status == 408
