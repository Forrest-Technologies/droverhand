"""A private address where a memory service reaches the models the server owner chose.

The service has one secret and no provider key. It sends the two requests of the compatible form,
chat completions and embeddings, on a port of their own that is never published and never served
beside the application. The model, the address and the key come from the saved choice, whatever a
request names. A refusal is a fixed sentence: nothing of a provider's reply is repeated or logged.
"""

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Final, cast
from uuid import uuid4

import uvicorn
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

from drover.agents.completion import Completion, Role, complete
from drover.config import secret
from drover.data import DatabasePool
from drover.memory.model_choice import (
    Chosen,
    ModelUnavailable,
    load_chosen,
    record_chat,
    record_embedding,
)
from drover.models.embeddings import EmbeddingOptions, EmbeddingService
from drover.policy import Policy
from drover.providers import ProviderClientFactory, ProviderError
from drover.sandboxes.network_guard import SandboxRange, guard_connections
from drover.startup import SettingError
from drover.vault import Vault

_LOG = logging.getLogger(__name__)
PORT_SETTING: Final = "Drover__Memory__Relay__Port"
SECRET_SETTING: Final = "Drover__Memory__Relay__Secret"  # noqa: S105 (a setting's name)
_SHORTEST_SECRET = 32

MAX_BODY_BYTES: Final = 1024 * 1024
MAX_OUTPUT_TOKENS: Final = 8000
MAX_MESSAGES: Final = 200
MAX_INPUTS: Final = 100
BODY_SECONDS: Final = 15.0
CALL_SECONDS: Final = 120.0
CHATS_AT_ONCE: Final = 4
EMBEDDINGS_AT_ONCE: Final = 8
_CONNECTIONS = 64
_DEFAULT_OUTPUT_TOKENS = 2000
_STOP_SECONDS = 5

# Named by the caller and decided here, so a request that names others changes nothing.
_IGNORED = frozenset({"model", "base_url", "api_key"})
# Checked, then left to the model: the caller does not know which model was chosen, and several
# refuse a request that sets them.
_SAMPLING = {"temperature": 2, "top_p": 1}
_CHAT_FIELDS = (
    _IGNORED
    | _SAMPLING.keys()
    | {"messages", "max_tokens", "max_completion_tokens", "response_format"}
)
_EMBEDDING_FIELDS = _IGNORED | {"input", "encoding_format", "dimensions"}
_JSON_ONLY = "Answer with one JSON object and nothing else."


class _Refused(Exception):
    def __init__(self, status: int, message: str, code: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def _invalid(message: str) -> _Refused:
    return _Refused(400, message, "invalid_request")


@dataclass(frozen=True, slots=True)
class ChatRequest:
    messages: tuple[tuple[Role, str], ...]
    max_tokens: int
    json_object: bool


@dataclass(frozen=True, slots=True)
class EmbeddingsRequest:
    inputs: tuple[str, ...]
    dimensions: int | None


def read_chat(body: Mapping[str, object]) -> ChatRequest:
    _only(body, _CHAT_FIELDS)
    given = body.get("messages")
    if not isinstance(given, list) or not 0 < len(given) <= MAX_MESSAGES:
        raise _invalid(f"messages must be a list of 1 to {MAX_MESSAGES} messages.")
    messages: list[tuple[Role, str]] = []
    for item in given:
        role, text = (
            (item["role"], item["content"])
            if isinstance(item, dict) and item.keys() == {"role", "content"}
            else (None, None)
        )
        if role not in ("system", "user", "assistant") or not isinstance(text, str):
            raise _invalid("A message has a role (system, user or assistant) and a text content.")
        messages.append((cast("Role", role), text))
    for name, most in _SAMPLING.items():
        value = body.get(name)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= most
        ):
            raise _invalid(f"{name} must be a number from 0 to {most}.")
    form = body.get("response_format")
    if form not in (None, {"type": "text"}, {"type": "json_object"}):
        raise _invalid("response_format must be text or json_object.")
    asked = [
        value
        for name in ("max_tokens", "max_completion_tokens")
        if (value := _whole(body, name)) is not None
    ]
    return ChatRequest(
        tuple(messages),
        min([MAX_OUTPUT_TOKENS, *(asked or [_DEFAULT_OUTPUT_TOKENS])]),
        form == {"type": "json_object"},
    )


def read_embeddings(body: Mapping[str, object]) -> EmbeddingsRequest:
    _only(body, _EMBEDDING_FIELDS)
    given = body.get("input")
    inputs = [given] if isinstance(given, str) else given
    if (
        not isinstance(inputs, list)
        or not 0 < len(inputs) <= MAX_INPUTS
        or not all(isinstance(text, str) and text for text in inputs)
    ):
        raise _invalid(f"input must be a text, or a list of 1 to {MAX_INPUTS} texts.")
    if body.get("encoding_format") not in (None, "float"):
        raise _invalid("encoding_format must be float.")
    return EmbeddingsRequest(tuple(inputs), _whole(body, "dimensions"))


def _only(body: Mapping[str, object], known: frozenset[str]) -> None:
    if body.keys() - known:
        # The names are the caller's own words, so they are not repeated.
        raise _invalid(f"Only these fields are taken: {', '.join(sorted(known - _IGNORED))}.")


def _whole(body: Mapping[str, object], name: str) -> int | None:
    value = body.get(name)
    if value is None:
        return None
    if type(value) is not int or value < 1:
        raise _invalid(f"{name} must be a whole number of 1 or more.")
    return value


@dataclass(slots=True)
class _Places:
    """How many calls of one kind may be under way. A full one refuses at once: a queue here would
    only outlive the caller's own patience."""

    most: int
    taken: int = 0

    @contextlib.contextmanager
    def take(self) -> Iterator[None]:
        if self.taken >= self.most:
            raise _Refused(429, "Too many requests at once. Try again shortly.", "busy")
        self.taken += 1
        try:
            yield
        finally:
            self.taken -= 1


@dataclass(slots=True)
class ModelRelay:
    """The ASGI application of the private port."""

    pool: DatabasePool
    vault: Vault | None
    policy: Policy
    secret: str = field(repr=False)
    embeddings: EmbeddingService
    call_seconds: float = field(default_factory=lambda: CALL_SECONDS)
    _chats: _Places = field(default_factory=lambda: _Places(CHATS_AT_ONCE))
    _embeddings: _Places = field(default_factory=lambda: _Places(EMBEDDINGS_AT_ONCE))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await (await self._respond(scope, receive))(scope, receive, send)

    async def _respond(self, scope: Scope, receive: Receive) -> Response:
        # Before the path and the body: without the secret, every address answers the same nothing.
        if not self._admits(scope):
            return Response(status_code=401)
        answer = {"/v1/chat/completions": self._chat, "/v1/embeddings": self._embed}.get(
            scope["path"]
        )
        if answer is None or scope["method"] != "POST":
            return Response(status_code=404)
        try:
            return await self._answer(answer, receive)
        except _Refused as refused:
            return _refusal(refused)

    async def _answer(
        self,
        answer: Callable[[Mapping[str, object]], Awaitable[dict[str, object]]],
        receive: Receive,
    ) -> Response:
        body = await _read_body(receive)
        try:
            return JSONResponse(await answer(body))
        except _Refused:
            raise
        except ModelUnavailable as unavailable:
            raise _Refused(503, str(unavailable), "no_memory_model") from None
        except TimeoutError:
            raise _Refused(504, "The model did not answer in time.", "timeout") from None
        except ProviderError as error:
            # The kind only. A provider's words can quote what it was sent.
            _LOG.warning("A model call for memory failed (%s)", getattr(error, "kind", "refused"))
            raise _Refused(502, "The model did not answer.", "model_failed") from None
        except Exception as error:  # noqa: BLE001 (a traceback could hold the text or a key)
            _LOG.warning("A model call for memory failed (%s)", type(error).__name__)
            raise _Refused(500, "The request could not be carried out.", "failed") from None

    def _admits(self, scope: Scope) -> bool:
        given = [value for name, value in scope["headers"] if name == b"authorization"]
        return len(given) == 1 and hmac.compare_digest(given[0], b"Bearer " + self.secret.encode())

    async def _chat(self, body: Mapping[str, object]) -> dict[str, object]:
        asked = read_chat(body)
        with self._chats.take():
            chosen = await load_chosen(self.pool, self.vault, self.policy, "chat")
            async with asyncio.timeout(self.call_seconds):
                result = await _complete(chosen, asked)
            answer = result.answer
            await record_chat(
                self.pool, chosen, answer.input_tokens, answer.output_tokens, answer.cached_tokens
            )
        return {
            "id": f"chatcmpl-{uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "memory",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": answer.text},
                    "finish_reason": "length" if result.cut else "stop",
                }
            ],
            "usage": _tokens(answer.input_tokens, answer.output_tokens),
        }

    async def _embed(self, body: Mapping[str, object]) -> dict[str, object]:
        asked = read_embeddings(body)
        with self._embeddings.take():
            chosen = await load_chosen(self.pool, self.vault, self.policy, "embedding")
            if asked.dimensions not in (None, chosen.dimensions):
                raise _invalid(f"The chosen model makes vectors of {chosen.dimensions} numbers.")
            async with asyncio.timeout(self.call_seconds):
                batch = await self.embeddings.embed(
                    chosen.space, chosen.user, chosen.connection, chosen.model, asked.inputs
                )
            await record_embedding(
                self.pool, chosen.space, chosen.user, chosen.connection, chosen.model, batch
            )
        if batch.dimensions != chosen.dimensions:
            # Kept vectors have the size that was confirmed. Others must not be stored beside them.
            raise _Refused(502, "The model's vectors changed their size.", "size_changed")
        return {
            "object": "list",
            "model": _same_vectors(chosen.model, batch.dimensions),
            "data": [
                {"object": "embedding", "index": index, "embedding": vector}
                for index, vector in enumerate(batch.vectors)
            ],
            "usage": _tokens(batch.input_tokens or 0, 0),
        }


async def _complete(chosen: Chosen, asked: ChatRequest) -> Completion:
    # This provider has no JSON-only reply without a schema, so it is asked for in words.
    in_words = asked.json_object and chosen.kind == "anthropic"
    messages: list[tuple[Role, str]] = [*asked.messages]
    if in_words:
        messages.append(("system", _JSON_ONLY))
    async with ProviderClientFactory.create(chosen.config) as client:
        return await complete(
            client,
            messages,
            asked.max_tokens,
            json_object=asked.json_object and not in_words,
        )


def _same_vectors(model: str, dimensions: int) -> str:
    """One name for each kind of vector, so a memory service knows when to make its own again. It
    does not say which model that is."""
    return "memory-" + hashlib.sha256(f"{model}\n{dimensions}".encode()).hexdigest()[:16]


def _tokens(inputs: int, outputs: int) -> dict[str, int]:
    return {
        "prompt_tokens": inputs,
        "completion_tokens": outputs,
        "total_tokens": inputs + outputs,
    }


async def _read_body(receive: Receive) -> Mapping[str, object]:
    raw = bytearray()
    try:
        async with asyncio.timeout(BODY_SECONDS):
            while True:
                message = await receive()
                if message["type"] != "http.request":
                    raise _invalid("The request ended early.")
                raw += message.get("body", b"")
                if len(raw) > MAX_BODY_BYTES:
                    raise _Refused(413, "The request is too large.", "too_large")
                if not message.get("more_body"):
                    break
    except TimeoutError:
        raise _Refused(408, "The request took too long to arrive.", "timeout") from None
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise _invalid("Send one JSON object.")
    return body


def _refusal(refused: _Refused) -> Response:
    return JSONResponse(
        {"error": {"message": refused.message, "type": refused.code, "code": refused.code}},
        status_code=refused.status,
        # The provider was already asked again where that helps, and a refused choice stays refused
        # until a person changes it. Only a full relay is worth another try.
        headers={"retry-after": "2"} if refused.status == 429 else {"x-should-retry": "false"},
    )


@dataclass(frozen=True, slots=True)
class RelaySettings:
    host: str
    port: int
    secret: str = field(repr=False)

    @classmethod
    def load(cls, env: Mapping[str, str], policy: Policy) -> "RelaySettings | None":
        """None where the relay does not listen: no port is set, or the deployment's
        AllowMemoryService rule forbids a memory service, whatever is set."""
        port = (env.get(PORT_SETTING) or "").strip()
        if not port or not policy.enabled("AllowMemoryService"):
            return None
        taken = {
            env.get("DROVER_PORT", "8080").strip(),
            (env.get("DROVER_EGRESS_PORT") or "").strip(),
        }
        if not port.isdecimal() or not 1 <= int(port) <= 65535 or port in taken:
            raise SettingError(
                f"{PORT_SETTING} must be a port number that nothing else here listens on. "
                "It is private: never publish it."
            )
        try:
            value = secret(SECRET_SETTING)
        except (OSError, ValueError):
            value = ""
        if len(value) < _SHORTEST_SECRET or not value.isascii() or not value.isprintable():
            raise SettingError(
                f"{PORT_SETTING} is set, so exactly one of {SECRET_SETTING} and "
                f"{SECRET_SETTING}File must hold a secret of at least {_SHORTEST_SECRET} "
                "characters, readable by this server alone."
            )
        return cls(env.get("DROVER_BIND", "127.0.0.1"), int(port), value)


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        # The application's own server in this process handles them, and stops this one.
        yield


@contextlib.asynccontextmanager
async def serve_relay(
    settings: RelaySettings | None,
    pool: DatabasePool,
    vault: Vault | None,
    policy: Policy,
    options: EmbeddingOptions,
    sandboxes: SandboxRange | None,
) -> AsyncIterator[int | None]:
    """Serves the relay while the block runs, and gives the port it listens on, or None."""
    if settings is None:
        yield None
        return
    config = uvicorn.Config(
        ModelRelay(
            pool,
            vault,
            policy,
            settings.secret,
            EmbeddingService(pool, vault, policy, options),
        ),
        http="h11",
        ws="none",
        lifespan="off",
        proxy_headers=False,
        access_log=False,
        server_header=False,
        log_config=None,
        limit_concurrency=_CONNECTIONS,
        timeout_graceful_shutdown=_STOP_SECONDS,
    )
    config.load()
    # A sandbox network reaches this container too, and nothing on it may reach the models here.
    config.http_protocol_class = guard_connections(config.http_protocol_class, sandboxes)
    family = socket.AF_INET6 if ":" in settings.host else socket.AF_INET
    try:
        bound = socket.create_server((settings.host, settings.port), family=family)
    except OSError as error:
        raise SettingError(f"{PORT_SETTING} names a port this server cannot listen on.") from error
    server = _Server(config)
    serving = asyncio.create_task(server.serve(sockets=[bound]))
    try:
        yield bound.getsockname()[1]
    finally:
        server.should_exit = True
        await serving
