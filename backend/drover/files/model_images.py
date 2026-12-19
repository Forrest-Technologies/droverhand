"""Bound and resize stored pictures for multimodal model input.

`fit_for_model` is the pure function and the oracle. The server never calls it on a person's
bytes in its own process: `fit_image` hands the picture to a one-shot constrained process
(`image_worker.py`) and checks everything that process answers.
"""

import asyncio
import atexit
import os
import select
import struct
import subprocess
import sys
import threading
import time
import warnings
import weakref
from collections import deque
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PROVIDER_IMAGE_BYTES = 3_750_000
_MAX_DECODED_BYTES = 64 * 1024 * 1024
_MAX_SOURCE_PIXELS = _MAX_DECODED_BYTES // 4
_MAX_EDGE = 1_568
_JPEG_QUALITY = 85
_MEDIA_TYPES = {
    "GIF": "image/gif",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}
_FORMATS = tuple(_MEDIA_TYPES)


def preload() -> None:
    """Import every codec `fit_for_model` can reach, so a worker needs no file afterwards."""
    from PIL import (  # noqa: F401 - imported for their registration side effect.
        ExifTags,
        GifImagePlugin,
        JpegImagePlugin,
        MpoImagePlugin,
        PngImagePlugin,
        TiffImagePlugin,
        WebPImagePlugin,
    )

    Image.preinit()
    # Walk the real paths once (orientation, alpha, palette, each encoder) so that every import
    # those paths make lazily has already happened before the worker gives up opening files.
    exif = Image.Exif()
    exif[0x0112] = 6
    for mode, kind, extra in (
        ("RGB", "JPEG", {"exif": exif}),
        ("RGBA", "PNG", {}),
        ("P", "GIF", {}),
        ("RGB", "WEBP", {}),
    ):
        sample = BytesIO()
        Image.new(mode, (_MAX_EDGE + 1, 2)).save(sample, format=kind, **extra)
        fit_for_model(sample.getvalue())


# Rust candidate: move bounded decode, orientation, resize, and encode here if profiling shows CPU pressure.
# Measured on one core: 0.10 s of CPU for a 2000x1500 JPEG, 0.30 s for 4000x3000 and 1.6 s for a
# 3000x3000 PNG with alpha. The codec work already runs in native code, so benchmark a native
# pipeline against this one first. Preserve the pixel, byte and edge limits and every refusal.
def fit_for_model(content: bytes) -> tuple[bytes, str, int, int] | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content), formats=_FORMATS) as probe:
                media_type = _MEDIA_TYPES.get(probe.format or "")
                width, height = probe.size
                frames = getattr(probe, "n_frames", 1)
                if (
                    media_type is None
                    or width <= 0
                    or height <= 0
                    or width * height > _MAX_SOURCE_PIXELS
                ):
                    return None
                probe.verify()
            if (
                frames > 1
                and len(content) <= MAX_PROVIDER_IMAGE_BYTES
                and max(width, height) <= _MAX_EDGE
            ):
                return content, media_type, width, height
            with Image.open(BytesIO(content), formats=_FORMATS) as opened:
                if frames > 1:
                    return None
                source: Image.Image = ImageOps.exif_transpose(opened)
                try:
                    width, height = source.size
                    if max(width, height) <= _MAX_EDGE and len(content) <= MAX_PROVIDER_IMAGE_BYTES:
                        source.load()
                        return content, media_type, width, height
                    source.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.Resampling.LANCZOS)
                    width, height = source.size
                    output = BytesIO()
                    if "A" in source.getbands():
                        source.save(output, format="PNG", optimize=True)
                        media_type = "image/png"
                    else:
                        if source.mode != "RGB":
                            converted = source.convert("RGB")
                            source.close()
                            source = converted
                        source.save(output, format="JPEG", quality=_JPEG_QUALITY, optimize=True)
                        media_type = "image/jpeg"
                    fitted = output.getvalue()
                    if len(fitted) > MAX_PROVIDER_IMAGE_BYTES:
                        return None
                    return fitted, media_type, width, height
                finally:
                    source.close()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ):
        return None


_WORKER = Path(__file__).with_name("image_worker.py")
_HEADER = struct.Struct(">BBII")
_ANSWER_TYPES = ("image/gif", "image/jpeg", "image/png", "image/webp")
_MAGIC = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
_DEADLINE_SECONDS = 20.0
# Decoding is CPU work, so it is bounded by the cores and one core is left for the event loop.
# Measured on four shared cores, 48 pictures of 2000x1500 JPEG at once: 21.0 a second decoded
# on threads in this process, 13.6 with two decoders, 17.8 with three and 18.2 with four.
# One picture alone costs 3 ms more than in process when small and 13 ms more at 1.5 MB.
_SLOTS = max(2, min(4, (os.cpu_count() or 2) - 1))


class _Decoders:
    """Warm one-shot decoders. Each process answers one picture and is never used again."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._warm: deque[subprocess.Popen[bytes]] = deque()
        self._closed = False

    def _spawn(self) -> subprocess.Popen[bytes]:
        return subprocess.Popen(  # noqa: S603 - fixed interpreter and script, no shell.
            [sys.executable, "-I", "-B", str(_WORKER)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={},
            cwd="/",
        )

    def take(self) -> subprocess.Popen[bytes]:
        """Hand out a process that is already loading or loaded, and start its replacement."""
        with self._lock:
            taken = None
            while self._warm and taken is None:
                candidate = self._warm.popleft()
                if candidate.poll() is None:
                    taken = candidate
                else:
                    _reap(candidate)
            if not self._closed:
                while len(self._warm) < _SLOTS:
                    self._warm.append(self._spawn())
        return taken or self._spawn()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            idle = list(self._warm)
            self._warm.clear()
        for process in idle:
            _reap(process)

    def reopen(self) -> None:
        with self._lock:
            self._closed = False


def _reap(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.kill()
    for stream in (process.stdin, process.stdout):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
    process.wait()


_DECODERS = _Decoders()
atexit.register(_DECODERS.close)


class _Job:
    def __init__(self) -> None:
        self.process: subprocess.Popen[bytes] | None = None
        self.cancelled = False
        self._lock = threading.Lock()

    def attach(self, process: subprocess.Popen[bytes]) -> bool:
        with self._lock:
            self.process = process
            return not self.cancelled

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            process = self.process
        if process is not None and process.poll() is None:
            process.kill()


def _exchange(
    process: subprocess.Popen[bytes], content: bytes, limit: int, deadline: float
) -> bytes | None:
    """Write the picture and read the answer on one thread; stop at the cap or the deadline."""
    stdin, stdout = process.stdin, process.stdout
    if stdin is None or stdout is None:
        return None
    os.set_blocking(stdin.fileno(), False)
    os.set_blocking(stdout.fileno(), False)
    pending = memoryview(content)
    received = bytearray()
    ends = time.monotonic() + deadline
    writing = True
    while True:
        left = ends - time.monotonic()
        if left <= 0:
            return None
        readable, writable, _ = select.select([stdout], [stdin] if writing else [], [], left)
        if writable:
            try:
                pending = pending[os.write(stdin.fileno(), pending[:65536]) :]
            except BlockingIOError:
                pass
            except OSError:
                pending = pending[:0]
            if not pending:
                writing = False
                try:
                    stdin.close()
                except OSError:
                    pass
        if readable:
            try:
                chunk = os.read(stdout.fileno(), 1 << 20)
            except BlockingIOError:
                continue
            if not chunk:
                return bytes(received)
            received += chunk
            if len(received) > limit:
                return None


def _isolated(content: bytes, job: _Job, deadline: float) -> tuple[bytes, str, int, int] | None:
    process = _DECODERS.take()
    try:
        if not job.attach(process):
            return None
        answer = _exchange(process, content, 1 + _HEADER.size + MAX_PROVIDER_IMAGE_BYTES, deadline)
        if answer is None:
            return None
        try:
            code = process.wait(timeout=max(0.0, deadline))
        except subprocess.TimeoutExpired:
            return None
        return _checked(content, answer) if code == 0 else None
    finally:
        _reap(process)


def _checked(content: bytes, answer: bytes) -> tuple[bytes, str, int, int] | None:
    """Believe nothing the decoder says that this process cannot bound."""
    if len(answer) < 1 + _HEADER.size or answer[:1] != b"R":
        return None
    kind, media, width, height = _HEADER.unpack_from(answer, 1)
    body = answer[1 + _HEADER.size :]
    if (
        kind not in (1, 2)
        or media >= len(_ANSWER_TYPES)
        or not 0 < width <= _MAX_EDGE
        or not 0 < height <= _MAX_EDGE
    ):
        return None
    media_type = _ANSWER_TYPES[media]
    if kind == 1:
        if body or len(content) > MAX_PROVIDER_IMAGE_BYTES:
            return None
        return content, media_type, width, height
    magic = _MAGIC.get(media_type)
    if magic is None or not body.startswith(magic) or len(body) > MAX_PROVIDER_IMAGE_BYTES:
        return None
    return body, media_type, width, height


_GATES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


async def fit_image(
    content: bytes, *, deadline: float = _DEADLINE_SECONDS
) -> tuple[bytes, str, int, int] | None:
    """Fit one picture for a model in a constrained process that is thrown away afterwards.

    The answer equals `fit_for_model(content)`. A picture the decoder cannot finish inside its
    limits is treated like a picture it cannot read.
    """
    if not content:
        return None
    loop = asyncio.get_running_loop()
    gate = _GATES.get(loop)
    if gate is None:
        gate = _GATES[loop] = asyncio.Semaphore(_SLOTS)
    async with gate:
        job = _Job()
        work = loop.run_in_executor(None, _isolated, content, job, deadline)
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            job.cancel()
            # The slot stays taken until the process is gone, so a cancelled burst cannot
            # run more decoders than the bound.
            await asyncio.wait([work])
            raise
