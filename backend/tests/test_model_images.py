import asyncio
import functools
import random
import shutil
import time
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from drover.files import model_images
from drover.files.model_images import fit_for_model, fit_image


def _noise(mode: str, size: tuple[int, int]) -> Image.Image:
    bands = len(Image.new(mode, (1, 1)).getbands())
    width, height = size
    row = random.Random(7).randbytes(width * bands)  # noqa: S311 - a fixed picture.
    return Image.frombytes(
        mode, size, b"".join(row[y % 97 :] + row[: y % 97] for y in range(height))
    )


def _encoded(mode: str, size: tuple[int, int], kind: str, **options: object) -> bytes:
    out = BytesIO()
    _noise(mode, size).save(out, format=kind, **options)
    return out.getvalue()


@functools.cache
def _corpus() -> dict[str, bytes]:
    turned = Image.Exif()
    turned[0x0112] = 6
    frames = [Image.new("RGB", (40, 30), color).convert("P") for color in ("red", "blue", "green")]
    moving = BytesIO()
    frames[0].save(moving, format="GIF", save_all=True, append_images=frames[1:])
    wide_moving = BytesIO()
    big = [Image.new("RGB", (1700, 20), color).convert("P") for color in ("red", "blue")]
    big[0].save(wide_moving, format="GIF", save_all=True, append_images=big[1:])
    return {
        "small jpeg": _encoded("RGB", (64, 48), "JPEG"),
        "small png": _encoded("RGBA", (64, 48), "PNG"),
        "small webp": _encoded("RGB", (64, 48), "WEBP"),
        "small gif": _encoded("P", (64, 48), "GIF"),
        "turned small jpeg": _encoded("RGB", (64, 48), "JPEG", exif=turned),
        "turned large jpeg": _encoded("RGB", (2000, 900), "JPEG", exif=turned),
        "large jpeg": _encoded("RGB", (2400, 1800), "JPEG"),
        "large grey jpeg": _encoded("L", (1800, 400), "JPEG"),
        "large cmyk jpeg": _encoded("CMYK", (1800, 300), "JPEG"),
        "large png with alpha": _encoded("RGBA", (1700, 600), "PNG"),
        "large palette png": _encoded("P", (1700, 300), "PNG"),
        "large grey alpha png": _encoded("LA", (1700, 200), "PNG"),
        "large webp": _encoded("RGB", (1900, 500), "WEBP"),
        "large webp with alpha": _encoded("RGBA", (1900, 300), "WEBP", lossless=True),
        "moving gif": moving.getvalue(),
        "moving gif too wide": wide_moving.getvalue(),
        "bitmap": _encoded("RGB", (10, 10), "BMP"),
        "tiff": _encoded("RGB", (10, 10), "TIFF"),
        "cut jpeg": _encoded("RGB", (2400, 1800), "JPEG")[:4000],
        "cut png": _encoded("RGBA", (1700, 600), "PNG")[:900],
        "not a picture": b"hello " * 100,
        "one byte": b"\x89",
    }


@pytest.mark.parametrize("name", sorted(_corpus()))
async def test_the_constrained_decoder_answers_exactly_what_the_function_answers(
    name: str,
) -> None:
    content = _corpus()[name]

    assert await fit_image(content) == fit_for_model(content)


async def test_some_of_the_corpus_is_resized_and_some_is_refused() -> None:
    answers = {name: fit_for_model(content) for name, content in _corpus().items()}

    assert answers["large jpeg"] is not None and answers["large jpeg"][2:] == (1568, 1176)
    assert answers["turned large jpeg"] is not None and answers["turned large jpeg"][2] == 706
    assert answers["large png with alpha"] is not None
    assert answers["large png with alpha"][1] == "image/png"
    assert answers["moving gif"] is not None and answers["moving gif"][1] == "image/gif"
    for refused in (
        "bitmap",
        "tiff",
        "cut jpeg",
        "cut png",
        "not a picture",
        "moving gif too wide",
    ):
        assert answers[refused] is None


async def test_a_picture_is_never_decoded_in_the_calling_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = _corpus()["large jpeg"]
    expected = fit_for_model(content)

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("decoded in the calling process")

    monkeypatch.setattr(model_images, "fit_for_model", refuse)
    monkeypatch.setattr(Image, "open", refuse)

    assert await fit_image(content) == expected


def _worker_with(tmp_path: Path, body: str) -> Path:
    shutil.copy(model_images._WORKER, tmp_path / "image_worker.py")
    (tmp_path / "model_images.py").write_text(body)
    return tmp_path / "image_worker.py"


@pytest.fixture
def fresh_decoders(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    decoders = model_images._Decoders()
    monkeypatch.setattr(model_images, "_DECODERS", decoders)
    yield
    decoders.close()


async def test_the_decoder_cannot_open_a_file_a_socket_or_a_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fresh_decoders: None
) -> None:
    probe = """
import os, socket, subprocess
def preload():
    pass
def fit_for_model(content):
    found = []
    for name, attempt in (
        ("file", lambda: open("/etc/hostname", "rb")),
        ("write", lambda: open("/tmp/drover-image-probe", "wb")),
        ("socket", lambda: socket.socket()),
        ("pipe", lambda: os.pipe()),
        ("process", lambda: subprocess.run(["/bin/true"])),
    ):
        try:
            attempt()
            found.append(name)
        except OSError:
            pass
    return b"\\x89PNG\\r\\n\\x1a\\n" + ",".join(found).encode(), "image/png", 1, 1
"""
    monkeypatch.setattr(model_images, "_WORKER", _worker_with(tmp_path, probe))

    answer = await fit_image(b"anything")

    assert answer == (b"\x89PNG\r\n\x1a\n", "image/png", 1, 1)


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("import time\ndef preload(): pass\ndef fit_for_model(c):\n    time.sleep(60)\n", "hangs"),
        ("def preload(): pass\ndef fit_for_model(c):\n    while True: pass\n", "spins"),
        (
            (
                "import sys\ndef preload(): pass\ndef fit_for_model(c):\n"
                "    while True: sys.stdout.buffer.write(b'x' * 65536)\n"
            ),
            "writes without end",
        ),
        (
            "def preload(): pass\ndef fit_for_model(c):\n    return bytearray(1 << 30) and None\n",
            "memory",
        ),
        (
            "def preload(): pass\ndef fit_for_model(c):\n    return b'<html>', 'image/png', 1, 1\n",
            "wrong bytes",
        ),
        (
            "def preload(): pass\ndef fit_for_model(c):\n    return b'\\xff\\xd8\\xff', 'image/jpeg', 9000, 1\n",
            "wrong size",
        ),
        (
            "def preload(): pass\ndef fit_for_model(c):\n    return b'GIF89a', 'image/gif', 1, 1\n",
            "new gif",
        ),
        ("def preload(): pass\ndef fit_for_model(c):\n    raise SystemExit(0)\n", "silent"),
    ],
)
async def test_a_decoder_that_misbehaves_reads_as_an_unreadable_picture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fresh_decoders: None, body: str, why: str
) -> None:
    monkeypatch.setattr(model_images, "_WORKER", _worker_with(tmp_path, body))
    started = time.monotonic()

    assert await fit_image(b"anything", deadline=3.0) is None, why
    assert time.monotonic() - started < 9


async def test_decoders_run_at_most_the_bound_at_once_and_each_serves_one_picture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fresh_decoders: None
) -> None:
    body = (
        "import os, time\ndef preload(): pass\ndef fit_for_model(c):\n"
        "    time.sleep(0.3)\n"
        "    return b'\\x89PNG\\r\\n\\x1a\\n' + str(os.getpid()).encode(), 'image/png', 1, 1\n"
    )
    monkeypatch.setattr(model_images, "_WORKER", _worker_with(tmp_path, body))
    running = 0
    peak = 0
    real = model_images._isolated

    def counted(*arguments: object) -> object:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        try:
            return real(*arguments)  # type: ignore[arg-type]
        finally:
            running -= 1

    monkeypatch.setattr(model_images, "_isolated", counted)

    answers = await asyncio.gather(*(fit_image(b"1") for _ in range(10)))

    assert peak == model_images._SLOTS
    assert len({answer[0] for answer in answers if answer}) == 10


async def test_cancelling_a_fit_stops_its_decoder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fresh_decoders: None
) -> None:
    body = "import time\ndef preload(): pass\ndef fit_for_model(c):\n    time.sleep(60)\n"
    monkeypatch.setattr(model_images, "_WORKER", _worker_with(tmp_path, body))
    task = asyncio.ensure_future(fit_image(b"anything"))
    await asyncio.sleep(0.5)
    started = time.monotonic()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 3
