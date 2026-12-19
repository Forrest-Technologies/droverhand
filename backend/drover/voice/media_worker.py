"""Decode provider H.264 into bounded JPEG pictures inside a constrained child process.

The parent sends complete Annex B access units on stdin and reads JPEG pictures and keyframe
requests from stdout. This file imports nothing from drover so `python -I` can run it by path
with an empty environment: the native decoder parses provider-controlled bytes and must not
share an address space with keys, database connections or request state.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import io
import os
import struct
import sys
import threading
import time
from dataclasses import dataclass
from typing import BinaryIO, Final

from PIL import Image

QUALITY: Final = 83
KEY_FRAME_RETRY_SECONDS: Final = 0.35
MAX_ACCESS_UNIT: Final = 4 << 20
MAX_PICTURE_PIXELS: Final = 8_388_608
MINIMUM_OPENH264: Final = (2, 6, 0)
ACCESS_UNIT_HEADER: Final = struct.Struct("<IIB")
OUTPUT_HEADER: Final = struct.Struct("<BIIB")
OUTPUT_PICTURE: Final = 1
OUTPUT_KEY_FRAME_REQUEST: Final = 2
OUTPUT_READY: Final = 3
FLAG_SPEAKING_KNOWN: Final = 1
FLAG_SPEAKING: Final = 2
FLAG_DAMAGED: Final = 4

_LIMITED_LUMA: Final = bytes(min(255, max(0, (298 * (v - 16) + 128) >> 8)) for v in range(256))
_LIMITED_CHROMA: Final = bytes(
    min(255, max(0, 128 + ((v - 128) * 255 * 2 + 224) // 448)) for v in range(256)
)


class MediaError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class VideoLimits:
    """The largest encoded picture and frame rate sent to a call client."""

    max_edge: int = 720
    frames_per_second: int = 25

    def __post_init__(self) -> None:
        if not 16 <= self.max_edge <= 4096 or not 1 <= self.frames_per_second <= 60:
            raise ValueError("Invalid avatar video limits")


DEFAULT_LIMITS: Final = VideoLimits(720, 25)
NARROW_LIMITS: Final = VideoLimits(360, 15)


class FrameCadence:
    """Select pictures on the 90 kHz RTP clock without changing their presentation timestamps."""

    __slots__ = ("_interval", "_last", "_remainder")

    def __init__(self, frames_per_second: int) -> None:
        self._interval = 90_000 // frames_per_second
        self._last: int | None = None
        self._remainder = 0

    def take(self, timestamp: int) -> bool:
        timestamp &= 0xFFFFFFFF
        if self._last is not None:
            elapsed = (timestamp - self._last) & 0xFFFFFFFF
            if elapsed >= 0x80000000:
                elapsed -= 0x100000000
            # Ignore duplicates and short reversals. Rebase on a clock restart or a long gap.
            if -90_000 < elapsed < 2 * self._interval:
                if elapsed < self._interval // 2 or elapsed + self._remainder < self._interval:
                    return False
                # Carry fractional intervals forward. Starting each interval at the last selected
                # picture would halve a 30 fps stream when the requested rate is 25 fps.
                self._remainder = (elapsed + self._remainder - self._interval) % self._interval
                self._last = timestamp
                return True
        self._remainder = 0
        self._last = timestamp
        return True


@dataclass(slots=True)
class YuvFrame:
    """One 8-bit 4:2:0 picture copied out of the decoder, with its own strides."""

    width: int
    height: int
    y: bytes
    u: bytes
    v: bytes
    luma_stride: int
    chroma_stride: int
    full_range: bool
    timestamp: int
    speaking: bool | None = None


def nal_units(access_unit: bytes) -> list[tuple[int, int]]:
    """Return (start, end) of each NAL unit payload in an Annex B access unit."""
    found: list[tuple[int, int]] = []
    position = access_unit.find(b"\x00\x00\x01")
    while position >= 0:
        start = position + 3
        following = access_unit.find(b"\x00\x00\x01", start)
        end = len(access_unit) if following < 0 else following
        while end > start and access_unit[end - 1] == 0 and following >= 0:
            end -= 1
        if end > start:
            found.append((start, end))
        position = following
    return found


def is_key_frame(access_unit: bytes) -> bool:
    return any(access_unit[start] & 0x1F == 5 for start, _ in nal_units(access_unit))


class _Bits:
    __slots__ = ("_data", "_position", "_size")

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._position = 0
        self._size = len(data) * 8

    def bit(self) -> int:
        if self._position >= self._size:
            raise MediaError("Truncated parameter set")
        value = (self._data[self._position >> 3] >> (7 - (self._position & 7))) & 1
        self._position += 1
        return value

    def bits(self, count: int) -> int:
        value = 0
        for _ in range(count):
            value = (value << 1) | self.bit()
        return value

    def ue(self) -> int:
        zeros = 0
        while not self.bit():
            zeros += 1
            if zeros > 32:
                raise MediaError("Invalid parameter set")
        return (1 << zeros) - 1 + self.bits(zeros)

    def se(self) -> int:
        value = self.ue()
        return (value + 1) >> 1 if value & 1 else -(value >> 1)


def sps_full_range(nal: bytes) -> bool | None:
    """Read video_full_range_flag from a sequence parameter set. None when it cannot be read."""
    if not nal or nal[0] & 0x1F != 7 or len(nal) > 4096:
        return None
    try:
        return _sps_full_range(_Bits(nal[1:].replace(b"\x00\x00\x03", b"\x00\x00")))
    except MediaError:
        return None


def _sps_full_range(bits: _Bits) -> bool:
    profile = bits.bits(8)
    bits.bits(16)
    bits.ue()
    if profile in {100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135}:
        chroma = bits.ue()
        if chroma == 3:
            bits.bit()
        bits.ue()
        bits.ue()
        bits.bit()
        if bits.bit():
            for index in range(8 if chroma != 3 else 12):
                if bits.bit():
                    last = following = 8
                    for _ in range(16 if index < 6 else 64):
                        if following:
                            following = (last + bits.se()) & 0xFF
                        last = following or last
    bits.ue()
    order = bits.ue()
    if order == 0:
        bits.ue()
    elif order == 1:
        bits.bit()
        bits.se()
        bits.se()
        cycle = bits.ue()
        if cycle > 255:
            raise MediaError("Invalid parameter set")
        for _ in range(cycle):
            bits.se()
    bits.ue()
    bits.bit()
    bits.ue()
    bits.ue()
    if not bits.bit():
        bits.bit()
    bits.bit()
    if bits.bit():
        for _ in range(4):
            bits.ue()
    if not bits.bit():
        return False
    if bits.bit() and bits.bits(8) == 255:
        bits.bits(32)
    if bits.bit():
        bits.bit()
    if not bits.bit():
        return False
    bits.bits(3)
    return bool(bits.bit())


class _SystemBuffer(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("format", ctypes.c_int),
        ("stride", ctypes.c_int * 2),
    ]


class _BufferInfo(ctypes.Structure):
    _fields_ = [
        ("status", ctypes.c_int),
        ("input_timestamp", ctypes.c_ulonglong),
        ("output_timestamp", ctypes.c_ulonglong),
        ("buffer", _SystemBuffer),
        ("planes", ctypes.c_void_p * 3),
    ]


class _VideoProperty(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("kind", ctypes.c_int)]


class _DecodingParam(ctypes.Structure):
    _fields_ = [
        ("file_name", ctypes.c_char_p),
        ("cpu_load", ctypes.c_uint),
        ("target_layer", ctypes.c_ubyte),
        ("concealment", ctypes.c_int),
        ("parse_only", ctypes.c_bool),
        ("property", _VideoProperty),
    ]


class _Version(ctypes.Structure):
    _fields_ = [
        ("major", ctypes.c_uint),
        ("minor", ctypes.c_uint),
        ("revision", ctypes.c_uint),
        ("reserved", ctypes.c_uint),
    ]


_INITIALIZE = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_DecodingParam))
_UNINITIALIZE = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p)
_DECODE = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_char_p,
    ctypes.c_int,
    ctypes.POINTER(ctypes.c_void_p * 3),
    ctypes.POINTER(_BufferInfo),
)
_SET_OPTION = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
_I420: Final = 23
_OPTION_TRACE_LEVEL: Final = 9
_CONCEAL_SLICE_COPY: Final = 2


def library_path() -> str:
    return (
        os.environ.get("DROVER_OPENH264_LIBRARY")
        or ctypes.util.find_library("openh264")
        or "libopenh264.so.8"
    )


class H264Decoder:
    """OpenH264 (BSD-2-Clause) through its C interface. One instance per stream and thread."""

    def __init__(self, library: str | None = None) -> None:
        self._handle = ctypes.c_void_p()
        try:
            self._library = ctypes.CDLL(library or library_path())
        except OSError as error:
            raise MediaError("The H.264 decoder library is not installed") from error
        version = _Version()
        self._library.WelsGetCodecVersionEx.argtypes = [ctypes.POINTER(_Version)]
        self._library.WelsGetCodecVersionEx.restype = None
        self._library.WelsGetCodecVersionEx(ctypes.byref(version))
        self.version = (int(version.major), int(version.minor), int(version.revision))
        if self.version < MINIMUM_OPENH264:
            # Earlier decoders have a heap overflow in slice parsing (CVE-2025-27091).
            raise MediaError("The H.264 decoder library is older than 2.6.0")
        self._library.WelsCreateDecoder.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        self._library.WelsCreateDecoder.restype = ctypes.c_long
        self._library.WelsDestroyDecoder.argtypes = [ctypes.c_void_p]
        self._library.WelsDestroyDecoder.restype = None
        if self._library.WelsCreateDecoder(ctypes.byref(self._handle)) or not self._handle:
            raise MediaError("The H.264 decoder could not start")
        table = ctypes.cast(
            ctypes.cast(self._handle, ctypes.POINTER(ctypes.c_void_p))[0],
            ctypes.POINTER(ctypes.c_void_p * 10),
        )[0]
        self._uninitialize = _UNINITIALIZE(table[1])
        self._decode = _DECODE(table[3])
        quiet = ctypes.c_int(0)
        _SET_OPTION(table[8])(self._handle, _OPTION_TRACE_LEVEL, ctypes.addressof(quiet))
        parameters = _DecodingParam()
        parameters.concealment = _CONCEAL_SLICE_COPY
        parameters.property.size = ctypes.sizeof(_VideoProperty)
        if _INITIALIZE(table[0])(self._handle, ctypes.byref(parameters)):
            self.close()
            raise MediaError("The H.264 decoder could not start")
        self._initialized = True
        self._full_range = False
        self._planes = (ctypes.c_void_p * 3)()
        self._info = _BufferInfo()

    def decode(self, access_unit: bytes, timestamp: int) -> tuple[YuvFrame | None, bool]:
        """Decode one access unit. Returns the picture, if clean, and whether it was damaged."""
        if not 0 < len(access_unit) <= MAX_ACCESS_UNIT:
            raise MediaError("Invalid access unit")
        has_picture = False
        for start, end in nal_units(access_unit):
            kind = access_unit[start] & 0x1F
            if kind == 7:
                found = sps_full_range(access_unit[start:end])
                if found is not None:
                    self._full_range = found
            elif 1 <= kind <= 5:
                has_picture = True
        info = self._info
        ctypes.memset(ctypes.byref(info), 0, ctypes.sizeof(info))
        info.input_timestamp = timestamp
        state = self._decode(
            self._handle, access_unit, len(access_unit), ctypes.byref(self._planes), info
        )
        if state:
            return None, True
        if info.status != 1:
            # Slice data without a finished picture means part of the picture never arrived.
            return None, has_picture
        width, height = int(info.buffer.width), int(info.buffer.height)
        luma, chroma = int(info.buffer.stride[0]), int(info.buffer.stride[1])
        chroma_width, chroma_height = (width + 1) >> 1, (height + 1) >> 1
        if info.buffer.format != _I420:
            raise MediaError("The avatar video must use 8-bit YUV 4:2:0.")
        if (
            min(width, height) < 1
            or width * height > MAX_PICTURE_PIXELS
            or luma < width
            or chroma < chroma_width
        ):
            return None, True
        first, second, third = self._planes[0], self._planes[1], self._planes[2]
        if not first or not second or not third:
            return None, True
        # The decoder reuses these planes on its next call. One copy per plane leaves them free.
        # Its pictures are padded on every side, so whole strides stay inside the allocation.
        return (
            YuvFrame(
                width,
                height,
                ctypes.string_at(first, luma * height),
                ctypes.string_at(second, chroma * chroma_height),
                ctypes.string_at(third, chroma * chroma_height),
                luma,
                chroma,
                self._full_range,
                timestamp & 0xFFFFFFFF,
            ),
            False,
        )

    def close(self) -> None:
        handle, self._handle = self._handle, ctypes.c_void_p()
        if handle:
            if getattr(self, "_initialized", False):
                self._uninitialize(handle)
            self._library.WelsDestroyDecoder(handle)


def target_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    scale = min(1.0, max_edge / max(width, height))
    if scale >= 1.0:
        return width, height
    return max(1, round(width * scale)), max(1, round(height * scale))


# Rust candidate: this is the cost of a live face. Scaling and JPEG coding already run in
# Pillow's C with the GIL released, yet 1280x720 to 720x405 measured p50 5.4 ms a picture (p95
# 5.8 ms) against 1.3 ms to decode it, and a 720p stream at 25 pictures a second takes 21% of a
# core in this process. The luma resize is 1.7 ms of it, chroma resizes 0.4 ms, coding 0.8 ms and
# the rest is plane copies. A SIMD planar scaler writing straight into a raw 4:2:0 JPEG encoder
# would remove the copies and most of the resize. Benchmark picture latency and pictures shown
# under concurrent streams first (12 streams on 4 shared cores: all shown, p99 40 ms). Preserve
# color range, per-plane stride, odd width and height tails, banker's rounding of the target
# size, and BT.601 output any JFIF reader shows unchanged.
def encode_jpeg(frame: YuvFrame, limits: VideoLimits = DEFAULT_LIMITS) -> bytes:
    """Scale each plane once to its final size and encode a 4:2:0 JPEG without visiting RGB."""
    width, height = frame.width, frame.height
    chroma_size = ((width + 1) >> 1, (height + 1) >> 1)
    wide, high = target_size(width, height, limits.max_edge)
    half = ((wide + 1) >> 1, (high + 1) >> 1)
    luma = Image.frombuffer("L", (width, height), frame.y, "raw", "L", frame.luma_stride, 1)
    blue = Image.frombuffer("L", chroma_size, frame.u, "raw", "L", frame.chroma_stride, 1)
    red = Image.frombuffer("L", chroma_size, frame.v, "raw", "L", frame.chroma_stride, 1)
    if (wide, high) != (width, height):
        luma = luma.resize((wide, high), Image.Resampling.BILINEAR)
    if half != chroma_size:
        blue = blue.resize(half, Image.Resampling.BILINEAR)
        red = red.resize(half, Image.Resampling.BILINEAR)
    if not frame.full_range:
        # JFIF carries full-range BT.601. Expanding here matches the limited-range matrix.
        luma = luma.point(_LIMITED_LUMA)
        blue = blue.point(_LIMITED_CHROMA)
        red = red.point(_LIMITED_CHROMA)
    # Each chroma sample is repeated over its 2 x 2 block, so the encoder's own 4:2:0
    # reduction returns exactly the samples above.
    box = (0, 0, wide, high)
    doubled = (half[0] * 2, half[1] * 2)
    blue = blue.resize(doubled, Image.Resampling.NEAREST)
    red = red.resize(doubled, Image.Resampling.NEAREST)
    if doubled != (wide, high):
        blue, red = blue.crop(box), red.crop(box)
    output = io.BytesIO()
    Image.merge("YCbCr", (luma, blue, red)).save(
        output, "JPEG", quality=QUALITY, subsampling="4:2:0", optimize=False
    )
    return output.getvalue()


class AvatarVideo:
    """Decode rules shared by the stream loop and direct callers: cadence and damage."""

    def __init__(self, limits: VideoLimits = DEFAULT_LIMITS, library: str | None = None) -> None:
        self.limits = limits
        self._decoder = H264Decoder(library)
        self._cadence = FrameCadence(limits.frames_per_second)

    def decode_yuv(
        self, access_unit: bytes, timestamp: int, show: bool = True
    ) -> tuple[YuvFrame | None, bool]:
        frame, damaged = self._decoder.decode(access_unit, timestamp)
        if frame is None or not show or not self._cadence.take(frame.timestamp):
            return None, damaged
        return frame, damaged

    def decode(
        self, access_unit: bytes, timestamp: int, show: bool = True
    ) -> tuple[bytes | None, bool]:
        frame, damaged = self.decode_yuv(access_unit, timestamp, show)
        return (encode_jpeg(frame, self.limits) if frame else None), damaged

    def close(self) -> None:
        self._decoder.close()


class LatestFrame:
    """Single-slot handoff from decoding to encoding. A newer picture replaces an unread one."""

    def __init__(self) -> None:
        self._ready = threading.Condition()
        self._frame: YuvFrame | None = None
        self._completed = False
        self.replaced = 0

    def publish(self, frame: YuvFrame) -> None:
        with self._ready:
            if self._frame is not None:
                self.replaced += 1
            self._frame = frame
            self._ready.notify()

    def complete(self) -> None:
        with self._ready:
            self._completed = True
            self._ready.notify()

    def take(self) -> YuvFrame | None:
        with self._ready:
            while self._frame is None and not self._completed:
                self._ready.wait()
            frame, self._frame = self._frame, None
            return frame


class _Output:
    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream
        self._lock = threading.Lock()

    def write(self, kind: int, timestamp: int = 0, flags: int = 0, body: bytes = b"") -> None:
        with self._lock:
            self._stream.write(OUTPUT_HEADER.pack(kind, len(body), timestamp, flags) + body)
            self._stream.flush()


def _read_exactly(stream: BinaryIO, count: int) -> bytes | None:
    data = stream.read(count)
    if not data:
        return None
    if len(data) != count:
        raise MediaError("Truncated input")
    return data


def _encode_loop(latest: LatestFrame, output: _Output, limits: VideoLimits) -> None:
    try:
        while (frame := latest.take()) is not None:
            flags = 0
            if frame.speaking is not None:
                flags = FLAG_SPEAKING_KNOWN | (FLAG_SPEAKING if frame.speaking else 0)
            output.write(OUTPUT_PICTURE, frame.timestamp, flags, encode_jpeg(frame, limits))
    except (OSError, ValueError):
        os._exit(1)


def serve(source: BinaryIO, sink: BinaryIO, limits: VideoLimits, library: str | None) -> None:
    """Hide pictures until a clean keyframe after damage and ask for one every 350 ms."""
    video = AvatarVideo(limits, library)
    latest = LatestFrame()
    output = _Output(sink)
    encoder = threading.Thread(
        target=_encode_loop, args=(latest, output, limits), name="avatar-encode", daemon=True
    )
    encoder.start()
    _confine()
    output.write(OUTPUT_READY)
    waiting = True
    requested: float | None = None
    try:
        while (header := _read_exactly(source, ACCESS_UNIT_HEADER.size)) is not None:
            length, timestamp, flags = ACCESS_UNIT_HEADER.unpack(header)
            if not 0 < length <= MAX_ACCESS_UNIT:
                raise MediaError("Invalid access unit")
            access_unit = _read_exactly(source, length)
            if access_unit is None:
                raise MediaError("Truncated input")
            key = is_key_frame(access_unit)
            if flags & FLAG_DAMAGED:
                waiting = True
            # Decode even before an IDR so separately sent parameter sets are retained.
            frame, damaged = video.decode_yuv(access_unit, timestamp, not waiting or key)
            waiting = damaged or (waiting and not key)
            if frame is not None and not damaged:
                if flags & FLAG_SPEAKING_KNOWN:
                    frame.speaking = bool(flags & FLAG_SPEAKING)
                latest.publish(frame)
            now = time.monotonic()
            if waiting and (requested is None or now - requested >= KEY_FRAME_RETRY_SECONDS):
                output.write(OUTPUT_KEY_FRAME_REQUEST)
                requested = now
    finally:
        latest.complete()
        encoder.join(2)
        video.close()


def _confine() -> None:
    """After every library and thread exists, refuse new files, sockets, processes and cores."""
    try:
        import resource
    except ImportError:
        return
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (3, 3))
    for name, limit in (("RLIMIT_AS", 1 << 30), ("RLIMIT_NPROC", 0), ("RLIMIT_FSIZE", 0)):
        if hasattr(resource, name) and not (name == "RLIMIT_AS" and sys.platform == "darwin"):
            try:
                resource.setrlimit(getattr(resource, name), (limit, limit))
            except (OSError, ValueError):
                pass


def main(arguments: list[str]) -> int:
    try:
        limits = VideoLimits(int(arguments[0]), int(arguments[1]))
        library = arguments[2] if len(arguments) > 2 else None
        # Warm the codecs before the descriptor limit forbids loading anything else.
        encode_jpeg(YuvFrame(2, 2, bytes(4), b"\x80", b"\x80", 2, 1, False, 0), limits)
        serve(sys.stdin.buffer, sys.stdout.buffer, limits, library)
    except (MediaError, OSError, ValueError, IndexError):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
