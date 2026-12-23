"""The browser client's files, served from a folder the image builds (``NativeClient__Path``, the
previous server's name for it).

Only an address no route answers reaches this: a file in the folder, or else ``index.html`` for a
page address, so the client's own navigation works after a reload. The previous server's fallback
did the same and, like it, never answered an address whose last part looks like a file name. An
address under a prefix the server routes (``/api``, ``/health``, ``/preview``, a sign-in return,
a socket) is never answered with the page, so a missing API address stays a 404 and never becomes
HTML. With no folder, or no ``index.html`` in it, nothing is served and every such address is a
404, as before.

``/native`` was the address the previous browser build used. Those requests move to the same path
at the root. A browser that still has a worker registered under ``/native/`` is given a retiring
worker, and the installed app's old manifest now opens ``/``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, RedirectResponse, Response

SETTING = "NativeClient__Path"
_PAGE = "index.html"
# Never the page, whatever routes are mapped: the API, health checks and file previews.
_ALWAYS_RESERVED = frozenset({"api", "health", "preview", "auth", "hubs"})
_TYPES = {
    ".webmanifest": "application/manifest+json",
    ".wasm": "application/wasm",
    ".mjs": "text/javascript",
    ".js": "text/javascript",
}
_NATIVE_SEGMENT = re.compile(r"^[A-Za-z0-9._~-]+$")
# The retiring worker only clears the old shell, unregisters itself, and moves open pages to
# the same path at the root. It does not touch a push subscription.
_RETIRED_NATIVE_WORKER = """\
self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});
self.addEventListener("activate", (event) => {
  event.waitUntil(retire());
});
async function retire() {
  const names = await caches.keys();
  await Promise.all(
    names.filter((name) => name.startsWith("drover-shell-")).map((name) => caches.delete(name)),
  );
  await self.registration.unregister();
  const windows = await self.clients.matchAll({ type: "window" });
  await Promise.all(
    windows.map((client) => {
      const url = new URL(client.url);
      if (url.origin !== self.location.origin) return undefined;
      const path =
        url.pathname === "/native" || url.pathname.startsWith("/native/")
          ? url.pathname.slice("/native".length) || "/"
          : url.pathname;
      return client.navigate(path + url.search);
    }),
  );
}
"""
_RETIRED_NATIVE_MANIFEST = """\
{
  "id": "/native/",
  "name": "DroverHand",
  "short_name": "DroverHand",
  "start_url": "/",
  "scope": "/",
  "display": "standalone",
  "theme_color": "#0B1022",
  "background_color": "#0B1022",
  "icons": [
    {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
    {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    {"src": "/maskable-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
    {"src": "/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}
  ]
}
"""


def _first(path: str) -> str:
    return path.lstrip("/").split("/", 1)[0].lower()


def native_target(path: str) -> str:
    """The root address for a retired ``/native`` path. Hostile segments become ``/``."""
    rest = path[len("/native") :]
    if rest in {"", "/"}:
        return "/"
    parts = rest.lstrip("/").split("/")
    if not parts or any(
        part in {".", ".."} or not _NATIVE_SEGMENT.fullmatch(part) for part in parts
    ):
        return "/"
    return "/" + "/".join(parts)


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
        retired = self._retired_native(request, path)
        if retired is not None:
            return retired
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

    def _retired_native(self, request: Request, path: str) -> Response | None:
        if path != "/native" and not path.startswith("/native/"):
            return None
        if path == "/native/service-worker.js":
            return Response(_RETIRED_NATIVE_WORKER, media_type="text/javascript")
        if path == "/native/manifest.webmanifest":
            return Response(_RETIRED_NATIVE_MANIFEST, media_type="application/manifest+json")
        target = native_target(path)
        query = request.url.query
        if "\r" in query or "\n" in query:
            query = ""
        location = target if not query else f"{target}?{query}"
        if not location.startswith("/") or location.startswith("//"):
            location = "/"
        return RedirectResponse(location, status_code=302)

    @staticmethod
    def _file(root: Path, relative: str) -> Path | None:
        parts = relative.split("/")
        if any(part in {"", ".", ".."} or part.startswith(".") or "\\" in part for part in parts):
            return None
        try:
            candidate = (root / relative).resolve()
            found = candidate.is_relative_to(root) and candidate.is_file()
        except (OSError, ValueError):
            # An address can hold a NUL or a name longer than the file system takes.
            return None
        return candidate if found else None
