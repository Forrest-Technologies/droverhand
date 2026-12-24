"""Closed extension format. Import never opens a connection or installs a grant."""

import json
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError

from drover.bots.contracts import WireModel
from drover.bots.transfer import show_hidden
from drover.http import Problem
from drover.policy import Policy
from drover.providers.transport import address_literal, is_refused_address, outbound_host
from drover.rules.store import validate
from drover.rules.types import RuleBody, RuleCondition
from drover.skills.document import read as read_skill

_VAR = re.compile(r"\{([a-z][a-z0-9-]{0,39})\}")
_RESERVED = {
    "front-office",
    "night-yard",
    "signal-room",
    "paper-ledger",
    "workbench",
    "blueprint",
    "quiet-hours",
    "foundry",
    "candy-circuit",
    "green-screen",
}


class Text(WireModel):
    package: str


class Connect(WireModel):
    acceptLocalAddress: bool = False
    headerValue: str | None = Field(None, repr=False)
    settings: dict[str, str] | None = Field(None, repr=False)


class Setting(WireModel):
    key: str = Field(pattern="^[a-z][a-z0-9-]{0,39}$")
    label: str = Field(min_length=1, max_length=100)
    type: Literal["text", "number", "choice", "toggle", "secret"]
    help: str = Field("", max_length=500)
    choices: list[str] = Field(default_factory=list, max_length=50)
    default: str | None = None

    def check(self, value: str) -> str:
        if (
            not value.strip()
            or len(value) > (4096 if self.type == "secret" else 200)
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
        ):
            raise ValueError
        if self.type == "number" and not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value
        ):
            raise ValueError
        if self.type == "toggle" and value not in {"true", "false"}:
            raise ValueError
        if self.type == "choice" and value not in self.choices:
            raise ValueError
        return value if self.type == "secret" else value.strip()


class Suggested(WireModel):
    name: str = Field(min_length=1, max_length=200)
    why: str = Field("", max_length=500)


def fill(text: str, values: dict[str, str]) -> str:
    return _VAR.sub(lambda m: values.get(m[1], m[0]), text)


def local(url: str) -> bool:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (
        not host
        or parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or not parsed.port
        and parsed.port is not None
        or len(url) > 2048
        or "\\" in url
        or any(c.isspace() for c in url)
    ):
        raise ValueError
    # Judge the host as the connector will read it, not as it was typed.
    host = outbound_host(url, allow_private_network=True)
    literal = address_literal(host)
    if (
        parsed.scheme != "https"
        or "." not in host
        or host.rstrip(".").endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa"))
    ):
        return True
    return literal is not None and is_refused_address(literal)


class Recipe(WireModel):
    kind: Literal["mcp_connection"]
    name: str = Field(min_length=1, max_length=200)
    url: str
    auth: Literal["none", "header", "oauth"] = "none"
    headerName: str | None = None
    headerTemplate: str | None = None
    suggestedTools: list[Suggested] = Field(default_factory=list, max_length=50)

    def view(self, values: dict[str, str], policy: Policy) -> dict[str, object]:
        url = fill(self.url.strip(), values)
        pending = bool(_VAR.search(url))
        return {
            "name": self.name.strip(),
            "url": url,
            "host": url.split("://", 1)[-1].split("/")[0] if pending else urlsplit(url).hostname,
            "auth": self.auth,
            "headerName": self.headerName,
            "isLocal": not pending and local(url),
            "available": policy.enabled("AllowToolConnections"),
            "dependsOnSettings": pending,
            "asksForHeader": self.auth == "header" and self.headerTemplate is None,
        }


class Theme(WireModel):
    kind: Literal["theme"]
    theme: dict[str, object]

    def summary(self) -> dict[str, object]:
        return {key: self.theme[key] for key in ("id", "name", "intent")}


class Template(WireModel):
    kind: Literal["rule"]
    name: str
    checkpoint: str
    effect: str
    conditions: list[RuleCondition] = Field(default_factory=list)

    def body(self) -> RuleBody:
        return RuleBody.model_validate({"enabled": True, **self.model_dump(exclude={"kind"})})


class SkillPart(WireModel):
    """One SKILL.md. It joins the space's library only after a person reviews it there."""

    kind: Literal["skill"]
    document: str


class Package(WireModel):
    version: Literal[2]
    id: str = Field(pattern="^[a-z0-9][a-z0-9.-]{2,99}$")
    name: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=2000)
    settings: list[Setting] = Field(default_factory=list, max_length=20)
    contents: list[
        Annotated[Recipe | Theme | Template | SkillPart, Field(discriminator="kind")]
    ] = Field(max_length=49)

    @property
    def recipe(self) -> Recipe | None:
        return next((item for item in self.contents if isinstance(item, Recipe)), None)

    @property
    def themes(self) -> list[Theme]:
        return [item for item in self.contents if isinstance(item, Theme)]

    @property
    def rules(self) -> list[Template]:
        return [item for item in self.contents if isinstance(item, Template)]

    @property
    def skills(self) -> list[SkillPart]:
        return [item for item in self.contents if isinstance(item, SkillPart)]

    def defaults(self) -> dict[str, str]:
        return {
            s.key: s.default for s in self.settings if s.default is not None and s.type != "secret"
        }

    def view(self) -> dict[str, object]:
        return {
            "packageId": self.id,
            "name": self.name.strip(),
            "description": self.description,
            "parts": {
                "settings": [s.model_dump() for s in self.settings],
                "themes": [t.summary() for t in self.themes],
                "rules": [r.body().model_dump(by_alias=True) for r in self.rules],
                "skills": [
                    {"name": s.name, "description": show_hidden(s.description)[0]}
                    for s in (read_skill(part.document) for part in self.skills)
                ],
            },
        }

    def check(self, policy: Policy) -> None:
        if (
            not self.name.strip()
            or not self.contents
            or len(self.themes) > 8
            or len(self.rules) > 20
            or len(self.skills) > 20
            or sum(isinstance(item, Recipe) for item in self.contents) > 1
        ):
            raise ValueError
        if len({read_skill(part.document).name for part in self.skills}) != len(self.skills):
            raise ValueError
        if len({r.name.strip().casefold() for r in self.rules}) != len(self.rules):
            raise ValueError
        for template in self.rules:
            validate(template.body(), policy)
        ids = set(_RESERVED)
        for item in self.themes:
            from drover.extensions.themes import check_theme

            check_theme(item.theme)
            identifier = str(item.theme["id"])
            if identifier in ids:
                raise ValueError
            ids.add(identifier)
        for s in self.settings:
            if (
                not s.label.strip()
                or (s.type == "choice") != bool(s.choices)
                or len(set(s.choices)) != len(s.choices)
                or any(not v.strip() or len(v) > 100 for v in s.choices)
            ):
                raise ValueError
            if s.default is not None:
                if s.type == "secret":
                    raise ValueError
                s.check(s.default)
        recipe = self.recipe
        if not recipe:
            if self.settings:
                raise ValueError
            return
        local(_VAR.sub("1", recipe.url.strip()))
        if (
            not recipe.name.strip()
            or (recipe.auth == "header") != (recipe.headerName is not None)
            or (recipe.headerTemplate is not None and recipe.auth != "header")
        ):
            raise ValueError
        if recipe.headerName is not None and (
            not re.fullmatch("[A-Za-z0-9-]{1,100}", recipe.headerName)
            or recipe.headerName.lower()
            in {
                "host",
                "connection",
                "content-length",
                "cookie",
                "transfer-encoding",
                "proxy-authorization",
            }
        ):
            raise ValueError
        if len({t.name for t in recipe.suggestedTools}) != len(recipe.suggestedTools):
            raise ValueError
        address = set(_VAR.findall(recipe.url))
        header = set(_VAR.findall(recipe.headerTemplate or ""))
        keys = {s.key for s in self.settings}
        secrets = {s.key for s in self.settings if s.type == "secret"}
        if (
            keys != address | header
            or len(keys) != len(self.settings)
            or address & secrets
            or (recipe.headerTemplate is not None and not header & secrets)
        ):
            raise ValueError


def parse(text: str, policy: Policy, *, stored: bool = False) -> Package:
    try:
        if not stored and len(text.encode()) > 256 * 1024:
            raise ValueError
        raw = json.loads(text)
        if stored and isinstance(raw, dict) and raw.get("version") == 1:
            raw["version"] = 2
            raw["contents"] = [p for p in raw.get("contents", []) if p.get("kind") != "bot"]
        package = Package.model_validate(raw)
        if not stored:
            package.check(policy)
        return package
    except (ValueError, ValidationError, KeyError, TypeError, RecursionError):
        raise Problem(
            400, "The extension file is invalid or uses an unsupported feature."
        ) from None
