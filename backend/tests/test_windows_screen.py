"""What a bot can do on Windows beyond a click: menus, choices, drags and held keys.

The driver is the scripted stand-in of test_desktop_screen_driver. client/windows/tools/screen does
the same with the real one on a real desktop.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_desktop_screen_driver import WINDOW, FakeDriver
from test_desktop_screen_fakes import png_header

from drover.desktop_screen import driver_screen
from drover.desktop_screen import sentences as msg
from drover.desktop_screen.driver_process import DriverAnswer
from drover.desktop_screen.driver_screen import (
    CLICK_TOOL,
    DRAG_TOOL,
    FIELD_CHECK_SESSION,
    KEY_TOOL,
    LIST_WINDOWS_TOOL,
    LONG_READ,
    VALUE_TOOL,
    WHOLE_READ,
    WINDOW_STATE_TOOL,
    CuaDriverScreen,
    ScreenSystem,
)
from drover.desktop_screen.errors import ConnectorRefusedError, DriverFailedError, NotAmongError
from drover.desktop_screen.models import (
    ScreenAct,
    ScreenButton,
    ScreenField,
    ScreenStroke,
    ScreenTarget,
    ScreenTouchPoint,
)
from drover.desktop_screen.windows_host import screen_system


def _element(
    index: int, role: str, label: str, x: int = 0, y: int = 0, **more: Any
) -> dict[str, Any]:
    return {
        "element_index": index,
        "role": role,
        "label": label,
        "parent_index": 0,
        # The screen is not where a drag goes by, the picture is.
        "frame": {"x": x + 1000, "y": y + 1000, "w": 100, "h": 20},
        "screenshot_frame": {"x": x, "y": y, "w": 100, "h": 20},
        **more,
    }


FILE = _element(1, "ListItem", "a.txt", 20, 100)
FOLDER = _element(2, "ListItem", "Folder", 20, 200)
COLOR = _element(3, "ComboBox", "Color", 200, 20)
SIZE = _element(4, "ComboBox", "Size", 200, 50)
SIZE_FIELD = _element(5, "Edit", "Size", 200, 50, parent_index=4)
PAGE_LIST = _element(6, "ComboBox", "Country", 200, 80, in_web_content=True)
LEVEL = _element(7, "Slider", "Level", 200, 110)
BELOW = _element(8, "ListItem", "z.txt", 20, 900)
ELEMENTS = [FILE, FOLDER, COLOR, SIZE, SIZE_FIELD, PAGE_LIST, LEVEL, BELOW]


class Windows:
    def __init__(self, tmp_path: Path) -> None:
        self.driver = FakeDriver(tmp_path)
        self.shows(ELEMENTS)
        for tool in (CLICK_TOOL, DRAG_TOOL, KEY_TOOL, VALUE_TOOL):
            self.driver.answers(tool, {"effect": "unverifiable"})
        self.front(77)

    def shows(self, elements: list[dict[str, Any]]) -> None:
        state: dict[str, object] = {
            "snapshot_id": "s0000000a",
            "elements": elements,
            "tree_markdown": '- [1] ListItem "a.txt"\n',
        }
        self.driver.answers(WINDOW_STATE_TOOL, state, png_header(800, 600))

    def front(self, window: int) -> None:
        windows = [
            {"pid": 4242, "window_id": 77, "app_name": "Sample", "z_index": 1 + (window == 77)},
            {"pid": 5, "window_id": 6, "app_name": "Other", "z_index": 1 + (window == 6)},
        ]
        self.driver.answers(LIST_WINDOWS_TOOL, {"windows": windows})

    def sent(self, tool: str) -> list[dict[str, Any]]:
        return [arguments for name, arguments in self.driver.calls() if name == tool]


@pytest.fixture
async def windows(tmp_path: Path) -> AsyncIterator[tuple[Windows, CuaDriverScreen]]:
    made = Windows(tmp_path)
    screen = await made.driver.start(
        ScreenSystem(
            app_of=lambda pid: "sample.exe",
            locked=lambda: False,
            elevated=lambda pid: False,
            is_windows=True,
        )
    )
    try:
        yield made, screen
    finally:
        await screen.aclose()


def _drag(start: ScreenTarget, end: ScreenTarget) -> list[ScreenStroke]:
    return [ScreenStroke((ScreenTouchPoint(start), ScreenTouchPoint(end)), 500)]


async def test_the_windows_host_says_that_it_is_one() -> None:
    assert screen_system().is_windows


async def test_a_long_window_is_read_as_far_as_on_a_mac(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    await screen.read_tree(WINDOW)
    asked = made.sent(WINDOW_STATE_TOOL)[-1]
    assert {name: asked[name] for name in LONG_READ} == LONG_READ
    await screen.read_whole_tree(WINDOW)
    asked = made.sent(WINDOW_STATE_TOOL)[-1]
    assert {name: asked[name] for name in WHOLE_READ} == WHOLE_READ


async def test_held_keys_need_the_window_in_front(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    await screen.read_tree(WINDOW)
    keys = ["ctrl", "shift"]
    came = await screen.click_holding(WINDOW, ScreenTarget("2"), keys, False)
    assert came is ScreenAct.NOT_IN_BACKGROUND and not made.sent(CLICK_TOOL)
    came = await screen.click_holding(WINDOW, ScreenTarget("2"), keys, True)
    assert came is ScreenAct.DONE
    (sent,) = made.sent(CLICK_TOOL)
    assert sent["modifier"] == keys and sent["delivery_mode"] == "foreground"
    assert str(sent["element_token"]).endswith(":2") and "x" not in sent


async def test_the_windows_key_is_never_held(windows: tuple[Windows, CuaDriverScreen]) -> None:
    made, screen = windows
    await screen.read_tree(WINDOW)
    with pytest.raises(ConnectorRefusedError) as refused:
        await screen.click_holding(WINDOW, ScreenTarget("2"), ["ctrl", "super"], True)
    assert str(refused.value) == msg.WINDOWS_HELD_KEYS_SENTENCE and not made.sent(CLICK_TOOL)


async def test_a_drag_goes_from_element_to_element_in_one_picture(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    await screen.capture(WINDOW)
    came = await screen.touch(WINDOW, _drag(ScreenTarget("1"), ScreenTarget("2")), False)
    assert came is ScreenAct.DONE
    (sent,) = made.sent(DRAG_TOOL)
    assert [sent[name] for name in ("from_x", "from_y", "to_x", "to_y")] == [70, 110, 70, 210]
    assert sent["duration_ms"] == 500 and sent["delivery_mode"] == "background"
    read = made.sent(WINDOW_STATE_TOOL)[-1]
    # The numbers that the bot saw stay good, because this read has a session of its own.
    assert read["session"] == sent["session"] == FIELD_CHECK_SESSION
    assert read["include_screenshot"] is True
    assert {name: read[name] for name in LONG_READ} == LONG_READ


async def test_a_drag_between_points_goes_by_the_same_places(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    await screen.capture(WINDOW)
    ends = _drag(ScreenTarget(None, 10, 20), ScreenTarget(None, 30, 40))
    assert await screen.touch(WINDOW, ends, True) is ScreenAct.DONE
    (sent,) = made.sent(DRAG_TOOL)
    assert [sent[name] for name in ("from_x", "from_y", "to_x", "to_y")] == [10, 20, 30, 40]
    read = made.sent(WINDOW_STATE_TOOL)[-1]
    assert read["session"] == sent["session"] == FIELD_CHECK_SESSION


@pytest.mark.parametrize(
    ("now", "sentence"),
    [
        # A new file took the number of the one that the bot saw.
        ([{**FILE, "label": "b.txt"}, FOLDER], msg.STALE_ELEMENT_SENTENCE),
        ([{**FILE, "role": "Button"}, FOLDER], msg.STALE_ELEMENT_SENTENCE),
        ([FOLDER], msg.STALE_ELEMENT_SENTENCE),
        ([{**FILE, "screenshot_frame": BELOW["screenshot_frame"]}, FOLDER], msg.NOT_THERE_SENTENCE),
        ([{**FILE, "screenshot_frame": None}, FOLDER], msg.NOT_THERE_SENTENCE),
    ],
)
async def test_an_element_that_is_not_what_the_bot_saw_is_not_dragged(
    windows: tuple[Windows, CuaDriverScreen], now: list[dict[str, Any]], sentence: str
) -> None:
    made, screen = windows
    await screen.capture(WINDOW)
    made.shows(now)
    with pytest.raises(ConnectorRefusedError) as refused:
        await screen.touch(WINDOW, _drag(ScreenTarget("1"), ScreenTarget("2")), False)
    assert str(refused.value) == sentence and not made.sent(DRAG_TOOL)


async def test_nothing_is_dropped_in_a_password_field(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    made.shows([FILE, {**SIZE_FIELD, "is_password": True}])
    await screen.capture(WINDOW)
    with pytest.raises(ConnectorRefusedError) as refused:
        await screen.touch(WINDOW, _drag(ScreenTarget("1"), ScreenTarget("5")), True)
    assert str(refused.value) == msg.SECURE_FIELD_SENTENCE and not made.sent(DRAG_TOOL)


@pytest.mark.parametrize("end", [ScreenTarget("5"), ScreenTarget(None, 250, 60)])
async def test_nothing_is_dropped_in_a_field_that_became_one_for_a_password(
    windows: tuple[Windows, CuaDriverScreen], end: ScreenTarget
) -> None:
    made, screen = windows
    made.shows([FILE, SIZE_FIELD])
    await screen.capture(WINDOW)
    made.shows([FILE, {**SIZE_FIELD, "is_password": True}])
    with pytest.raises(ConnectorRefusedError) as refused:
        await screen.touch(WINDOW, _drag(ScreenTarget("1"), end), True)
    assert str(refused.value) == msg.SECURE_FIELD_SENTENCE and not made.sent(DRAG_TOOL)


@pytest.mark.parametrize("secret", [False, True])
@pytest.mark.parametrize("end", [ScreenTarget("2"), ScreenTarget(None, 70, 210)])
async def test_what_a_cut_read_left_out_is_looked_for_before_a_drop(
    windows: tuple[Windows, CuaDriverScreen],
    monkeypatch: pytest.MonkeyPatch,
    end: ScreenTarget,
    secret: bool,
) -> None:
    made, screen = windows
    await screen.capture(WINDOW)
    cut = {"snapshot_id": "s1", "elements": [FILE, FOLDER], "truncated": True}
    field = _element(9, "Edit", "Code", 20, 200, is_password=secret)
    whole = {"snapshot_id": "s2", "elements": [FILE, FOLDER, field]}
    ask = screen._call

    async def call(tool: str, arguments: dict[str, object], limit: float) -> DriverAnswer:
        if tool != WINDOW_STATE_TOOL:
            return await ask(tool, arguments, limit)
        long = arguments["max_elements"] == WHOLE_READ["max_elements"]
        return DriverAnswer(False, whole if long else cut, (), png_header(800, 600))

    monkeypatch.setattr(screen, "_call", call)
    ends = _drag(ScreenTarget("1"), end)
    if secret:
        with pytest.raises(ConnectorRefusedError) as refused:
            await screen.touch(WINDOW, ends, True)
        assert str(refused.value) == msg.SECURE_FIELD_SENTENCE and not made.sent(DRAG_TOOL)
    else:
        assert await screen.touch(WINDOW, ends, True) is ScreenAct.DONE


async def test_keys_and_text_without_an_element_go_to_a_long_window(
    windows: tuple[Windows, CuaDriverScreen], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, screen = windows
    rows = [_element(index, "ListItem", f"{index}.txt") for index in range(1, 1_201)]
    ask = screen._call

    async def call(tool: str, arguments: dict[str, object], limit: float) -> DriverAnswer:
        if tool != WINDOW_STATE_TOOL:
            return await ask(tool, arguments, limit)
        most = arguments.get("max_elements", 250)
        assert isinstance(most, int)
        shown = {"snapshot_id": "s1", "elements": rows[:most], "truncated": most < len(rows)}
        return DriverAnswer(False, shown, (), png_header(800, 600))

    monkeypatch.setattr(screen, "_call", call)
    assert await screen.field(WINDOW, None) is ScreenField.OPEN
    await screen.read_tree(WINDOW)
    assert await screen.field(WINDOW, None) is ScreenField.OPEN
    # A password field far down in the window still counts.
    rows.append(_element(1_201, "Edit", "Code", is_password=True))
    assert await screen.field(WINDOW, None) is ScreenField.MAY_BE_SECURE


async def test_a_place_in_a_window_that_was_cut_is_read_as_a_whole(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    ends = _drag(ScreenTarget(None, 10, 20), ScreenTarget(None, 250, 60))
    await screen.capture(WINDOW)
    cut = {"snapshot_id": "s0000000a", "elements": [FILE], "truncated": True}
    made.driver.answers(WINDOW_STATE_TOOL, cut, png_header(800, 600))
    with pytest.raises(ConnectorRefusedError) as refused:
        await screen.touch(WINDOW, ends, True)
    assert str(refused.value) == msg.UNKNOWN_FIELD_SENTENCE and not made.sent(DRAG_TOOL)
    asked = made.sent(WINDOW_STATE_TOOL)[-1]
    assert {name: asked[name] for name in WHOLE_READ} == WHOLE_READ


ROWS = ["select", "invoke"]


@pytest.mark.parametrize("target", [ScreenTarget("1"), ScreenTarget(None, 70, 110)])
async def test_a_click_behind_other_windows_chooses_a_row_and_does_not_open_it(
    windows: tuple[Windows, CuaDriverScreen], target: ScreenTarget
) -> None:
    made, screen = windows
    # The name in a row is a part of its own, but not one that can be pressed.
    name = _element(9, "Edit", "Name", 20, 100, parent_index=1, actions=["set_value"])
    name["screenshot_frame"]["w"] = 60
    made.shows([{**FILE, "actions": ROWS}, name, COLOR])
    await screen.capture(WINDOW)
    came = await screen.click(WINDOW, target, ScreenButton.LEFT, False, False)
    assert came is ScreenAct.DONE and not made.sent(CLICK_TOOL)
    (sent,) = made.sent(DRAG_TOOL)
    assert [sent[name] for name in ("from_x", "from_y", "to_x", "to_y")] == [70, 110, 70, 110]
    assert sent["duration_ms"] == 0 and sent["delivery_mode"] == "background"


@pytest.mark.parametrize(
    ("elements", "target", "button", "twice", "foreground"),
    [
        # A person's own click, and one that is meant to open.
        ([{**FILE, "actions": ROWS}], ScreenTarget("1"), ScreenButton.LEFT, False, True),
        ([{**FILE, "actions": ROWS}], ScreenTarget("1"), ScreenButton.LEFT, True, False),
        ([{**FILE, "actions": ROWS}], ScreenTarget("1"), ScreenButton.RIGHT, False, False),
        # Not a row that opens, and not a row.
        ([{**FILE, "actions": ["select"]}], ScreenTarget("1"), ScreenButton.LEFT, False, False),
        (
            [{**FILE, "actions": ROWS, "in_web_content": True}],
            ScreenTarget("1"),
            ScreenButton.LEFT,
            False,
            False,
        ),
        (
            [{**FILE, "actions": ROWS}, COLOR],
            ScreenTarget(None, 210, 30),
            ScreenButton.LEFT,
            False,
            False,
        ),
        # A button in the row.
        (
            [
                {**FILE, "actions": ROWS},
                {
                    **_element(9, "Button", "Delete", parent_index=1, actions=["invoke"]),
                    "screenshot_frame": {"x": 60, "y": 102, "w": 20, "h": 16},
                },
            ],
            ScreenTarget(None, 70, 110),
            ScreenButton.LEFT,
            False,
            False,
        ),
    ],
)
async def test_other_clicks_stay_the_drivers_own(
    windows: tuple[Windows, CuaDriverScreen],
    elements: list[dict[str, Any]],
    target: ScreenTarget,
    button: ScreenButton,
    twice: bool,
    foreground: bool,
) -> None:
    made, screen = windows
    made.shows(elements)
    await screen.capture(WINDOW)
    came = await screen.click(WINDOW, target, button, twice, foreground)
    assert came is ScreenAct.DONE
    assert len(made.sent(CLICK_TOOL)) == 1 and not made.sent(DRAG_TOOL)


async def test_a_row_out_of_view_is_not_clicked(windows: tuple[Windows, CuaDriverScreen]) -> None:
    made, screen = windows
    made.shows([{**FILE, "actions": ROWS, "frame": None, "screenshot_frame": None}])
    await screen.capture(WINDOW)
    with pytest.raises(ConnectorRefusedError) as refused:
        await screen.click(WINDOW, ScreenTarget("1"), ScreenButton.LEFT, False, False)
    assert str(refused.value) == msg.NOT_THERE_SENTENCE and not made.sent(DRAG_TOOL)


async def test_a_row_whose_middle_is_not_its_own_is_not_clicked(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    row = {**FILE, "actions": ROWS}
    button = _element(9, "Button", "Delete", 60, 102, parent_index=1, actions=["invoke"])
    button["screenshot_frame"] = {"x": 60, "y": 102, "w": 20, "h": 16}
    # The list ends above the middle of the row.
    short = _element(9, "List", "Files", 0, 0)
    short["screenshot_frame"]["h"] = 105
    box = {**button, "role": "CheckBox", "actions": ["toggle"]}
    for shown in ([row, button], [row, box], [{**row, "parent_index": 9}, short]):
        made.shows(shown)
        await screen.capture(WINDOW)
        with pytest.raises(ConnectorRefusedError) as refused:
            await screen.click(WINDOW, ScreenTarget("1"), ScreenButton.LEFT, False, False)
        assert str(refused.value) == msg.NOT_THERE_SENTENCE
    assert not made.sent(DRAG_TOOL) and not made.sent(CLICK_TOOL)


@pytest.mark.parametrize("target", [ScreenTarget("1"), ScreenTarget(None, 70, 110)])
async def test_a_row_with_cells_or_in_an_open_list_is_clicked(
    windows: tuple[Windows, CuaDriverScreen], target: ScreenTarget
) -> None:
    made, screen = windows
    row = {**FILE, "actions": ROWS, "parent_index": 9}
    cell = _element(4, "Custom", "a", 50, 100, parent_index=1, actions=["invoke"])
    cell["screenshot_frame"]["w"] = 40
    # An open list hangs below the field that it belongs to.
    listed = _element(9, "List", "Files", 0, 90, parent_index=10)
    listed["screenshot_frame"].update(w=300, h=300)
    made.shows([row, cell, listed, _element(10, "ComboBox", "Files", 0, 60)])
    await screen.capture(WINDOW)
    came = await screen.click(WINDOW, target, ScreenButton.LEFT, False, False)
    assert came is ScreenAct.DONE
    assert len(made.sent(DRAG_TOOL)) == 1 and not made.sent(CLICK_TOOL)


async def test_a_row_of_a_tree_is_not_inside_the_row_it_belongs_to(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    above = _element(1, "TreeItem", "Folder", 20, 100, actions=ROWS)
    below = _element(2, "TreeItem", "a.txt", 20, 120, parent_index=1, actions=ROWS)
    made.shows([above, below])
    await screen.capture(WINDOW)
    came = await screen.click(WINDOW, ScreenTarget("2"), ScreenButton.LEFT, False, False)
    assert came is ScreenAct.DONE and len(made.sent(DRAG_TOOL)) == 1


def _item(name: str, y: int, *more: str, **other: Any) -> dict[str, Any]:
    # Windows lists an open menu beside its item, not below it.
    more_of_it = {"parent_index": None, "actions": ["invoke", *more], **other}
    return _element(0, "MenuItem", name, 0, y, **more_of_it)


SAVE = _item("Save Copy", 40)
OFF = _item("Undo", 60, enabled=False)
SHARE = _item("Share", 80, "expand")
FILE_MENU = _item("File", 20, "expand")
EDIT_MENU = _item("Edit", 21, "expand")
PAGE_MENU = _item("File", 22, "expand", in_web_content=True)


class Menus:
    """A window whose menus open and close as the driver is asked to."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, screen: CuaDriverScreen) -> None:
        self.below = {
            "File": [_item("Export\u2026\tCtrl+E", 30), SAVE, OFF, SHARE],
            "Share": [_item("Copy Link", 81)],
            "Edit": [],
        }
        # What is in the window beside the menus, and what else the driver says of it.
        self.others: list[dict[str, Any]] = []
        self.says: dict[str, Any] = {}
        self.fails_at_read = 0
        self.waits_at_read = 0
        self.waiting = asyncio.Event()
        # Presses of this item wait, and then happen all the same.
        self.slow = ""
        self.go_on = asyncio.Event()
        # The driver answers that it did not press this one.
        self.refuses = ""
        # Windows' own menu bar keeps the keyboard until one more Escape.
        self.bar_is_active = False
        screen._system = replace(screen._system, in_menu=lambda window: self.bar_is_active)
        self.open: list[str] = []
        self.did: list[tuple[str, str]] = []
        self.reads = 0
        self.delay_items = 0
        self.nested = False
        self.draws_with_windows = True
        self._driver = screen._call
        monkeypatch.setattr(screen, "_call", self._call)

    def shown(self) -> list[dict[str, Any]]:
        bar = [EDIT_MENU, PAGE_MENU, FILE_MENU]
        opened = (
            []
            if self.delay_items > 0
            else [item for name in reversed(self.open) for item in self.below[name]]
        )
        rows = [{**row, "element_index": index} for index, row in enumerate([*opened, *bar])]
        if self.nested:
            number = {row["label"]: row["element_index"] for row in rows}
            for name in self.below:
                for row in rows:
                    if row["label"] in [item["label"] for item in self.below[name]]:
                        row["parent_index"] = number[name]
        return rows

    async def _call(self, tool: str, arguments: dict[str, object], limit: float) -> DriverAnswer:
        if tool == LIST_WINDOWS_TOOL:
            return await self._driver(tool, arguments, limit)
        data: dict[str, Any] = {"effect": "unverifiable"}
        if tool == WINDOW_STATE_TOOL:
            self.reads += 1
            if self.open and self.delay_items > 0:
                self.delay_items -= 1
            if self.reads == self.waits_at_read:
                self.waiting.set()
                await asyncio.Event().wait()
            if self.reads == self.fails_at_read:
                return DriverAnswer(True, None, (), None)
            shown = [*self.shown(), *self.others]
            data = {"snapshot_id": f"s{self.reads}", "elements": shown, **self.says}
        elif tool == KEY_TOOL:
            self.did.append((str(arguments["key"]), self.open.pop() if self.open else "the bar"))
            if self.did[-1][1] == "the bar":
                self.bar_is_active = False
        else:
            snapshot, _, number = str(arguments["element_token"]).partition(":")
            assert tool == CLICK_TOOL and snapshot == f"s{self.reads}"
            name = self.shown()[int(number)]["label"]
            if name == self.slow:
                self.waiting.set()
                await self.go_on.wait()
            if name == self.refuses:
                return DriverAnswer(False, {"effect": "refused"}, (), None)
            self.did.append((str(arguments["delivery_mode"]), name))
            if arguments.get("action") == "expand":
                self.open.append(name)
                self.bar_is_active = self.draws_with_windows
        return DriverAnswer(False, data, (), None)


@pytest.fixture
def menus(windows: tuple[Windows, CuaDriverScreen], monkeypatch: pytest.MonkeyPatch) -> Menus:
    monkeypatch.setattr(driver_screen, "MENU_READ_SECONDS", 0)
    return Menus(monkeypatch, windows[1])


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize(
    "path", [["File", "Save Copy"], ["File", "Export\u2026"], ["File", "Share", "Copy Link"]]
)
async def test_a_menu_opens_step_by_step(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus, path: list[str], nested: bool
) -> None:
    menus.nested = nested
    assert await windows[1].choose_menu(WINDOW, path, False) is ScreenAct.DONE
    assert [name.partition("\t")[0] for _, name in menus.did] == path
    assert {delivery for delivery, _ in menus.did} == {"background"}


async def test_a_slow_opening_menu_waits_beyond_six_reads(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    menus.delay_items = 8
    assert await windows[1].choose_menu(WINDOW, ["File", "Save Copy"], False) is ScreenAct.DONE
    assert menus.did == [("background", "File"), ("background", "Save Copy")]


async def test_a_menu_never_brings_a_window_forward_unasked(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    made, screen = windows
    made.front(6)
    path = ["File", "Save Copy"]
    assert await screen.choose_menu(WINDOW, path, False) is ScreenAct.NOT_IN_BACKGROUND
    assert not menus.did
    assert await screen.choose_menu(WINDOW, path, True) is ScreenAct.DONE
    # The first menu brings the window forward, and a click would close it again.
    assert menus.did == [("foreground", "File"), ("background", "Save Copy")]


async def test_a_menu_item_that_is_not_there_answers_with_those_that_are(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    with pytest.raises(NotAmongError) as refused:
        await windows[1].choose_menu(WINDOW, ["File", "Share", "Nothing"], False)
    assert str(refused.value) == msg.NO_MENU_ITEM_SENTENCE
    assert refused.value.names == ["Copy Link"]
    # What was opened on the way is closed again.
    assert menus.did[-3:] == [("escape", "Share"), ("escape", "File"), ("escape", "the bar")]
    did = len(menus.did)
    with pytest.raises(NotAmongError) as refused:
        await windows[1].choose_menu(WINDOW, ["View"], False)
    assert refused.value.names == ["Edit", "File"] and len(menus.did) == did


async def test_a_menu_item_that_cannot_be_used_says_so(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    menus.below["File"] = [SAVE, {**SAVE, "frame": None}, OFF]
    # One that is off, two with one name, and a menu that shows nothing.
    for path in (["File", "Undo"], ["File", "Save Copy"], ["Edit", "Undo"]):
        with pytest.raises(ConnectorRefusedError) as refused:
            await windows[1].choose_menu(WINDOW, path, False)
        assert str(refused.value) == msg.NO_WINDOWS_MENU_ITEM_SENTENCE
        assert not menus.open and not menus.bar_is_active


@pytest.mark.parametrize(
    ("path", "sentence", "pressed"),
    [
        (["File", "Save Copy", "Copy Link"], msg.OPENS_NO_MENU_SENTENCE, ["File"]),
        (["File", "Share"], msg.OPENS_A_MENU_SENTENCE, ["File"]),
        (["File"], msg.OPENS_A_MENU_SENTENCE, []),
    ],
)
async def test_a_path_that_does_not_end_on_its_only_item_presses_none(
    windows: tuple[Windows, CuaDriverScreen],
    menus: Menus,
    path: list[str],
    sentence: str,
    pressed: list[str],
) -> None:
    with pytest.raises(ConnectorRefusedError) as refused:
        await windows[1].choose_menu(WINDOW, path, False)
    assert str(refused.value) == sentence and not menus.open
    assert [name for how, name in menus.did if how != "escape"] == pressed


@pytest.mark.parametrize("by_windows", [True, False])
async def test_a_menu_that_a_program_draws_gets_no_escape_too_many(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus, by_windows: bool
) -> None:
    menus.draws_with_windows = by_windows
    with pytest.raises(NotAmongError):
        await windows[1].choose_menu(WINDOW, ["File", "Share", "Nothing"], False)
    escapes = [name for how, name in menus.did if how == "escape"]
    assert escapes == ["Share", "File", *(["the bar"] if by_windows else [])]


@pytest.mark.parametrize("by_windows", [True, False])
async def test_a_stop_or_a_failure_leaves_no_menu_open(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus, by_windows: bool
) -> None:
    menus.draws_with_windows = by_windows
    menus.fails_at_read = 3
    with pytest.raises(DriverFailedError):
        await windows[1].choose_menu(WINDOW, ["File", "Share", "Copy Link"], False)
    assert not menus.open and not menus.bar_is_active
    menus.did.clear()
    menus.waits_at_read = menus.reads + 3
    choosing = asyncio.create_task(
        windows[1].choose_menu(WINDOW, ["File", "Share", "Copy Link"], False)
    )
    async with asyncio.timeout(5):
        await menus.waiting.wait()
    assert menus.open == ["File", "Share"]
    choosing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await choosing
    assert not menus.open and not menus.bar_is_active
    assert ("background", "Copy Link") not in menus.did


@pytest.mark.parametrize("by_windows", [True, False])
@pytest.mark.parametrize("slow", ["File", "Share"])
async def test_a_stop_while_a_menu_opens_waits_for_it_and_closes_it(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus, slow: str, by_windows: bool
) -> None:
    menus.draws_with_windows, menus.slow = by_windows, slow
    path = ["File", "Share", "Copy Link"]
    choosing = asyncio.create_task(windows[1].choose_menu(WINDOW, path, False))
    async with asyncio.timeout(5):
        await menus.waiting.wait()
    choosing.cancel()
    asyncio.get_running_loop().call_soon(menus.go_on.set)
    with pytest.raises(asyncio.CancelledError):
        await choosing
    assert ("background", slow) in menus.did
    assert not menus.open and not menus.bar_is_active


async def test_a_stop_during_the_last_press_sends_no_escape_to_the_program(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    menus.draws_with_windows, menus.slow = False, "Save Copy"
    choosing = asyncio.create_task(windows[1].choose_menu(WINDOW, ["File", "Save Copy"], False))
    async with asyncio.timeout(5):
        await menus.waiting.wait()
    choosing.cancel()
    asyncio.get_running_loop().call_soon(menus.go_on.set)
    with pytest.raises(asyncio.CancelledError):
        await choosing
    # The item may have opened a dialog, where Escape would mean Cancel.
    assert menus.did == [("background", "File"), ("background", "Save Copy")]


async def test_a_stop_during_a_last_press_that_is_refused_closes_the_menu(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    menus.draws_with_windows, menus.slow, menus.refuses = False, "Save Copy", "Save Copy"
    choosing = asyncio.create_task(windows[1].choose_menu(WINDOW, ["File", "Save Copy"], False))
    async with asyncio.timeout(5):
        await menus.waiting.wait()
    choosing.cancel()
    asyncio.get_running_loop().call_soon(menus.go_on.set)
    with pytest.raises(asyncio.CancelledError):
        await choosing
    assert menus.did == [("background", "File"), ("escape", "File")]


@pytest.mark.parametrize(("refuses", "escapes"), [("File", []), ("Share", ["File"])])
async def test_a_menu_that_the_driver_did_not_open_gets_no_escape(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus, refuses: str, escapes: list[str]
) -> None:
    menus.draws_with_windows, menus.refuses = False, refuses
    with pytest.raises(ConnectorRefusedError):
        await windows[1].choose_menu(WINDOW, ["File", "Share", "Copy Link"], False)
    assert [name for how, name in menus.did if how == "escape"] == escapes


async def test_a_menu_that_the_person_has_open_stays_open(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    menus.bar_is_active = True
    with pytest.raises(NotAmongError):
        await windows[1].choose_menu(WINDOW, ["View", "Zoom"], False)
    assert menus.bar_is_active and not menus.did


async def test_a_password_field_that_comes_with_a_menu_stops_it(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    menus.below["File"].append({**SIZE_FIELD, "is_password": True})
    with pytest.raises(ConnectorRefusedError) as refused:
        await windows[1].choose_menu(WINDOW, ["File", "Save Copy"], False)
    assert str(refused.value) == msg.WINDOWS_SECURE_MENU_SENTENCE and not menus.open
    assert ("background", "Save Copy") not in menus.did


@pytest.mark.parametrize(
    ("others", "says"),
    [
        ([{**SIZE_FIELD, "is_password": True}], {}),
        ([], {"truncated": True}),
        ([], {"elements_complete": False}),
        ([], {"degraded": True}),
    ],
)
async def test_no_menu_opens_in_a_window_that_may_show_a_password_field(
    windows: tuple[Windows, CuaDriverScreen],
    menus: Menus,
    others: list[dict[str, Any]],
    says: dict[str, Any],
) -> None:
    menus.others, menus.says = others, says
    with pytest.raises(ConnectorRefusedError) as refused:
        await windows[1].choose_menu(WINDOW, ["File", "Save Copy"], False)
    assert str(refused.value) == msg.WINDOWS_SECURE_MENU_SENTENCE and not menus.did


async def test_no_menu_opens_in_a_window_that_cannot_be_read(
    windows: tuple[Windows, CuaDriverScreen], menus: Menus
) -> None:
    menus.fails_at_read = 1
    with pytest.raises(DriverFailedError):
        await windows[1].choose_menu(WINDOW, ["File", "Save Copy"], False)
    assert not menus.did


async def test_a_menu_waits_while_the_window_has_a_password_field(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    assert await screen.field(WINDOW, None) is ScreenField.OPEN
    made.shows([FILE, {**SIZE_FIELD, "is_password": True}])
    assert await screen.field(WINDOW, None) is ScreenField.MAY_BE_SECURE


async def test_only_lists_and_sliders_take_a_value(
    windows: tuple[Windows, CuaDriverScreen],
) -> None:
    made, screen = windows
    assert not screen.takes_value(WINDOW, "3")
    await screen.read_tree(WINDOW)
    # A list with a field in it is typed in, and a page may not hear of a value.
    taken = [str(index) for index in range(1, 9) if screen.takes_value(WINDOW, str(index))]
    assert taken == ["3", "7"]
    assert await screen.set_value(WINDOW, "3", "Blue") is ScreenAct.DONE
    assert made.sent(VALUE_TOOL)[-1]["value"] == "Blue"
    said = "the drop-down combo box [3] has no option 'Pink'; nothing was changed. "
    made.driver.answers(
        VALUE_TOOL,
        {"code": "option_not_found", "effect": "none"},
        is_error=True,
        text=f'set_value: {said}Options: ["Red", "Blue"].',
    )
    with pytest.raises(NotAmongError) as choices:
        await screen.set_value(WINDOW, "3", "Pink")
    assert choices.value.names == ["Red", "Blue"]
