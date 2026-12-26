"""Errors the connector program raises, each carrying the sentence a person or bot reads."""

from __future__ import annotations


class ConnectorRefusedError(Exception):
    """A job or a start the connector refuses, with the sentence to show."""


class ServerUnreachableError(ConnectorRefusedError):
    """The server gave no answer, or said to come back later. The same request can work again."""


class ConnectorRemovedError(Exception):
    """The server no longer knows this computer."""

    SENTENCE = "This computer was removed in DroverHand."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.SENTENCE)


class CliUsageError(Exception):
    """The command line was not one the program understands."""


class JobCancelledError(Exception):
    """A job must stop now and send no result."""
