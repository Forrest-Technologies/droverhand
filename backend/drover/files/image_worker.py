"""One-shot picture fitting for model input. Run with an empty environment and bounded stdin.

The process loads its codecs, gives up the right to open anything (files, sockets, processes),
and only then reads the picture. It answers one picture and exits.
"""

import importlib.util
import os
import resource
import struct
import sys
from pathlib import Path
from typing import BinaryIO, NoReturn

_MAX_INPUT_BYTES = 64 << 20
_MEDIA_TYPES = ("image/gif", "image/jpeg", "image/png", "image/webp")


def main() -> None:
    spec = importlib.util.spec_from_file_location(
        "model_images", Path(__file__).with_name("model_images.py")
    )
    if spec is None or spec.loader is None:
        raise ImportError
    images = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(images)
    images.preload()
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (10, 11))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
    # No descriptor can be opened from here on: no file, no socket, no pipe.
    resource.setrlimit(resource.RLIMIT_NOFILE, (0, 0))
    stdout.write(b"R")
    stdout.flush()
    content = stdin.read(_MAX_INPUT_BYTES + 1)
    if not content or len(content) > _MAX_INPUT_BYTES:
        raise ValueError
    fitted = images.fit_for_model(content)
    if fitted is None:
        _finish(stdout, struct.pack(">BBII", 0, 0, 0, 0))
    data, media_type, width, height = fitted
    same = data is content
    header = struct.pack(">BBII", 1 if same else 2, _MEDIA_TYPES.index(media_type), width, height)
    _finish(stdout, header if same else header + data)


def _finish(stdout: BinaryIO, answer: bytes) -> NoReturn:
    stdout.write(answer)
    stdout.flush()
    # Nothing here is worth tearing down: leaving at once saves about 20 ms for every picture.
    os._exit(0)


if __name__ == "__main__":
    main()
