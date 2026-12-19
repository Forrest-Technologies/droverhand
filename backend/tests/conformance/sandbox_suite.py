"""The suite every sandbox provider must pass: a port of
tests/Drover.Adapters.Conformance/Sandboxes/SandboxProviderConformance.cs, SandboxScenarios.cs and
SandboxUnderTest.cs.

The scenarios are data. An adapter's rig wires its provider for one scenario (recorded answers or a
local stand-in, offline) and the suite asks every scenario the provider's claims list. A new behavior
every sandbox adapter must have is added here first, as in .NET.

Where the Python provider protocol differs from ISandboxProvider the scenario keeps its intent and
checks the protocol's form of the same thing, and says so:

* A command's time limit is ``Output("exit", timed_out=True)`` after the command is stopped, where
  .NET throws ``SandboxFailure.TimedOut``.
* A paused sandbox is the state ``"stopped"`` (ProviderSandboxState.Paused).
* The protocol has no ``CommandStarted`` frame and ``SandboxInfo`` has no metadata, so the pid and
  metadata assertions have nothing to read. The rig's ``started`` hook stands in for the frame where
  a scenario must act once the command has started.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, fields, replace
from uuid import uuid4

import pytest

from drover.sandboxes import protocol
from drover.sandboxes.protocol import (
    Capabilities,
    Command,
    Handle,
    Output,
    SandboxFailure,
    SandboxProvider,
    SandboxProviderError,
    Spec,
)

# region Fixed inputs (SandboxProviderConformance.cs)

STREAMING_COMMAND = "for i in 1 2 3; do echo line$i; sleep 0.3; done; echo oops >&2; exit 3"
"""Several lines of output, a pause between them so they arrive as separate pieces, stderr, and a
failure."""

REACH_OUT_COMMAND = "curl -sS -m 5 -o /dev/null https://example.com"
NO_SLEEP_LEFT_COMMAND = "pgrep -x sleep"
FILE_CONTENT = bytes([0x68, 0x65, 0x6C, 0x6C, 0x6F, 0x00, 0xFF, 0x01])
"""A NUL and bytes that are not UTF-8, so a text round trip would fail."""

LONG_SLEEP = Command("/bin/sleep", ("30",), 60)
INPUT_CONTENT = bytes([0x68, 0x69, 0x00, 0xFF])
PROBE_VALUE = "drover-probe-7f3a"
PRIVATE_ADDRESS_COMMAND = "curl -sS -m 5 -o /dev/null http://169.254.169.254/"
REACH_IPV6_COMMAND = "curl -6 -sS -m 5 -o /dev/null https://[2606:4700:4700::1111]/"
REACH_UNLISTED_COMMAND = "curl -sS -m 5 -o /dev/null https://example.org"
CORES_COMMAND = (
    "n=$(nproc); if [ -r /sys/fs/cgroup/cpu.max ]; then read q p < /sys/fs/cgroup/cpu.max; "
    'if [ "$q" != max ] && [ "${p:-0}" -gt 0 ]; then c=$(( (q + p - 1) / p )); '
    '[ "$c" -lt "$n" ] && n=$c; fi; fi; echo $n'
)
MEMORY_BYTES_COMMAND = (
    "m=max; [ -r /sys/fs/cgroup/memory.max ] && m=$(cat /sys/fs/cgroup/memory.max); "
    "if [ \"$m\" = max ]; then m=$(( $(awk '/MemTotal/ {print $2}' /proc/meminfo) * 1024 )); fi; "
    "echo $m"
)
DESKTOP_TOOLS_COMMAND = "command -v Xvfb startxfce4 xdotool scrot xdpyinfo setsid pgrep"
_MEGABYTE = 1024 * 1024
NETWORKS = ("off", "allowlist", "open")
"""Every NetworkAccess setting DroverHand knows."""

# endregion
# region Scenarios (SandboxScenarios.cs), in the order they run

CREATES_WITH_METADATA = "creates_with_metadata"
KEEPS_ALIVE = "keeps_alive"
RUNS_A_COMMAND = "runs_a_command"
EXITS_ZERO = "exits_zero"
ROUND_TRIPS_BINARY = "round_trips_binary"
LISTS_FILES = "lists_files"
DENIES_NETWORK = "denies_network"
PAUSES_AND_RESUMES = "pauses_and_resumes"
REFUSES_A_PAUSED_SANDBOX = "refuses_a_paused_sandbox"
PAUSES_A_PAUSED_SANDBOX = "pauses_a_paused_sandbox"
DESTROYS = "destroys"
REFUSES_ANOTHER_GROUPS_HANDLE = "refuses_another_groups_handle"
REFUSES_A_WRONG_TOKEN = "refuses_a_wrong_token"  # noqa: S105 - a scenario name, not a secret
KILLS_ON_CANCEL = "kills_on_cancel"
STOPS_AT_THE_TIME_LIMIT = "stops_at_the_time_limit"
REPORTS_WHAT_IT_CAN_DO = "reports_what_it_can_do"
REFUSES_WHAT_IT_DOES_NOT_CLAIM = "refuses_what_it_does_not_claim"
CREATES_ONCE_PER_KEY = "creates_once_per_key"
RESUME_KEEPS_A_RUNNING_SANDBOX = "resume_keeps_a_running_sandbox"
REPORTS_A_GONE_SANDBOX = "reports_a_gone_sandbox"
PAUSES_AT_THE_IDLE_TIME = "pauses_at_the_idle_time"
PASSES_STDIN_ENVIRONMENT_AND_FOLDER = "passes_stdin_environment_and_folder"
REPORTS_A_MISSING_PATH = "reports_a_missing_path"
RESOLVES_RELATIVE_PATHS_UNDER_HOME = "resolves_relative_paths_under_home"
ALLOWS_ONLY_LISTED_HOSTS = "allows_only_listed_hosts"
"""Listed only for an adapter that claims the allowlist."""
OPEN_DENIES_PRIVATE_RANGES = "open_denies_private_ranges"
"""Listed only for an adapter that claims an open network."""
CLOSES_IPV6_WITH_IPV4 = "closes_ipv6_with_ipv4"
"""Listed for every adapter; checks the limited setting too when the adapter claims it."""
HAS_THE_DESKTOP_TOOLS = "has_the_desktop_tools"
"""Listed only for an adapter that claims a desktop."""
CREATES_WITH_THE_ASKED_CPU = "creates_with_the_asked_cpu"
"""Listed only for an adapter that sets cores at creation."""
CREATES_WITH_THE_ASKED_MEMORY = "creates_with_the_asked_memory"
"""Listed only for an adapter that sets memory at creation."""

ALL = (
    CREATES_WITH_METADATA,
    KEEPS_ALIVE,
    RUNS_A_COMMAND,
    EXITS_ZERO,
    ROUND_TRIPS_BINARY,
    LISTS_FILES,
    DENIES_NETWORK,
    PAUSES_AND_RESUMES,
    REFUSES_A_PAUSED_SANDBOX,
    PAUSES_A_PAUSED_SANDBOX,
    DESTROYS,
    REFUSES_ANOTHER_GROUPS_HANDLE,
    REFUSES_A_WRONG_TOKEN,
    KILLS_ON_CANCEL,
    STOPS_AT_THE_TIME_LIMIT,
    REPORTS_WHAT_IT_CAN_DO,
    REFUSES_WHAT_IT_DOES_NOT_CLAIM,
    CREATES_ONCE_PER_KEY,
    RESUME_KEEPS_A_RUNNING_SANDBOX,
    REPORTS_A_GONE_SANDBOX,
    PAUSES_AT_THE_IDLE_TIME,
    PASSES_STDIN_ENVIRONMENT_AND_FOLDER,
    REPORTS_A_MISSING_PATH,
    RESOLVES_RELATIVE_PATHS_UNDER_HOME,
    ALLOWS_ONLY_LISTED_HOSTS,
    OPEN_DENIES_PRIVATE_RANGES,
    CLOSES_IPV6_WITH_IPV4,
    HAS_THE_DESKTOP_TOOLS,
    CREATES_WITH_THE_ASKED_CPU,
    CREATES_WITH_THE_ASKED_MEMORY,
)


def _claimed(scenario: str, capabilities: Capabilities) -> bool:
    return {
        ALLOWS_ONLY_LISTED_HOSTS: "allowlist" in capabilities.networks,
        OPEN_DENIES_PRIVATE_RANGES: "open" in capabilities.networks,
        HAS_THE_DESKTOP_TOOLS: capabilities.desktop,
        CREATES_WITH_THE_ASKED_CPU: capabilities.cpu_at_create,
        CREATES_WITH_THE_ASKED_MEMORY: capabilities.memory_at_create,
        KEEPS_ALIVE: capabilities.pauses_on_own,
        PAUSES_AT_THE_IDLE_TIME: capabilities.pauses_on_own,
    }.get(scenario, True)


def scenarios_for(capabilities: Capabilities) -> list[str]:
    """The scenarios an adapter with these abilities is asked. A scenario that needs an ability is
    listed only when it is claimed; refuses_what_it_does_not_claim is always listed and checks the
    rest."""
    return [scenario for scenario in ALL if _claimed(scenario, capabilities)]


# endregion
# region The rig (SandboxUnderTest.cs)


@dataclass(frozen=True, slots=True)
class SandboxCall:
    """One call an adapter made to its provider. ``changes`` is true unless it only read."""

    name: str
    changes: bool


@dataclass(frozen=True)
class SandboxUnderTest:
    """A provider wired for one scenario. ``spec`` is what the scenario creates, ``desktop_spec`` a
    spec with a screen (None when no desktop is claimed), ``work_folder`` a folder the sandbox's
    user may write in, ``calls`` what the adapter has asked of its provider so far, ``wait`` lets
    time pass (nothing offline), and ``started`` returns once the command being run has started at
    the provider (the protocol has no CommandStarted frame)."""

    provider: SandboxProvider
    spec: Spec
    desktop_spec: Spec | None
    work_folder: str
    calls: Callable[[], list[SandboxCall]]
    wait: Callable[[float], Awaitable[None]]
    started: Callable[[], Awaitable[None]]


type Start = Callable[[str], Awaitable[SandboxUnderTest]]


async def run_scenario(scenario: str, start: Start) -> None:
    subject = await start(scenario)
    if scenario == REPORTS_WHAT_IT_CAN_DO:
        await reports_what_it_can_do(subject, await start(scenario))
        return
    await _SCENARIOS[scenario](subject)


# endregion
# region Lifecycle


async def creates_with_metadata(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    assert handle.provider_id.strip()
    assert handle.access_token.strip()
    assert handle.space_id == subject.spec.space_id
    assert handle.group_id == subject.spec.group_id
    assert handle.access_token not in repr(handle), "a printed handle must never show the token"
    assert handle.access_token not in str(handle)

    info = await subject.provider.describe(handle)

    assert info.state == "running"
    _should_be_drover_types(handle, info)


async def keeps_alive(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    before = await subject.provider.describe(handle)

    await subject.provider.keep_alive(handle, subject.spec.idle_seconds + 60)
    after = await subject.provider.describe(handle)

    assert before.ends_at is not None
    assert after.ends_at is not None and after.ends_at > before.ends_at


async def pauses_and_resumes(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    path = f"{subject.work_folder}/data.bin"
    await subject.provider.write_file(handle, path, FILE_CONTENT)

    await subject.provider.pause(handle)
    paused = await subject.provider.describe(handle)
    resumed = await subject.provider.resume(handle, subject.spec.idle_seconds)

    assert paused.state == "stopped"
    assert resumed.provider_id == handle.provider_id
    assert await _read_all(subject, resumed, path) == FILE_CONTENT, (
        "a file written before the pause survives it"
    )


async def refuses_a_paused_sandbox(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    path = f"{subject.work_folder}/data.bin"
    await subject.provider.write_file(handle, path, FILE_CONTENT)
    await subject.provider.pause(handle)

    for operation in (
        lambda: _run_to_end(subject, handle, _shell("true")),
        lambda: _read_all(subject, handle, path),
        lambda: subject.provider.write_file(handle, path, FILE_CONTENT),
        lambda: subject.provider.list_files(handle, subject.work_folder),
    ):
        failure = await _refused(operation)
        assert failure.failure == SandboxFailure.NOT_RUNNING

    assert (await subject.provider.describe(handle)).state == "stopped"
    resumed = await subject.provider.resume(handle, subject.spec.idle_seconds)

    assert await _read_all(subject, resumed, path) == FILE_CONTENT, (
        "a file written before the pause survives it"
    )


async def pauses_a_paused_sandbox(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    await subject.provider.pause(handle)
    await subject.provider.pause(handle)

    assert (await subject.provider.describe(handle)).state == "stopped"


async def destroys(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    await subject.provider.destroy(handle)
    info = await subject.provider.describe(handle)
    await subject.provider.destroy(handle)

    assert info.state == "gone"


async def creates_once_per_key(subject: SandboxUnderTest) -> None:
    first = await _create(subject)
    second = await _create(subject)

    assert second.provider_id == first.provider_id, (
        "a retried creation with the same key makes one sandbox"
    )
    assert (await subject.provider.describe(first)).state == "running"

    await subject.provider.destroy(first)

    assert (await subject.provider.describe(second)).state == "gone", (
        "there was only one to destroy"
    )


async def resume_keeps_a_running_sandbox(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    path = f"{subject.work_folder}/data.bin"
    await subject.provider.write_file(handle, path, FILE_CONTENT)
    before = await subject.provider.describe(handle)

    resumed = await subject.provider.resume(handle, subject.spec.idle_seconds + 60)
    after = await subject.provider.describe(resumed)

    assert resumed.provider_id == handle.provider_id
    assert after.state == "running"

    # Only a provider with its own idle timer holds a deadline. For the others Drover's row holds it.
    if subject.provider.capabilities.pauses_on_own:
        assert before.ends_at is not None
        assert after.ends_at is not None and after.ends_at > before.ends_at, (
            "resuming a running sandbox keeps it longer"
        )

    assert await _read_all(subject, resumed, path) == FILE_CONTENT, (
        "resuming a running sandbox leaves it as it was"
    )


async def reports_a_gone_sandbox(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    path = f"{subject.work_folder}/data.bin"
    await subject.provider.destroy(handle)

    for operation in (
        lambda: subject.provider.keep_alive(handle, subject.spec.idle_seconds),
        lambda: subject.provider.pause(handle),
        lambda: subject.provider.resume(handle, subject.spec.idle_seconds),
        lambda: _run_to_end(subject, handle, _shell("true")),
        lambda: _read_all(subject, handle, path),
        lambda: subject.provider.write_file(handle, path, FILE_CONTENT),
        lambda: subject.provider.list_files(handle, subject.work_folder),
        lambda: subject.provider.set_network_policy(handle, "off", ()),
    ):
        failure = await _refused(operation)
        assert failure.failure == SandboxFailure.NOT_FOUND
        assert handle.access_token not in str(failure)

    assert (await subject.provider.describe(handle)).state == "gone"


async def pauses_at_the_idle_time(subject: SandboxUnderTest) -> None:
    handle = await subject.provider.create(replace(subject.spec, idle_seconds=10))
    path = f"{subject.work_folder}/data.bin"
    await subject.provider.write_file(handle, path, FILE_CONTENT)

    await subject.wait(25)
    idle = await subject.provider.describe(handle)
    resumed = await subject.provider.resume(handle, subject.spec.idle_seconds)

    assert idle.state == "stopped", "the provider pauses a sandbox on its own at the idle time"
    assert await _read_all(subject, resumed, path) == FILE_CONTENT, (
        "a pause at the idle time keeps the files"
    )


# endregion
# region Commands


async def runs_a_command(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    outputs = await _run_to_end(subject, handle, _shell(STREAMING_COMMAND))

    assert len(_of(outputs, "stdout")) > 1, "output streams as it is written"
    assert _text(outputs, "stdout") == "line1\nline2\nline3\n"
    assert _text(outputs, "stderr") == "oops\n"
    _should_exit(outputs, 3)
    assert all(output.stream != "exit" for output in outputs[:-1])
    _should_be_drover_types(*outputs)


async def exits_zero(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    outputs = await _run_to_end(subject, handle, _shell("true"))

    _should_exit(outputs, 0)


async def passes_stdin_environment_and_folder(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    await subject.provider.write_file(handle, f"{subject.work_folder}/data.bin", FILE_CONTENT)

    echoed = await _run_to_end(subject, handle, Command("/bin/cat", (), 60, stdin=INPUT_CONTENT))
    printed = await _run_to_end(
        subject,
        handle,
        Command(
            "/usr/bin/printenv", ("DROVER_PROBE",), 60, environment={"DROVER_PROBE": PROBE_VALUE}
        ),
    )
    folder = await _run_to_end(
        subject, handle, Command("/bin/pwd", (), 60, working_directory=subject.work_folder)
    )

    assert _bytes(echoed, "stdout") == INPUT_CONTENT, (
        "standard input reaches the program byte for byte"
    )
    assert _text(printed, "stdout") == f"{PROBE_VALUE}\n"
    assert _text(folder, "stdout") == f"{subject.work_folder}\n"
    for outputs in (echoed, printed, folder):
        _should_exit(outputs, 0)


async def kills_on_cancel(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    async def running() -> None:
        async for _ in subject.provider.run(handle, LONG_SLEEP):
            pass

    task = asyncio.create_task(running())
    await subject.started()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    await _should_have_no_sleep_left(subject, handle)


async def stops_at_the_time_limit(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    outputs = await _run_to_end(subject, handle, replace(LONG_SLEEP, timeout_seconds=2))

    # The protocol's TimedOut: the last frame says the command was stopped at its limit.
    assert outputs[-1] == Output("exit", timed_out=True)
    await _should_have_no_sleep_left(subject, handle)


# endregion
# region Files


async def round_trips_binary(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    path = f"{subject.work_folder}/data.bin"

    await subject.provider.write_file(handle, path, FILE_CONTENT)

    assert await _read_all(subject, handle, path) == FILE_CONTENT


async def lists_files(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    await subject.provider.write_file(handle, f"{subject.work_folder}/data.bin", FILE_CONTENT)

    entries = await subject.provider.list_files(handle, subject.work_folder)

    assert len(entries) == 1
    entry = entries[0]
    assert entry.name == "data.bin"
    assert entry.path.endswith("/data.bin")
    assert entry.kind == "file"
    assert entry.size == len(FILE_CONTENT)
    assert entry.modified_at is not None
    _should_be_drover_types(*entries)


async def reports_a_missing_path(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    absent = f"{subject.work_folder}/absent"

    for operation in (
        lambda: _read_all(subject, handle, absent),
        lambda: subject.provider.list_files(handle, absent),
    ):
        assert (await _refused(operation)).failure == SandboxFailure.NOT_FOUND


async def resolves_relative_paths_under_home(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    await subject.provider.write_file(handle, "probe/rel.bin", FILE_CONTENT)
    read = await _run_to_end(subject, handle, _shell('cat "$HOME/probe/rel.bin"'))
    entries = await subject.provider.list_files(handle, "probe")

    assert _bytes(read, "stdout") == FILE_CONTENT, "a relative path is under the user's home"
    _should_exit(read, 0)
    assert [entry.name for entry in entries] == ["rel.bin"]


# endregion
# region Network


async def denies_network(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    reach = _shell(REACH_OUT_COMMAND, 30)

    opened = await _run_to_end(subject, handle, reach)
    await subject.provider.set_network_policy(handle, "off", ())
    closed = await _run_to_end(subject, handle, reach)

    if subject.spec.network != "off":
        _should_exit(opened, 0, "the network starts open")
    _should_fail_to_reach(closed)


async def allows_only_listed_hosts(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    await subject.provider.set_network_policy(handle, "allowlist", ("example.com",))
    listed = await _run_to_end(subject, handle, _shell(REACH_OUT_COMMAND, 30))
    unlisted = await _run_to_end(subject, handle, _shell(REACH_UNLISTED_COMMAND, 30))

    _should_exit(listed, 0, "a listed host is reachable")
    _should_fail_to_reach(unlisted)


async def open_denies_private_ranges(subject: SandboxUnderTest) -> None:
    """A refused or timed out connection is the pass: nothing needs to listen at the address."""
    handle = await _create(subject)

    await subject.provider.set_network_policy(handle, "open", ())
    outside = await _run_to_end(subject, handle, _shell(REACH_OUT_COMMAND, 30))
    inside = await _run_to_end(subject, handle, _shell(PRIVATE_ADDRESS_COMMAND, 30))

    _should_exit(outside, 0, "an open network reaches the internet")
    _should_fail_to_reach(inside)


async def closes_ipv6_with_ipv4(subject: SandboxUnderTest) -> None:
    """A literal IPv6 address, so no lookup is involved. Refused, timed out and no route all pass."""
    handle = await _create(subject)
    capabilities = subject.provider.capabilities

    await subject.provider.set_network_policy(handle, "off", ())
    closed = await _run_to_end(subject, handle, _shell(REACH_IPV6_COMMAND, 30))

    _should_fail_to_reach(closed, "a closed network reaches nothing over IPv6")

    if "allowlist" in capabilities.networks:
        await subject.provider.set_network_policy(handle, "allowlist", ("example.com",))
        limited = await _run_to_end(subject, handle, _shell(REACH_IPV6_COMMAND, 30))

        _should_fail_to_reach(limited, "a limited network reaches nothing over IPv6")


# endregion
# region Desktop


async def has_the_desktop_tools(subject: SandboxUnderTest) -> None:
    desktop = subject.desktop_spec
    if desktop is None:
        raise AssertionError("The desktop scenario is listed only for an adapter with a desktop.")
    assert "DISPLAY" in desktop.environment, (
        "the engine sets the display in the desktop sandbox's environment"
    )
    handle = await subject.provider.create(desktop)

    tools = await _run_to_end(subject, handle, _shell(DESKTOP_TOOLS_COMMAND))
    display = await _run_to_end(subject, handle, Command("/usr/bin/printenv", ("DISPLAY",), 60))

    _should_exit(tools, 0, "every program the desktop scripts call is installed")
    _should_exit(display, 0)
    assert _text(display, "stdout") == f"{desktop.environment['DISPLAY']}\n"


# endregion
# region Size


async def creates_with_the_asked_cpu(subject: SandboxUnderTest) -> None:
    handle = await subject.provider.create(replace(subject.spec, cpu=1))

    cores = await _run_to_end(subject, handle, _shell(CORES_COMMAND))

    _should_exit(cores, 0)
    assert _text(cores, "stdout") == "1\n", "the sandbox was asked for one core"


async def creates_with_the_asked_memory(subject: SandboxUnderTest) -> None:
    handle = await subject.provider.create(replace(subject.spec, memory_mb=1024))

    memory = await _run_to_end(subject, handle, _shell(MEMORY_BYTES_COMMAND))

    _should_exit(memory, 0)
    asked = 1024 * _MEGABYTE
    assert asked * 95 // 100 <= int(_text(memory, "stdout").strip()) <= asked * 105 // 100, (
        "the sandbox was asked for 1 GB, within 5 percent"
    )


# endregion
# region Capabilities


async def reports_what_it_can_do(subject: SandboxUnderTest, another: SandboxUnderTest) -> None:
    """``another`` is a second provider wired the same way, as a restarted server would build it.
    The record is the same on two reads and from both, holds only settings DroverHand knows with
    off among them, and agrees with the rig: a desktop spec is offered exactly when claimed."""
    first = subject.provider.capabilities
    second = subject.provider.capabilities

    assert second == first, "a provider's abilities are fixed while the server runs"
    assert another.provider.capabilities == first, "the same configuration claims the same"
    assert "off" in first.networks, "every provider can close a sandbox's network"
    assert first.networks <= set(NETWORKS), "a claim names a setting DroverHand knows"
    assert (subject.desktop_spec is not None) == first.desktop, (
        "the rig offers a screen exactly when the provider claims one"
    )
    _should_be_drover_types(first)


async def refuses_what_it_does_not_claim(subject: SandboxUnderTest) -> None:
    """For each ability the provider does not claim, the matching call is refused with
    NotSupported and changes nothing at the provider."""
    claimed = subject.provider.capabilities

    if not claimed.desktop:
        before = len(subject.calls())
        failure = await _refused(
            lambda: subject.provider.create(replace(subject.spec, desktop=True))
        )
        assert failure.failure == SandboxFailure.NOT_SUPPORTED
        assert subject.calls()[before:] == [], (
            "a sandbox with a screen the provider cannot make is not asked for"
        )

    if not claimed.cpu_at_create:
        await _refuse_a_size(subject, replace(subject.spec, cpu=1), "cores")

    if not claimed.memory_at_create:
        await _refuse_a_size(subject, replace(subject.spec, memory_mb=1024), "memory")

    unclaimed = [access for access in NETWORKS if access not in claimed.networks]
    if not unclaimed:
        return

    handle = await subject.provider.create(
        replace(subject.spec, desktop=False, network="off", allowed_hosts=())
    )

    for access in unclaimed:
        before = len(subject.calls())
        failure = await _refused(
            lambda access=access: subject.provider.set_network_policy(  # type: ignore[misc]
                handle, access, ("example.com",)
            )
        )
        assert failure.failure == SandboxFailure.NOT_SUPPORTED
        assert all(not call.changes for call in subject.calls()[before:]), (
            "a network setting the provider cannot enforce is refused before anything changes"
        )


async def _refuse_a_size(subject: SandboxUnderTest, spec: Spec, what: str) -> None:
    before = len(subject.calls())

    failure = await _refused(lambda: subject.provider.create(spec))

    assert failure.failure == SandboxFailure.NOT_SUPPORTED
    assert subject.calls()[before:] == [], (
        f"a sandbox with {what} the provider cannot set is not asked for"
    )


# endregion
# region Refusals


async def refuses_another_groups_handle(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)

    for foreign in (replace(handle, group_id=uuid4()), replace(handle, space_id=uuid4())):
        before = len(subject.calls())

        for operation in _operations(subject, foreign):
            failure = await _refused(operation)
            assert failure.failure == SandboxFailure.HANDLE_MISMATCH
            assert handle.access_token not in str(failure)

        assert all(not call.changes for call in subject.calls()[before:]), (
            "a refused handle may only read the provider's record, never change or enter the sandbox"
        )

    assert (await subject.provider.describe(handle)).state == "running"


async def refuses_a_wrong_token(subject: SandboxUnderTest) -> None:
    handle = await _create(subject)
    wrong = replace(handle, access_token=f"wrong-{uuid4().hex}")

    for operation in (
        lambda: subject.provider.list_files(wrong, subject.work_folder),
        lambda: _read_all(subject, wrong, f"{subject.work_folder}/data.bin"),
    ):
        failure = await _refused(operation)
        assert failure.failure == SandboxFailure.UNAUTHORIZED
        for text in (str(failure), repr(failure)):
            assert wrong.access_token not in text
            assert handle.access_token not in text


def _operations(subject: SandboxUnderTest, handle: Handle) -> list[Callable[[], Awaitable[object]]]:
    """Every operation that takes a handle."""
    path = f"{subject.work_folder}/data.bin"
    idle = subject.spec.idle_seconds
    return [
        lambda: subject.provider.describe(handle),
        lambda: subject.provider.keep_alive(handle, idle),
        lambda: subject.provider.pause(handle),
        lambda: subject.provider.resume(handle, idle),
        lambda: subject.provider.destroy(handle),
        lambda: _run_to_end(subject, handle, _shell("true")),
        lambda: _read_all(subject, handle, path),
        lambda: subject.provider.write_file(handle, path, FILE_CONTENT),
        lambda: subject.provider.list_files(handle, subject.work_folder),
        lambda: subject.provider.set_network_policy(handle, "open", ()),
    ]


# endregion
# region Assertions


def _shell(script: str, timeout: int = 60) -> Command:
    """CommandRequest.Shell: a login shell runs the script."""
    return Command("/bin/bash", ("-l", "-c", script), timeout)


async def _create(subject: SandboxUnderTest) -> Handle:
    return await subject.provider.create(subject.spec)


async def _run_to_end(subject: SandboxUnderTest, handle: Handle, command: Command) -> list[Output]:
    return [output async for output in subject.provider.run(handle, command)]


async def _read_all(subject: SandboxUnderTest, handle: Handle, path: str) -> bytes:
    return b"".join([chunk async for chunk in subject.provider.read_file(handle, path)])


async def _refused(operation: Callable[[], Awaitable[object]]) -> SandboxProviderError:
    with pytest.raises(SandboxProviderError) as failure:
        await operation()
    return failure.value


async def _should_have_no_sleep_left(subject: SandboxUnderTest, handle: Handle) -> None:
    check = await _run_to_end(subject, handle, _shell(NO_SLEEP_LEFT_COMMAND))

    _should_exit(check, 1, "the abandoned command was killed")


def _should_exit(outputs: list[Output], code: int, because: str = "") -> None:
    assert outputs, "a command ends with its exit"
    assert outputs[-1].stream == "exit", because
    assert not outputs[-1].timed_out, because
    assert outputs[-1].exit_code == code, because


def _should_fail_to_reach(outputs: list[Output], because: str = "") -> None:
    """Exits with a failure that is not 127: the program ran and could not connect."""
    assert outputs and outputs[-1].stream == "exit" and not outputs[-1].timed_out, because
    assert outputs[-1].exit_code not in (0, 127, None), because


def _of(outputs: list[Output], stream: str) -> list[Output]:
    return [output for output in outputs if output.stream == stream]


def _bytes(outputs: list[Output], stream: str) -> bytes:
    return b"".join(output.data for output in _of(outputs, stream))


def _text(outputs: list[Output], stream: str) -> str:
    return _bytes(outputs, stream).decode()


def _should_be_drover_types(*values: object) -> None:
    """No vendor object may leave the adapter: every value, and every field of one, is a protocol
    type or a plain value."""
    for value in values:
        assert type(value).__module__ == protocol.__name__, "no vendor object may leave the adapter"
        for item in fields(value):  # type: ignore[arg-type]
            inner = getattr(value, item.name)
            assert type(inner).__module__ in ("builtins", "datetime", "uuid"), item.name


# endregion

_SCENARIOS: dict[str, Callable[[SandboxUnderTest], Awaitable[None]]] = {
    CREATES_WITH_METADATA: creates_with_metadata,
    KEEPS_ALIVE: keeps_alive,
    RUNS_A_COMMAND: runs_a_command,
    EXITS_ZERO: exits_zero,
    ROUND_TRIPS_BINARY: round_trips_binary,
    LISTS_FILES: lists_files,
    DENIES_NETWORK: denies_network,
    PAUSES_AND_RESUMES: pauses_and_resumes,
    REFUSES_A_PAUSED_SANDBOX: refuses_a_paused_sandbox,
    PAUSES_A_PAUSED_SANDBOX: pauses_a_paused_sandbox,
    DESTROYS: destroys,
    REFUSES_ANOTHER_GROUPS_HANDLE: refuses_another_groups_handle,
    REFUSES_A_WRONG_TOKEN: refuses_a_wrong_token,
    KILLS_ON_CANCEL: kills_on_cancel,
    STOPS_AT_THE_TIME_LIMIT: stops_at_the_time_limit,
    REFUSES_WHAT_IT_DOES_NOT_CLAIM: refuses_what_it_does_not_claim,
    CREATES_ONCE_PER_KEY: creates_once_per_key,
    RESUME_KEEPS_A_RUNNING_SANDBOX: resume_keeps_a_running_sandbox,
    REPORTS_A_GONE_SANDBOX: reports_a_gone_sandbox,
    PAUSES_AT_THE_IDLE_TIME: pauses_at_the_idle_time,
    PASSES_STDIN_ENVIRONMENT_AND_FOLDER: passes_stdin_environment_and_folder,
    REPORTS_A_MISSING_PATH: reports_a_missing_path,
    RESOLVES_RELATIVE_PATHS_UNDER_HOME: resolves_relative_paths_under_home,
    ALLOWS_ONLY_LISTED_HOSTS: allows_only_listed_hosts,
    OPEN_DENIES_PRIVATE_RANGES: open_denies_private_ranges,
    CLOSES_IPV6_WITH_IPV4: closes_ipv6_with_ipv4,
    HAS_THE_DESKTOP_TOOLS: has_the_desktop_tools,
    CREATES_WITH_THE_ASKED_CPU: creates_with_the_asked_cpu,
    CREATES_WITH_THE_ASKED_MEMORY: creates_with_the_asked_memory,
}
