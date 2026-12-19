"""Runner configuration loaded from the isolated sidecar environment."""

import os
from dataclasses import dataclass
from pathlib import Path

FORWARDED_VARIABLES = (
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "NODE_EXTRA_CA_CERTS",
)


def _read(name: str) -> str | None:
    """A setting by its own name, else by the .NET runner's ClaudeRunner__ name in any letter
    case, so a runner app configured for the .NET runner keeps working."""
    if (value := os.environ.get(name)) is not None:
        return value
    reference = _REFERENCE_NAMES[name].lower()
    return next((value for key, value in os.environ.items() if key.lower() == reference), None)


def _positive(name: str, default: int) -> int:
    try:
        value = int(_read(name) or "", 10)
    except ValueError:
        return default
    return value if value > 0 else default


# This runner's names and the .NET runner's (ClaudeRunner:* in its configuration).
_REFERENCE_NAMES = {
    "CLAUDE_RUNNER_SECRET": "ClaudeRunner__Secret",
    "CLAUDE_RUNNER_SECRET_FILE": "ClaudeRunner__SecretFile",
    "CLAUDE_RUNNER_CLI_PATH": "ClaudeRunner__CliPath",
    "CLAUDE_RUNNER_INSTALLER_PATH": "ClaudeRunner__InstallerPath",
    "CLAUDE_RUNNER_INSTALL_HOME": "ClaudeRunner__InstallHome",
    "CLAUDE_RUNNER_PROFILES_PATH": "ClaudeRunner__ProfilesPath",
    "CLAUDE_RUNNER_WORK_PATH": "ClaudeRunner__WorkPath",
    "CLAUDE_RUNNER_MOST_TURNS": "ClaudeRunner__MostTurns",
    "CLAUDE_RUNNER_MOST_TURNS_PER_PROFILE": "ClaudeRunner__MostTurnsPerProfile",
    "CLAUDE_RUNNER_MOST_QUEUED_PER_PROFILE": "ClaudeRunner__MostQueuedPerProfile",
    "CLAUDE_RUNNER_MOST_SIGN_INS": "ClaudeRunner__MostSignIns",
}


@dataclass(frozen=True, slots=True)
class RunnerOptions:
    cli_path: Path = Path("/opt/claude/.local/bin/claude")
    installer_path: Path = Path("/usr/local/bin/install-claude")
    install_home: Path = Path("/opt/claude")
    profiles_path: Path = Path("/var/lib/claude-runner/profiles")
    work_path: Path = Path("/tmp/claude-runner")  # noqa: S108 - container scratch volume.
    secret: str | None = None
    install_timeout: float = 600
    install_retry_after: float = 60
    most_turns: int = 8
    most_turns_per_profile: int = 2
    most_queued_per_profile: int = 4
    queue_wait: float = 30
    most_sign_ins: int = 4
    turn_timeout: float = 600
    sign_in_timeout: float = 600
    command_timeout: float = 60
    version_timeout: float = 30
    most_output_bytes: int = 32 * 1024 * 1024
    most_line_bytes: int = 8 * 1024 * 1024

    @classmethod
    def from_environment(cls) -> "RunnerOptions":
        defaults = cls()
        secret = _read("CLAUDE_RUNNER_SECRET")
        secret_file = _read("CLAUDE_RUNNER_SECRET_FILE")
        if (secret is None or not secret.strip()) and secret_file:
            path = Path(secret_file)
            secret = path.read_text(encoding="utf-8").strip() if path.is_file() else None
        return cls(
            cli_path=Path(_read("CLAUDE_RUNNER_CLI_PATH") or defaults.cli_path),
            installer_path=Path(_read("CLAUDE_RUNNER_INSTALLER_PATH") or defaults.installer_path),
            install_home=Path(_read("CLAUDE_RUNNER_INSTALL_HOME") or defaults.install_home),
            profiles_path=Path(_read("CLAUDE_RUNNER_PROFILES_PATH") or defaults.profiles_path),
            work_path=Path(_read("CLAUDE_RUNNER_WORK_PATH") or defaults.work_path),
            secret=secret.strip() if secret and secret.strip() else None,
            most_turns=_positive("CLAUDE_RUNNER_MOST_TURNS", 8),
            most_turns_per_profile=_positive("CLAUDE_RUNNER_MOST_TURNS_PER_PROFILE", 2),
            most_queued_per_profile=_positive("CLAUDE_RUNNER_MOST_QUEUED_PER_PROFILE", 4),
            most_sign_ins=_positive("CLAUDE_RUNNER_MOST_SIGN_INS", 4),
        )
