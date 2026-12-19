"""A running command's output as it comes: CommandTranscript.cs (the live half) and the run log's
tool.output writer (RunEventWriter.Output, RunSession.ToolOutput)."""

import asyncio
import random
import secrets
import string
from typing import Any, Self
from uuid import uuid4

import pytest

from drover.redaction import MARK, SHAPE_HOLD_LIMIT, Secrets, redact
from drover.sandboxes.transcript import TOKEN_MARK, LiveTranscript
from drover.worker import tool_output
from drover.worker.tool_output import LiveToolOutput, cut_note


class Shown:
    def __init__(self) -> None:
        self.pieces: list[tuple[str, str]] = []

    async def __call__(self, stream: str, text: str) -> bool:
        self.pieces.append((stream, text))
        return True

    def text(self, stream: str) -> str:
        return "".join(text for name, text in self.pieces if name == stream)


async def _through(transcript: LiveTranscript, *pieces: tuple[str, bytes]) -> None:
    for stream, data in pieces:
        await transcript.take(stream, data)
    await transcript.finish()


@pytest.mark.parametrize("split", range(1, 24))
async def test_a_secret_split_anywhere_across_two_pieces_is_never_shown(split: int) -> None:
    secret, token = "ghp_" + uuid4().hex[:12], "tok-" + uuid4().hex[:6]
    data = f"start {secret} mid {token} end".encode()
    shown = Shown()
    await _through(
        LiveTranscript([secret], shown, token=token),
        ("stdout", data[:split]),
        ("stdout", data[split:]),
    )
    assert shown.text("stdout") == f"start {MARK} mid {TOKEN_MARK} end"
    assert all(secret[:6] not in text and token[:6] not in text for _, text in shown.pieces)


async def test_a_character_split_across_pieces_is_kept_whole_and_each_stream_on_its_own() -> None:
    shown = Shown()
    snowman, accent = "☃".encode(), "é".encode()
    await _through(
        LiveTranscript([], shown),
        ("stdout", b"a" + snowman[:1]),
        ("stderr", accent[:1]),
        ("stdout", snowman[1:] + b"b"),
        ("stderr", accent[1:] + b"\0"),
        ("stdout", b"\xff"),
    )
    assert shown.text("stdout") == "a☃b\ufffd"
    # PostgreSQL's JSON cannot store U+0000.
    assert shown.text("stderr") == "é\ufffd"


async def test_without_secrets_nothing_is_held_back() -> None:
    shown = Shown()
    transcript = LiveTranscript(["", ""], shown)
    await transcript.take("stdout", b"line\n")
    assert shown.pieces == [("stdout", "line\n")]


async def test_only_the_longest_secret_less_one_waits_and_the_end_comes_at_the_finish() -> None:
    shown = Shown()
    transcript = LiveTranscript(["abcd", "xy"], shown)
    await transcript.take("stdout", b"0123456789")
    assert shown.text("stdout") == "0123456"
    await transcript.finish()
    assert shown.text("stdout") == "0123456789"


class _Work:
    def __init__(self, log: list[object]) -> None:
        self.log = log

    async def __aenter__(self) -> Self:
        self.log.append("begin")
        return self

    async def __aexit__(self, *_: object) -> None:
        self.log.append("end")

    async def commit(self) -> None:
        self.log.append("commit")


class _Claim:
    def __init__(self, log: list[object], gate: asyncio.Event | None = None) -> None:
        self.log = log
        self.gate = gate

    def begin(self, pool: object) -> _Work:
        del pool
        return _Work(self.log)


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    log: list[object] = []

    async def append(work: _Work, claim: _Claim, kind: str, data: dict[str, Any]) -> None:
        del work
        if claim.gate is not None:
            await claim.gate.wait()
        assert kind == "tool.output"
        log.append((data["stream"], data["text"]))

    monkeypatch.setattr(tool_output, "append", append)
    return log


def _output(log: list[object], gate: asyncio.Event | None = None) -> LiveToolOutput:
    return LiveToolOutput(None, _Claim(log, gate), uuid4())  # type: ignore[arg-type]


async def test_text_waits_for_512_characters_or_100_ms_and_goes_in_one_short_transaction(
    written: list[object],
) -> None:
    output = _output(written)
    await output.take("stdout", "a")
    await output.take("stdout", "b")
    await output.take("stderr", "c")
    await asyncio.sleep(0)
    assert written == []
    await asyncio.sleep(0.15)
    # One transaction, one event per run of the same stream, in order.
    assert written == ["begin", ("stdout", "ab"), ("stderr", "c"), "commit", "end"]
    written.clear()
    await output.take("stdout", "x" * 512)
    await asyncio.sleep(0.01)
    assert written == ["begin", ("stdout", "x" * 512), "commit", "end"]
    written.clear()
    await output.take("stdout", "tail")
    await output.close()
    assert written == ["begin", ("stdout", "tail"), "commit", "end"]


async def test_taking_text_never_waits_for_the_database(written: list[object]) -> None:
    gate = asyncio.Event()
    output = _output(written, gate)
    async with asyncio.timeout(1):
        for _ in range(2_000):
            await output.take("stdout", "y" * 100)
    # Everything queued while one write waited goes in the next write.
    gate.set()
    await output.close()
    texts = [item for item in written if isinstance(item, tuple)]
    assert "".join(text for _, text in texts) == "y" * 200_000 + cut_note(200_000)
    assert written.count("begin") <= 3


async def test_a_call_shows_at_most_the_limit_and_says_so_once(
    written: list[object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_output, "MAX_TOOL_OUTPUT_CHARACTERS", 10)
    output = _output(written)
    await output.take("stdout", "12345678")
    await output.take("stderr", "abcdef")
    await output.take("stderr", "more")
    await output.close()
    assert [item for item in written if isinstance(item, tuple)] == [
        ("stdout", "12345678"),
        ("stderr", "ab" + cut_note(10)),
    ]


async def test_a_token_in_live_output_is_redacted_before_it_is_stored(
    written: list[object],
) -> None:
    # As RunSession.ToolOutput: redactor.Redact runs on every piece, not only named secrets.
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    output = _output(written)
    await output.take("stdout", f"GITHUB_TOKEN={token}\n")
    await output.close()
    shown = "".join(text for _, text in (item for item in written if isinstance(item, tuple)))
    assert token not in shown
    assert shown.startswith("GITHUB_TOKEN=")


async def test_a_call_without_output_writes_nothing(written: list[object]) -> None:
    output = _output(written)
    await output.close()
    assert written == []


async def test_once_the_log_wants_no_more_the_rest_is_not_decoded() -> None:
    pieces: list[str] = []

    async def show(stream: str, text: str) -> bool:
        del stream
        pieces.append(text)
        return len(pieces) < 2

    transcript = LiveTranscript(["secret"], show)
    for data in (b"first piece ", b"second piece ", b"third piece "):
        await transcript.take("stdout", data)
    await transcript.finish()
    assert pieces == ["first p", "iece second p"]


async def test_the_writer_says_when_the_call_has_shown_all_it_may(
    written: list[object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_output, "MAX_TOOL_OUTPUT_CHARACTERS", 5)
    output = _output(written)
    assert await output.take("stdout", "123")
    assert not await output.take("stdout", "456")
    assert not await output.take("stdout", "789")
    await output.close()


def _random(alphabet: str, size: int) -> str:
    # Made up at run time: no credential is written down in a test.
    return "".join(secrets.choice(alphabet) for _ in range(size))


_B64URL = string.ascii_letters + string.digits + "_-"


def _shaped() -> dict[str, str]:
    body = "\n".join(_random(string.ascii_letters + string.digits + "+/", 64) for _ in range(3))
    return {
        "github": "ghp_" + _random(string.ascii_letters + string.digits, 36),
        "key": "sk-" + _random(_B64URL, 40),
        "web token": ".".join(
            ("eyJ" + _random(_B64URL, 17), _random(_B64URL, 24), _random(_B64URL, 22))
        ),
        "private key": f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----",
    }


@pytest.mark.parametrize("named", [False, True])
@pytest.mark.parametrize("kind", ["github", "key", "web token", "private key"])
async def test_a_shaped_credential_split_anywhere_across_two_pieces_is_never_stored(
    kind: str, named: bool, written: list[object]
) -> None:
    # The live path as it runs: the transcript hands its text to the writer, which redacts each
    # piece by shape (RunSession.ToolOutput) before it is stored.
    secret = _shaped()[kind]
    data = f"before {secret} after\n".encode()
    named_secrets = [_random(string.ascii_letters, 20)] if named else []
    for split in range(1, len(data)):
        written.clear()
        output = _output(written)
        await _through(
            # A named secret holds back its own tail; that must not cut a shape in two either.
            LiveTranscript(named_secrets, output.take),
            ("stdout", data[:split]),
            ("stdout", data[split:]),
        )
        await output.close()
        texts = [text for item in written if isinstance(item, tuple) for text in item[1:]]
        assert "".join(texts) == f"before {MARK} after\n", split
        assert not any(secret[-12:] in text or secret[:12] in text for text in texts), split


async def test_ordinary_text_is_shown_as_it_comes_with_nothing_held_back() -> None:
    shown = Shown()
    transcript = LiveTranscript([], shown)
    lines = (b"compiling 12 files\n", b"warning: unused import os\n", b"progress 50%", b"hello wor")
    for line in lines:
        await transcript.take("stdout", line)
    assert [text.encode() for _, text in shown.pieces] == list(lines)


async def test_a_shape_held_back_is_shown_as_soon_as_it_cannot_be_a_credential() -> None:
    shown = Shown()
    transcript = LiveTranscript([], shown)
    await transcript.take("stdout", b"see sk-ab")
    assert shown.text("stdout") == "see "
    await transcript.take("stdout", b"c. ok\n")
    assert shown.text("stdout") == "see sk-abc. ok\n"


async def test_a_shape_that_never_ends_is_let_go_at_the_limit_and_redacted() -> None:
    shown = Shown()
    transcript = LiveTranscript([], shown)
    await transcript.take("stdout", b"sk-")
    for _ in range(SHAPE_HOLD_LIMIT // 1024 + 1):
        await transcript.take("stdout", b"a" * 1024)
    # Shown before the command ends, so a long run of token characters cannot stall the log.
    assert shown.text("stdout").startswith("sk-")
    assert redact(shown.pieces[0][1]) == MARK


@pytest.mark.parametrize("split", range(1, 40))
async def test_the_runs_own_model_key_split_anywhere_is_never_shown(split: int) -> None:
    # A key of no known shape: only the exact value finds it (RunExecutor's Redactor).
    key = "AIza" + _random(_B64URL, 35)
    data = f"env MODEL_KEY={key} done\n".encode()
    shown = Shown()
    await _through(LiveTranscript([key], shown), ("stdout", data[:split]), ("stdout", data[split:]))
    assert shown.text("stdout") == f"env MODEL_KEY={MARK} done\n"
    assert all(key[:8] not in text and key[-8:] not in text for _, text in shown.pieces)


@pytest.mark.parametrize("split", range(1, 30))
async def test_a_value_the_run_remembers_mid_command_is_removed_from_then_on(split: int) -> None:
    # Redactor.Remember: the run's one set of secrets, read again once a value joins it, so a
    # sign-in token renewed while the command runs is removed from the output after it, split
    # anywhere, while the git credentials and the sandbox's token given at the start still are.
    key, renewed, git = "AIza" + _random(_B64URL, 35), "AIza" + _random(_B64URL, 35), "git-cred-1"
    run_secrets, sandbox_token = Secrets([key]), "tok-" + uuid4().hex[:6]
    shown = Shown()
    transcript = LiveTranscript(run_secrets, shown, token=sandbox_token, also=[git])
    await transcript.take("stdout", f"a {key} {git} {sandbox_token}\n".encode())
    run_secrets.remember(renewed)
    data = f"b {renewed} {git}\n".encode()
    await _through(transcript, ("stdout", data[:split]), ("stdout", data[split:]))
    assert shown.text("stdout") == f"a {MARK} {MARK} {TOKEN_MARK}\nb {MARK} {MARK}\n"
    assert all(renewed[:8] not in text and renewed[-8:] not in text for _, text in shown.pieces)


@pytest.mark.parametrize("seed", range(60))
async def test_output_in_any_pieces_is_shown_as_the_whole_output_redacted(seed: int) -> None:
    # Seeded, so a failure repeats: any run of pieces, with or without a named secret holding
    # its own tail back, shows exactly what redacting the whole output at once shows.
    chosen = random.Random(seed)  # noqa: S311 - a fixed seed on purpose; the values are made up

    def made(alphabet: str, size: int) -> str:
        return "".join(chosen.choice(alphabet) for _ in range(size))

    body = "\n".join(made(string.ascii_letters + string.digits + "+/", 64) for _ in range(3))
    words = [
        "ghp_" + made(string.ascii_letters + string.digits, 36),
        "sk-" + made(_B64URL, 40),
        ".".join(("eyJ" + made(_B64URL, 17), made(_B64URL, 24), made(_B64URL, 22))),
        f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----",
        "Bearer " + made(_B64URL, 30),
        "AKIA" + made("ABC123", 16),
        *("plain", "words", "sk-", "e", "-----", "ghp", "x=", "\n", " ", "eyJ.", "Bearer"),
    ]
    text = "".join(chosen.choice(words) + chosen.choice(("", " ", "\n", "=")) for _ in range(60))
    named = [made(string.ascii_letters, 24)] if seed % 2 else []
    data = text.encode()
    cuts = sorted(chosen.sample(range(1, len(data)), chosen.choice((2, 12, 60))))
    shown: list[str] = []

    async def show(stream: str, piece: str) -> bool:
        del stream
        shown.append(redact(piece))
        return True

    transcript = LiveTranscript(named, show)
    for start, end in zip([0, *cuts], [*cuts, len(data)], strict=True):
        await transcript.take("stdout", data[start:end])
    await transcript.finish()
    assert "".join(shown) == redact(text)
