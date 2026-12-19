"""An environment written for the reference server starts this one unchanged where it can."""

import os
from pathlib import Path

import pytest

from drover.config import ReferenceSettingError, accept_reference_names


def accepted(env: dict[str, str]) -> dict[str, str]:
    accept_reference_names(env)
    return env


def test_reference_compose_environment_reaches_this_servers_names() -> None:
    # The environment compose.yaml gives the reference server, with its optional values set.
    env = accepted(
        {
            "Files__Path": "/var/lib/drover/files",
            "Drover__Sandbox__Docker__Endpoint": "tcp://docker-gate:2375",
            "Drover__Sandbox__Docker__DesktopImage": "",
            "Drover__Models__ClaudeRunner__Address": "http://claude-runner:8080",
            "Drover__Git__GitHub__ClientId": "Iv1.sample",
            "Drover__Git__GitHub__AppSlug": "sample-app",
            "Drover__Git__GitHub__PrivateKeyFile": "/run/secrets/github.pem",
            "drover__voice__speech__baseurl": "http://speech:8880/v1/",
        }
    )
    assert env["Files__Root"] == "/var/lib/drover/files"
    assert env["DROVER_ENGINE_GATE_URL"] == "http://docker-gate:2375"
    # Empty means "offer no desktops" in both servers, so the empty value is carried.
    assert env["DROVER_SANDBOX_DESKTOP_IMAGE"] == ""
    assert env["DROVER_CLAUDE_RUNNER_URL"] == "http://claude-runner:8080"
    assert env["DROVER__GIT__GITHUB__CLIENTID"] == "Iv1.sample"
    assert env["DROVER__GIT__GITHUB__APPSLUG"] == "sample-app"
    assert env["DROVER__GIT__GITHUB__PRIVATEKEYFILE"] == "/run/secrets/github.pem"
    assert env["DROVER_VOICE_SPEECH_BASE_URL"] == "http://speech:8880/v1/"


def test_this_servers_own_name_wins() -> None:
    env = accepted(
        {
            "Files__Path": "/old",
            "Files__Root": "/new",
            "Drover__Sandbox__Docker__DesktopImage": "old:desktop",
            "DROVER_SANDBOX_DESKTOP_IMAGE": "",
        }
    )
    assert env["Files__Root"] == "/new"
    assert env["DROVER_SANDBOX_DESKTOP_IMAGE"] == ""


def test_reference_names_match_in_any_letter_case() -> None:
    env = accepted(
        {
            "DATABASE__HOST": "db",
            "database__apppasswordfile": "/run/secrets/app_password",
            "RUNS__WORKERS": "4",
            "drover__memory__provider": "honcho",
            "Drover__Memory__Honcho__BASEURL": "https://memory.example/",
        }
    )
    assert env["Database__Host"] == "db"
    assert env["Database__AppPasswordFile"] == "/run/secrets/app_password"
    assert env["Runs__Workers"] == "4"
    assert env["Drover__Memory__Provider"] == "honcho"
    assert env["Drover__Memory__Honcho__BaseUrl"] == "https://memory.example/"


def test_sandbox_and_broker_settings() -> None:
    env = accepted(
        {
            "Drover__Sandbox__Docker__Cpus": "3.0",
            "Drover__Sandbox__Docker__PidsLimit": "512",
            "Drover__Sandbox__Docker__ServerContainer": "drover-api",
            "Drover__SecretBroker__Port": "9081",
            "Drover__SecretBroker__Ports": "443",
        }
    )
    assert env["DROVER_SANDBOX_CPUS"] == "3"
    assert env["DROVER_SANDBOX_PIDS"] == "512"
    assert env["DROVER_SERVER_CONTAINER"] == "drover-api"
    assert env["DROVER_EGRESS_PORT"] == "9081"
    assert env["DROVER_EGRESS_ALLOWED_PORTS"] == "443"


def test_a_broker_the_reference_does_not_listen_on_stays_off() -> None:
    env = accepted({"Drover__SecretBroker__Listen": "false", "Drover__SecretBroker__Port": "9081"})
    assert "DROVER_EGRESS_PORT" not in env


def test_a_fractional_cpu_limit_stops_the_start_instead_of_changing() -> None:
    # Rounding either way would change a limit the operator set; one way would loosen it.
    with pytest.raises(ReferenceSettingError, match="Drover__Sandbox__Docker__Cpus"):
        accept_reference_names({"Drover__Sandbox__Docker__Cpus": "1.5"})


def test_a_non_http_engine_endpoint_is_named() -> None:
    with pytest.raises(ReferenceSettingError, match="Drover__Sandbox__Docker__Endpoint"):
        accept_reference_names({"Drover__Sandbox__Docker__Endpoint": "unix:///var/run/docker.sock"})


def test_runner_secret_file_is_read_with_the_key_file_checks(tmp_path: Path) -> None:
    path = tmp_path / "secret"
    path.write_text("r" * 48 + "\n", encoding="utf-8")
    path.chmod(0o400)
    env = accepted({"Drover__Models__ClaudeRunner__SecretFile": str(path)})
    assert env["DROVER_CLAUDE_RUNNER_SECRET"] == "r" * 48
    assert "Drover__Models__ClaudeRunner__SecretFile" in env

    path.chmod(0o644)
    with pytest.raises(PermissionError):
        accept_reference_names({"Drover__Models__ClaudeRunner__SecretFile": str(path)})


def test_reference_only_storage_is_named_not_guessed() -> None:
    with pytest.raises(
        ReferenceSettingError, match="DataProtection__KeyPath.*DROVER_VAULT_KEYS_FILE"
    ):
        accept_reference_names({"DataProtection__KeyPath": "/var/lib/drover/keys"})
    with pytest.raises(ReferenceSettingError, match="ConnectionStrings__Drover.*Database__Host"):
        accept_reference_names({"ConnectionStrings__Drover": "Host=db"})
    # With this server's own settings present they are ignored, as an unused setting would be.
    env = {
        "DataProtection__KeyPath": "/k",
        "DROVER_VAULT_KEYS_FILE": "/v",
        "DROVER_TICKET_KEYS_FILE": "/t",
        "ConnectionStrings__Drover": "Host=db",
        "Database__Host": "db",
    }
    assert accepted(dict(env)) == env


def test_errors_never_repeat_a_value() -> None:
    value = "unix:///private/value"
    with pytest.raises(ReferenceSettingError) as raised:
        accept_reference_names({"Drover__Sandbox__Docker__Endpoint": value})
    assert value not in str(raised.value)


def test_the_server_names_the_setting_it_cannot_take(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from drover import __main__ as entry

    monkeypatch.setattr(os, "environ", {"Drover__Sandbox__Docker__Cpus": "1.5"})
    assert entry.main() == 1
    assert "Drover startup failed. Drover__Sandbox__Docker__Cpus" in capsys.readouterr().err
