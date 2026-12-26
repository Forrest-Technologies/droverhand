"""Every Python memory provider through the one memory suite (memory_suite.py), offline.

Ports HonchoMemoryProviderTests.cs's rig: the Honcho provider talks to a local stand-in of the
Honcho v3 API that keeps workspaces, sessions and messages the way HonchoFixture does (a deleted
session stops being listed while its stored facts outlive it; a workspace is refused deletion while
a session is still active), records every identifier it is sent, and answers a set failure with the
status .NET's fixture uses, echoing the key in its body as a careless service would. A new provider
joins by adding a rig. Mem0's stand-in is mem0_stand_in.py.

The services differ in one thing. Mem0 has deleted a forgotten conversation when it answers. Honcho
answers 202, stops listing the session, and deletes its messages and conclusions some time later,
with no way to ask whether it has (Honcho's documentation, "Deleting data"). Until then only
DroverHand's own list of conversations, which a recall is limited to, keeps them out.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from mem0_stand_in import mem0_service

pytest.register_assert_rewrite("memory_suite")

from memory_suite import CHECKS, MemoryFailure, MemoryUnderTest, Rig

from drover.memory import registry
from drover.memory.honcho import Honcho
from drover.providers.transport import SecureTransport

_FAILURE_STATUS = {
    MemoryFailure.INVALID_KEY: 401,
    MemoryFailure.RETRY_LATER: 429,
    MemoryFailure.OUT_OF_CREDIT: 402,
    MemoryFailure.UNREACHABLE: 503,
    MemoryFailure.REJECTED: 400,
}


@dataclass
class _Session:
    bot: str
    active: bool = True
    messages: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class HonchoStandIn:
    """HonchoFixture in HonchoMemoryProviderTests.cs, as a local HTTP server."""

    identifiers: list[str] = field(default_factory=list)
    failure: MemoryFailure | None = None
    workspaces: dict[str, dict[str, _Session]] = field(default_factory=dict)

    def clean_up(self) -> None:
        """The deletion that Honcho does in the background after it answered."""
        for sessions in self.workspaces.values():
            for thread in [thread for thread, session in sessions.items() if not session.active]:
                del sessions[thread]

    async def answer(self, request: web.Request) -> web.Response:
        if self.failure is not None:
            key = request.headers.get("Authorization", "").removeprefix("Bearer ")
            return web.json_response({"detail": key}, status=_FAILURE_STATUS[self.failure])
        body = await request.json() if request.can_read_body else None
        path = [part for part in request.path.split("/") if part]
        self.identifiers.append(path[2])
        return self._route(request.method, path, body or {})

    def _route(self, method: str, path: list[str], body: dict[str, Any]) -> web.Response:
        workspace = path[2]
        if method == "POST" and len(path) == 4 and path[3] == "sessions":
            sessions = self.workspaces.setdefault(workspace, {})
            thread = body["id"]
            peers = body["peers"]
            bot = next(name for name, peer in peers.items() if peer["observe_others"])
            self.identifiers.append(thread)
            self.identifiers.extend(peers)
            sessions.setdefault(thread, _Session(bot))
            return web.json_response({"id": thread})
        stored = self.workspaces.get(workspace)
        if stored is None:
            return web.Response(status=404)
        if method == "DELETE" and len(path) == 3:
            if any(session.active for session in stored.values()):
                return web.Response(status=409)
            del self.workspaces[workspace]
            return web.Response(status=202)
        if method == "POST" and path[3:] == ["sessions", "list"]:
            wanted = (body.get("filters") or {}).get("id")
            items = [
                {"id": thread}
                for thread, session in stored.items()
                if session.active and wanted in (None, thread)
            ][:25]
            return web.json_response({"items": items})
        if (
            method == "POST"
            and len(path) == 6
            and path[3] == "peers"
            and path[5] == "representation"
        ):
            observer, target = path[4], body["target"]
            ids = body["filters"]["session_id"]
            self.identifiers.extend([observer, target, *ids])
            # Deliberately ignore active: Honcho's stored facts can outlive the session's status.
            remembered = [
                text
                for thread in ids
                if (session := stored.get(thread)) is not None and session.bot == observer
                for peer, text in session.messages
                if peer == target
            ]
            return web.json_response({"representation": "\n".join(remembered)})
        session = stored.get(path[4]) if len(path) >= 5 else None
        if session is None or not session.active:
            return web.Response(status=404)
        self.identifiers.append(path[4])
        if method == "DELETE" and len(path) == 5:
            session.active = False
            return web.Response(status=202)
        if method == "POST" and len(path) == 6 and path[5] == "messages":
            for message in body["messages"]:
                self.identifiers.append(message["peer_id"])
                session.messages.append((message["peer_id"], message["content"]))
            return web.json_response([], status=201)
        return web.Response(status=405)


@asynccontextmanager
async def honcho(api_key: str) -> AsyncIterator[MemoryUnderTest]:
    stand_in = HonchoStandIn()
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", stand_in.answer)
    server = TestServer(app)
    await server.start_server()
    # An operator's own Honcho on a private address, which the policy allows here.
    transport = SecureTransport(
        str(server.make_url("/")).rstrip("/"), allow_private_network=True, timeout_seconds=10
    )
    try:
        yield MemoryUnderTest(
            Honcho(transport, api_key),
            api_key,
            lambda: stand_in.identifiers,
            lambda failure: setattr(stand_in, "failure", failure),
            stand_in.clean_up,
        )
    finally:
        await transport.aclose()
        await server.close()


@asynccontextmanager
async def mem0(api_key: str) -> AsyncIterator[MemoryUnderTest]:
    async with mem0_service(api_key) as (service, stand_in):

        def fail(failure: MemoryFailure | None) -> None:
            stand_in.status = _FAILURE_STATUS[failure] if failure else None

        yield MemoryUnderTest(service, api_key, lambda: stand_in.identifiers, fail)


ADAPTERS: dict[str, Rig] = {"honcho": honcho, "mem0": mem0}


@pytest.mark.parametrize("check", list(CHECKS))
@pytest.mark.parametrize("adapter", list(ADAPTERS))
async def test_passes_the_memory_suite(adapter: str, check: str) -> None:
    await CHECKS[check](ADAPTERS[adapter])


def test_every_memory_service_the_server_knows_passes_the_suite() -> None:
    assert set(ADAPTERS) == set(registry.ADAPTERS)


def test_every_adapter_is_asked_every_scenario() -> None:
    """The memory suite has no claims: every scenario applies to every provider, so each adapter
    is asked all of them, the five failures of the key check included."""
    assert len(CHECKS) == 17
    assert {name for name in CHECKS if name.startswith("The_key_is_in_no_exception_message")} == {
        f"The_key_is_in_no_exception_message[{failure.name}]" for failure in MemoryFailure
    }
