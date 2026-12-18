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


def _positive(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ""), 10)
    except ValueError:
        return default
    return value if value > 0 else default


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
        secret = os.environ.get("CLAUDE_RUNNER_SECRET")
        secret_file = os.environ.get("CLAUDE_RUNNER_SECRET_FILE")
        if (secret is None or not secret.strip()) and secret_file:
            path = Path(secret_file)
            secret = path.read_text(encoding="utf-8").strip() if path.is_file() else None
        return cls(
            cli_path=Path(os.environ.get("CLAUDE_RUNNER_CLI_PATH", defaults.cli_path)),
            installer_path=Path(
                os.environ.get("CLAUDE_RUNNER_INSTALLER_PATH", defaults.installer_path)
            ),
            install_home=Path(os.environ.get("CLAUDE_RUNNER_INSTALL_HOME", defaults.install_home)),
            profiles_path=Path(
                os.environ.get("CLAUDE_RUNNER_PROFILES_PATH", defaults.profiles_path)
            ),
            work_path=Path(os.environ.get("CLAUDE_RUNNER_WORK_PATH", defaults.work_path)),
            secret=secret.strip() if secret and secret.strip() else None,
            most_turns=_positive("CLAUDE_RUNNER_MOST_TURNS", 8),
            most_turns_per_profile=_positive("CLAUDE_RUNNER_MOST_TURNS_PER_PROFILE", 2),
            most_queued_per_profile=_positive("CLAUDE_RUNNER_MOST_QUEUED_PER_PROFILE", 4),
            most_sign_ins=_positive("CLAUDE_RUNNER_MOST_SIGN_INS", 4),
        )
