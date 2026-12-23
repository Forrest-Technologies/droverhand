"""The one pinned screen driver this build runs, read from driver.json.

Port of Drover.Native/Platforms/Desktop/Screen/DriverPin.cs. driver.json is copied from
dotnet-final with the same version, addresses, SHA-256 hashes and environment switches.
"""

from __future__ import annotations

import json
import platform as platform_module
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, TypeGuard
from urllib.parse import urlsplit

_HASH = re.compile(r"^[0-9a-f]{64}$")
_CODE_HASH = re.compile(r"^[0-9a-f]{40}$")
DEFAULT_PIN_PATH: Final = Path(__file__).with_name("driver.json")


@dataclass(frozen=True, slots=True)
class DriverFile:
    path: str
    sha256: str
    size: int

    @property
    def name(self) -> str:
        return self.path[self.path.rfind("/") + 1 :]


@dataclass(frozen=True, slots=True)
class DriverArtifact:
    url: str
    sha256: str
    size: int
    run: str
    files: tuple[DriverFile, ...]
    # What this system adds to the pin's own arguments and environment.
    arguments: tuple[str, ...] = ()
    environment: Mapping[str, str] = field(default_factory=dict)
    # macOS: the CDHash of the program for each processor, as `codesign -dvvv --arch` prints it.
    code_hashes: tuple[str, ...] = ()

    @property
    def is_whole(self) -> bool:
        parsed = urlsplit(self.url)
        return (
            parsed.scheme == "https"
            and bool(parsed.netloc)
            and bool(_HASH.match(self.sha256))
            and self.size > 0
            and bool(self.files)
            and all(
                file.path and file.size > 0 and bool(_HASH.match(file.sha256))
                for file in self.files
            )
            and any(file.path == self.run for file in self.files)
            and all(_CODE_HASH.match(code) for code in self.code_hashes)
        )


@dataclass(frozen=True, slots=True)
class DriverPin:
    name: str
    version: str
    arguments: tuple[str, ...]
    environment: Mapping[str, str]
    artifacts: Mapping[str, DriverArtifact]

    @staticmethod
    def this_system() -> str | None:
        system = platform_module.system().lower()
        machine = platform_module.machine().lower()
        x64 = machine in ("amd64", "x86_64", "x64")
        arm64 = machine in ("arm64", "aarch64")
        if system == "windows":
            if x64:
                return "windows-x64"
            if arm64:
                return "windows-arm64"
        elif system == "darwin":
            if x64 or arm64:
                return "macos"
        elif system == "linux":
            if x64:
                return "linux-x64"
            if arm64:
                return "linux-arm64"
        return None

    @classmethod
    def read(cls, path: str | Path | None = None) -> DriverPin:
        source = Path(path) if path is not None else DEFAULT_PIN_PATH
        try:
            raw: object = json.loads(source.read_text(encoding="utf-8"))
            return cls.from_dict(raw)
        except (OSError, ValueError, TypeError) as error:
            raise ValueError("The pin for the screen driver is not whole.") from error

    @classmethod
    def from_dict(cls, raw: object) -> DriverPin:
        if not isinstance(raw, dict):
            raise TypeError("The pin for the screen driver is not whole.")
        name = raw.get("name")
        version = raw.get("version")
        arguments = raw.get("arguments")
        environment = raw.get("environment")
        artifacts = raw.get("artifacts")
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(version, str)
            or not version
            or not _are_arguments(arguments)
            or not _is_environment(environment)
            or not isinstance(artifacts, dict)
        ):
            raise ValueError("The pin for the screen driver is not whole.")
        built: dict[str, DriverArtifact] = {}
        for key, value in artifacts.items():
            if not isinstance(key, str):
                raise TypeError("The pin for the screen driver is not whole.")
            built[key] = _artifact(value)
        pin = cls(
            name,
            version,
            tuple(arguments),
            dict(environment),
            built,
        )
        if not all(artifact.is_whole for artifact in pin.artifacts.values()):
            raise ValueError("The pin for the screen driver is not whole.")
        return pin

    def for_system(self, system: str | None) -> DriverArtifact | None:
        if system is None:
            return None
        return self.artifacts.get(system)

    def launch(self, artifact: DriverArtifact | None) -> tuple[tuple[str, ...], dict[str, str]]:
        """The arguments and switches the driver starts with on the artifact's system."""
        if artifact is None:
            return self.arguments, dict(self.environment)
        return (
            (*self.arguments, *artifact.arguments),
            {**self.environment, **artifact.environment},
        )


def _are_arguments(raw: object) -> TypeGuard[list[str]]:
    return isinstance(raw, list) and all(isinstance(item, str) for item in raw)


def _is_environment(raw: object) -> TypeGuard[dict[str, str]]:
    return isinstance(raw, dict) and all(
        isinstance(key, str) and isinstance(value, str) for key, value in raw.items()
    )


def _artifact(raw: object) -> DriverArtifact:
    if not isinstance(raw, dict):
        raise TypeError("The pin for the screen driver is not whole.")
    url = raw.get("url")
    sha256 = raw.get("sha256")
    size = raw.get("size")
    run = raw.get("run")
    files_raw = raw.get("files")
    arguments = raw.get("arguments", [])
    environment = raw.get("environment", {})
    code_hashes = raw.get("codeHashes", [])
    if (
        not isinstance(url, str)
        or not isinstance(sha256, str)
        or type(size) is not int
        or not isinstance(run, str)
        or not isinstance(files_raw, list)
        or not _are_arguments(arguments)
        or not _is_environment(environment)
        or not _are_arguments(code_hashes)
    ):
        raise ValueError("The pin for the screen driver is not whole.")
    files: list[DriverFile] = []
    for item in files_raw:
        if not isinstance(item, dict):
            raise TypeError("The pin for the screen driver is not whole.")
        path = item.get("path")
        file_hash = item.get("sha256")
        file_size = item.get("size")
        if (
            not isinstance(path, str)
            or not path
            or not isinstance(file_hash, str)
            or type(file_size) is not int
            or file_size <= 0
        ):
            raise ValueError("The pin for the screen driver is not whole.")
        files.append(DriverFile(path, file_hash, file_size))
    return DriverArtifact(
        url,
        sha256,
        size,
        run,
        tuple(files),
        tuple(arguments),
        dict(environment),
        tuple(code_hashes),
    )
