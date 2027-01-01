"""The model selects registered fields. Only the server defines labels, audiences and URLs."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, SecretStr
from pydantic import Field as WireField

from drover.catalog import builtins
from drover.policy import Policy

NAME = "conversation.request_input"
MODEL_NAME = "conversation_request_input"
TOOL = next(t for t in builtins() if t.name == NAME)
_REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}")


class Field(BaseModel):
    name: str
    label: str
    type: str
    sharedWithAgent: bool


class Receipt(BaseModel):
    status: str
    expiresAt: datetime | None


class Card(Receipt):
    requestId: UUID
    runId: UUID
    botId: UUID
    reason: str
    operation: str
    destination: str
    confirmation: str
    fields: list[Field]
    ttlMinutes: list[int]


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    confirmation: str
    ttlMinutes: int
    shareAnswer: bool = False
    answer: str | None = None
    githubToken: SecretStr | None = WireField(default=None, repr=False, exclude=True)


@dataclass(frozen=True, slots=True)
class Question:
    reason: str
    answer: bool
    repository: str | None

    @property
    def operation(self) -> str:
        return "Read latest GitHub Actions run" if self.repository else "Share an answer"

    @property
    def destination(self) -> str:
        if self.repository:
            return f"https://api.github.com/repos/{self.repository}/actions/runs?per_page=1"
        return "This conversation's agent"

    def fields(self) -> list[Field]:
        fields = []
        if self.answer:
            fields.append(
                Field(
                    name="answer",
                    label="Answer (visible to the agent)",
                    type="text",
                    sharedWithAgent=True,
                )
            )
        if self.repository:
            fields.append(
                Field(
                    name="githubToken",
                    label="GitHub token (Actions read only)",
                    type="secret",
                    sharedWithAgent=False,
                )
            )
        return fields


def question(value: object, policy: Policy) -> Question | None:
    if not isinstance(value, dict) or value.keys() - {"reason", "fields", "repository"}:
        return None
    reason, fields = value.get("reason"), value.get("fields")
    if (
        not isinstance(reason, str)
        or not reason.strip()
        or len(reason) > 400
        or not reason.isprintable()
    ):
        return None
    if fields == ["answer"] and "repository" not in value:
        return Question(reason, True, None)
    repo = value.get("repository")
    if (
        fields not in (["githubToken"], ["answer", "githubToken"], ["githubToken", "answer"])
        or not policy.enabled("AllowWebTools")
        or not isinstance(repo, str)
        or not _REPO.fullmatch(repo)
        or repo.split("/")[1] in {".", ".."}
    ):
        return None
    return Question(reason, "answer" in fields, repo)


@dataclass(frozen=True, slots=True)
class Scope:
    space: UUID
    user: UUID
    thread: UUID
    run: UUID
    bot: UUID
    call: UUID
    model_call: str
    tool: UUID
    request: str
    prompt: Question

    def context(self, expiry: datetime | None = None) -> bytes:
        return json.dumps(
            [
                self.space,
                self.user,
                self.thread,
                self.run,
                self.bot,
                self.call,
                self.model_call,
                self.tool,
                TOOL.definitionHash,
                self.request,
                self.prompt.reason,
                self.prompt.answer,
                self.prompt.operation,
                self.prompt.destination,
                expiry,
            ],
            default=str,
            separators=(",", ":"),
        ).encode()

    @property
    def confirmation(self) -> str:
        return hashlib.sha256(self.context()).hexdigest()
