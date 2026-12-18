"""Bounded audio and video conversions for the avatar adapter."""

from struct import Struct

_INPUT = Struct("<hhh")
_OUTPUT = Struct("<hh")


def _third(sample: int) -> int:
    return sample // 3 if sample >= 0 else -(-sample // 3)


class AvatarPcm:
    def __init__(self) -> None:
        self._tail = b""

    def reset(self) -> None:
        self._tail = b""

    # Rust candidate: measure concurrent 24 to 16 kHz CPU and p99 delay against the audio deadline.
    # Preserve truncation, reset and phase at every split including half a PCM16 sample.
    def from_call(self, pcm: bytes) -> bytes:
        if len(pcm) > 480_000:
            raise ValueError("Audio chunk exceeds ten seconds")
        data = self._tail + pcm
        end = len(data) // 6 * 6
        self._tail = data[end:]
        result = bytearray(end // 6 * 4)
        for i, (a, b, c) in enumerate(_INPUT.iter_unpack(memoryview(data)[:end])):
            _OUTPUT.pack_into(result, 4 * i, _third(2 * a + b), _third(b + 2 * c))
        return bytes(result)


def _color(fixed: int) -> int:
    return min(255, max(0, (fixed + 128) >> 8))


# Rust candidate: compare frame latency, copies and dropped frames under concurrent streams
# with native codecs first. Preserve color range, per-plane stride and odd tails.
def bgra(
    width: int,
    height: int,
    y: bytes,
    u: bytes,
    v: bytes,
    *,
    strides: tuple[int, int, int],
    full: bool,
) -> bytes:
    if min(width, height) < 1 or width * height > 8_388_608:
        raise ValueError("Invalid frame dimensions")
    for plane, stride, w, h in (
        (y, strides[0], width, height),
        (u, strides[1], (width + 1) // 2, (height + 1) // 2),
        (v, strides[2], (width + 1) // 2, (height + 1) // 2),
    ):
        if stride < w or len(plane) < stride * (h - 1) + w:
            raise ValueError("Incomplete frame")
    out = bytearray(width * height * 4)
    blue, green_u, green_v, red = (454, 88, 183, 359) if full else (516, 100, 208, 409)
    for row in range(height):
        for x in range(width):
            luma = y[row * strides[0] + x]
            light = luma << 8 if full else 298 * (luma - 16)
            cb = u[(row >> 1) * strides[1] + (x >> 1)] - 128
            cr = v[(row >> 1) * strides[2] + (x >> 1)] - 128
            start = (row * width + x) * 4
            out[start : start + 4] = bytes(
                (
                    _color(light + blue * cb),
                    _color(light - green_u * cb - green_v * cr),
                    _color(light + red * cr),
                    255,
                )
            )
    return bytes(out)
