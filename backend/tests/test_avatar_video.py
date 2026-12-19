"""Avatar pictures: cadence, limits, color and damage, with the vectors the previous server used."""

from __future__ import annotations

import base64
import io
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from PIL import Image

from drover.voice import media_worker
from drover.voice.media_worker import (
    ACCESS_UNIT_HEADER,
    DEFAULT_LIMITS,
    FLAG_DAMAGED,
    FLAG_SPEAKING,
    FLAG_SPEAKING_KNOWN,
    NARROW_LIMITS,
    OUTPUT_HEADER,
    OUTPUT_KEY_FRAME_REQUEST,
    OUTPUT_PICTURE,
    OUTPUT_READY,
    AvatarVideo,
    FrameCadence,
    VideoLimits,
    YuvFrame,
    encode_jpeg,
    is_key_frame,
    sps_full_range,
    target_size,
)

# An original 32 x 32 red test frame, encoded as a baseline H.264 keyframe.
RED = base64.b64decode(
    "AAAAAWdCwArZCWwEQAAAAwBAAAAHo8SJkgAAAAFoy4PLIAAAAWWIhAS8RigACovHAAEo2OAAL60nXXg="
)
WIDE_RED = base64.b64decode(
    "AAAAAWdCwB7cGf4jARAAAAMAEAAAAwMg8WL4AAAAAWjODyyAAAABZYiEBLxGKAAKi8cAAS"
    "jY4AAvrScnJycnJycnJycnJycnJycnJycnJycnJycnJ4A="
)
# A two-pixel light stripe at x=201 on a dark 400 x 16 background.
STRIPE = base64.b64decode(
    "AAAAAWdCwArZAZ7ARAAAAwAEAAADAMg8SJkgAAAAAWjLgEMsgAAAAWWIhDomKAALBsnJycnJycnJ"
    "ycnJ/4f+H4OAAIrIAAieMeTk5OTk5OTk5OTk5PA="
)


def _open(jpeg: bytes | None) -> Image.Image:
    assert jpeg is not None and jpeg[:3] == b"\xff\xd8\xff"
    return Image.open(io.BytesIO(jpeg)).convert("RGB")


def test_the_decoder_is_a_patched_release() -> None:
    video = AvatarVideo()
    try:
        assert video._decoder.version >= media_worker.MINIMUM_OPENH264
    finally:
        video.close()


def test_rate_conversion_keeps_source_timestamps_for_speech_even_when_it_skips_a_picture() -> None:
    avatar = AvatarVideo()
    timestamps = []
    for index in range(7):
        frame, damaged = avatar.decode_yuv(WIDE_RED, index * 3000)
        assert not damaged
        if frame is not None:
            timestamps.append(frame.timestamp)
    avatar.close()
    assert timestamps == [0, 6000, 9000, 12000, 15000, 18000]


@pytest.mark.parametrize(("source", "target"), [(30, 25), (25, 15), (25, 25), (24, 25)])
def test_an_hour_of_pictures_keeps_its_cadence_across_rtp_wrap(source: int, target: int) -> None:
    cadence = FrameCadence(target)
    timestamp = 0xFFFFFFFF - 90_000
    selected = 0
    for second in range(1, 3601):
        for _ in range(source):
            selected += cadence.take(timestamp)
            timestamp = (timestamp + 90_000 // source) & 0xFFFFFFFF
        assert selected == second * min(source, target)


def test_a_pause_does_not_bank_pictures_and_late_frames_do_not_move_the_clock_back() -> None:
    cadence = FrameCadence(25)
    taken = [cadence.take(at) for at in (0, 6000, 90_000, 87_000, 90_000, 93_000, 93_600)]
    assert taken == [True, True, True, False, False, False, True]


def test_a_narrow_picture_preserves_a_fine_highlight() -> None:
    avatar = AvatarVideo(NARROW_LIMITS)
    jpeg, _ = avatar.decode(STRIPE, 0)
    avatar.close()
    image = _open(jpeg)
    assert image.getpixel((181, 7))[0] - image.getpixel((175, 7))[0] > 140  # type: ignore[index]


def test_an_annex_b_avatar_frame_becomes_a_jpeg_any_head_can_draw() -> None:
    avatar = AvatarVideo()
    jpeg, damaged = avatar.decode(RED, 0)
    avatar.close()
    assert not damaged
    image = _open(jpeg)
    assert image.size == (32, 32)
    red, green, blue = image.getpixel((16, 16))  # type: ignore[misc]
    assert red > 220 and green < 25 and blue < 25
    # Baseline 4:2:0 at quality 83, as the previous server wrote it.
    with Image.open(io.BytesIO(jpeg or b"")) as written:
        assert written.get_format_mimetype() == "image/jpeg"
        assert [layer[1:3] for layer in written.layer] == [(2, 2), (1, 1), (1, 1)]  # type: ignore[attr-defined]


def test_an_avatar_picture_carries_its_decoded_90_khz_presentation_timestamp() -> None:
    avatar = AvatarVideo()
    frame, damaged = avatar.decode_yuv(RED, 12_345)
    avatar.close()
    assert not damaged and frame is not None and frame.timestamp == 12_345
    assert encode_jpeg(frame)[:3] == b"\xff\xd8\xff"


def test_a_damaged_picture_is_hidden_and_the_next_clean_keyframe_can_be_shown() -> None:
    avatar = AvatarVideo()
    broken, damaged = avatar.decode(RED[:47], 0)
    assert damaged and broken is None
    shown, damaged = avatar.decode(RED, 9000)
    avatar.close()
    assert shown is not None and not damaged


def test_a_narrow_picture_is_at_most_360_pixels_and_15_frames_per_second() -> None:
    narrow, full = AvatarVideo(NARROW_LIMITS), AvatarVideo()
    first, _ = narrow.decode(WIDE_RED, 0)
    early, _ = narrow.decode(WIDE_RED, 5000)
    following, _ = narrow.decode(WIDE_RED, 6000)
    full.decode(WIDE_RED, 0)
    full_next, _ = full.decode(WIDE_RED, 5000)
    narrow.close()
    full.close()
    assert _open(first).size == (360, 2)
    assert early is None and following is not None
    # The full profile keeps its 25 frame per second limit.
    assert full_next is not None


def test_repeated_decoded_frames_preserve_pixel_accuracy() -> None:
    avatar = AvatarVideo(DEFAULT_LIMITS)
    last = None
    for frame in range(30):
        last, damaged = avatar.decode(WIDE_RED, frame * 3600)
        assert not damaged and last is not None
    avatar.close()
    image = _open(last)
    assert image.size == (400, 2)
    red, green, blue = image.getpixel((200, 1))  # type: ignore[misc]
    assert red > 220 and green < 25 and blue < 25


def test_limits_are_the_two_the_call_can_ask_for_and_sizes_stay_even_and_in_proportion() -> None:
    assert (DEFAULT_LIMITS.max_edge, DEFAULT_LIMITS.frames_per_second) == (720, 25)
    assert (NARROW_LIMITS.max_edge, NARROW_LIMITS.frames_per_second) == (360, 15)
    assert target_size(1280, 720, 720) == (720, 405)
    assert target_size(720, 1280, 360) == (202, 360)
    assert target_size(32, 32, 720) == (32, 32)
    assert target_size(400, 2, 360) == (360, 2)
    for edge, rate in ((0, 25), (720, 0), (8192, 25), (720, 121)):
        with pytest.raises(ValueError):
            VideoLimits(edge, rate)


def _gray(luma: int, *, full: bool) -> tuple[int, ...]:
    frame = YuvFrame(4, 4, bytes([luma]) * 16, bytes([128]) * 4, bytes([128]) * 4, 4, 2, full, 0)
    return _open(encode_jpeg(frame)).getpixel((1, 1))  # type: ignore[return-value]


def test_limited_range_video_is_stretched_and_full_range_video_is_left_alone() -> None:
    for luma, limited, full in ((16, 0, 16), (235, 255, 235), (126, 128, 126)):
        assert all(abs(value - limited) <= 2 for value in _gray(luma, full=False))
        assert all(abs(value - full) <= 2 for value in _gray(luma, full=True))
    # Studio video may undershoot black and overshoot white; neither wraps.
    assert max(_gray(0, full=False)) <= 1 and min(_gray(255, full=False)) >= 254


def test_the_color_range_comes_from_the_stream_and_defaults_to_limited() -> None:
    units = [RED[start:end] for start, end in media_worker.nal_units(RED)]
    parameters = next(unit for unit in units if unit[0] & 0x1F == 7)
    assert sps_full_range(parameters) in (None, False)
    assert is_key_frame(RED) and not is_key_frame(parameters)
    assert sps_full_range(b"\x67\x42") is None


@contextmanager
def _worker(*arguments: str) -> Iterator[subprocess.Popen[bytes]]:
    with subprocess.Popen(  # noqa: S603 - the interpreter running this test
        [sys.executable, "-I", "-B", str(Path(media_worker.__file__)), *arguments],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={},
    ) as worker:
        try:
            yield worker
        finally:
            worker.kill()


def _record(worker: subprocess.Popen[bytes]) -> tuple[int, int, int, bytes]:
    assert worker.stdout is not None
    kind, size, timestamp, flags = OUTPUT_HEADER.unpack(worker.stdout.read(OUTPUT_HEADER.size))
    return kind, timestamp, flags, worker.stdout.read(size)


def _send(worker: subprocess.Popen[bytes], unit: bytes, timestamp: int, flags: int = 0) -> None:
    assert worker.stdin is not None
    worker.stdin.write(ACCESS_UNIT_HEADER.pack(len(unit), timestamp, flags) + unit)
    worker.stdin.flush()


def test_the_decoding_process_hides_pictures_after_damage_until_a_clean_keyframe() -> None:
    with _worker("720", "25", media_worker.library_path()) as worker:
        assert _record(worker)[0] == OUTPUT_READY
        _send(worker, RED, 9000, FLAG_SPEAKING_KNOWN | FLAG_SPEAKING)
        kind, timestamp, flags, jpeg = _record(worker)
        assert (kind, timestamp, flags) == (
            OUTPUT_PICTURE,
            9000,
            FLAG_SPEAKING_KNOWN | FLAG_SPEAKING,
        )
        assert _open(jpeg).size == (32, 32)

        # A unit the transport marked damaged is not shown, and a keyframe is asked for.
        slice_only = RED[RED.rindex(b"\x00\x00\x00\x01") :]
        _send(worker, slice_only[:20], 18_000, FLAG_DAMAGED)
        assert _record(worker)[0] == OUTPUT_KEY_FRAME_REQUEST
        _send(worker, RED, 27_000, FLAG_SPEAKING_KNOWN)
        kind, timestamp, flags, _ = _record(worker)
        assert (kind, timestamp, flags) == (OUTPUT_PICTURE, 27_000, FLAG_SPEAKING_KNOWN)

        assert worker.stdin is not None
        worker.stdin.close()
        assert worker.wait(10) == 0


@pytest.mark.parametrize(
    "record",
    [ACCESS_UNIT_HEADER.pack(0, 0, 0), ACCESS_UNIT_HEADER.pack((4 << 20) + 1, 0, 0), b"\x01\x02"],
)
def test_the_decoding_process_ends_on_input_it_cannot_frame(record: bytes) -> None:
    with _worker("360", "15", media_worker.library_path()) as worker:
        assert _record(worker)[0] == OUTPUT_READY
        assert worker.stdin is not None
        worker.stdin.write(record)
        worker.stdin.close()
        assert worker.wait(10) != 0


def test_the_decoding_process_refuses_to_start_without_its_decoder_or_with_bad_limits() -> None:
    for arguments in (("720", "25", "/nonexistent/libopenh264.so"), ("0", "25"), ("720",)):
        with _worker(*arguments) as worker:
            assert worker.wait(10) != 0
            assert worker.stdout is not None and worker.stdout.read() == b""
