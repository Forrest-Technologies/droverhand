import base64
import os
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from drover.data import DatabasePool
from drover.egress import EgressTokens
from drover.policy import DEFAULT, Policy
from drover.sandboxes.host import SandboxSettingError, chosen_adapter, proxy_config, sandbox_host


def test_egress_is_opt_in_and_requires_private_signing_keys(tmp_path: Path) -> None:
    assert proxy_config({}) is None
    config = {"DROVER_EGRESS_PORT": "8081"}
    with pytest.raises(KeyError):
        proxy_config(config)
    path = tmp_path / "keys"
    path.write_bytes(base64.urlsafe_b64encode(os.urandom(32)))
    config["DROVER_EGRESS_KEYS_FILE"] = str(path)
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        proxy_config(config)
    path.chmod(0o600)
    loaded = proxy_config(config)
    assert loaded
    settings, keys = loaded
    assert settings.port == 8081
    box = uuid4()
    assert EgressTokens(keys).verify(box, EgressTokens(keys).issue(box))
    config.update(DROVER_ENGINE_GATE_URL="http://gate", DROVER_EGRESS_CERTIFICATE="tls.pem")
    with pytest.raises(ValueError):
        proxy_config(config)


# Ports of SandboxKeySettingTests (tests/Drover.Server.Tests/SandboxServerTests.cs) for the one
# adapter this server has, and of PolicyStartupTests.A_named_provider_the_adapter_rule_leaves_out.

_GATE = {"DROVER_ENGINE_GATE_URL": "http://docker-gate:2375"}
_STRICT = Policy.resolve(overrides={"SandboxAdapters": "HardBoundaryOnly"})


def test_no_endpoint_registers_no_provider_and_is_not_an_error() -> None:
    assert chosen_adapter({}, DEFAULT) is None
    assert chosen_adapter({"DROVER_ENGINE_GATE_URL": "  "}, DEFAULT) is None


def test_a_docker_endpoint_alone_registers_the_docker_provider() -> None:
    assert chosen_adapter(_GATE, DEFAULT) == "docker"
    assert chosen_adapter({**_GATE, "drover__sandbox__provider": " Docker "}, DEFAULT) == "docker"


@pytest.mark.parametrize("value", ["none", "None"])
def test_provider_none_registers_nothing(value: str) -> None:
    assert chosen_adapter({**_GATE, "Drover__Sandbox__Provider": value}, DEFAULT) is None
    assert chosen_adapter({**_GATE, "Drover__Sandbox__Provider": value}, _STRICT) is None


def test_naming_docker_without_an_endpoint_stops_the_server_naming_the_setting() -> None:
    with pytest.raises(SandboxSettingError) as failure:
        chosen_adapter({"Drover__Sandbox__Provider": "docker"}, DEFAULT)
    assert str(failure.value) == (
        "Drover__Sandbox__Provider is docker, but DROVER_ENGINE_GATE_URL is not set."
    )


def test_an_unknown_provider_stops_the_server() -> None:
    key = "e2b_" + os.urandom(20).hex()
    for named, shown in (
        ("elsewhere", '"elsewhere"'),
        (key, "not a provider name"),
        ("x" * 33, ""),
    ):
        with pytest.raises(SandboxSettingError) as failure:
            chosen_adapter({**_GATE, "Drover__Sandbox__Provider": named}, DEFAULT)
        message = str(failure.value)
        assert "Drover__Sandbox__Provider" in message
        assert shown in message
        assert "docker, none" in message
        assert key not in message
        assert key[:8] not in message
        assert "x" * 33 not in message
    # The other server's hard-boundary adapter is not one this server has, and it says so.
    with pytest.raises(SandboxSettingError, match='"e2b"'):
        chosen_adapter({**_GATE, "Drover__Sandbox__Provider": "e2b"}, DEFAULT)


@pytest.mark.parametrize(
    "setting", ["Drover__Sandbox__E2B__ApiKey", "DROVER__SANDBOX__E2B__APIKEYFILE"]
)
def test_an_e2b_key_never_falls_back_to_docker_unasked(setting: str) -> None:
    key = "e2b_" + os.urandom(20).hex()
    with pytest.raises(SandboxSettingError) as failure:
        chosen_adapter({**_GATE, setting: key}, DEFAULT)
    assert "Drover__Sandbox__Provider" in str(failure.value)
    assert key not in str(failure.value)
    # Naming docker uses it even with an E2B key present, and none still means none.
    assert chosen_adapter({**_GATE, setting: key, "Drover__Sandbox__Provider": "docker"}, DEFAULT)
    assert not chosen_adapter({**_GATE, setting: key, "Drover__Sandbox__Provider": "none"}, DEFAULT)


def test_the_strict_adapter_rule_leaves_a_detected_docker_out_and_stops_the_server_when_named(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert chosen_adapter(_GATE, _STRICT) is None
    assert any("SandboxAdapters" in record.getMessage() for record in caplog.records)
    with pytest.raises(SandboxSettingError) as failure:
        chosen_adapter({**_GATE, "Drover__Sandbox__Provider": "docker"}, _STRICT)
    message = str(failure.value)
    assert "Drover__Sandbox__Provider" in message
    assert "docker" in message
    assert "SandboxAdapters" in message
    assert "HardBoundaryOnly" in message
    assert _GATE["DROVER_ENGINE_GATE_URL"] not in message


def test_the_hosted_preset_does_not_register_docker() -> None:
    hosted = Policy.resolve("hosted", protected_keys=True)
    assert hosted.values["SandboxAdapters"] == "HardBoundaryOnly"
    assert not hosted.allows_sandbox_adapter(hard_boundary=False)
    assert hosted.allows_sandbox_adapter(hard_boundary=True)
    assert DEFAULT.allows_sandbox_adapter(hard_boundary=False)
    assert chosen_adapter(_GATE, hosted) is None


async def test_a_provider_the_rule_leaves_out_is_never_built_and_nothing_listens(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "keys"
    path.write_bytes(base64.urlsafe_b64encode(os.urandom(32)))
    path.chmod(0o600)
    monkeypatch.setenv("DROVER_ENGINE_GATE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("DROVER_EGRESS_PORT", "18081")
    monkeypatch.setenv("DROVER_EGRESS_KEYS_FILE", str(path))

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("the adapter the rule leaves out was built")

    monkeypatch.setattr("drover.sandboxes.host.docker_provider_from_environment", refuse)
    monkeypatch.setattr("drover.sandboxes.host.EgressBroker", refuse)
    async with sandbox_host(cast("DatabasePool", None), _STRICT, listen=True) as provider:
        assert provider is None
