"""The self-test: the app opens a small window, the screen finds it, reads it and clicks its button.

Port of Drover.Native/Platforms/Desktop/Screen/ScreenTest.cs. It runs against the Screen
directly, because screen jobs never let a bot into the app's own windows, and sends nothing
anywhere: the picture and tree are read here and dropped.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Final, Protocol

from drover.desktop_screen.constants import MAX_PICTURE_SIDE
from drover.desktop_screen.errors import ConnectorRefusedError
from drover.desktop_screen.models import (
    ScreenAct,
    ScreenButton,
    ScreenPictureAsk,
    ScreenTarget,
    ScreenWindow,
)
from drover.desktop_screen.screen import Screen

_LOGGER = logging.getLogger(__name__)
LIMIT_SECONDS: Final = 20.0
LIST_EVERY_SECONDS: Final = 0.25
_ELEMENT_NUMBER = re.compile(r"\[(\d{1,9})\]")


class ScreenTestWindow(Protocol):
    @property
    def title(self) -> str: ...

    @property
    def button_words(self) -> str: ...

    async def wait_clicked(self) -> None: ...

    async def aclose(self) -> None: ...


OpenTestWindow = Callable[[], Awaitable[ScreenTestWindow]]


class ScreenTest:
    @staticmethod
    async def run(
        screen: Screen,
        open_window: OpenTestWindow,
        *,
        limit: float = LIMIT_SECONDS,
        list_every: float = LIST_EVERY_SECONDS,
        logger: logging.Logger | None = None,
    ) -> bool:
        log = logger or _LOGGER
        window = await open_window()
        try:
            try:
                async with asyncio.timeout(limit):
                    listed = await _find(screen, window.title, list_every)
                    look = await screen.capture(listed.id, ScreenPictureAsk(MAX_PICTURE_SIDE, None))
                    element = ScreenTest.element(look.tree, window.button_words)
                    target = (
                        ScreenTarget(element, None, None)
                        if element is not None
                        else ScreenTarget(None, look.width // 2, look.height // 2)
                    )
                    came = await screen.click(listed.id, target, ScreenButton.LEFT, False, False)
                    if came is ScreenAct.NOT_IN_BACKGROUND:
                        await screen.click(listed.id, target, ScreenButton.LEFT, False, True)
                    await window.wait_clicked()
                    return True
            except TimeoutError as error:
                log.warning(
                    "The screen's self-test did not finish in time (%s).",
                    type(error).__name__,
                )
                return False
            except ConnectorRefusedError as error:
                log.warning(
                    "The screen's self-test was refused (%s).",
                    type(error).__name__,
                )
                return False
        finally:
            await window.aclose()

    @staticmethod
    def element(tree: str | None, words: str) -> str | None:
        if tree is None:
            return None
        for line in tree.split("\n"):
            if words in line:
                match = _ELEMENT_NUMBER.search(line)
                if match is not None:
                    return match.group(1)
        return None


async def _find(screen: Screen, title: str, list_every: float) -> ScreenWindow:
    while True:
        windows = await screen.windows()
        for window in windows:
            if window.title == title:
                return window
        await asyncio.sleep(list_every)
