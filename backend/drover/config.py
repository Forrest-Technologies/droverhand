"""Load explicit operator settings. Error messages name settings, never values."""

import os
import re
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlsplit

from drover.accounts.credentials import Tickets
from drover.keys import private_bytes
from drover.vault_protection import KeyProtection


class ReferenceSettingError(ValueError):
    """A reference server setting this server cannot take as it is. Names settings, never values."""


def _engine_endpoint(value: str) -> str:
    # The reference reaches the engine with tcp://host:port, which is plain HTTP.
    parts = urlsplit(value.strip())
    if parts.scheme not in {"tcp", "http"} or not parts.hostname:
        raise ReferenceSettingError(
            "Drover__Sandbox__Docker__Endpoint must be tcp:// or http:// with a host and port "
            "here (the engine gate). Set DROVER_ENGINE_GATE_URL instead."
        )
    return parts._replace(scheme="http").geturl()


def _whole_cpus(value: str) -> str:
    # Rounding either way changes a limit the operator chose, and one way loosens it.
    try:
        cpus = float(value)
    except ValueError:
        return value
    if not cpus.is_integer():
        raise ReferenceSettingError(
            "Drover__Sandbox__Docker__Cpus must be a whole number of CPUs here. Set "
            "DROVER_SANDBOX_CPUS to the limit you want."
        )
    return str(int(cpus))


def _file_text(value: str) -> str:
    return private_bytes(Path(value)).decode("utf-8").strip()


def _same(value: str) -> str:
    return value


def _origin_of(value: str) -> str:
    # The reference takes a whole address; this server reads only its scheme and host.
    parts = urlsplit(value.strip())
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else value


# (reference name, this server's name, conversion). The reference reads settings in any letter
# case; so does this table. docs/python-backend/self-hosting.md lists what is not here.
_RENAMED: tuple[tuple[str, str, Callable[[str], str]], ...] = (
    ("Files__Path", "Files__Root", _same),
    ("DROVER_PREVIEW_URL", "Preview__Origin", _origin_of),
    ("Drover__PreviewUrl", "Preview__Origin", _origin_of),
    ("Drover__Sandbox__Docker__Endpoint", "DROVER_ENGINE_GATE_URL", _engine_endpoint),
    ("Drover__Sandbox__Docker__Image", "DROVER_SANDBOX_IMAGE", _same),
    ("Drover__Sandbox__Docker__DesktopImage", "DROVER_SANDBOX_DESKTOP_IMAGE", _same),
    ("Drover__Sandbox__Docker__Runtime", "DROVER_SANDBOX_RUNTIME", _same),
    ("Drover__Sandbox__Docker__MemoryMb", "DROVER_SANDBOX_MEMORY_MB", _same),
    ("Drover__Sandbox__Docker__DesktopMemoryMb", "DROVER_SANDBOX_DESKTOP_MEMORY_MB", _same),
    ("Drover__Sandbox__Docker__DesktopSharedMemoryMb", "DROVER_SANDBOX_DESKTOP_SHM_MB", _same),
    ("Drover__Sandbox__Docker__Cpus", "DROVER_SANDBOX_CPUS", _whole_cpus),
    ("Drover__Sandbox__Docker__PidsLimit", "DROVER_SANDBOX_PIDS", _same),
    ("Drover__Sandbox__Docker__Subnet", "DROVER_SANDBOX_SUBNET", _same),
    ("Drover__Sandbox__Docker__ServerContainer", "DROVER_SERVER_CONTAINER", _same),
    ("Drover__SecretBroker__CertificatePath", "DROVER_EGRESS_CERTIFICATE", _same),
    ("Drover__SecretBroker__CertificateKeyPath", "DROVER_EGRESS_CERTIFICATE_KEY", _same),
    ("Drover__SecretBroker__IdleSeconds", "DROVER_EGRESS_IDLE_SECONDS", _same),
    ("Drover__SecretBroker__ConnectSeconds", "DROVER_EGRESS_CONNECT_SECONDS", _same),
    (
        "Drover__SecretBroker__SignInFailuresPerMinute",
        "DROVER_EGRESS_SIGN_IN_FAILURES_PER_MINUTE",
        _same,
    ),
    ("Drover__SecretBroker__Ports", "DROVER_EGRESS_ALLOWED_PORTS", _same),
    ("Drover__Models__ClaudeRunner__Address", "DROVER_CLAUDE_RUNNER_URL", _same),
    ("Drover__Models__ClaudeRunner__Secret", "DROVER_CLAUDE_RUNNER_SECRET", _same),
    # Read with the same owner-only checks as every key file. The serving process starts its
    # helpers with an empty environment, so the value goes no further than this process.
    ("Drover__Models__ClaudeRunner__SecretFile", "DROVER_CLAUDE_RUNNER_SECRET", _file_text),
    ("Drover__Models__SignIn__copilot_signin__ClientId", "DROVER_COPILOT_CLIENT_ID", _same),
    (
        "Drover__Models__SignIn__copilot_signin__ClientSecret",
        "DROVER_COPILOT_CLIENT_SECRET",
        _same,
    ),
    ("Drover__Models__SignIn__xai_signin__ClientId", "DROVER_XAI_CLIENT_ID", _same),
    ("Drover__Models__SignIn__poe_signin__ClientId", "DROVER_POE_CLIENT_ID", _same),
    (
        "Drover__Models__SignIn__openai_signin__Code__ClientId",
        "DROVER_OPENAI_CODE_CLIENT_ID",
        _same,
    ),
    ("Drover__Voice__Speech__BaseUrl", "DROVER_VOICE_SPEECH_BASE_URL", _same),
    ("Drover__Voice__Speech__Model", "DROVER_VOICE_SPEECH_MODEL", _same),
    ("Drover__Voice__Speech__Voice", "DROVER_VOICE_SPEECH_VOICE", _same),
    ("Drover__Voice__Transcription__BaseUrl", "DROVER_VOICE_TRANSCRIPTION_BASE_URL", _same),
    ("Drover__Voice__Transcription__Model", "DROVER_VOICE_TRANSCRIPTION_MODEL", _same),
)
# Names both servers use, which this one reads in one letter case only.
_SAME_NAME = (
    *(
        f"Database__{name}"
        for name in (
            "Host",
            "Port",
            "Database",
            "SslMode",
            "TimeoutSeconds",
            "Password",
            "PasswordFile",
            "OwnerPassword",
            "OwnerPasswordFile",
            "AppPassword",
            "AppPasswordFile",
        )
    ),
    "Files__UnsentUploadDays",
    "Runs__Workers",
    "Runs__PollSeconds",
    "Drover__Memory__Provider",
    "Drover__Memory__RecallMaxCharacters",
    "Drover__Memory__RecallTimeoutSeconds",
    "Drover__Memory__RememberTimeoutSeconds",
    *(
        f"Drover__Memory__Honcho__{name}"
        for name in ("BaseUrl", "ApiKey", "ApiKeyFile", "MaxResponseBytes", "RequestTimeoutSeconds")
    ),
)
_GITHUB = "drover__git__github__"


def accept_reference_names(env: MutableMapping[str, str]) -> None:
    """Give each setting the reference server's environment names to the name this server reads.

    Run once at start, before anything reads the environment. This server's own name wins when
    both are set, and a value is carried as it is, empty included: an empty desktop image means
    no desktops in both servers.
    """
    folded = {name.lower(): name for name in env}

    def given(name: str) -> str | None:
        found = folded.get(name.lower())
        return None if found is None else env[found]

    for name in _SAME_NAME:
        if name not in env and (value := given(name)) is not None:
            env[name] = value
    for name in [name for name in env if name.lower().startswith(_GITHUB)]:
        env.setdefault(name.upper(), env[name])
    for reference, own, convert in _RENAMED:
        if own not in env and (value := given(reference)) is not None:
            env[own] = convert(value)
    # The reference frames previews for the application at its public address.
    if env.get("Preview__Origin") and "App__Origin" not in env and env.get("DROVER_PUBLIC_URL"):
        env["App__Origin"] = _origin_of(env["DROVER_PUBLIC_URL"])
    # The reference listens for sandbox egress unless told not to. Here the listener also needs
    # DROVER_EGRESS_KEYS_FILE, so it is turned on by a port, never by default.
    port = given("Drover__SecretBroker__Port")
    listen = (given("Drover__SecretBroker__Listen") or "true").strip().lower()
    if "DROVER_EGRESS_PORT" not in env and port is not None and listen != "false":
        env["DROVER_EGRESS_PORT"] = port
    if given("DataProtection__KeyPath") is not None and not (
        env.get("DROVER_VAULT_KEYS_FILE") and env.get("DROVER_TICKET_KEYS_FILE")
    ):
        raise ReferenceSettingError(
            "DataProtection__KeyPath is the reference server's key ring, which this server does "
            "not read. Set DROVER_VAULT_KEYS_FILE and DROVER_TICKET_KEYS_FILE; "
            "backend/cutover/README.md converts stored secrets."
        )
    if given("ConnectionStrings__Drover") is not None and "Database__Host" not in env:
        raise ReferenceSettingError(
            "ConnectionStrings__Drover is not read here. Set Database__Host and "
            "Database__AppPassword (or Database__AppPasswordFile) instead."
        )


class MissingSettingError(ValueError):
    """Settings every server process needs are not set. Names the settings, never a value."""


def require_settings(env: Mapping[str, str]) -> None:
    """Stops the start, naming each missing setting, before anything tries to use one. Run after
    accept_reference_names, which gives the reference server's names this server's spelling."""

    def given(*names: str) -> bool:
        return any((env.get(name) or "").strip() for name in names)

    missing = []
    if not given("Database__Host"):
        missing.append("Database__Host (the database server's name)")
    if not given("Database__AppPassword", "Database__AppPasswordFile"):
        missing.append("Database__AppPassword or Database__AppPasswordFile (drover_app's password)")
    if missing:
        raise MissingSettingError(
            f"Not set: {'; '.join(missing)}. docs/platform-deploy.md lists every setting."
        )


def secret(setting: str) -> str:
    value, path = os.getenv(setting), os.getenv(setting + "File")
    if bool(value) == bool(path):
        raise ValueError(f"Supply exactly one of {setting} and {setting}File")
    if path:
        value = private_bytes(Path(path)).decode("utf-8")
    if not value or not value.strip():
        raise ValueError(f"Empty {setting}")
    return value.strip()


@dataclass(frozen=True, slots=True)
class Database:
    host: str
    port: int
    name: str
    ssl: str
    timeout: int
    password: str = field(repr=False)
    role: str

    @classmethod
    def load(cls, role: str = "drover_app") -> "Database":
        key = {
            "postgres": "Password",
            "drover_owner": "OwnerPassword",
            "drover_app": "AppPassword",
        }[role]
        host = os.environ["Database__Host"]
        port = int(os.getenv("Database__Port", "5432"))
        name = os.getenv("Database__Database", "postgres")
        timeout = int(os.getenv("Database__TimeoutSeconds", "3"))
        mode = os.getenv("Database__SslMode", "Prefer").lower().replace("-", "")
        ssl = {
            "disable": "disable",
            "allow": "allow",
            "prefer": "prefer",
            "require": "require",
            "verifyca": "verify-ca",
            "verifyfull": "verify-full",
        }.get(mode)
        if (
            not re.fullmatch(r"[a-zA-Z0-9._-]+", host)
            or not name
            or not ssl
            or not 1 <= port <= 65535
            or timeout <= 0
        ):
            raise ValueError("Invalid PostgreSQL configuration")
        return cls(host, port, name, ssl, timeout, secret("Database__" + key), role)

    def dsn(self) -> str:
        return (
            f"postgresql://{self.role}:{quote(self.password, safe='')}@{self.host}:"
            f"{self.port}/{quote(self.name, safe='')}?sslmode={self.ssl}"
        )


def ticket_keys(protection: KeyProtection | None = None) -> Tickets:
    """The keys in DROVER_TICKET_KEYS_FILE, through the certificate that protects them if any."""
    if protection is None:
        protection = KeyProtection.load(os.environ)
    path = Path(os.environ["DROVER_TICKET_KEYS_FILE"])
    keys = protection.read("DROVER_TICKET_KEYS_FILE", path)
    if not 1 <= len(keys) <= 8:
        raise ValueError("Invalid ticket key count")
    return Tickets(keys)
