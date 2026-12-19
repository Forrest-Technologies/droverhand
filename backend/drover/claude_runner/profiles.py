"""Private profile and scratch directory management."""

import re
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Self

_PROFILE = re.compile(r"^[0-9a-f]{32}$", re.ASCII)


class Profiles:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    @staticmethod
    def new_id() -> str:
        return secrets.token_hex(16)

    @staticmethod
    def is_valid_id(profile: str | None) -> bool:
        return profile is not None and _PROFILE.fullmatch(profile) is not None

    def path_of(self, profile: str) -> Path:
        if not self.is_valid_id(profile):
            raise ValueError("Not a profile id.")
        return self._root / profile

    def create(self, profile: str) -> Path:
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.path_of(profile)
        path.mkdir(mode=0o700, exist_ok=False)
        path.chmod(0o700)
        return path

    def exists(self, profile: str) -> bool:
        return self.is_valid_id(profile) and self.path_of(profile).is_dir()

    def delete(self, profile: str) -> bool:
        if not self.exists(profile):
            return False
        shutil.rmtree(self.path_of(profile))
        return True


class WorkFolder:
    def __init__(self, root: Path) -> None:
        root.resolve().mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = Path(tempfile.mkdtemp(dir=root.resolve()))
        self.path.chmod(0o700)

    def close(self) -> None:
        shutil.rmtree(self.path, ignore_errors=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
