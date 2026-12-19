"""The browser client's files, served from a folder the image builds (``NativeClient__Path``, the
previous server's name for it).

Only an address no route answers reaches this: a file in the folder, or else ``index.html`` for a
page address, so the client's own navigation works after a reload. The previous server's fallback
did the same and, like it, never answered an address whose last part looks like a file name. An
address under a prefix the server routes (``/api``, ``/health``, ``/preview``, a sign-in return,
a socket) is never answered with the page, so a missing API address stays a 404 and never becomes
HTML. With no folder, or no ``index.html`` in it, nothing is served and every such address is a
404, as before."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, Response

SETTING = "NativeClient__Path"
_PAGE = "index.html"
# Never the page, whatever routes are mapped: the API, health checks and file previews.
_ALWAYS_RESERVED = frozenset({"api", "health", "preview", "auth", "hubs"})
_TYPES = {
    ".webmanifest": "application/manifest+json",
    ".wasm": "application/wasm",
    ".mjs": "text/javascript",
}


def _first(path: str) -> str:
    return path.lstrip("/").split("/", 1)[0].lower()


class ClientFiles:
    def __init__(self, root: Path | None) -> None:
        self.root = root.resolve() if root is not None and (root / _PAGE).is_file() else None
        self._reserved: frozenset[str] | None = None

    @classmethod
    def from_environment(cls, env: Mapping[str, str] = os.environ) -> ClientFiles:
        value = env.get(SETTING, "").strip()
        return cls(Path(value) if value else None)

    def reserve(self, paths: Iterable[str]) -> None:
        """The first part of every mapped route's address, which the page never answers."""
        self._reserved = _ALWAYS_RESERVED | {_first(path) for path in paths if _first(path)}

    def response(self, request: Request) -> Response | None:
        if self.root is None or request.method not in {"GET", "HEAD"}:
            return None
        path = request.scope["path"]
        if _first(path) in (self._reserved or _ALWAYS_RESERVED):
            return None
        relative = path.lstrip("/")
        if relative:
            found = self._file(self.root, relative)
            if found is not None:
                return FileResponse(found, media_type=_TYPES.get(found.suffix))
        if "." in path.rsplit("/", 1)[-1]:
            return None
        return FileResponse(self.root / _PAGE, media_type="text/html")

    @staticmethod
    def _file(root: Path, relative: str) -> Path | None:
        parts = relative.split("/")
        if any(part in {"", ".", ".."} or part.startswith(".") or "\\" in part for part in parts):
            return None
        candidate = (root / relative).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            return None
        return candidate
