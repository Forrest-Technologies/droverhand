"""Byte filters for bounded preview buffers. Call after enforcing the decompression budget."""

from struct import unpack_from
from zlib import crc32

_PNG = b"\x89PNG\r\n\x1a\n"


# Rust candidate: benchmark chunk scans and copies on metadata-heavy PNGs separately
# from codec time. Preserve byte bounds, malformed refusals and retained checksums.
# Measured: 6 ms of CPU for 15 MiB with 2,000 text chunks and 38 ms for 25 MiB. The checksum
# and the copies already run in native code, and the preview caller stops at 1 MiB.
def strip_png_metadata(data: bytes, *, rendered: bool = False) -> bytes:
    if not data.startswith(_PNG):
        return data
    view = memoryview(data)
    output = bytearray(_PNG)
    pos = 8
    image = False
    while pos + 12 <= len(data):
        size, kind = unpack_from(">I4s", data, pos)
        end = pos + 12 + size
        if end > len(data) or crc32(view[pos + 4 : end - 4]) != unpack_from(">I", data, end - 4)[0]:
            raise ValueError("malformed")
        if (pos == 8) != (kind == b"IHDR") or (kind == b"IHDR" and size != 13):
            raise ValueError("malformed")
        if kind == b"IDAT" and size:
            image = True
        retain = (
            kind in {b"IHDR", b"IDAT", b"IEND"}
            if rendered
            else kind not in {b"iCCP", b"zTXt", b"iTXt"}
        )
        if retain:
            output.extend(view[pos:end])
        if kind == b"IEND":
            if size or not image:
                raise ValueError("malformed")
            return bytes(output)
        pos = end
    raise ValueError("malformed")


def _paeth(a: int, b: int, c: int) -> int:
    left, up, diag = abs(b - c), abs(a - c), abs(a + b - 2 * c)
    if left <= up and left <= diag:
        return a
    return b if up <= diag else c


# Rust candidate: profile byte reconstruction on large bounded rows in the isolated
# preview worker. Preserve exact decoded bytes, refusal reasons and memory limits.
# Measured on one core: Paeth rows take 0.92 s of CPU for 1000x1000 RGB (2.9 MiB) and 4.6 s
# for 2000x2000 (11 MiB). Predictor 2 takes 0.26 s and 0.91 s for the same sizes.
def decode_predictor(data: bytearray, predictor: int, colors: int, bits: int, columns: int) -> int:
    if colors < 1 or columns < 1 or bits not in (1, 2, 4, 8, 16):
        raise ValueError("malformed")
    width = (colors * bits * columns + 7) // 8
    if data and len(data) < width:
        raise ValueError("malformed")
    if predictor == 2 and bits == 8:
        for i in range(len(data)):
            if i % width >= colors:
                data[i] = (data[i] + data[i - colors]) & 255
        return len(data)
    if not 10 <= predictor <= 15:
        raise ValueError("tooComplex")
    if len(data) % (width + 1):
        raise ValueError("malformed")
    step = (colors * bits + 7) // 8
    out = 0
    for start in range(0, len(data), width + 1):
        mode = data[start]
        if mode > 4:
            raise ValueError("malformed")
        for x in range(width):
            a = data[out - step] if x >= step else 0
            b = data[out - width] if start else 0
            c = data[out - width - step] if start and x >= step else 0
            delta = 0
            if mode == 1:
                delta = a
            elif mode == 2:
                delta = b
            elif mode == 3:
                delta = (a + b) // 2
            elif mode == 4:
                delta = _paeth(a, b, c)
            data[out] = (data[start + x + 1] + delta) & 255
            out += 1
    return out
