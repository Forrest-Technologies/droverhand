"""Validated listener settings for the sandbox-only egress proxy."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BrokerSettings:
    port: int = 8081
    host: str = "0.0.0.0"  # noqa: S104 - dedicated broker listener is container-reachable
    idle_seconds: int = 120
    connect_seconds: int = 15
    revalidate_seconds: int = 15
    sign_in_failures_per_minute: int = 20
    allowed_ports: frozenset[int] = frozenset({80, 443, 8080, 8443})
    certificate_path: str | None = None
    certificate_key_path: str | None = None

    def __post_init__(self) -> None:
        if (
            not 1 <= self.port <= 65535
            or self.idle_seconds < 1
            or self.connect_seconds < 1
            or not 1 <= self.revalidate_seconds <= 60
            or self.sign_in_failures_per_minute < 1
            or not self.allowed_ports
            or any(not 1 <= port <= 65535 for port in self.allowed_ports)
            or not self.host
            or bool(self.certificate_key_path)
            and not self.certificate_path
        ):
            raise ValueError("The egress broker settings are invalid.")

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> BrokerSettings:
        port = _integer(environment, "DROVER_EGRESS_PORT", 8081)
        ports = environment.get("DROVER_EGRESS_ALLOWED_PORTS", "80,443,8080,8443")
        try:
            allowed = frozenset(int(value.strip()) for value in ports.split(",") if value.strip())
        except ValueError:
            allowed = frozenset()
        return cls(
            port=port,
            host=environment.get("DROVER_EGRESS_HOST", "0.0.0.0"),  # noqa: S104
            idle_seconds=_integer(environment, "DROVER_EGRESS_IDLE_SECONDS", 120),
            connect_seconds=_integer(environment, "DROVER_EGRESS_CONNECT_SECONDS", 15),
            revalidate_seconds=_integer(environment, "DROVER_EGRESS_REVALIDATE_SECONDS", 15),
            sign_in_failures_per_minute=_integer(
                environment, "DROVER_EGRESS_SIGN_IN_FAILURES_PER_MINUTE", 20
            ),
            allowed_ports=allowed,
            certificate_path=environment.get("DROVER_EGRESS_CERTIFICATE") or None,
            certificate_key_path=environment.get("DROVER_EGRESS_CERTIFICATE_KEY") or None,
        )


def _integer(environment: Mapping[str, str], name: str, default: int) -> int:
    try:
        return int(environment.get(name, str(default)))
    except ValueError:
        return 0
