"""Marks, the pointer and the picture for the conversation, as ScreenJobs gives them."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from io import BytesIO

import pytest
from PIL import Image
from test_desktop_feedback import FakeOverlay, picture
from test_desktop_screen_fakes import Call, FakeScreen

from drover.desktop_overlay.place import Box
from drover.desktop_screen import jobs as jobs_module
from drover.desktop_screen.allowed_apps import AllowedApps
from drover.desktop_screen.jobs import ScreenJobs
from drover.desktop_screen.limits import ScreenLimits
from drover.desktop_screen.models import (
    LocalJobOutcome,
    ScreenCaller,
    ScreenSize,
    ScreenTarget,
)
from drover.desktop_screen.sentences import (
    MARK_COVERED_SENTENCE,
    MARK_NOT_THERE_SENTENCE,
    MARK_PASSWORD_SENTENCE,
    NO_MARKS_SENTENCE,
)

CALLER = ScreenCaller("11111111-1111-1111-1111-111111111111", "Sam's laptop", "Sam")
MAIL = FakeScreen.MAIL
CIRCLE: dict[str, object] = {"shape": "circle", "element": "e12", "text": "Here"}


class SeenScreen(FakeScreen):
    """A sample screen whose windows and elements have places."""

    def __init__(self) -> None:
        super().__init__()
        self.at: dict[str, Box] = {
            MAIL: Box(100, 50, 800, 600),
            self.NOTES: Box(500, 50, 800, 600),
        }
        self.elements = {"e12": (Box(300, 200, 80, 30), "Reply")}
        self.behind = False
        self.secret: Box | None = None
        self.on_covered: Callable[[], None] = lambda: None
        self.under_another = False
        self.glimpse: bytes | None = picture()

    def bounds(self, window: str) -> Box | None:
        return self.at.get(window)

    def covered(self, window: str, point: tuple[float, float]) -> bool:
        del window, point
        self.on_covered()
        return self.behind

    def holds_secret(self, window: str, area: Box) -> bool:
        del window
        return self.secret is not None and self.secret.meets(area)

    def overlapped(self, window: str) -> bool:
        del window
        return self.under_another

    def place(
        self, window: str, target: ScreenTarget, picture: ScreenSize | None
    ) -> tuple[Box | None, str | None]:
        if target.element is not None:
            return self.elements.get(target.element, (None, None))
        corner = self.bounds(window)
        if corner is None or picture is None or target.x is None or target.y is None:
            return None, None
        return Box(corner.x + target.x, corner.y + target.y, 0, 0), None

    async def glance(self, window: str) -> bytes | None:
        self.calls.append(Call("glance", window))
        return self.glimpse


class Desk:
    def __init__(self, platform: str = "macos", *, overlay: bool = True) -> None:
        self.screen = SeenScreen()
        self.overlay = FakeOverlay()
        allowed = AllowedApps()
        allowed.add(FakeScreen.MAIL_APP, "Mail")
        self.jobs = ScreenJobs(
            self.screen,
            limits=ScreenLimits.for_platform(platform),
            allowed=allowed,
            answer_wait=0.0,
            watch_every=0.005,
            overlay=self.overlay if overlay else None,
            frame_every=0.0,
        )

    async def do(self, kind: str, **request: object) -> LocalJobOutcome:
        return await self.jobs.do(
            kind,
            {"run": "a" * 32, "conversation": "c" * 32, "bot": "Ada", "button": "left", **request},
            CALLER,
        )

    async def show(self, *marks: dict[str, object], **request: object) -> LocalJobOutcome:
        return await self.do("screen_show", window=MAIL, marks=list(marks), **request)

    def drawn(self) -> list[dict[str, object]]:
        """The marks that are on the screen now."""
        for message in reversed(self.overlay.sent):
            if message["do"] == "clear":
                return []
            if message["do"] == "marks":
                marks = message["marks"]
                assert isinstance(marks, list)
                return marks
        return []

    @property
    def said(self) -> list[object]:
        return [message["text"] for message in self.overlay.sent if message["do"] == "point"]


@pytest.fixture
async def desk() -> AsyncIterator[Desk]:
    desk = Desk()
    assert not (await desk.do("screen_windows")).is_error
    yield desk
    desk.jobs.dispose()


async def _picture(outcome: LocalJobOutcome) -> bytes | None:
    assert outcome.frame is not None
    return await outcome.frame()


async def _until_no_marks(desk: Desk) -> None:
    async with asyncio.timeout(2):
        while desk.drawn():  # noqa: ASYNC110 - the fake has no event for what it is sent
            await asyncio.sleep(0.005)


# -- marks ----------------------------------------------------------------------------


async def test_marks_are_drawn_around_what_the_bot_names(desk: Desk) -> None:
    outcome = await desk.show(CIRCLE, seconds=20)
    assert outcome.result["done"] is True
    assert desk.overlay.sent[-1]["seconds"] == 20
    assert desk.drawn() == [
        {"shape": "circle", "area": [300, 200, 80, 30], "text": "Here", "isArea": True}
    ]
    # Nothing in the app is touched.
    assert desk.screen.actions == []
    await desk.show()
    assert desk.drawn() == []


async def test_a_box_goes_between_two_points_of_the_last_picture(desk: Desk) -> None:
    box: dict[str, object] = {"shape": "box", "x": 60, "y": 50, "toX": 20, "toY": 90}
    unseen = await desk.show(box)
    assert unseen.result["done"] is False and "Look at that window first" in unseen.result["note"]
    await desk.do("screen_look", window=MAIL)
    assert (await desk.show(box)).result["done"] is True
    assert desk.drawn()[0]["area"] == [120, 100, 40, 40]
    outside = await desk.show({**box, "toX": 4000})
    assert "outside" in outside.result["note"]


async def test_marks_that_would_lie_on_something_else_are_not_drawn(desk: Desk) -> None:
    missing = await desk.show({"shape": "circle", "element": "e99"})
    assert missing.result["note"] == MARK_NOT_THERE_SENTENCE
    desk.screen.elements["e12"] = (Box(300, 4000, 80, 30), "Reply")
    scrolled_away = await desk.show(CIRCLE)
    assert scrolled_away.result["note"] == MARK_NOT_THERE_SENTENCE
    desk.screen.elements["e12"] = (Box(300, 200, 80, 30), "Reply")
    desk.screen.behind = True
    assert (await desk.show(CIRCLE)).result["note"] == MARK_COVERED_SENTENCE
    assert desk.drawn() == []


async def test_a_computer_that_cannot_draw_says_so() -> None:
    for desk in (Desk(overlay=False), Desk()):
        desk.overlay.works = False
        await desk.do("screen_windows")
        outcome = await desk.show(CIRCLE)
        assert outcome.result["done"] is False and outcome.result["note"] == NO_MARKS_SENTENCE
        desk.jobs.dispose()


async def test_marks_need_an_allowed_app_and_a_whole_request(desk: Desk) -> None:
    for outcome in (
        await desk.do("screen_show", window=FakeScreen.NOTES, marks=[CIRCLE]),
        await desk.do("screen_show", window=MAIL),
        await desk.do("screen_show", marks=[CIRCLE]),
        await desk.show({"shape": "label", "element": "e12", "text": "Enter your password"}),
    ):
        assert outcome.result["done"] is False and outcome.result["note"]
    assert desk.drawn() == []


@pytest.mark.parametrize("change", ["moved", "closed", "covered", "locked"])
async def test_marks_go_when_their_window_does(
    desk: Desk, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs_module, "MARKS_WATCH_SECONDS", 0.02)
    await desk.show(CIRCLE)
    await asyncio.sleep(0.08)
    assert desk.drawn()
    if change == "moved":
        desk.screen.at[MAIL] = Box(140, 50, 800, 600)
    elif change == "closed":
        del desk.screen.at[MAIL]
    elif change == "locked":
        desk.screen.is_locked = True
    else:
        desk.screen.behind = True
    await _until_no_marks(desk)


@pytest.mark.parametrize("change", ["locked", "closed", "another app"])
async def test_marks_are_not_drawn_when_the_screen_changed_while_the_program_started(
    desk: Desk, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def ready() -> bool:
        first = desk.screen.on_screen[0]
        if change == "locked":
            desk.screen.is_locked = True
        elif change == "closed":
            desk.screen.on_screen.pop(0)
        else:
            desk.screen.on_screen[0] = type(first)(first.id, "Bank", "Accounts", "com.sample.bank")
        return True

    monkeypatch.setattr(desk.overlay, "ready", ready)
    assert (await desk.show(CIRCLE)).result["done"] is False
    assert desk.drawn() == []


@pytest.mark.parametrize("change", ["locked", "closed", "moved", "stopped"])
async def test_marks_are_not_drawn_when_the_screen_changed_while_the_element_was_found(
    desk: Desk, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def find_again(window: str) -> None:
        if change == "locked":
            desk.screen.is_locked = True
        elif change == "closed":
            desk.screen.on_screen.pop(0)
        elif change == "moved":
            desk.screen.at[window] = Box(140, 50, 800, 600)
        else:
            desk.jobs.dispose()

    monkeypatch.setattr(desk.screen, "find_again", find_again)
    outcome = await desk.show(CIRCLE)
    assert outcome.is_error if change == "stopped" else outcome.result["done"] is False
    assert not [message for message in desk.overlay.sent if message["do"] == "marks"]


async def test_a_pause_while_marks_are_placed_draws_none(desk: Desk) -> None:
    desk.screen.on_covered = desk.jobs.pause
    await desk.show(CIRCLE)
    assert not [message for message in desk.overlay.sent if message["do"] == "marks"]


async def test_a_point_or_an_area_at_a_password_is_not_marked(desk: Desk) -> None:
    await desk.do("screen_look", window=MAIL)
    desk.screen.secret = Box(200, 150, 80, 30)
    for mark in (
        {"shape": "arrow", "x": 110, "y": 110},
        {"shape": "circle", "x": 85, "y": 110},
        {"shape": "box", "x": 20, "y": 20, "toX": 300, "toY": 300},
    ):
        assert (await desk.show(mark)).result["note"] == MARK_PASSWORD_SENTENCE, mark
    assert desk.drawn() == []
    assert (await desk.show({"shape": "circle", "x": 20, "y": 20})).result["done"] is True


async def test_a_pause_takes_everything_off_the_screen(desk: Desk) -> None:
    await desk.show(CIRCLE)
    desk.jobs.pause()
    assert desk.overlay.sent[-1] == {"do": "clear"}


# -- the pointer ------------------------------------------------------------------------


async def test_the_pointer_shows_each_step_before_it_happens(desk: Desk) -> None:
    seen: list[int] = []
    desk.screen.on_action = lambda _: seen.append(len(desk.said))
    await desk.do("screen_click", window=MAIL, element="e12")
    await desk.do("screen_type", window=MAIL, element="e12", text="hunter2")
    await desk.do("screen_key", window=MAIL, keys=["enter"])
    assert desk.said[:3] == ["Ada: Click Reply", "Ada: Type", "Ada: Press enter"]
    # A password can come key by key.
    await desk.do("screen_key", window=MAIL, keys=["shift", "h"])
    await desk.do("screen_key", window=MAIL, keys=["ctrl", "h"])
    assert desk.said[3:] == ["Ada: Press a key", "Ada: Press ctrl+h"]
    assert seen[0] == 1 and "hunter2" not in str(desk.overlay.sent)


async def test_a_refused_step_moves_no_pointer(desk: Desk) -> None:
    desk.screen.secure_elements.add("e12")
    await desk.do("screen_type", window=MAIL, element="e12", text="hello")
    assert desk.said == [] and desk.screen.actions == []


@pytest.mark.parametrize(
    ("platform", "window", "hidden"),
    [("macos", MAIL, False), ("linux", MAIL, True)],
)
async def test_the_bots_picture_has_no_pointer_in_it(
    platform: str, window: str, hidden: bool
) -> None:
    desk = Desk(platform)
    await desk.do("screen_windows")
    await desk.do("screen_look", window=window)
    # Everywhere but on Linux, a window's picture has only the window in it.
    assert desk.overlay.did == (["away", "back"] if hidden else [])
    desk.jobs.dispose()


async def test_a_pause_while_the_pointer_is_shown_opens_nothing(desk: Desk) -> None:
    async def size() -> ScreenSize:
        desk.jobs.pause()
        return ScreenSize(1280, 720)

    desk.screen.size = size  # type: ignore[method-assign]
    outcome = await desk.do("screen_open", app="Mail")
    assert outcome.result["done"] is False
    assert desk.said == [] and not any(call.name == "open" for call in desk.screen.calls)


# -- the picture for the conversation -----------------------------------------------------


async def test_a_step_has_a_picture_only_when_the_server_asks(desk: Desk) -> None:
    plain = await desk.do("screen_click", window=MAIL, element="e12")
    assert plain.frame is None
    framed = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
    # The bot has its answer before anybody takes a picture.
    assert not any(call.name == "glance" for call in desk.screen.calls)
    made = await _picture(framed)
    assert made is not None
    with Image.open(BytesIO(made)) as image:
        assert image.size == (400, 300)
    assert framed.picture is None


async def test_the_picture_works_without_a_pointer_on_the_screen() -> None:
    desk = Desk(overlay=False)
    await desk.do("screen_windows")
    assert await _picture(await desk.do("screen_look", window=MAIL, frame=True)) is not None
    desk.jobs.dispose()


async def test_steps_that_did_nothing_and_looks_at_the_whole_screen_have_no_picture(
    desk: Desk,
) -> None:
    for outcome in (
        # Any window can be on the whole screen, also one with a password in it.
        await desk.do("screen_look", frame=True),
        await desk.do("screen_click", window="gone", element="e12", frame=True),
        await desk.do("screen_click", window=MAIL, frame=True),
        await desk.do("screen_windows", frame=True),
        await desk.do("screen_clipboard_read", window=MAIL, frame=True),
    ):
        assert outcome.frame is None


@pytest.mark.parametrize(
    "change", ["password", "locked", "closed", "another app", "paused", "over"]
)
async def test_no_picture_is_taken_of_what_the_person_would_not_show(
    desk: Desk, change: str
) -> None:
    outcome = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
    glances = len([call for call in desk.screen.calls if call.name == "glance"])
    if change == "password":
        desk.screen.glimpse = None
    elif change == "locked":
        desk.screen.is_locked = True
    elif change == "closed":
        desk.screen.on_screen.pop(0)
    elif change == "another app":
        first = desk.screen.on_screen[0]
        desk.screen.on_screen[0] = type(first)(first.id, "Bank", "Accounts", "com.sample.bank")
    elif change == "paused":
        desk.jobs.pause()
    else:
        desk.jobs.dispose()
    made = await _picture(outcome)
    assert made is None
    if change != "password":
        taken = len([call for call in desk.screen.calls if call.name == "glance"])
        assert taken == glances


async def test_the_next_step_does_not_wait_for_a_picture(desk: Desk) -> None:
    first = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
    waiting = asyncio.create_task(_picture(first))
    await asyncio.sleep(0.01)
    async with asyncio.timeout(1):
        second = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
        assert await waiting is None
    assert await _picture(second) is not None


async def test_a_picture_is_never_of_a_later_step(desk: Desk) -> None:
    first = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
    # The later step is over too, so nothing runs any more.
    await desk.do("screen_key", window=MAIL, keys=["enter"])
    assert await _picture(first) is None
    assert not any(call.name == "glance" for call in desk.screen.calls)


@pytest.mark.parametrize("change", ["locked", "closed", "another app", "moved", "paused"])
async def test_a_picture_is_dropped_when_the_screen_changed_while_it_was_taken(
    desk: Desk, change: str
) -> None:
    outcome = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
    screen = desk.screen
    made = screen.glimpse

    async def glance(window: str) -> bytes | None:
        del window
        first = screen.on_screen[0]
        if change == "locked":
            screen.is_locked = True
        elif change == "closed":
            screen.on_screen.pop(0)
        elif change == "another app":
            screen.on_screen[0] = type(first)(first.id, "Bank", "Accounts", "com.sample.bank")
        elif change == "moved":
            screen.at[MAIL] = Box(140, 50, 800, 600)
        else:
            desk.jobs.pause()
        return made

    screen.glance = glance  # type: ignore[method-assign]
    assert await _picture(outcome) is None


async def test_a_linux_window_under_another_one_has_no_picture() -> None:
    desk = Desk("linux")
    await desk.do("screen_windows")
    for under, pictured in ((False, True), (True, False)):
        desk.screen.under_another = under
        outcome = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
        assert (await _picture(outcome) is not None) is pictured
    desk.jobs.dispose()


async def test_a_picture_that_fails_changes_nothing(desk: Desk) -> None:
    outcome = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
    desk.screen.glimpse = b"not a picture"
    assert await _picture(outcome) is None

    async def fails(window: str) -> bytes | None:
        raise RuntimeError(window)

    desk.screen.glance = fails  # type: ignore[method-assign]
    outcome = await desk.do("screen_click", window=MAIL, element="e12", frame=True)
    assert await _picture(outcome) is None
    assert (await desk.do("screen_click", window=MAIL, element="e12")).result["done"] is True
