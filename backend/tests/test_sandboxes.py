from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from uuid import uuid4

import pytest

from drover.sandboxes.contracts import SandboxInput
from drover.sandboxes.protocol import (
    Capabilities,
    Command,
    Entry,
    Handle,
    Output,
    Picture,
    SandboxInfo,
    SecretPayload,
    Spec,
)
from drover.sandboxes.runtime import SandboxRefusal, _input_action, _validate_command


def test_handles_and_specs_do_not_print_credentials() -> None:
    identifier = uuid4()
    handle = Handle("provider-id", identifier, identifier, "never-print-this")
    assert "never-print-this" not in repr(handle)
    command = Command("program", (), 1, stdin=b"never-print-this")
    assert "never-print-this" not in repr(command)
    spec = Spec(identifier, identifier, identifier, "off", (), None, False, None, None, 60)
    assert "environment={}" not in repr(spec)


def test_commands_and_inputs_are_bounded() -> None:
    _validate_command("printf ok")
    with pytest.raises(SandboxRefusal):
        _validate_command("")
    with pytest.raises(SandboxRefusal):
        _validate_command("x" * 4001)
    with pytest.raises(SandboxRefusal):
        _validate_command("bad\0command")
    assert _input_action(SandboxInput(kind="click", x=0, y=767))["kind"] == "click"
    with pytest.raises(SandboxRefusal):
        _input_action(SandboxInput(kind="click", x=1024, y=0))
    with pytest.raises(SandboxRefusal):
        _input_action(SandboxInput(kind="password", text="not accepted here"))


class SyntheticProvider:
    kind = "synthetic"
    capabilities = Capabilities(
        desktop=True,
        networks=frozenset({"off", "allowlist"}),
        cpu_at_create=True,
        memory_at_create=True,
    )

    async def create(self, spec: Spec) -> Handle:
        return Handle(
            "synthetic-" + spec.idempotency_key.hex, spec.space_id, spec.group_id, "token"
        )

    async def describe(self, handle: Handle) -> SandboxInfo:
        del handle
        return SandboxInfo("running")

    async def pause(self, handle: Handle) -> None:
        del handle

    async def resume(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        return handle

    async def restart(self, handle: Handle, idle_seconds: int) -> Handle:
        del idle_seconds
        return handle

    async def destroy(self, handle: Handle) -> None:
        del handle

    async def run(self, handle: Handle, command: Command) -> AsyncIterator[Output]:
        del handle, command
        yield Output("exit", exit_code=0)

    async def screen(self, handle: Handle) -> Picture:
        del handle
        return Picture(b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + (1).to_bytes(4, "big") * 2, 1, 1)

    async def input(self, handle: Handle, action: Mapping[str, object]) -> None:
        del handle, action

    async def secret_input(self, handle: Handle, payload: SecretPayload) -> None:
        del handle, payload

    # The file calls and keep-alive of the provider protocol; nothing here uses them.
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
