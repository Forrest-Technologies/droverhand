"""Bounded System One transport. A snapshot may be used only outside tenant transactions."""

import asyncio
import base64
import json
import math
import secrets
import time
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import quote, urlsplit

import aiohttp

from drover.providers.failures import from_status
from drover.providers.transport import OutboundBlockedError, SecureTransport

MAX_QUESTIONS_PER_REQUEST = 64
"""How many questions one request takes (SystemOneKinds.MaxQuestionsPerRequest); more go out as
several requests at the same time, answered as one."""
MAX_ANSWER_BYTES = 1024 * 1024
"""The most bytes one answer may hold (SystemOneProvider.MaxAnswerBytes)."""
MAX_PICTURE_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Kind:
    title: str
    address: str
    required: bool = True
    default: str | None = None
    choices: tuple[str, ...] = ()
    picture_wire: Literal["assets", "images"] | None = None
    locates_pictures: bool = False

    def view(self, name: str) -> dict[str, object]:
        return {
            "kind": name,
            "displayName": self.title,
            "addressRule": self.address,
            "keyRule": "required" if self.required else "optional",
            "defaultModel": self.default,
            "modelChoices": list(self.choices),
            "addressLabel": "Resource address" if name == "microsoft_foundry" else None,
            "keyLabel": "API token" if name == "cloudflare_workers_ai" else None,
        }


KINDS = {
    "typesafe": Kind(
        "TypeSafe",
        "fixed",
        default="jev-latest",
        picture_wire="assets",
        locates_pictures=True,
    ),
    "cloudflare_workers_ai": Kind(
        "Cloudflare Workers AI",
        "account",
        default="clef-flash",
        choices=("clef-flash", "clef"),
        picture_wire="images",
    ),
    "openrouter": Kind("OpenRouter", "fixed"),
    "microsoft_foundry": Kind("Microsoft Foundry", "address"),
    "systemone_compatible": Kind(
        "Another server that speaks this API", "address", False, picture_wire="images"
    ),
}


_WORDS = {
    "rejected": "The decision model refused the request.",
    "invalid_key": "The decision model needs a key. Add one to the connection.",
    "unreachable": "The decision model could not be reached. Check the address and try again.",
}


class Failure(RuntimeError):
    """ModelProviderException for a decision model. ``str(failure)`` is its kind, as callers read
    it; ``message`` says what is wrong in words a person setting up the connection can act on,
    never with the key or the provider's own text."""

    def __init__(self, kind: str, message: str | None = None) -> None:
        super().__init__(kind)
        self.kind = kind
        self.message = message or _WORDS.get(kind, "The decision model could not answer.")


_NOT_THIS_API = (
    "The server answered, but not in the decision model API DroverHand speaks. Check the address."
)
_TOO_LARGE = (
    "The decision model's answer is larger than any answer to these questions can be, "
    "so it was refused."
)


def _blocked(error: BaseException) -> OutboundBlockedError | None:
    """The outbound policy's refusal, however aiohttp wrapped it."""
    seen: BaseException | None = error
    for _ in range(8):
        if seen is None:
            return None
        if isinstance(seen, OutboundBlockedError):
            return seen
        if isinstance(found := getattr(seen, "os_error", None), OutboundBlockedError):
            return found
        seen = seen.__cause__ or seen.__context__
    return None


def _unsent(error: BaseException) -> Failure:
    blocked = _blocked(error)
    return Failure("unreachable") if blocked is None else Failure("rejected", str(blocked))


@dataclass(frozen=True, slots=True)
class DecisionAnswer:
    answers: dict[str, object]
    input_tokens: int
    metered: int = 0
    """How many of the requests it took said what they used."""


def _picture_format(picture: bytes) -> Literal["png", "jpg"] | None:
    if picture.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if picture.startswith(b"\xff\xd8\xff"):
        return "jpg"
    return None


@dataclass(frozen=True, slots=True)
class Client:
    kind: str
    address: str | None
    account: str | None
    model: str
    key: str | None = field(repr=False)
    private: bool = False
    max_answer_bytes: int = MAX_ANSWER_BYTES

    def target(self) -> str:
        if self.kind == "typesafe":
            return "https://api.typesafe.ai/v1/systemone"
        if self.kind == "cloudflare_workers_ai":
            if not self.account or self.model in {".", ".."}:
                raise Failure("rejected")
            return f"https://api.cloudflare.com/client/v4/accounts/{self.account}/ai/run/@cf/cloudflare/{quote(self.model, safe='')}"
        if self.kind == "openrouter":
            return "https://openrouter.ai/api/alpha/decisions"
        if not self.address:
            raise Failure("rejected")
        if self.kind == "microsoft_foundry":
            return self.address.rstrip("/") + "/providers/microsoft/v1/systemone"
        if self.kind != "systemone_compatible":
            raise Failure("rejected")
        return self.address

    async def ask(
        self,
        state: dict[str, str],
        questions: list[dict[str, object]],
        *,
        picture: bytes | None = None,
    ) -> dict[str, object]:
        return (await self.ask_metered(state, questions, picture=picture)).answers

    def connect(self, timeout_seconds: float = 15) -> SecureTransport:
        """A connection to this provider, for a caller that asks often enough to keep one open."""
        try:
            return SecureTransport(
                urlsplit(self.target())._replace(path="").geturl(),
                allow_private_network=self.private,
                timeout_seconds=timeout_seconds,
                max_json_bytes=8 * 1024 * 1024,
            )
        except (OSError, ValueError) as error:
            raise _unsent(error) from error

    @staticmethod
    def requests(questions: int) -> int:
        """How many requests this many questions take."""
        return -(-questions // MAX_QUESTIONS_PER_REQUEST)

    async def ask_metered(
        self,
        state: dict[str, str],
        questions: list[dict[str, object]],
        *,
        picture: bytes | None = None,
        transport: SecureTransport | None = None,
    ) -> DecisionAnswer:
        if not questions:
            raise Failure("rejected")
        kind = KINDS.get(self.kind)
        if kind is None:
            raise Failure("rejected")
        refusal = _refusal(kind, questions, picture)
        if refusal is not None:
            raise Failure("rejected", refusal)
        headers = {}
        if self.key:
            headers = (
                {"api-key": self.key}
                if self.kind == "microsoft_foundry"
                else {"Authorization": "Bearer " + self.key}
            )
        elif kind.required:
            raise Failure("invalid_key", f"{kind.title} needs a key. Add one to the connection.")
        request_state = dict(state)
        assets: dict[str, object] = {}
        if picture is not None:
            encoded = base64.b64encode(picture).decode("ascii")
            if kind.picture_wire == "assets":
                reference = f"drv-{secrets.token_hex(16)}"
                request_state["picture"] = reference
                assets["assets"] = {
                    reference: {
                        "type": "image",
                        "format": _picture_format(picture),
                        "data_base64": encoded,
                    }
                }
                headers["TypeSafe-Danger-Zone-Images"] = "true"
            else:
                request_state["picture"] = "picture 1"
                assets["images"] = [encoded]
        # One request per batch, numbered across the whole list, each carrying the whole state.
        batches = [
            {
                f"q{first + index}": item
                for index, item in enumerate(
                    questions[first : first + MAX_QUESTIONS_PER_REQUEST], 1
                )
            }
            for first in range(0, len(questions), MAX_QUESTIONS_PER_REQUEST)
        ]
        if transport is None:
            async with self.connect() as opened:
                read = await self._send_all(opened, headers, batches, request_state, assets)
        else:
            read = await self._send_all(transport, headers, batches, request_state, assets)
        answers: dict[str, object] = {}
        for batch, (answered, _) in zip(batches, read, strict=True):
            answers.update((name, answered[name]) for name in batch if name in answered)
        return DecisionAnswer(
            answers, sum(tokens for _, tokens in read), sum(tokens > 0 for _, tokens in read)
        )

    async def _send_all(
        self,
        transport: SecureTransport,
        headers: dict[str, str],
        batches: list[dict[str, dict[str, object]]],
        state: dict[str, str],
        assets: dict[str, object],
    ) -> list[tuple[dict[str, object], int]]:
        sending = [
            asyncio.ensure_future(
                self._send(
                    transport,
                    headers,
                    {"model": self.model, "state": state, "questions": batch, **assets},
                )
            )
            for batch in batches
        ]
        try:
            return await asyncio.gather(*sending)
        finally:
            # One failed batch fails them all, so none is left running on a closed connection.
            for request in sending:
                request.cancel()
            await asyncio.gather(*sending, return_exceptions=True)

    async def _send(
        self, transport: SecureTransport, headers: dict[str, str], body: dict[str, object]
    ) -> tuple[dict[str, object], int]:
        path = urlsplit(self.target()).path or "/"
        try:
            async with transport.stream("POST", path, headers=headers, body=body) as response:
                if not 200 <= response.status < 300:
                    failure = from_status(response.status)
                    raise Failure(failure.kind, failure.message)
                if (response.content_length or 0) > self.max_answer_bytes:
                    raise Failure("rejected", _TOO_LARGE)
                raw = bytearray()
                async for chunk in response.content.iter_chunked(16 * 1024):
                    if len(raw) + len(chunk) > self.max_answer_bytes:
                        raise Failure("rejected", _TOO_LARGE)
                    raw += chunk
        except (OSError, aiohttp.ClientError, ValueError) as error:
            raise _unsent(error) from error
        try:
            value = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise Failure("rejected", _NOT_THIS_API) from None
        if self.kind == "cloudflare_workers_ai" and isinstance(value, dict):
            value = value.get("result")
        answers = value.get("answers") if isinstance(value, dict) else None
        if not isinstance(answers, dict):
            raise Failure("rejected", _NOT_THIS_API)
        usage = value.get("usage") if isinstance(value, dict) else None
        tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
        input_tokens = (
            max(0, tokens)
            if isinstance(tokens, int)
            and not isinstance(tokens, bool)
            and tokens <= 9_223_372_036_854_775_807
            else 0
        )
        return answers, input_tokens


def _refusal(kind: Kind, questions: list[dict[str, object]], picture: bytes | None) -> str | None:
    """SystemOneClient.Refusal: why the kind cannot take the request, or None when it can."""
    locates = any(question.get("type") == "box" for question in questions)
    if picture is None:
        return (
            "A question that asks where something is needs a picture to look in. "
            "Add the picture to the request."
            if locates
            else None
        )
    if kind.picture_wire is None:
        return (
            f"{kind.title} is not sent pictures, so a question about a picture cannot go to it. "
            "Choose a decision model that reads pictures."
        )
    if locates and not kind.locates_pictures:
        return (
            f"{kind.title} does not say where something is in a picture. "
            "Choose a decision model that locates in pictures."
        )
    if not picture or len(picture) > MAX_PICTURE_BYTES:
        return "A picture must hold at least one byte and at most 4 MiB. Send a smaller picture."
    if _picture_format(picture) is None:
        return "A picture must be a PNG or a JPEG."
    return None


@dataclass(frozen=True, slots=True)
class TestResult:
    """ConnectionTestResult."""

    succeeded: bool
    failure: str | None
    message: str


async def test_connection(client: Client) -> TestResult:
    """SystemOneProvider.TestConnection: asks the one fixed question and says how long the answer
    took, or what is wrong in the words the failure maps to. An answer that is not yes is a model
    that does not work for rule checks."""
    started = time.monotonic()
    try:
        answers = await client.ask(
            {"text": "The sky on a clear day is blue."},
            [
                {
                    "type": "noul",
                    "instructions": "Does the text say that the sky on a clear day is blue?",
                }
            ],
        )
    except Failure as failure:
        return TestResult(False, failure.kind, failure.message)
    elapsed = int((time.monotonic() - started) * 1000)
    if (probability(answers.get("q1")) or 0) < 0.5:
        return TestResult(
            False, "rejected", "The model answered, but not correctly. Choose a decision model."
        )
    return TestResult(True, None, f"Connected. Answered in {elapsed} ms.")


def probability(answer: object) -> float | None:
    if not isinstance(answer, dict) or answer.get("type") != "noul":
        return None
    p = answer.get("noul")
    if isinstance(p, (float, int)) and not isinstance(p, bool) and 0 <= p <= 1:
        return float(p)
    return None


def box(answer: object) -> tuple[float, float, float, float, float | None] | None:
    if not isinstance(answer, dict) or answer.get("type") != "box":
        return None
    raw = answer.get("box")
    if not isinstance(raw, dict):
        return None

    def fraction(name: str) -> float | None:
        value = raw.get(name)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 0 <= value <= 1
        ):
            return None
        return float(value)

    left = fraction("left")
    top = fraction("top")
    right = fraction("right")
    bottom = fraction("bottom")
    if left is None or top is None or right is None or bottom is None:
        return None
    if left >= right or top >= bottom:
        return None
    confidence = answer.get("confidence")
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not math.isfinite(confidence)
        or not 0 <= confidence <= 1
    ):
        confidence = None
    return left, top, right, bottom, float(confidence) if confidence is not None else None


def choice(text: str, *options: str) -> dict[str, object]:
    return {"type": "choice", "instructions": text, "criteria": {item: item for item in options}}


def best(answer: object, question: dict[str, object]) -> str | None:
    if not isinstance(answer, dict) or answer.get("type") != "choice":
        return None
    values = answer.get("probabilities")
    expected = question["criteria"]
    if (
        not isinstance(values, dict)
        or not isinstance(expected, dict)
        or not values
        or not values.keys() <= expected.keys()
    ):
        return None
    if any(
        isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1
        for p in values.values()
    ):
        return None
    return str(max(values, key=values.__getitem__))
