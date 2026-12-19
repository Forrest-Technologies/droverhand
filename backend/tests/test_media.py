import struct
import zlib

import pytest

from drover.bots.pose import flood, poses
from drover.files.filters import decode_predictor, strip_png_metadata
from drover.files.preview import native_preview
from drover.voice.frames import AvatarPcm, bgra


def test_every_audio_split_and_reset() -> None:
    data = struct.pack("<6h", -32768, 1, 32767, 0, -2, -1)
    expected = struct.pack("<4h", -21845, 21845, 0, -1)
    for split in range(len(data) + 1):
        pcm = AvatarPcm()
        assert pcm.from_call(data[:split]) + pcm.from_call(data[split:]) == expected
        assert not pcm.from_call(data[:5])
        pcm.reset()
        assert pcm.from_call(data) == expected


def test_video_stride_range_odd_tail() -> None:
    for full, black, white in ((True, 0, 255), (False, 16, 235)):
        y = bytes([black, white, black, 99] * 3)
        out = bgra(3, 3, y, bytes([128] * 5), bytes([128] * 5), strides=(4, 3, 3), full=full)
        assert out == (bytes([0, 0, 0, 255]) + bytes([255] * 4) + bytes([0, 0, 0, 255])) * 3
    with pytest.raises(ValueError):
        bgra(2, 2, b"", b"", b"", strides=(2, 1, 1), full=False)


def test_border_connectivity_and_pose_order() -> None:
    mask = bytes([1, 0, 0, 0, 1, 0, 0, 0, 1])
    assert flood(mask, 3, 3) == bytes([1, 0, 0, 0, 0, 0, 0, 0, 1])
    assert flood(bytes([1] * 16), 4, 4) == bytes([1] * 16)
    pixels = bytes(int(i % 3 == 1 and (i // 9) % 3 == 1) for i in range(81))
    cells = poses(pixels, 9, 9)
    assert len(cells) == 9 and cells[0].bounds == (1, 1, 2, 2)
    assert cells[-1].bounds == (7, 7, 8, 8) and cells[-1].footing == 7.5
    assert cells[3].bounds == (1, 4, 2, 5)


def test_predictors() -> None:
    data = bytearray([0, 1, 2, 1, 3, 4, 2, 1, 2, 3, 0, 0, 4, 0, 0])
    n = decode_predictor(data, 15, 1, 8, 2)
    assert data[:n] == bytes([1, 2, 3, 7, 4, 9, 2, 5, 2, 5])
    tiff = bytearray([253, 2, 6, 1])
    assert decode_predictor(tiff, 2, 2, 8, 2) == 4
    assert tiff == bytes([253, 2, 3, 3])
    for malformed in ([5, 1, 1], [1, 1]):
        with pytest.raises(ValueError, match="malformed"):
            decode_predictor(bytearray(malformed), 15, 1, 8, 2)


def test_preview_refuses_broken_png_chunks() -> None:
    def chunk(kind: bytes, value: bytes) -> bytes:
        return (
            struct.pack(">I", len(value))
            + kind
            + value
            + struct.pack(">I", zlib.crc32(kind + value))
        )

    head = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    tail = chunk(b"IDAT", zlib.compress(bytes(4))) + chunk(b"IEND", b"")
    assert strip_png_metadata(head + chunk(b"iTXt", b"metadata") + tail) == head + tail
    assert native_preview(head + tail[:-1], "image/png")["refusal"] == "malformed"
