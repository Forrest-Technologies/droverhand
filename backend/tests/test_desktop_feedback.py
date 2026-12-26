"""What a person sees of a bot at work: marks, pointer, their program, and the picture for chat."""

from __future__ import annotations

import asyncio
import gc
import io
import json
import sys
import textwrap
from collections.abc import AsyncIterator, Callable
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from drover.desktop_overlay.marks import (
    ASKS_FOR_A_CODE_SENTENCE,
    CORNER_SENTENCE,
    COUNT_SENTENCE,
    MARK_SECONDS,
    SECONDS_SENTENCE,
    SHAPE_SENTENCE,
    TEXT_SENTENCE,
    Mark,
    MarkRefusedError,
    read_marks,
    read_seconds,
)
from drover.desktop_overlay.painting import BLUE, Drawn, Pointer, mark_sprites, paint_frame
from drover.desktop_overlay.place import Box
from drover.desktop_overlay.stage import (
    FLIGHT_SECONDS,
    POINTER_SECONDS,
    RING_SECONDS,
    Stage,
    drawn_from,
    drawn_message,
)
from drover.desktop_overlay.window import serve
from drover.desktop_screen import feedback
from drover.desktop_screen.feedback import Feedback
from drover.desktop_screen.models import ScreenDirection, ScreenTarget
from drover.desktop_screen.overlay import OverlayProcess, out_of_the_picture

SCREEN = Box(0, 0, 1000, 800)
GREY = (200, 200, 200)


def picture(width: int = 400, height: int = 300) -> bytes:
    output = BytesIO()
    Image.new("RGB", (width, height), GREY).save(output, "PNG")
    return output.getvalue()


def _blue(content: bytes, box: tuple[int, int, int, int]) -> bool:
    """Whether some of the pointer's color is in that part."""
    with Image.open(BytesIO(content)) as image:
        part = image.convert("RGB").crop(box)
    pixels = part.tobytes()
    return any(
        all(abs(pixels[at + c] - BLUE[c]) < 40 for c in range(3)) for at in range(0, len(pixels), 3)
    )


# -- marks ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "sentence"),
    [
        (None, COUNT_SENTENCE),
        ([{"shape": "circle", "element": "e1"}] * 9, COUNT_SENTENCE),
        (["circle"], SHAPE_SENTENCE),
        ([{"shape": "star", "element": "e1"}], SHAPE_SENTENCE),
        ([{"shape": "circle", "element": 4}], SHAPE_SENTENCE),
        ([{"shape": "circle", "x": 1.5, "y": 2}], "The points of a mark are whole numbers."),
        ([{"shape": "circle", "x": -1, "y": 2}], "The points of a mark are whole numbers."),
        ([{"shape": "circle", "x": True, "y": 2}], "The points of a mark are whole numbers."),
        ([{"shape": "box", "x": 1, "y": 2, "toX": 5}], CORNER_SENTENCE),
        ([{"shape": "arrow", "x": 1, "y": 2, "toX": 5, "toY": 6}], CORNER_SENTENCE),
        ([{"shape": "box", "element": "e1", "toX": 5, "toY": 6}], CORNER_SENTENCE),
        ([{"shape": "label", "element": "e1"}], TEXT_SENTENCE),
        ([{"shape": "circle", "element": "e1", "text": " "}], TEXT_SENTENCE),
        ([{"shape": "circle", "element": "e1", "text": "x" * 81}], TEXT_SENTENCE),
        ([{"shape": "circle", "element": "e1", "text": "two\nlines"}], TEXT_SENTENCE),
        ([{"shape": "circle", "element": "e1", "text": "turned \u202e around"}], TEXT_SENTENCE),
    ],
)
def test_marks_that_cannot_be_drawn_are_refused(raw: object, sentence: str) -> None:
    with pytest.raises(MarkRefusedError) as refused:
        read_marks(raw)
    assert str(refused.value) == sentence


def test_marks_never_ask_for_a_secret() -> None:
    texts = json.loads(
        (Path(__file__).parents[2] / "contracts" / "connectors" / "marks.json").read_bytes()
    )

    def read(*said: str) -> tuple[Mark, ...]:
        return read_marks([{"shape": "label", "x": 1, "y": 1, "text": text} for text in said])

    for said in [[text] for text in texts["refused"]] + texts["refusedTogether"]:
        with pytest.raises(MarkRefusedError) as refused:
            read(*said)
        assert str(refused.value) == ASKS_FOR_A_CODE_SENTENCE, said
    for text in texts["hidden"]:
        with pytest.raises(MarkRefusedError) as refused:
            read(text)
        assert str(refused.value) == TEXT_SENTENCE, text
    for text in texts["allowed"]:
        assert read(text)[0].text == text
    for said in texts["allowedTogether"]:
        assert [mark.text for mark in read(*said)] == said


def test_marks_and_their_time_are_read() -> None:
    (box, label) = read_marks(
        [
            {"shape": "box", "x": 1, "y": 2, "toX": 30, "toY": 40},
            {"shape": "label", "element": "e4", "text": " Change the password here "},
        ]
    )
    assert (box.x, box.y, box.to_x, box.to_y, box.text) == (1, 2, 30, 40, None)
    assert (label.element, label.text) == ("e4", "Change the password here")
    assert read_marks([]) == ()
    assert read_seconds(None) == MARK_SECONDS and read_seconds(60) == 60
    for wrong in (0, 61, True, "5", 1.5):
        with pytest.raises(MarkRefusedError, match=SECONDS_SENTENCE):
            read_seconds(wrong)


# -- the picture for the conversation ---------------------------------------------


def test_the_picture_has_the_pointer_and_the_marks_where_they_are_on_the_screen() -> None:
    # The window is at 100, 50 on a screen where the picture has half the size.
    seen = Box(100, 50, 800, 600)
    mark = Drawn("box", Box(700, 450, 100, 40))
    made = paint_frame(
        picture(), seen, Pointer((200, 150), "Ada: Click"), [mark], side=960, limit=1 << 20
    )
    assert made is not None and made.startswith(b"\xff\xd8")
    with Image.open(BytesIO(made)) as image:
        assert image.size == (400, 300)
    assert _blue(made, (50, 50, 64, 72))
    assert _blue(made, (292, 192, 360, 228))
    assert not _blue(made, (150, 180, 280, 300))


def test_the_picture_is_made_small_and_never_too_big_to_send() -> None:
    made = paint_frame(picture(2000, 1000), SCREEN, None, [], side=960, limit=1 << 20)
    assert made is not None
    with Image.open(BytesIO(made)) as image:
        assert image.size == (960, 480)
    assert paint_frame(picture(), SCREEN, None, [], side=960, limit=100) is None
    assert paint_frame(b"not a picture", SCREEN, None, [], side=960, limit=1 << 20) is None


def test_a_pointer_outside_the_window_is_not_in_its_picture() -> None:
    pointer = Pointer((5, 5), "Ada: Click")
    with_it = paint_frame(picture(), Box(100, 50, 800, 600), pointer, [], side=960, limit=1 << 20)
    without = paint_frame(picture(), Box(100, 50, 800, 600), None, [], side=960, limit=1 << 20)
    assert with_it == without


@pytest.mark.parametrize("corner", [(0, 0), (960, 0), (0, 760), (960, 760)])
@pytest.mark.parametrize("shape", ["circle", "box", "arrow", "label"])
def test_the_text_of_a_mark_stays_on_the_screen(shape: str, corner: tuple[int, int]) -> None:
    mark = Drawn(shape, Box(*corner, 40, 40), "Press this one when the list is ready")
    text = mark_sprites(mark, SCREEN, 1)[-1]
    assert text.x >= 0 and text.x + text.image.width <= SCREEN.width
    assert text.y >= 0 and text.y + text.image.height <= SCREEN.height


# -- the pointer and the marks over time -------------------------------------------


class FakeCanvas:
    def __init__(self, scale: tuple[float, float] = (1, 1), reduced: bool = False) -> None:
        self.reduced_motion = reduced
        self._scale = scale
        self.up: dict[str, tuple[float, float]] = {}
        self.sizes: dict[str, tuple[int, int]] = {}
        self.alpha: dict[str, float] = {}
        self.did: list[str] = []

    def area(self, at: tuple[float, float]) -> Box:
        del at
        return SCREEN

    def scale(self, at: tuple[float, float]) -> tuple[float, float]:
        del at
        return self._scale

    def put(self, key: str, image: Image.Image, at: tuple[float, float], scale: float) -> None:
        del scale
        self.up[key], self.sizes[key] = at, image.size

    def move(self, key: str, at: tuple[float, float]) -> None:
        self.up[key] = at

    def fade(self, key: str, alpha: float) -> None:
        self.alpha[key] = alpha

    def drop(self, key: str) -> None:
        del self.up[key]

    def hide(self, hidden: bool) -> None:
        self.did.append("hide" if hidden else "unhide")

    def pump(self) -> None:
        self.did.append("pump")


def _point(x: float, y: float, text: str = "Ada: Click", ring: bool = False) -> dict[str, object]:
    return {"do": "point", "at": [x, y], "text": text, "ring": ring}


def test_the_pointer_flies_to_the_next_place_and_goes_away() -> None:
    canvas = FakeCanvas()
    stage = Stage(canvas)
    stage.take(_point(100, 100), 0)
    start = canvas.up["pointer"]
    stage.take(_point(300, 200), 1)
    assert canvas.up["pointer"] == start
    stage.tick(1 + FLIGHT_SECONDS / 2)
    half = canvas.up["pointer"]
    assert start[0] < half[0] < start[0] + 200
    stage.tick(1 + FLIGHT_SECONDS)
    assert canvas.up["pointer"] == (start[0] + 200, start[1] + 100)
    stage.tick(1 + POINTER_SECONDS - 0.1)
    assert 0 < canvas.alpha["pointer"] < 1
    # Nothing is up any more, so nothing has to be looked at until the next message.
    assert stage.tick(1 + POINTER_SECONDS) is None
    assert canvas.up == {}


def test_reduced_motion_has_no_flight_no_ring_and_no_fade() -> None:
    canvas = FakeCanvas(reduced=True)
    stage = Stage(canvas)
    stage.take(_point(100, 100, ring=True), 0)
    first = canvas.up["pointer"]
    stage.take(_point(300, 200, ring=True), 1)
    assert canvas.up == {"pointer": (first[0] + 200, first[1] + 100)}
    stage.tick(1 + POINTER_SECONDS - 0.1)
    assert canvas.alpha == {}
    assert stage.tick(1 + POINTER_SECONDS) is None


def test_a_click_has_a_ring_around_its_place() -> None:
    canvas = FakeCanvas()
    stage = Stage(canvas)
    stage.take(_point(100, 100, ring=True), 0)
    x, y = canvas.up["ring"]
    width, height = canvas.sizes["ring"]
    assert (x + width / 2, y + height / 2) == pytest.approx((100, 100), abs=1)
    stage.tick(RING_SECONDS)
    assert set(canvas.up) == {"pointer"}


def test_marks_stay_for_their_time_and_new_ones_replace_them() -> None:
    canvas = FakeCanvas()
    stage = Stage(canvas)
    circle = drawn_message(Drawn("circle", Box(100, 100, 40, 20), "Here"))
    stage.take({"do": "marks", "marks": [circle, circle], "seconds": 10}, 0)
    assert len(canvas.up) == 4
    stage.take({"do": "marks", "marks": [circle], "seconds": 10}, 1)
    assert len(canvas.up) == 2
    stage.tick(10.9)
    assert len(canvas.up) == 2
    assert stage.tick(11) is None
    assert canvas.up == {}


def test_places_are_those_of_the_screen_on_a_sharp_display() -> None:
    canvas = FakeCanvas(scale=(2, 2))
    Stage(canvas).take(
        {
            "do": "marks",
            "marks": [drawn_message(Drawn("box", Box(100, 100, 40, 20)))],
            "seconds": 5,
        },
        0,
    )
    (key,) = canvas.up
    (x, y), (width, height) = canvas.up[key], canvas.sizes[key]
    assert (x + width / 4, y + height / 4) == pytest.approx((120, 110), abs=1)


def test_the_stage_answers_when_everything_is_hidden_and_ignores_the_rest() -> None:
    canvas = FakeCanvas()
    stage = Stage(canvas)
    assert stage.take({"do": "hide", "id": 7}, 0) == "hidden 7"
    # The answer comes after the screen has changed.
    assert canvas.did == ["hide", "pump"]
    stage.take({"do": "unhide"}, 0)
    for odd in ({}, {"do": "point"}, {"do": "marks", "marks": 4, "seconds": 5}, {"do": "marks"}):
        assert stage.take(odd, 0) is None
    assert drawn_from("circle") is None and drawn_from({"area": [1, 2]}) is None
    assert canvas.up == {}


def test_the_program_reads_lines_and_ends_with_its_input() -> None:
    canvas, answers = FakeCanvas(), BytesIO()
    lines = [json.dumps(_point(10, 10)), "not json", "[]", '{"do":"hide","id":1}']
    serve(canvas, io.BytesIO("\n".join(lines).encode() + b"\n"), answers)
    assert answers.getvalue() == b"ready\nhidden 1\n"
    assert "pointer" in canvas.up


# -- the program that draws ----------------------------------------------------------


def _program(tmp_path: Path, body: str) -> list[str]:
    """A stand-in for the program that draws. It writes what it is sent to a file."""
    file = tmp_path / "overlay.py"
    file.write_text(
        "import json, sys, time\n"
        f"log = open({str(tmp_path / 'log')!r}, 'a')\n"
        "def say(text):\n    print(text, flush=True)\n" + textwrap.dedent(body)
    )
    return [sys.executable, str(file)]


_WORKS = """
say("ready")
for line in sys.stdin:
    log.write(line)
    log.flush()
    message = json.loads(line)
    if message["do"] == "hide":
        say(f"hidden {message['id']}")
"""


def _sent(tmp_path: Path) -> list[str]:
    log = tmp_path / "log"
    if not log.exists():
        return []
    return [json.loads(line)["do"] for line in log.read_text().splitlines()]


async def _until(condition: Callable[[], bool]) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("The condition was not met in time.")


@pytest.fixture
async def ends() -> AsyncIterator[None]:
    """Waits until the programs of a test have ended, which none of them may outlive."""
    yield
    async with asyncio.timeout(5):
        if others := asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait(others)
        # On Windows the pipes of an ended program close a moment later. Left open, they fail
        # whichever later test happens to collect the garbage.
        pipes = [
            each
            for each in gc.get_objects()
            if isinstance(each, asyncio.SubprocessTransport) and not each.is_closing()
        ]
        await _until(lambda: all(each.is_closing() for each in pipes))


@pytest.mark.usefixtures("ends")
async def test_the_program_gets_what_was_sent_before_it_started_and_ends(tmp_path: Path) -> None:
    overlay = OverlayProcess(_program(tmp_path, _WORKS))
    assert overlay.process is None
    overlay.send({"do": "point"})
    assert await overlay.ready() and overlay.process is not None
    async with out_of_the_picture(overlay):
        assert _sent(tmp_path) == ["point", "hide"]
    await _until(lambda: _sent(tmp_path) == ["point", "hide", "unhide"])
    overlay.rest()
    assert overlay.process is None
    # Nothing to take away does not start it, and the next step does.
    overlay.send({"do": "clear"})
    await overlay.away()
    assert overlay.process is None
    overlay.send({"do": "point"})
    assert await overlay.ready()
    overlay.rest()


@pytest.mark.usefixtures("ends")
@pytest.mark.parametrize("body", ["sys.exit(1)", "say('no')\ntime.sleep(30)"])
async def test_a_program_that_does_not_work_is_not_tried_at_each_step(
    tmp_path: Path, body: str
) -> None:
    overlay = OverlayProcess(_program(tmp_path, f"log.write('x')\nlog.flush()\n{body}"))
    assert not await overlay.ready()
    overlay.send({"do": "point"})
    assert not await overlay.ready()
    assert (tmp_path / "log").read_text() == "x"
    async with out_of_the_picture(overlay):
        pass
    missing = OverlayProcess([str(tmp_path / "nothing")])
    assert not await missing.ready()


@pytest.mark.usefixtures("ends")
async def test_a_program_that_does_not_answer_is_ended_before_the_picture(tmp_path: Path) -> None:
    overlay = OverlayProcess(_program(tmp_path, "say('ready')\ntime.sleep(30)"))
    assert await overlay.ready()
    process = overlay._process
    assert process is not None
    async with asyncio.timeout(3), out_of_the_picture(overlay):
        # What it drew could be in the picture as long as it runs.
        assert process.returncode is not None
    overlay.rest()


@pytest.mark.usefixtures("ends")
async def test_a_program_that_starts_during_a_picture_begins_hidden(tmp_path: Path) -> None:
    overlay = OverlayProcess(_program(tmp_path, _WORKS))
    async with out_of_the_picture(overlay):
        overlay.send({"do": "point"})
        assert await overlay.ready()
        async with out_of_the_picture(overlay):
            pass
        await _until(lambda: _sent(tmp_path) == ["hide", "point", "hide"])
    await _until(lambda: _sent(tmp_path) == ["hide", "point", "hide", "unhide"])
    overlay.rest()


@pytest.mark.usefixtures("ends")
async def test_a_picture_that_is_given_up_brings_the_pointer_back(tmp_path: Path) -> None:
    quiet = _WORKS.replace("say(f\"hidden {message['id']}\")", "pass")
    overlay = OverlayProcess(_program(tmp_path, quiet))
    assert await overlay.ready()

    async def picture() -> None:
        async with out_of_the_picture(overlay):
            raise AssertionError("The picture was given up.")

    taking = asyncio.create_task(picture())
    await _until(lambda: _sent(tmp_path) == ["hide"])
    taking.cancel()
    await asyncio.wait({taking})
    assert taking.cancelled()
    await _until(lambda: _sent(tmp_path) == ["hide", "unhide"])
    overlay.rest()


@pytest.mark.usefixtures("ends")
async def test_a_message_from_another_thread_is_sent(tmp_path: Path) -> None:
    overlay = OverlayProcess(_program(tmp_path, _WORKS))
    assert await overlay.ready()
    await asyncio.to_thread(overlay.send, {"do": "clear"})
    await _until(lambda: _sent(tmp_path) == ["clear"])
    await asyncio.to_thread(overlay.rest)
    await _until(lambda: overlay.process is None)


# -- the words and the place -------------------------------------------------------------


class FakeOverlay:
    def __init__(self, works: bool = True) -> None:
        self.works = works
        self.process: int | None = 4711
        self.sent: list[dict[str, object]] = []
        self.did: list[str] = []

    async def ready(self) -> bool:
        return self.works

    def send(self, message: dict[str, object]) -> None:
        self.sent.append(message)

    async def away(self) -> None:
        self.did.append("away")

    def back(self) -> None:
        self.did.append("back")

    def rest(self) -> None:
        self.did.append("rest")


def _show(
    shown: Feedback,
    deed: feedback.Deed,
    *,
    place: Box | None = None,
    name: str | None = None,
    window: str = "w",
    covered: bool = False,
) -> None:
    shown.point(
        window,
        "Ada",
        deed,
        place=place,
        name=name,
        seen=Box(100, 100, 400, 300),
        app="Mail",
        covered=lambda _: covered,
    )


def test_the_pointer_says_what_the_bot_does_and_where() -> None:
    overlay = FakeOverlay()
    now = [0.0]
    shown = Feedback(overlay, lambda: now[0])
    target = ScreenTarget("e4")
    _show(shown, feedback.click(target), place=Box(200, 200, 40, 20), name="Reply")
    assert overlay.sent[-1] == {
        "do": "point",
        "at": [220, 210],
        "text": "Ada: Click Reply",
        "ring": True,
    }
    # A step without a place of its own stays where the bot was.
    _show(shown, feedback.press(["ctrl", "s"]))
    assert overlay.sent[-1] == {
        "do": "point",
        "at": [220, 210],
        "text": "Ada: Press ctrl+s",
        "ring": False,
    }
    now[0] = 60
    _show(shown, feedback.scroll(ScreenDirection.DOWN, target), covered=True)
    assert overlay.sent[-1]["at"] == [300, 160]
    assert overlay.sent[-1]["text"] == "Ada: Scroll down in Mail"


def test_what_a_bot_types_is_never_shown() -> None:
    for deed in (feedback.type_into("e4"), feedback.set_value("e4")):
        overlay = FakeOverlay()
        _show(Feedback(overlay), deed, place=Box(200, 200, 40, 20), name="hunter2")
        assert overlay.sent[-1]["text"] in ("Ada: Type", "Ada: Choose a value")


def test_the_picture_shows_the_step_without_a_program_that_draws() -> None:
    shown = Feedback(None)
    seen = Box(100, 100, 400, 300)
    _show(shown, feedback.READ, place=Box(200, 200, 0, 0))
    made = shown.paint("w", picture(), seen)
    other = shown.paint("another", picture(), seen)
    assert made is not None and _blue(made, (100, 100, 116, 124))
    assert other is not None and not _blue(other, (0, 0, 400, 300))
    shown.clear()
    cleared = shown.paint("w", picture(), seen)
    assert cleared == other


async def test_only_what_is_up_is_taken_off_the_screen() -> None:
    overlay = FakeOverlay()
    now = [0.0]
    shown = Feedback(overlay, lambda: now[0])
    async with shown.away():
        assert overlay.did == []
    shown.mark("w", [Drawn("box", Box(1, 1, 2, 2))], 10)
    async with shown.away():
        assert overlay.did == ["away"]
    assert overlay.did == ["away", "back"]
    assert shown.marked is not None and shown.marked[0] == "w"
    now[0] = 10
    assert shown.marked is None
    shown.rest()
    assert overlay.did[-1] == "rest"
