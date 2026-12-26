"""The files a self-hoster runs, read as data: compose.yaml with its overlays, and the Dockerfiles the
captain-definition files build. Each rule is one a careless edit could break without any container
noticing: a privilege, a port open to the network, an image that is not pinned, a secret the serving
process should never see, a service that starts when nobody asked for it."""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ALLOWED_CAPABILITIES = {
    "CHOWN",
    "DAC_OVERRIDE",
    "DAC_READ_SEARCH",
    "FOWNER",
    "SETGID",
    "SETUID",
    "NET_BIND_SERVICE",
}
# compose.voice.yaml is left out: its speech service writes to its own filesystem (not read-only).
OVERLAYS = ("compose.proxy.yaml", "compose.preview.yaml")


@cache
def _read(name: str) -> dict[str, Any]:
    # safe_load resolves the `<<: *server` merge keys the way compose does.
    loaded = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _services(name: str) -> dict[str, dict[str, Any]]:
    services = _read(name).get("services") or {}
    assert isinstance(services, dict)
    return services


MAIN = "compose.yaml"


def _service_cases() -> list[tuple[str, str]]:
    cases = [(MAIN, name) for name in _services(MAIN)]
    for overlay in OVERLAYS:
        # Only services an overlay adds; the ones it extends are checked through compose.yaml.
        cases += [(overlay, name) for name, body in _services(overlay).items() if "image" in body]
    return cases


@pytest.mark.parametrize(("file", "name"), _service_cases())
def test_every_service_drops_every_capability_and_cannot_gain_privileges(
    file: str, name: str
) -> None:
    service = _services(file)[name]
    assert service.get("privileged") is not True
    assert "ALL" in service.get("cap_drop", [])
    assert set(service.get("cap_add", [])) <= ALLOWED_CAPABILITIES
    assert "no-new-privileges:true" in service.get("security_opt", [])
    assert service.get("read_only") is True
    assert service.get("network_mode") in (None, "none")
    assert "pid" not in service and "ipc" not in service
    assert not service.get("devices")
    if name != "docker-proxy":
        assert not any("docker.sock" in str(volume) for volume in service.get("volumes", []))


@pytest.mark.parametrize(("file", "name"), _service_cases())
def test_every_image_from_elsewhere_is_pinned_by_digest(file: str, name: str) -> None:
    service = _services(file)[name]
    if "build" not in service:
        assert re.search(r"@sha256:[0-9a-f]{64}$", str(service["image"])), name


@pytest.mark.parametrize("name", ["drover", "worker"])
def test_the_serving_processes_run_as_their_own_non_root_user_without_privileges(
    name: str,
) -> None:
    service = _services(MAIN)[name]
    assert service["user"] == "1654:1654"
    assert service["cap_drop"] == ["ALL"]
    assert "cap_add" not in service
    assert "no-new-privileges:true" in service["security_opt"]


@pytest.mark.parametrize("name", ["drover", "worker"])
def test_the_serving_processes_mount_only_their_own_secret(name: str) -> None:
    volumes = _services(MAIN)[name]["volumes"]
    assert "drover-app-secrets:/run/secrets:ro" in volumes
    assert not any(volume.startswith("drover-secrets:") for volume in volumes)
    assert not any(volume.startswith("drover-upgrade-backup:") for volume in volumes)


def test_every_port_of_the_main_file_is_bound_to_this_machine_only() -> None:
    ports = [port for body in _services(MAIN).values() for port in body.get("ports", [])]
    assert ports
    assert all(str(port).startswith("127.0.0.1:") for port in ports)


def test_speech_loads_its_phonemizer_outside_the_audio_tmpfs() -> None:
    speech = _services("compose.voice.yaml")["speech"]
    assert not speech.get("ports")
    audio = Path(speech["environment"]["TEMP_FILE_DIR"])
    library = Path(speech["environment"]["TMPDIR"])
    assert str(audio.parent) in speech["tmpfs"]
    assert library == Path("/home/appuser")
    assert not library.is_relative_to(audio.parent)


def test_data_secrets_keys_and_files_each_live_on_a_named_volume() -> None:
    volumes = _read(MAIN)["volumes"]
    for name in (
        "drover-db",
        "drover-secrets",
        "drover-app-secrets",
        "drover-keys",
        "drover-files",
        "drover-upgrade-backup",
    ):
        assert name in volumes


@pytest.mark.parametrize("name", ["drover", "worker"])
def test_the_server_keeps_files_and_keys_on_the_volumes_mounted_for_them(name: str) -> None:
    service = _services(MAIN)[name]
    environment = service["environment"]
    volumes = service["volumes"]
    assert f"drover-files:{environment['Files__Root']}" in volumes
    for setting in ("DROVER_VAULT_KEYS_FILE", "DROVER_TICKET_KEYS_FILE", "DROVER_EGRESS_KEYS_FILE"):
        assert f"drover-keys:{Path(environment[setting]).parent}" in volumes


def test_only_the_api_and_the_memory_service_get_the_memory_relays_secret() -> None:
    services = _services(MAIN)
    environment = services["drover"]["environment"]
    port = environment["Drover__Memory__Relay__Port"]
    folder = Path(environment["Drover__Memory__Relay__SecretFile"]).parent
    assert f"drover-memory-relay:{folder}:ro" in services["drover"]["volumes"]
    assert "drover-memory-relay:/memory-relay" in services["init"]["volumes"]
    assert "create /memory-relay/secret 1654:1654 0400" in str(services["init"]["command"])
    for name, service in services.items():
        assert not [published for published in service.get("ports", []) if port in str(published)]
        if name not in {"init", "drover", "mem0"}:
            assert "drover-memory-relay" not in str(service.get("volumes", []))
        if name != "drover":
            assert "Drover__Memory__Relay__Port" not in str(service.get("environment", {}))
    memory = services["mem0"]
    assert memory["environment"]["MEMORY_MODELS_URL"] == f"http://drover:{port}/v1"
    key = Path(memory["environment"]["MEMORY_MODELS_KEY_FILE"])
    assert key.name == "secret"
    assert f"drover-memory-relay:{key.parent.as_posix()}:ro" in memory["volumes"]


def test_the_memory_service_is_closed_in_and_nothing_waits_for_it() -> None:
    services = _services(MAIN)
    memory = services["mem0"]
    assert memory["user"] == "1654:1654"
    assert "cap_add" not in memory and "ports" not in memory and "expose" not in memory
    assert memory["networks"] == ["memory"]
    assert _read(MAIN)["networks"]["memory"] == {"internal": True}
    assert {name for name, body in services.items() if "memory" in body.get("networks", [])} == {
        "db",
        "drover",
        "worker",
        "mem0",
    }
    assert memory["mem_limit"] and memory["pids_limit"] and memory["healthcheck"]
    assert memory["restart"] == "unless-stopped"
    for name, body in services.items():
        assert "mem0" not in body.get("depends_on", {}), name


def test_the_memory_service_gets_files_with_its_own_secrets_and_no_other() -> None:
    services = _services(MAIN)
    memory = services["mem0"]
    assert set(memory["volumes"]) == {
        "drover-mem0-database:/run/mem0-database:ro",
        "drover-mem0-key:/run/mem0-key:ro",
        "drover-memory-relay:/run/memory-relay:ro",
    }
    # Every secret is a file: `docker inspect` shows the environment.
    assert {name for name in memory["environment"] if name.endswith(("PASSWORD", "KEY"))} == set()
    for name, service in services.items():
        if name not in {"init", "mem0"}:
            assert "drover-mem0-database" not in str(service.get("volumes", [])), name
    setup = services["database-init"]["environment"]["Database__Mem0PasswordFile"]
    assert setup == "/run/secrets/mem0_password"
    command = str(services["init"]["command"])
    assert "create /secrets/mem0_password 0:0 0400" in command
    assert "create /mem0-key/key 1654:1654 0400" in command


@pytest.mark.parametrize("name", ["drover", "worker"])
def test_the_server_uses_the_memory_service_unless_env_says_otherwise(name: str) -> None:
    service, memory = _services(MAIN)[name], _services(MAIN)["mem0"]
    environment = service["environment"]
    # Without a colon, so that an empty value in .env still means none.
    assert environment["Drover__Memory__Provider"] == "${DROVER_MEMORY_PROVIDER-mem0}"
    assert environment["Drover__Memory__Mem0__BaseUrl"] == "http://mem0:8000"
    assert environment["Drover__Memory__Mem0__ApiKeyFile"] == "/run/mem0-key/key"
    assert "Drover__Memory__Mem0__ApiKey" not in environment
    assert memory["environment"]["MEMORY_API_KEY_FILE"] == "/run/mem0-key/key"
    for body in (service, memory):
        assert "drover-mem0-key:/run/mem0-key:ro" in body["volumes"]
        assert "memory" in body["networks"]


def test_optional_services_stay_off_unless_their_profile_is_asked_for() -> None:
    required = {name for name, body in _services(MAIN).items() if not body.get("profiles")}
    assert required == {
        "init",
        "db",
        "upgrade-backup",
        "upgrade",
        "database-init",
        "drover",
        "worker",
        "claude-runner",
        "mem0",
        "sandbox-image",
        "sandbox-desktop-image",
        "docker-proxy",
        "docker-gate",
    }


@pytest.mark.parametrize("name", ["drover", "worker"])
def test_the_desktop_image_is_a_closed_one_shot_the_server_waits_for(name: str) -> None:
    image = _services(MAIN)["sandbox-desktop-image"]
    depends = _services(MAIN)[name]["depends_on"]
    assert image["network_mode"] == "none"
    assert image["restart"] == "no"
    assert image["image"] == "drover-sandbox-desktop:local"
    assert depends["sandbox-desktop-image"]["condition"] == "service_completed_successfully"


def test_the_upgrade_runs_before_the_migrations_and_the_servers() -> None:
    services = _services(MAIN)
    assert services["upgrade"]["depends_on"]["upgrade-backup"]["condition"] == (
        "service_completed_successfully"
    )
    assert services["database-init"]["depends_on"]["upgrade"]["condition"] == (
        "service_completed_successfully"
    )
    for name in ("drover", "worker"):
        assert services[name]["depends_on"]["database-init"]["condition"] == (
            "service_completed_successfully"
        )


def test_the_server_reaches_docker_only_through_the_gate_and_the_gate_only_through_the_proxy() -> (
    None
):
    services = _services(MAIN)
    gate = services["docker-gate"]
    proxy = services["docker-proxy"]
    for name in ("drover", "worker"):
        environment = services[name]["environment"]
        assert environment["DROVER_ENGINE_GATE_URL"] == "http://docker-gate:2375"
        assert not any("docker.sock" in str(volume) for volume in services[name]["volumes"])
    assert gate["environment"]["DROVER_GATE_UPSTREAM"] == "docker-proxy:2375"
    assert gate["environment"]["DROVER_GATE_ALLOW_FROM"] == "drover,worker"
    assert "-allowfrom=docker-gate" in proxy["command"]
    assert not any(item.startswith("-allowfrom=drover") for item in proxy["command"])
    assert not gate.get("ports")
    assert not gate.get("volumes")


def test_the_proxy_lets_through_only_the_network_calls_for_sandbox_networks() -> None:
    command = _services(MAIN)["docker-proxy"]["command"]
    post = next(item for item in command if item.startswith("-allowPOST="))
    delete = next(item for item in command if item.startswith("-allowDELETE="))
    get = next(item for item in command if item.startswith("-allowGET="))
    assert "networks/create" in post
    assert "networks/drover-net-[0-9a-f]{32}/(connect|disconnect)" in post
    assert "containers/drover-[0-9a-f]{32}/rename" in post
    assert "networks/drover-net-[0-9a-f]{32}" in delete
    assert "networks/drover-net-[0-9a-f]{32}" in get
    for item in (post, delete, get):
        assert "networks/.+" not in item and "networks/.*" not in item


def _last_stage(dockerfile: Path) -> list[str]:
    lines = dockerfile.read_text(encoding="utf-8").splitlines()
    start = max(index for index, line in enumerate(lines) if line.startswith("FROM "))
    return lines[start:]


def _captain(name: str) -> Path:
    definition = json.loads((ROOT / name).read_text(encoding="utf-8"))
    assert definition["schemaVersion"] == 2
    path: Path = ROOT / str(definition["dockerfilePath"])
    assert path.is_file(), name
    return path


@pytest.mark.parametrize(
    ("definition", "entrypoint"),
    [
        ("captain-definition", '["python", "-m", "drover.standalone"]'),
        ("captain-definition-claude-runner", '["python", "-m", "drover.claude_runner"]'),
        ("captain-definition-docker-gate", '["python", "-m", "drover.engine_gate"]'),
        ("captain-definition-mem0", '["python", "-m", "memory_server"]'),
    ],
)
def test_each_captain_definition_builds_the_python_image_as_a_non_root_user(
    definition: str, entrypoint: str
) -> None:
    # CapRover builds the last stage of the file it names, with the repository root as context.
    stage = _last_stage(_captain(definition))
    users = [line for line in stage if line.startswith("USER ")]
    assert users and users[-1] == "USER 1654:1654"
    assert f"ENTRYPOINT {entrypoint}" in stage


def test_compose_builds_the_same_files_the_captain_definitions_name() -> None:
    services = _services(MAIN)
    assert services["drover"]["build"] == {"context": ".", "target": "api"}
    assert services["worker"]["build"] == {"context": ".", "target": "worker"}
    for service, definition in (
        ("claude-runner", "captain-definition-claude-runner"),
        ("docker-gate", "captain-definition-docker-gate"),
        ("mem0", "captain-definition-mem0"),
    ):
        build = services[service]["build"]
        assert build["context"] == "."
        assert ROOT / build["dockerfile"] == _captain(definition)
    assert _captain("captain-definition") == ROOT / "Dockerfile"


def test_the_single_image_keeps_its_upgrade_backup_and_keys_on_volumes_it_owns() -> None:
    stage = "\n".join(_last_stage(ROOT / "Dockerfile"))
    assert "/var/lib/drover/keys /var/lib/drover/upgrade-backup" in stage
    assert "install -d -o 1654 -g 1654 -m 0700" in stage
