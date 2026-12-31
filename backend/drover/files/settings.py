"""Validated file service settings."""

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from drover.policy import DEFAULT, Policy
from drover.vault import Vault

_LEGACY_ROOT = Path("/var/lib/drover/files")


def _root() -> Path:
    configured = os.environ.get("Files__Root")
    if configured:
        return Path(configured)
    # Existing image deployments can still mount the previous path without an override.
    return _LEGACY_ROOT if _LEGACY_ROOT.is_dir() else Path("/data")


def _positive(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ""), 10)
    except ValueError:
        return default
    return value if value > 0 else default


def _origin(name: str) -> str | None:
    value = os.environ.get(name)
    if not value:
        return None
    parsed = urlsplit(value.rstrip("/"))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path:
        raise ValueError(f"{name} must be an HTTP origin without a path.")
    return value.rstrip("/")


@dataclass(frozen=True, slots=True)
class FileSettings:
    root: Path
    max_file_bytes: int = 25 * 1024 * 1024
    max_space_bytes: int = 10 * 1024 * 1024 * 1024
    max_files_per_message: int = 10
    preview_origin: str | None = None
    app_origin: str | None = None
    sandbox_available: bool = False
    unsent_upload_days: int = 7
    max_document_pages: int = 500
    policy: Policy = DEFAULT
    storage_vault: Vault | None = field(default=None, repr=False, compare=False)

    def constrained(self, policy: Policy) -> "FileSettings":
        def maximum(key: str, configured: int, factor: int = 1) -> int:
            value = policy.values[key]
            return configured if value == "No limit" else min(configured, int(value) * factor)

        space = maximum("MaxSpaceFileMegabytes", self.max_space_bytes, 1 << 20)
        return replace(
            self,
            policy=policy,
            max_file_bytes=min(space, maximum("MaxFileBytes", self.max_file_bytes)),
            max_space_bytes=space,
            max_files_per_message=maximum("MaxFilesPerMessage", self.max_files_per_message),
            max_document_pages=maximum("MaxDocumentPages", self.max_document_pages),
        )

    def __post_init__(self) -> None:
        if not 0 <= self.unsent_upload_days <= 100000:
            raise ValueError("Files__UnsentUploadDays must be between 0 and 100000.")
        if self.max_file_bytes <= 0 or self.max_space_bytes < self.max_file_bytes:
            raise ValueError("File byte limits are invalid.")
        if self.max_files_per_message <= 0 or self.max_document_pages <= 0:
            raise ValueError("The per-message file limit must be positive.")

    @classmethod
    def from_environment(cls, *, sandbox_available: bool = False) -> "FileSettings":
        root = _root()
        return cls(
            root=root,
            unsent_upload_days=int(os.getenv("Files__UnsentUploadDays", "7")),
            max_file_bytes=_positive("Policy__MaxFileBytes", 25 * 1024 * 1024),
            max_space_bytes=_positive("Policy__MaxSpaceFileBytes", 10 * 1024 * 1024 * 1024),
            max_files_per_message=_positive("Policy__MaxFilesPerMessage", 10),
            preview_origin=_origin("Preview__Origin"),
            app_origin=_origin("App__Origin"),
            sandbox_available=sandbox_available,
        )
