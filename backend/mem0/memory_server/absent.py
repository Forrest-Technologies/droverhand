"""Stand-ins for the packages Mem0 names at import and this server does not install.

``httpx`` and ``requests`` serve Mem0's cloud client, ``posthog`` its telemetry and ``qdrant_client``
a store that is not used here. With none of them installed, no setting can turn them on. Using one
raises, so a new version of Mem0 that needs one fails its tests instead of doing something quietly.
"""

import os
import sys
from types import ModuleType

_NAMES = ("httpx", "requests", "posthog", "qdrant_client", "qdrant_client.models")


class _Absent(ModuleType):
    def __getattr__(self, name: str) -> type:
        if name.startswith("__"):
            raise AttributeError(name)
        package = self.__name__

        def refuse(*_: object, **__: object) -> None:
            raise RuntimeError(f"{package} is not part of this server")

        return type(name, (Exception,), {"__init__": refuse})


def install() -> None:
    """Before the first import of Mem0."""
    os.environ["MEM0_TELEMETRY"] = "false"
    # Mem0 makes this folder when it is imported and keeps nothing in it here.
    os.environ.setdefault("MEM0_DIR", "/tmp/mem0")  # noqa: S108 (a private tmpfs in the image)
    for name in _NAMES:
        sys.modules.setdefault(name, _Absent(name))
