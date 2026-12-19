"""Operator-configured Honcho v3 transport for private conversation memory."""

import hashlib
import json
import os
from dataclasses import dataclass, field
from uuid import UUID

from drover.config import secret
from drover.policy import Policy
from drover.providers.transport import SecureTransport


def workspace(space: UUID, person: UUID) -> str:
    digest = hashlib.sha256(space.bytes + person.bytes).digest()
    # The original adapter constructs a Guid from a little-endian byte array.
    return f"/v3/workspaces/{UUID(bytes_le=digest[:16]).hex}"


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

    @classmethod
    def load(cls, policy: Policy) -> "Honcho | None":
        provider = os.getenv("Drover__Memory__Provider", "").strip().lower()
        if not provider or not policy.enabled("AllowMemoryService"):
            return None
        if provider != "honcho":
            raise ValueError("Unsupported memory provider")
        prefix = "Drover__Memory__Honcho__"
        key = prefix + "ApiKey"
        token = secret(key) if key in os.environ or key + "File" in os.environ else None
        limit = int(os.getenv(prefix + "MaxResponseBytes", "1048576"))
        timeout = int(os.getenv("Drover__Memory__RememberTimeoutSeconds", "5"))
        request_timeout = int(os.getenv(prefix + "RequestTimeoutSeconds", "10"))
        recall_timeout = int(os.getenv("Drover__Memory__RecallTimeoutSeconds", "5"))
        maximum = int(os.getenv("Drover__Memory__RecallMaxCharacters", "4000"))
        if min(timeout, request_timeout, limit, recall_timeout, maximum) <= 0 or limit > 8388608:
            raise ValueError("Invalid memory service limits")
        transport = SecureTransport(
            os.environ[prefix + "BaseUrl"].strip(),
            allow_private_network=policy.enabled("AllowPrivateAddresses"),
            timeout_seconds=request_timeout,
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
        batch = []
        for speaker, text, at in turns:
            for start in range(0, len(text), 25000):
                batch.append(
                    {
                        "peer_id": speaker.hex,
                        "content": text[start : start + 25000],
                        "created_at": at,
                    }
                )
                if len(batch) == 4:
                    await self.send(f"{root}/sessions/{thread.hex}/messages", {"messages": batch})
                    batch = []
        if batch:
            await self.send(f"{root}/sessions/{thread.hex}/messages", {"messages": batch})

    async def recall(
        self, space: UUID, person: UUID, bot: UUID, sources: list[UUID], query: str, maximum: int
    ) -> str:
        if not sources or maximum <= 0:
            return ""
        root = workspace(space, person)
        count = min(25, max(1, maximum // 120))
        search = query[:25000] if count > 1 and query.strip() else None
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
        return text.strip()[:maximum]
