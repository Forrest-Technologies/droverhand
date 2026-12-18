"""Bounded System One transport. A snapshot may be used only outside tenant transactions."""

from dataclasses import dataclass, field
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
    "typesafe": Kind("TypeSafe", "fixed", default="jev-latest"),
    "cloudflare_workers_ai": Kind(
        "Cloudflare Workers AI", "account", default="clef-flash", choices=("clef-flash", "clef")
    ),
    "openrouter": Kind("OpenRouter", "fixed"),
    "microsoft_foundry": Kind("Microsoft Foundry", "address"),
    "systemone_compatible": Kind("Another server that speaks this API", "address", False),
}


class Failure(RuntimeError):
    pass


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
        self, state: dict[str, str], questions: list[dict[str, object]]
    ) -> dict[str, object]:
        if not 1 <= len(questions) <= 64:
            raise Failure("rejected")
        headers = {}
        if self.key:
            headers = (
                {"api-key": self.key}
                if self.kind == "microsoft_foundry"
                else {"Authorization": "Bearer " + self.key}
            )
        elif KINDS[self.kind].required:
            raise Failure("invalid_key")
        body = {
            "model": self.model,
            "state": state,
            "questions": {f"q{i}": item for i, item in enumerate(questions, 1)},
        }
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
        return answers


def probability(answer: object) -> float | None:
    if not isinstance(answer, dict) or answer.get("type") != "noul":
        return None
    p = answer.get("noul")
    if isinstance(p, (float, int)) and not isinstance(p, bool) and 0 <= p <= 1:
        return float(p)
    return None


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
