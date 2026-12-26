"""Mem0, given this server's models and store. The only module that knows Mem0's types."""

import asyncio
import json
import logging
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Final

from memory_server import absent
from memory_server.models import ModelFailed, Models, Session
from memory_server.store import Fact, Found, Scope, Store, Turn

absent.install()

from mem0.embeddings.base import EmbeddingBase
from mem0.llms.base import LLMBase
from mem0.memory.main import Memory
from mem0.vector_stores.base import VectorStoreBase

# Mem0 writes memories, prompts and provider replies to its log.
logging.getLogger("mem0").setLevel(logging.CRITICAL + 1)

# How much one extraction reads. A longer turn is read in parts.
_MESSAGE_CHARACTERS: Final = 20_000
_PART_CHARACTERS: Final = 60_000
_RECALL_SECONDS: Final = 3.0
# Mem0 takes today for the day of every message, and one may wait days for its models.
_INSTRUCTIONS: Final = """The new messages were said on {date}. That is their observation date: read \
words such as "yesterday" or "next week" from that day and not from the current date.
Write each memory in the language of the words it comes from."""


class _Embedder(EmbeddingBase):  # type: ignore[misc]  # Mem0 ships no types
    def __init__(self, session: Session) -> None:
        self.session = session

    def embed(self, text: str, memory_action: str | None = None) -> list[float]:
        return self.session.embed([text])[0]

    def embed_batch(self, texts: list[str], memory_action: str = "add") -> list[list[float]]:
        return self.session.embed(texts) if texts else []


class _Extractor(LLMBase):  # type: ignore[misc]  # Mem0 ships no types
    def __init__(self, session: Session) -> None:
        self.session = session

    def generate_response(self, messages: list[dict[str, str]], **_: object) -> str:
        text = self.session.chat(messages)
        # Mem0 reads an answer it cannot parse as "nothing to remember", so it is checked first.
        try:
            answer = json.loads(text[text.find("{") : text.rfind("}") + 1], strict=False)
            valid = isinstance(answer, dict) and isinstance(answer.get("memory"), list)
        except ValueError:
            valid = False
        if not valid:
            self.session.failure = ModelFailed("unreadable facts")
            raise self.session.failure
        return json.dumps(answer)


class _NoHistory:
    """Mem0's history file and last messages. Nothing is kept, so nothing is left to forget."""

    def get_last_messages(self, *_: object, **__: object) -> list[dict[str, str]]:
        return []

    def save_messages(self, *_: object, **__: object) -> None: ...

    def batch_add_history(self, *_: object, **__: object) -> None: ...


class _View(VectorStoreBase):  # type: ignore[misc]  # Mem0 ships no types
    """The store as one call to Mem0 sees it. What Mem0 inserts is held here until the whole turn
    is read, then kept in one transaction."""

    def __init__(
        self,
        store: Store,
        session: Session,
        user: str,
        agents: Sequence[str],
        runs: Sequence[str],
    ) -> None:
        self.store = store
        self.session = session
        self.user = user
        self.agents = agents
        self.runs = runs
        self.held: list[Fact] = []
        self.loop = asyncio.get_running_loop()

    def _wait[T](self, work: Coroutine[Any, Any, T]) -> T:
        return asyncio.run_coroutine_threadsafe(work, self.loop).result()

    def search(
        self,
        query: str,
        vectors: list[float],
        top_k: int = 5,
        filters: dict[str, object] | None = None,
    ) -> list[SimpleNamespace]:
        # The scope is this view's own, whatever the filters say.
        found = self._wait(
            self.store.nearest(
                self.user, self.agents, self.runs, self.session.model, vectors, top_k
            )
        )
        return [
            SimpleNamespace(
                id=item.id,
                score=item.score,
                payload={
                    "data": item.text,
                    "hash": item.hash,
                    "created_at": item.learned_at.isoformat(),
                },
            )
            for item in found
        ]

    def insert(
        self,
        vectors: list[list[float]],
        payloads: list[dict[str, Any]] | None = None,
        ids: list[str] | None = None,
    ) -> None:
        for vector, payload, identity in zip(vectors, payloads or [], ids or [], strict=True):
            learned_at = datetime.fromisoformat(payload["created_at"])
            self.held.append(Fact(identity, payload["data"], payload["hash"], learned_at, vector))

    def _unused(self, *_: object, **__: object) -> Any:
        raise NotImplementedError("Mem0 is not asked to do this here")

    create_col = delete = update = get = list_cols = delete_col = col_info = _unused
    list = reset = _unused


class _Mem0(Memory):  # type: ignore[misc]  # Mem0 ships no types
    def __init__(self, view: _View, session: Session) -> None:
        # Not Mem0's own set-up, which opens a history file and builds clients from a configuration.
        self.config = SimpleNamespace(llm=SimpleNamespace(config={}))
        self.embedding_model = _Embedder(session)
        self.llm = _Extractor(session)
        self.vector_store = view
        self.db = _NoHistory()
        self.collection_name = "facts"
        self.api_version = "v1.1"
        self.custom_instructions = None
        self.reranker = None
        self._entity_store = None


def parts(messages: Sequence[dict[str, str]]) -> list[list[dict[str, str]]]:
    """The messages in groups that one extraction can read."""
    groups: list[list[dict[str, str]]] = [[]]
    size = 0
    for message in messages:
        text = message["content"]
        for start in range(0, len(text), _MESSAGE_CHARACTERS):
            piece = text[start : start + _MESSAGE_CHARACTERS]
            if groups[-1] and size + len(piece) > _PART_CHARACTERS:
                groups.append([])
                size = 0
            groups[-1].append({"role": message["role"], "content": piece})
            size += len(piece)
    return [group for group in groups if group]


def _read(view: _View, session: Session, scope: Scope, turn: Turn) -> None:
    for group in parts(turn.messages):
        try:
            _Mem0(view, session).add(
                group,
                # All three, so a fact never rests on what another conversation said.
                user_id=scope.user,
                agent_id=scope.agent,
                run_id=scope.run,
                metadata={"created_at": turn.said_at.isoformat()},
                prompt=_INSTRUCTIONS.format(date=turn.said_at.date().isoformat()),
            )
        except Exception as error:  # noqa: BLE001 - raised again, as what caused it.
            raise session.failure or error from None
        # Mem0 goes on after some failures. A fact lost that way would never be missed.
        if session.failure is not None:
            raise session.failure


@dataclass(frozen=True, slots=True)
class Engine:
    store: Store
    models: Models

    async def learn(self, turn: Turn) -> bool:
        """Take the facts out of a turn and keep them. False when it was forgotten meanwhile."""
        scope, session = turn.scope, Session(self.models)
        view = _View(self.store, session, scope.user, [scope.agent], [scope.run])
        await asyncio.to_thread(_read, view, session, scope, turn)
        return await self.store.finish(turn, session.model, view.held)

    async def recall(
        self, user: str, agents: Sequence[str], runs: Sequence[str], query: str, limit: int
    ) -> list[Found]:
        """Facts about the question, filled up with the newest ones, in order of time, newest
        first."""
        found: dict[str, Found] = {}
        if query.strip():
            session = Session(self.models, timeout=_RECALL_SECONDS)
            view = _View(self.store, session, user, agents, runs)
            try:
                results = await asyncio.to_thread(
                    _Mem0(view, session).search,
                    query,
                    # The rest is for what is new, which the question may not name.
                    top_k=max(1, limit * 2 // 3),
                    filters={"user_id": user},
                )
            except Exception:
                # Without a model the newest facts still help. Anything else is a fault.
                if session.failure is None:
                    raise
            else:
                for item in results["results"]:
                    learned_at = datetime.fromisoformat(item["created_at"])
                    found[item["id"]] = Found(
                        item["id"], item["memory"], item["hash"], learned_at, item["score"]
                    )
        for fact in await self.store.newest(user, agents, runs, limit):
            if len(found) >= limit:
                break
            found.setdefault(fact.id, fact)
        return sorted(found.values(), key=lambda fact: fact.learned_at, reverse=True)

    async def renew(self) -> None:
        """Make the vectors again that another embedding model made."""
        current = (await asyncio.to_thread(self.models.embed, ["memory"])).model
        while old := await self.store.outdated(current, 64):
            made = await asyncio.to_thread(self.models.embed, [text for _, text in old])
            if made.model != current:
                raise ModelFailed("the model changed")
            await self.store.renew(
                current, [(item[0], vector) for item, vector in zip(old, made.values, strict=True)]
            )
