"""The private HTTP form, and the loops that turn what was said into facts.

POST /v1/turns    words of one conversation; answered before they are read
POST /v1/recall   facts from the conversations named, for the bots named
POST /v1/forget   one conversation, or everything about a person
GET  /v1/status   whether the models answer
GET  /health      whether the database answers; needs no key
"""

import asyncio
import contextlib
import hmac
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, ValidationError
from pydantic import Field as Limit
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from memory_server.engine import Engine
from memory_server.models import ModelsUnavailable
from memory_server.store import Scope, Store

_LOG = logging.getLogger(__name__)
_MAX_BODY_BYTES: Final = 8 * 1024 * 1024
_READERS: Final = 2
_IDLE_SECONDS: Final = 30.0
# How long nothing is asked of the models after they were not there.
_AWAY_SECONDS: Final = 30
_TIDY_SECONDS: Final = 3_600.0

type Identity = Annotated[str, StringConstraints(pattern=r"\A[0-9a-f]{32}\z")]
type Answer = Callable[[Request], Awaitable[Response]]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Message(_Body):
    role: Literal["user", "assistant"]
    content: str
    at: AwareDatetime


class Turns(_Body):
    user_id: Identity
    agent_id: Identity
    run_id: Identity
    messages: Annotated[list[Message], Limit(min_length=1, max_length=1_000)]


class Recall(_Body):
    user_id: Identity
    agent_ids: Annotated[list[Identity], Limit(min_length=1, max_length=10_000)]
    run_ids: Annotated[list[Identity], Limit(max_length=10_000)]
    query: str
    limit: Annotated[int, Limit(ge=1, le=100)]


class Forget(_Body):
    user_id: Identity
    run_id: Identity | None


class _TooLarge(Exception):
    pass


async def _read(request: Request) -> bytes:
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > _MAX_BODY_BYTES:
            raise _TooLarge
    return bytes(raw)


@dataclass(slots=True)
class Service:
    store: Store
    engine: Engine
    key: str = field(repr=False)
    _wake: asyncio.Event = field(default_factory=asyncio.Event)
    _away_until: float = 0.0
    _renewed: str = ""
    _tidied_at: float = float("-inf")
    _said_waiting: bool = False

    async def turns(self, request: Request) -> Response:
        body = Turns.model_validate_json(await _read(request))
        messages = [
            {"role": item.role, "content": item.content, "at": item.at.isoformat()}
            for item in body.messages
            if item.content.strip()
        ]
        if messages:
            scope = Scope(body.user_id, body.agent_id, body.run_id)
            await self.store.accept(scope, messages, max(item.at for item in body.messages))
            self._wake.set()
        return Response(status_code=202)

    async def recall(self, request: Request) -> Response:
        body = Recall.model_validate_json(await _read(request))
        facts = await self.engine.recall(
            body.user_id, body.agent_ids, body.run_ids, body.query, body.limit
        )
        return JSONResponse(
            {
                "facts": [
                    {"text": fact.text, "learned_at": fact.learned_at.isoformat()} for fact in facts
                ]
            }
        )

    async def forget(self, request: Request) -> Response:
        body = Forget.model_validate_json(await _read(request))
        await self.store.forget(body.user_id, body.run_id)
        return Response(status_code=204)

    async def status(self, request: Request) -> Response:
        await self.store.ready()
        return JSONResponse({"models": self.engine.models.available is True})

    async def health(self, request: Request) -> Response:
        try:
            await self.store.ready()
        except Exception:  # noqa: BLE001 - whatever it is, the server is not ready.
            return Response(status_code=503)
        return Response(status_code=200)

    def _private(self, answer: Answer) -> Answer:
        async def guarded(request: Request) -> Response:
            given = request.headers.getlist("authorization")
            wanted = b"Bearer " + self.key.encode()
            if len(given) != 1 or not hmac.compare_digest(given[0].encode(), wanted):
                return Response(status_code=401)
            try:
                return await answer(request)
            except _TooLarge:
                return Response(status_code=413)
            except ValidationError:
                # What was wrong could quote what was said.
                return Response(status_code=400)
            except Exception as error:  # noqa: BLE001 - a traceback could hold what was said.
                _LOG.warning("%s failed (%s)", request.url.path, type(error).__name__)
                return Response(status_code=503)

        return guarded

    def app(self) -> Starlette:
        @contextlib.asynccontextmanager
        async def running(_: Starlette) -> AsyncIterator[None]:
            tasks = [asyncio.create_task(self._reading()) for _ in range(_READERS)]
            tasks.append(asyncio.create_task(self._keeping()))
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        return Starlette(
            routes=[
                Route("/v1/turns", self._private(self.turns), methods=["POST"]),
                Route("/v1/recall", self._private(self.recall), methods=["POST"]),
                Route("/v1/forget", self._private(self.forget), methods=["POST"]),
                Route("/v1/status", self._private(self.status), methods=["GET"]),
                Route("/health", self.health, methods=["GET"]),
            ],
            lifespan=running,
        )

    def _waiting(self, error: ModelsUnavailable) -> None:
        # Said once, because it stays so until somebody chooses models.
        if not self._said_waiting:
            _LOG.info("Memory waits for its models (%s)", error)
            self._said_waiting = True

    async def step(self) -> bool:
        """Read one turn. False when there is none to read now."""
        clock = asyncio.get_running_loop().time
        if clock() < self._away_until or (turn := await self.store.take()) is None:
            return False
        try:
            await self.engine.learn(turn)
            self._said_waiting = False
        except ModelsUnavailable as error:
            self._waiting(error)
            self._away_until = clock() + _AWAY_SECONDS
            await self.store.wait(turn, _AWAY_SECONDS)
        except Exception as error:  # noqa: BLE001 - one turn must not stop the others.
            _LOG.warning("A turn was not read (%s)", type(error).__name__)
            await self.store.fail(turn)
        return True

    async def _reading(self) -> None:
        while True:
            self._wake.clear()
            try:
                if await self.step():
                    continue
            except Exception as error:  # noqa: BLE001 - the database may be away for a while.
                _LOG.warning("Memory could not look for work (%s)", type(error).__name__)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), _IDLE_SECONDS)

    async def keep(self) -> None:
        """Drop what waited too long, and follow a change of the embedding model."""
        now = asyncio.get_running_loop().time()
        if now - self._tidied_at >= _TIDY_SECONDS:
            await self.store.tidy()
            self._tidied_at = now
        models = self.engine.models
        if models.available is not True or models.embedding != self._renewed:
            await self.engine.renew()
            self._renewed = models.embedding
            self._said_waiting = False

    async def _keeping(self) -> None:
        while True:
            try:
                await self.keep()
            except ModelsUnavailable as error:
                self._waiting(error)
            except Exception as error:  # noqa: BLE001 - tried again a little later.
                _LOG.info("Memory was not tidied (%s)", type(error).__name__)
            await asyncio.sleep(_IDLE_SECONDS)
