"""Every Python sandbox adapter through the one sandbox suite (sandbox_suite.py), offline.

Ports DockerConformanceTests.cs and E2BConformanceTests.cs: each adapter is asked the scenarios its
rig's provider claims, so a new adapter joins by adding a rig here.
"""

from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest

# The suite's assertions say what they found, as a test module's do.
pytest.register_assert_rewrite("sandbox_suite", "sandbox_rigs")

from sandbox_rigs import (
    E2B_AWAITING_CAPTURE,
    DockerRigs,
    E2BRigs,
    NamespaceEngine,
    docker_settings,
    docker_spec,
    e2b_settings,
    namespaces_available,
)
from sandbox_suite import Start, run_scenario, scenarios_for

from drover.sandboxes.docker_adapter import DockerSandboxProvider
from drover.sandboxes.e2b_adapter import E2BSandboxProvider


class _NoEngine:
    """Claims are read without an engine: the constructor sends nothing."""


_E2B_CLAIMED = [
    scenario
    for scenario in scenarios_for(
        E2BSandboxProvider(e2b_settings("claims"), allow_private_network=True).capabilities
    )
    if scenario not in E2B_AWAITING_CAPTURE
]
_DOCKER_CLAIMED = scenarios_for(
    DockerSandboxProvider(_NoEngine(), docker_settings()).capabilities  # type: ignore[arg-type]
)


@pytest.fixture
async def e2b() -> AsyncIterator[Start]:
    rigs = E2BRigs()
    try:
        yield rigs.start
    finally:
        await rigs.close()


@pytest.fixture
async def docker(tmp_path: Path) -> AsyncIterator[Start]:
    missing = namespaces_available()
    if missing is not None:
        pytest.fail(missing)
    rigs = DockerRigs(tmp_path)
    try:
        yield rigs.start
    finally:
        await rigs.close()


@pytest.mark.parametrize("scenario", _E2B_CLAIMED)
async def test_e2b_passes_the_sandbox_suite(e2b: Start, scenario: str) -> None:
    await run_scenario(scenario, e2b)


@pytest.mark.parametrize("scenario", _DOCKER_CLAIMED)
async def test_docker_passes_the_sandbox_suite(docker: Start, scenario: str) -> None:
    await run_scenario(scenario, docker)


def test_every_adapter_is_asked_the_scenarios_it_claims() -> None:
    """SandboxSuiteSelfTests: what each rig claims decides what it is asked."""
    assert "has_the_desktop_tools" in _E2B_CLAIMED
    assert "keeps_alive" in _E2B_CLAIMED
    assert "creates_with_the_asked_memory" not in _E2B_CLAIMED
    assert "has_the_desktop_tools" not in _DOCKER_CLAIMED
    assert "keeps_alive" not in _DOCKER_CLAIMED
    assert {"creates_with_the_asked_cpu", "creates_with_the_asked_memory"} <= set(_DOCKER_CLAIMED)
    assert "refuses_what_it_does_not_claim" in _DOCKER_CLAIMED


async def test_a_file_survives_pruning_a_paused_offline_container(tmp_path: Path) -> None:
    missing = namespaces_available()
    if missing is not None:
        pytest.fail(missing)
    engine = NamespaceEngine(tmp_path)
    spec = docker_spec()
    provider = DockerSandboxProvider(engine, docker_settings())
    try:
        handle = await provider.create(spec)
        path = "/home/user/saved.bin"
        content = bytes(range(256))
        await provider.write_file(handle, path, content)
        await provider.pause(handle)
        del engine.containers[handle.provider_id]

        restarted = DockerSandboxProvider(engine, docker_settings())
        resumed = await restarted.resume(replace(handle, recovery_spec=spec), spec.idle_seconds)
        assert resumed.was_paused
        assert b"".join([chunk async for chunk in restarted.read_file(resumed, path)]) == content
    finally:
        await engine.close()
