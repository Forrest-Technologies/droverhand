"""Current sandbox egress grants and destination rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

NetworkAccess = Literal["off", "allowlist", "open"]

TRUSTED_HOSTS = (
    "github.com",
    "*.github.com",
    "*.githubusercontent.com",
    "ghcr.io",
    "gitlab.com",
    "*.gitlab.com",
    "bitbucket.org",
    "api.nuget.org",
    "*.nuget.org",
    "dot.net",
    "*.dot.net",
    "builds.dotnet.microsoft.com",
    "dotnetcli.azureedge.net",
    "dotnetcli.blob.core.windows.net",
    "aka.ms",
    "learn.microsoft.com",
    "registry.npmjs.org",
    "*.npmjs.org",
    "registry.yarnpkg.com",
    "repo.yarnpkg.com",
    "nodejs.org",
    "*.nodejs.org",
    "pypi.org",
    "files.pythonhosted.org",
    "python.org",
    "*.python.org",
    "crates.io",
    "*.crates.io",
    "static.rust-lang.org",
    "sh.rustup.rs",
    "*.rust-lang.org",
    "proxy.golang.org",
    "sum.golang.org",
    "go.dev",
    "*.go.dev",
    "golang.org",
    "repo.maven.apache.org",
    "repo1.maven.org",
    "plugins.gradle.org",
    "services.gradle.org",
    "rubygems.org",
    "*.rubygems.org",
    "deb.debian.org",
    "security.debian.org",
    "archive.ubuntu.com",
    "security.ubuntu.com",
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "api.mistral.ai",
    "api.deepseek.com",
    "openrouter.ai",
    "api.groq.com",
    "api.x.ai",
)


@dataclass(frozen=True, slots=True)
class NetworkPolicy:
    access: NetworkAccess
    allowed_hosts: tuple[str, ...] = ()

    def normalized(self) -> NetworkPolicy:
        if self.access != "allowlist":
            return NetworkPolicy(self.access)
        return NetworkPolicy(
            self.access,
            tuple(sorted({host.strip().lower() for host in self.allowed_hosts if host.strip()})),
        )


@dataclass(frozen=True, slots=True)
class EgressGrant:
    space_id: UUID
    sandbox_id: UUID
    network: NetworkPolicy


def host_matches(entries: tuple[str, ...], host: str) -> bool:
    lowered = host.lower()
    return any(
        lowered.endswith(entry[1:]) and len(lowered) > len(entry) - 1
        if entry.startswith("*.")
        else lowered == entry
        for entry in entries
    )


def destination_refusal(
    network: NetworkPolicy,
    host: str,
    port: int,
    allowed_ports: frozenset[int],
) -> tuple[str, str] | None:
    if port not in allowed_ports:
        return "port", f"This proxy does not forward to port {port}."
    if network.access == "off":
        return "network_off", "This sandbox's network is off."
    if network.access == "allowlist" and not (
        host_matches(network.allowed_hosts, host) or host_matches(TRUSTED_HOSTS, host)
    ):
        return "not_listed", f"{host} is not one of this sandbox's allowed hosts."
    if network.access not in ("allowlist", "open"):
        return "network_off", "This sandbox's network is off."
    return None
