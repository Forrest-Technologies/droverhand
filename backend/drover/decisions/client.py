"""Bounded System One transport. A snapshot may be used only outside tenant transactions."""

import base64
import math
import secrets
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import quote, urlsplit

import aiohttp

from drover.providers.transport import SecureTransport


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


class Failure(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class DecisionAnswer:
    answers: dict[str, object]
    input_tokens: int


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

    async def ask_metered(
        self,
        state: dict[str, str],
        questions: list[dict[str, object]],
        *,
        picture: bytes | None = None,
    ) -> DecisionAnswer:
        if not 1 <= len(questions) <= 64:
            raise Failure("rejected")
        kind = KINDS.get(self.kind)
        if kind is None:
            raise Failure("rejected")
        if picture is not None and (not picture or len(picture) > 4 * 1024 * 1024):
            raise Failure("too_long")
        if picture is not None and kind.picture_wire is None:
            raise Failure("rejected")
        picture_format = _picture_format(picture) if picture is not None else None
        if picture is not None and picture_format is None:
            raise Failure("rejected")
        headers = {}
        if self.key:
            headers = (
                {"api-key": self.key}
                if self.kind == "microsoft_foundry"
                else {"Authorization": "Bearer " + self.key}
            )
        elif kind.required:
            raise Failure("invalid_key")
        request_state = dict(state)
        body = {
            "model": self.model,
            "state": request_state,
            "questions": {f"q{i}": item for i, item in enumerate(questions, 1)},
        }
        if picture is not None:
            encoded = base64.b64encode(picture).decode("ascii")
            if kind.picture_wire == "assets":
                reference = f"drv-{secrets.token_hex(16)}"
                request_state["picture"] = reference
                body["assets"] = {
                    reference: {
                        "type": "image",
                        "format": picture_format,
                        "data_base64": encoded,
                    }
                }
                headers["TypeSafe-Danger-Zone-Images"] = "true"
            else:
                request_state["picture"] = "picture 1"
                body["images"] = [encoded]
        try:
            url = urlsplit(self.target())
            async with SecureTransport(
                url._replace(path="").geturl(),
                allow_private_network=self.private,
                timeout_seconds=15,
                max_json_bytes=1024 * 1024,
            ) as transport:
                reply = await transport.request_json(
                    "POST", url.path or "/", headers=headers, body=body
                )
        except (OSError, aiohttp.ClientError, ValueError) as error:
            raise Failure("unreachable") from error
        if not 200 <= reply.status < 300:
            raise Failure(
                {
                    401: "invalid_key",
                    403: "invalid_key",
                    402: "out_of_credit",
                    429: "retry_later",
                    413: "too_long",
                }.get(reply.status, "unreachable" if reply.status >= 500 else "rejected")
            )
        value = reply.body
        if self.kind == "cloudflare_workers_ai" and isinstance(value, dict):
            value = value.get("result")
        answers = value.get("answers") if isinstance(value, dict) else None
        if not isinstance(answers, dict):
            raise Failure("rejected")
        usage = value.get("usage") if isinstance(value, dict) else None
        tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
        input_tokens = (
            max(0, tokens)
            if isinstance(tokens, int)
            and not isinstance(tokens, bool)
            and tokens <= 9_223_372_036_854_775_807
            else 0
        )
        return DecisionAnswer(answers, input_tokens)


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
