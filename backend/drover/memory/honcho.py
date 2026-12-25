"""Operator-configured Honcho v3 transport for private conversation memory."""

import hashlib
import json
import os
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from uuid import UUID

from drover.config import secret
from drover.memory.service import flatten, quoted
from drover.policy import Policy
from drover.providers.transport import SecureTransport

# What people see the service called.
NAME = "Honcho"
# The longest message the service takes.
_MESSAGE_CHARACTERS = 25_000
# How much of the person's message is searched with. The start says what it is about, and the service
# refuses a search longer than its embedding model reads (8,192 tokens by default).
_SEARCH_CHARACTERS = 4_000
# How long, and for how many conversations, a session is taken to be set up as it was left.
_KNOWN_SECONDS = 1800.0
_KNOWN_LIMIT = 2048

_HEADINGS = frozenset(
    {
        "## Explicit Observations",
        "## Deductive Observations",
        "## Inductive Observations",
        "## Contradictions",
    }
)
_DATED = re.compile(r"\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] ")


def observations(representation: str) -> list[str]:
    """Each fact of a representation as one text, the newest first (RepresentationFacts)."""
    lines = [line.rstrip() for line in representation.split("\n")]
    if _HEADINGS.isdisjoint(lines):
        return [line.strip() for line in lines if line.strip()]
    found: list[list[str]] = []
    inside = begins = False
    for line in lines:
        text = line.strip()
        if line in _HEADINGS:
            inside = begins = True
        elif inside and text:
            if (
                begins
                or _DATED.match(text)
                or text.startswith(("**Pattern** [", "**CONTRADICTION**:"))
            ):
                found.append([])
                begins = False
            found[-1].append(text)
    facts = [" ".join(fact) for fact in found]

    def when(fact: str) -> str:
        dated = _DATED.match(fact)
        return dated[1] + dated[2] if dated else ""

    # The day a fact was learned says how old it is; the time of day only costs the model tokens.
    return [_DATED.sub(r"[\1] ", fact, count=1) for fact in sorted(facts, key=when, reverse=True)]


def bounded(facts: Iterable[str], maximum: int) -> str:
    """Each distinct fact as one quoted line, those that fit, and a count of those that do not."""
    lines = [f"- {quoted(fact)}" for fact in dict.fromkeys(map(flatten, facts)) if fact]
    whole = "\n".join(lines)
    if len(whole) <= maximum:
        return whole
    room = maximum - len(_left_out(len(lines))) - 2
    kept: list[str] = []
    for line in lines:
        cost = len(line) + (1 if kept else 0)
        if cost <= room:
            kept.append(line)
            room -= cost
    notice = _left_out(len(lines) - len(kept))
    if not kept:
        return notice if len(notice) <= maximum else ""
    return "\n".join(kept) + "\n\n" + notice


def _left_out(count: int) -> str:
    return f"{count} recalled {'fact' if count == 1 else 'facts'} did not fit."


def workspace(space: UUID, person: UUID) -> str:
    digest = hashlib.sha256(space.bytes + person.bytes).digest()
    # The original adapter constructs a Guid from a little-endian byte array.
    return f"/v3/workspaces/{UUID(bytes_le=digest[:16]).hex}"


def service_name(policy: Policy) -> str | None:
    """What people see this server's memory service called, or None when it has none."""
    return NAME if _configured(policy) == "honcho" else None


def _configured(policy: Policy) -> str:
    """The memory provider this server is set to use, or an empty text when it uses none."""
    if not policy.enabled("AllowMemoryService"):
        return ""
    return os.getenv("Drover__Memory__Provider", "").strip().lower()


class MemoryRefused(OSError):
    """The memory service answered with an error status; the status says why, no content."""

    def __init__(self, status: int) -> None:
        super().__init__("Memory service refused operation")
        self.status = status


@dataclass(frozen=True, slots=True)
class Honcho:
    transport: SecureTransport
    key: str | None = field(default=None, repr=False)
    limit: int = 1048576
    timeout: int = 5
    recall_timeout: int = 5
    maximum: int = 4000
    # Sessions this process set up, and until when it takes them to be so.
    known: dict[str, float] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def load(cls, policy: Policy) -> "Honcho | None":
        provider = _configured(policy)
        if not provider:
            return None
        if provider != "honcho":
            raise ValueError("Unsupported memory provider")
        prefix = "Drover__Memory__Honcho__"
        key = prefix + "ApiKey"
        # Compose passes an unset key as an empty one: an instance with no authentication.
        token = secret(key) if os.getenv(key) or os.getenv(key + "File") else None
        address = os.getenv(prefix + "BaseUrl", "").strip()
        if not address:
            raise ValueError(f"Set {prefix}BaseUrl to the address of the Honcho server")
        limit = int(os.getenv(prefix + "MaxResponseBytes", "1048576"))
        timeout = int(os.getenv("Drover__Memory__RememberTimeoutSeconds", "5"))
        request_timeout = int(os.getenv(prefix + "RequestTimeoutSeconds", "10"))
        recall_timeout = int(os.getenv("Drover__Memory__RecallTimeoutSeconds", "5"))
        maximum = int(os.getenv("Drover__Memory__RecallMaxCharacters", "4000"))
        if min(timeout, request_timeout, limit, recall_timeout, maximum) <= 0 or limit > 8388608:
            raise ValueError("Invalid memory service limits")
        transport = SecureTransport(
            address,
            allow_private_network=policy.enabled("AllowPrivateAddresses"),
            timeout_seconds=request_timeout,
            # It serves every space. A recall that read a late answer to another call would hand one
            # person's facts to another's bot.
            reuse=False,
        )
        return cls(transport, token, limit, timeout, recall_timeout, maximum)

    async def send(
        self, path: str, body: object | None = None, *, missing_ok: bool = False
    ) -> object:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        method = "DELETE" if body is None else "POST"
        async with self.transport.stream(method, path, headers=headers, body=body) as reply:
            if reply.status == 404 and missing_ok:
                return None
            if not 200 <= reply.status < 300:
                raise MemoryRefused(reply.status)
            if method == "DELETE":
                return None
            raw = bytearray()
            async for chunk in reply.content.iter_chunked(65536):
                if len(raw) + len(chunk) > self.limit:
                    raise ValueError("Memory response too large")
                raw.extend(chunk)
            result: object = json.loads(raw)
            if result is None:
                raise ValueError("Invalid memory response")
            return result

    async def forget(self, space: UUID, person: UUID, thread: UUID | None) -> None:
        root = workspace(space, person)
        if thread is not None:
            self.known.pop(f"{root}/sessions/{thread.hex}", None)
            await self.send(f"{root}/sessions/{thread.hex}", missing_ok=True)
            return
        # Deletions change pagination. Drain page one, bounding retries on stale responses.
        previous: set[UUID] = set()
        for _ in range(101):
            page = await self.send(f"{root}/sessions/list?size=25", {}, missing_ok=True)
            if page is None:
                return
            if (
                not isinstance(page, dict)
                or not isinstance(items := page.get("items"), list)
                or len(items) > 25
            ):
                raise ValueError("Invalid memory sessions page")
            if not items:
                await self.send(root, missing_ok=True)
                return
            current: set[UUID] = set()
            for item in items:
                if (
                    not isinstance(item, dict)
                    or not isinstance(raw := item.get("id"), str)
                    or len(raw) != 32
                ):
                    raise ValueError("Invalid session")
                session = UUID(raw)
                if session.hex != raw.lower() or session in previous or session in current:
                    raise ValueError("Unexpected session")
                current.add(session)
            for session in current:
                await self.send(f"{root}/sessions/{session.hex}", missing_ok=True)
            previous = current
        raise OSError("More sessions remain to be forgotten")

    async def remember(
        self, space: UUID, person: UUID, bot: UUID, thread: UUID, turns: list[tuple[UUID, str, str]]
    ) -> None:
        root = workspace(space, person)
        session = f"{root}/sessions/{thread.hex}"
        # Forgotten until every message is taken, so a failure sets the session up again next time.
        until = self.known.pop(session, 0.0)
        if until < time.monotonic():
            await self.send(
                f"{root}/sessions",
                {
                    "id": thread.hex,
                    "peers": {
                        person.hex: {"observe_me": True, "observe_others": False},
                        bot.hex: {"observe_me": False, "observe_others": True},
                    },
                    "configuration": {"summary": {"enabled": False}},
                },
            )
            until = time.monotonic() + _KNOWN_SECONDS
        messages = [
            {
                "peer_id": speaker.hex,
                "content": text[start : start + _MESSAGE_CHARACTERS],
                "created_at": at,
            }
            for speaker, text, at in turns
            for start in range(0, len(text), _MESSAGE_CHARACTERS)
        ]
        # The service echoes what it is sent, so a batch is small enough for the response limit.
        for start in range(0, len(messages), 4):
            await self.send(f"{session}/messages", {"messages": messages[start : start + 4]})
        if len(self.known) >= _KNOWN_LIMIT:
            self.known.clear()
        self.known[session] = until

    async def recall(
        self, space: UUID, person: UUID, bot: UUID, sources: list[UUID], query: str, maximum: int
    ) -> str:
        if not sources or maximum <= 0:
            return ""
        root = workspace(space, person)
        count = min(25, max(1, maximum // 120))
        search = query[:_SEARCH_CHARACTERS] if count > 1 and query.strip() else None
        data = await self.send(
            f"{root}/peers/{bot.hex}/representation",
            {
                "target": person.hex,
                "filters": {"session_id": [item.hex for item in sources[:1000]]},
                "search_query": search,
                "search_top_k": max(1, count // 3) if search else None,
                "include_most_frequent": count >= (3 if search else 2),
                "max_conclusions": count,
            },
            missing_ok=True,
        )
        if data is None:
            return ""
        if not isinstance(data, dict) or not isinstance(text := data.get("representation"), str):
            raise ValueError("Invalid memory representation")  # noqa: TRY004 - a malformed reply
        # The service names people by the IDs it was given, which mean nothing to the bot.
        named = text.replace(person.hex, "the person").replace(bot.hex, "you")
        return bounded(observations(named), maximum)
