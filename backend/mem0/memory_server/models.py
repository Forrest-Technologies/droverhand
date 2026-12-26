"""The two model calls, sent to DroverHand's private address. This server holds no provider key."""

import http.client
import json
import threading
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urlsplit

_EMBED_CHARACTERS: Final = 8_000
# DroverHand takes requests of up to 1 MiB, and a character may be four bytes.
_INPUTS_AT_ONCE: Final = 24
_ANSWER_TOKENS: Final = 8_000
_MAX_ANSWER_BYTES: Final = 32 * 1024 * 1024


class ModelsUnavailable(Exception):
    """No model can answer now, whatever is asked: none is chosen, or the address is silent."""


class ModelFailed(Exception):
    """The model did not answer this request."""


@dataclass(frozen=True, slots=True)
class Vectors:
    model: str
    """Tells two embedding models apart without naming them. Their vectors are never compared."""

    values: list[list[float]]


@dataclass(slots=True)
class Models:
    url: str
    key: str = field(repr=False)
    timeout: float = 150.0
    available: bool | None = None
    """What the last request found. None before the first one."""

    embedding: str = ""
    """The embedding model that answered last."""

    def _post(self, path: str, body: object, timeout: float) -> dict[str, Any]:
        address = urlsplit(self.url)
        secure = address.scheme == "https"
        kind = http.client.HTTPSConnection if secure else http.client.HTTPConnection
        connection = kind(str(address.hostname), address.port, timeout=timeout)
        try:
            connection.request(
                "POST",
                address.path + path,
                json.dumps(body, ensure_ascii=False).encode(),
                {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
            )
            reply = connection.getresponse()
            raw = reply.read(_MAX_ANSWER_BYTES + 1)
        except (OSError, http.client.HTTPException) as error:
            self.available = False
            raise ModelsUnavailable(type(error).__name__) from None
        finally:
            connection.close()
        if reply.status in (401, 404, 429, 503):
            # Busy is not away, but both mean: the same request later.
            self.available = reply.status == 429
            raise ModelsUnavailable(f"status {reply.status}")
        self.available = True
        if reply.status != 200 or len(raw) > _MAX_ANSWER_BYTES:
            raise ModelFailed(f"status {reply.status}")
        try:
            answer = json.loads(raw)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise ModelFailed("unreadable answer")
        return answer

    def chat(self, messages: list[dict[str, str]]) -> str:
        """The JSON object the model answers with, as text."""
        answer = self._post(
            "/chat/completions",
            {
                "model": "memory",
                "messages": messages,
                "max_tokens": _ANSWER_TOKENS,
                "response_format": {"type": "json_object"},
            },
            self.timeout,
        )
        try:
            choice = answer["choices"][0]
            text, reason = choice["message"]["content"], choice["finish_reason"]
        except (KeyError, IndexError, TypeError):
            raise ModelFailed("unreadable answer") from None
        if not isinstance(text, str) or reason == "length":
            raise ModelFailed("cut answer")
        return text

    def embed(self, texts: list[str], timeout: float | None = None) -> Vectors:
        model = ""
        values: list[list[float]] = []
        for start in range(0, len(texts), _INPUTS_AT_ONCE):
            batch = [
                text[:_EMBED_CHARACTERS] or " " for text in texts[start : start + _INPUTS_AT_ONCE]
            ]
            answer = self._post(
                "/embeddings", {"model": "memory", "input": batch}, timeout or self.timeout
            )
            try:
                named = str(answer["model"])
                made = [[float(number) for number in item["embedding"]] for item in answer["data"]]
            except (KeyError, TypeError, ValueError):
                raise ModelFailed("unreadable answer") from None
            if len(made) != len(batch) or (model and named != model):
                raise ModelFailed("the vectors do not fit")
            model = named
            values += made
        self.embedding = model
        return Vectors(model, values)


@dataclass(slots=True)
class Session:
    """The models as one piece of work uses them: one embedding model throughout, and the first
    failure kept, because Mem0 logs some failures and goes on without the fact."""

    models: Models
    timeout: float | None = None
    model: str = ""
    failure: Exception | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def chat(self, messages: list[dict[str, str]]) -> str:
        try:
            return self.models.chat(messages)
        except Exception as error:
            self.failure = self.failure or error
            raise

    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            found = self.models.embed(texts, self.timeout)
            with self._lock:
                if self.model and self.model != found.model:
                    raise ModelFailed("the model changed")
                self.model = found.model
            return found.values
        except Exception as error:
            self.failure = self.failure or error
            raise
