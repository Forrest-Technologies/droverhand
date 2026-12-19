"""CommandTranscript.cs, the live half: a running command's output as text, as it comes.

Each stream is decoded on its own, so a character split across two pieces is kept whole, and
scrubbed of the secrets the command was given and the sandbox's access token. A secret split
across two pieces is caught too: the end of the text that could start one (the longest secret
less one character) is held back until more arrives or the command ends. So is a credential
split by shape (redaction.shown_until): the text from the start of a token, key or bearer value
that the next piece could still complete is held back until it is complete, provably not a
credential, longer than redaction.SHAPE_HOLD_LIMIT, or the command ends. What is handed on can
then be redacted by shape piece by piece (tool_output.LiveToolOutput). Text that ends in no
such start is not held at all. PostgreSQL's JSON cannot store U+0000, so it is shown as U+FFFD.

The kept result is built from the raw bytes as before (runtime.execute and execution._scrubbed),
so what the model reads does not change; this is only what the run's log shows while it runs.
"""

from __future__ import annotations

import codecs
from collections.abc import Awaitable, Callable, Iterable

from drover.redaction import MARK, Secrets, shown_until

TOKEN_MARK = "[secret]"  # noqa: S105 - the placeholder shown in place of the token
"""What the sandbox's access token is replaced with, in the kept result too (runtime.execute)."""
OnOutput = Callable[[str, str], Awaitable[bool]]
"""Takes a stream name ("stdout" or "stderr") and text that is safe to show, and answers
whether it wants more. Once it says no, the rest of the output is not decoded for it."""


class LiveTranscript:
    """Turns a command's output pieces into scrubbed text and hands it to ``on_output``.

    ``secrets`` that are the run's ``Secrets`` are read again whenever a value joins them, so a
    sign-in token renewed while the command runs is removed from the pieces after it
    (Redactor.Remember). ``also`` (the git credentials) and ``token`` are fixed for the command.
    """

    __slots__ = (
        "_also",
        "_done",
        "_hold",
        "_on_output",
        "_secrets",
        "_seen",
        "_shared",
        "_streams",
        "_token",
    )

    def __init__(
        self,
        secrets: Iterable[str],
        on_output: OnOutput,
        *,
        token: str = "",
        also: Iterable[str] = (),
    ) -> None:
        self._shared = secrets if isinstance(secrets, Secrets) else None
        self._seen: tuple[str, ...] = secrets.values if isinstance(secrets, Secrets) else ()
        self._also = frozenset(value for value in also if value)
        if self._shared is None:
            self._also |= {secret for secret in secrets if secret}
        self._token = token
        self._secrets, self._hold = self._scrubbing()
        self._on_output = on_output
        self._streams: dict[str, _Stream] = {}
        self._done = False

    async def take(self, stream: str, data: bytes) -> None:
        """One piece of output; what is safe to show now is handed on."""
        if self._done:
            return
        # One identity check a piece: the run's set is a new tuple only once a value joins it.
        if self._shared is not None and self._shared.values is not self._seen:
            self._renew(self._shared)
        text = self._stream(stream).add(data)
        if text:
            self._done = not await self._on_output(stream, text)

    async def finish(self) -> None:
        """Hands on what was held back. Call once, after the last piece."""
        if self._shared is not None and self._shared.values is not self._seen:
            self._renew(self._shared)
        for name in ("stdout", "stderr"):
            stream = self._streams.get(name)
            if not self._done and stream is not None and (text := stream.flush()):
                self._done = not await self._on_output(name, text)

    def _scrubbing(self) -> tuple[tuple[tuple[str, str], ...], int]:
        """Each value with what it is replaced by, longest first, and how much to hold back."""
        values = sorted({*self._also, *self._seen}, key=len, reverse=True)
        # The sandbox's access token is shown as the command's kept result shows it.
        pairs = tuple((value, MARK) for value in values) + (
            ((self._token, TOKEN_MARK),) if self._token else ()
        )
        longest = max((len(value) for value, _ in pairs), default=0)
        return pairs, max(longest - 1, 0)

    def _renew(self, shared: Secrets) -> None:
        self._seen = shared.values
        self._secrets, self._hold = self._scrubbing()
        for stream in self._streams.values():
            stream.scrub_with(self._secrets, self._hold)

    def _stream(self, name: str) -> _Stream:
        stream = self._streams.get(name)
        if stream is None:
            stream = self._streams[name] = _Stream(self._secrets, self._hold)
        return stream


class _Stream:
    __slots__ = ("_decoder", "_held", "_hold", "_secrets")

    def __init__(self, secrets: tuple[tuple[str, str], ...], hold: int) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._held = ""
        self._secrets = secrets
        self._hold = hold

    def scrub_with(self, secrets: tuple[tuple[str, str], ...], hold: int) -> None:
        self._secrets = secrets
        self._hold = hold

    def add(self, data: bytes) -> str:
        text = self._scrub(self._held + self._decoder.decode(data))
        wait = len(text) - shown_until(text, self._hold)
        if wait:
            self._held = text[-wait:]
            text = text[:-wait]
        else:
            self._held = ""
        return text.replace("\0", "\ufffd")

    def flush(self) -> str:
        text = self._scrub(self._held + self._decoder.decode(b"", final=True))
        self._held = ""
        return text.replace("\0", "\ufffd")

    def _scrub(self, text: str) -> str:
        # Rust candidate: benchmark one multi-pattern scan against this replace per secret, and
        # redaction.shown_until after it, on 1 MiB of command output with many secrets (a 1 MiB
        # bench of runtime.execute). Preserve longest-first replacement and the held-back tail
        # (exact and by shape) across any split point. Measured with shown_until and the
        # per-piece redact, 1 MiB in 512-byte pieces: ordinary text 17 ms (11 ms before the
        # shape hold), one unbroken run of token characters 20 ms (10 ms); 64 KiB pieces add
        # under 10%. Only the first 200k characters of a call are decoded (tool_output).
        for secret, mark in self._secrets:
            if secret in text:
                text = text.replace(secret, mark)
        return text
