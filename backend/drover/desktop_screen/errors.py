"""Errors raised inside the screen host adapter. Messages are fixed app sentences."""

from __future__ import annotations


class ConnectorRefusedError(Exception):
    """The computer refuses this screen call; the message is the sentence for the bot/person."""


class TextLeftError(ConnectorRefusedError):
    """As above, but this text can be in a field now, so it counts as typed."""

    def __init__(self, sentence: str, text: str) -> None:
        super().__init__(sentence)
        self.text = text


class NotAmongError(ConnectorRefusedError):
    """What was asked for is not among these names, which are what the app shows."""

    def __init__(self, sentence: str, names: list[str]) -> None:
        super().__init__(sentence)
        self.names = names


class ScreenStartError(Exception):
    """The screen could not be started for a reason the person can act on."""


class DriverFailedError(Exception):
    """The screen driver failed, ended, or answered a request with an error."""


class _ClosedError(Exception):
    """Internal: the ScreenJobs instance was closed while this job was running."""


class _ScreenStopped(Exception):
    """Internal: Pause stopped an action between or during its steps."""
