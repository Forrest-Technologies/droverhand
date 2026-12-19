"""What a live call does beside its audio: words into the conversation, cards, and handed-over work.

Ports VoiceService.RecordExchange, ShowCallCard and DoWork and the words of VoiceCallSession.

A model that hands its work over answers nothing of substance itself: what the person asked becomes
their message, exactly as if they had sent it, and the bot answers it in an ordinary durable run
with its own model, rules, grants, gate, taint and budget. That run is claimed by the worker like
any other; nothing here runs it. This side only posts the message and watches the run's events,
with no transaction open while it waits, and tells the voice what the run came to.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.runs.contracts import UserSignal
from drover.runs.repository import EVENT_PAGE_SIZE, Runs
from drover.runs.signals import Notifications, publish_user_signal
from drover.threads.cards import card, limit
from drover.threads.service import Threads
from drover.voice.speech_text import plain

PROGRESS_PREFIX = "Progress, not the answer:"
STILL_WORKING = f"{PROGRESS_PREFIX} the bot is still working."
# Work that ends sooner than this is answered with no note about its progress.
PROGRESS_AFTER = 4.0
# The least time between two notes about the same work, so the voice is not told of every step.
PROGRESS_EVERY = 10.0
NOTHING_ASKED = "Nothing the person asked for was heard. Ask them to say it again."
WORK_NOT_SENT = "The request could not be given to the bot. Ask the person to try again."
WAITING_FOR_APPROVAL = (
    "The bot needs the person's approval before it goes on. "
    "The request is in the conversation on their screen."
)
WAITING_FOR_TAKEOVER = (
    "The bot needs the person to take over its screen before it goes on. "
    "The request is in the conversation on their screen."
)
WORK_FAILED = "The bot could not finish this. What went wrong is in the conversation."
WORK_STOPPED = "The bot was stopped before it finished."
NO_REPLY = "The bot finished and wrote no reply."
REST_IS_WRITTEN = "The rest of the reply is in the conversation."
CARD_SHOWN = "A card is shown in the conversation."
MAX_SPOKEN_REPLY = 4_000
RUN_STARTED = "The bot started working in this conversation, so the call ended."
CONVERSATION_GONE = "This conversation is no longer available, so the call ended."
BOT_IS_WORKING = "The bot is still working in this conversation. Call when it has finished."
CARD_TOOL = "conversation.show"
CARD_MODEL_NAME = "conversation_show"
CARD_RUN_GUIDANCE = (
    "Inline UI: you have the conversation_show tool to render native UI cards directly in the "
    "conversation.\n"
    'Use conversation_show with kind "board" for stock quotes, metrics, status, and figures, '
    '"table" for\n'
    'comparisons, and "checklist", "form", "choices", or "replies" for progress and interactive '
    "input.\n"
    "A board card is a snapshot of current figures, not an auto-refreshing widget. When asked for "
    "a live or\n"
    "refreshing quote, widget, or dashboard, fetch the current figures and show them now with "
    "conversation_show\n"
    '(kind "board"), and say it is a snapshot that can be refreshed on request.\n'
    "Never build a sandbox HTML page or take screenshots to show a UI unless the person "
    "explicitly asks for a file\n"
    "or a web page."
)
CARD_CALL_GUIDANCE = (
    "During a voice call, calling conversation_show posts the card in chat while you speak a "
    "short summary."
)
_MAX_MESSAGE = 100_000
_MAX_PROGRESS_TITLE = 80
_MAX_CALL_ID = 200
_HEARTBEAT_SECONDS = 1.0
_POLL_SECONDS = 15.0
_CLOSE_SECONDS = 5.0
_LOG = logging.getLogger(__name__)

WRITTEN, RUN_ACTIVE, GONE = "written", "run_active", "gone"

type Clock = Callable[[], float]
type Check = Callable[[TenantWork], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class CallScope:
    """Whose call it is: read from the plan's authorization, never from the client."""

    space_id: UUID
    user_id: UUID
    thread_id: UUID
    bot_id: UUID
    model: str


@dataclass(frozen=True, slots=True)
class CardOutcome:
    write: str
    output: str
    shown: bool


@runtime_checkable
class ReportingWire(Protocol):
    async def report(self, work_id: str, text: str) -> None: ...


class ToolResultWire(Protocol):
    async def send(self, value: Mapping[str, object]) -> None: ...


def progress(doing: str) -> str:
    """A note that the work goes on and what it is doing now, for the voice to mention or leave."""
    return f"{STILL_WORKING} Now: {doing}."


class CallWork:
    """The database side of a call. Every read and write is one short tenant transaction."""

    def __init__(
        self,
        pool: DatabasePool,
        policy: Policy,
        notifications: Notifications | None = None,
        *,
        clock: Clock = time.monotonic,
        heartbeat_seconds: float = _HEARTBEAT_SECONDS,
        poll_seconds: float = _POLL_SECONDS,
    ) -> None:
        self._pool = pool
        self._policy = policy
        self._notifications = notifications or Notifications(pool)
        self._runs = Runs(pool)
        self._clock = clock
        self._heartbeat = heartbeat_seconds
        self._poll = poll_seconds

    def _scope(self, call: CallScope) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(call.space_id, call.user_id))

    async def record_exchange(
        self, call: CallScope, person: str | None, bot: str | None, check: Check
    ) -> str:
        """VoiceService.RecordExchange: what was just said, in one short transaction.

        Either side may be missing. A reply written on a call belongs to no run. If a run has begun
        on the conversation meanwhile, nothing is written, so the conversation never holds two
        writers' messages out of order.
        """
        said = [
            (role, _clip(text))
            for role, text in (("user", person), ("assistant", bot))
            if text is not None and text.strip()
        ]
        if not said:
            return WRITTEN
        async with self._scope(call).begin() as work:
            db = work.connection
            thread = await db.fetchrow(
                """SELECT t.audience_user_id,t.owner_user_id,t.is_main,
                          EXISTS(SELECT 1 FROM runs r WHERE r.thread_id=t.id
                                 AND r.status IN ('queued','running','waiting')) active,
                          (SELECT row(m.id,m.position) FROM messages m WHERE m.thread_id=t.id
                             AND m.position IS NOT NULL AND m.shelved_at IS NULL
                           ORDER BY m.position DESC LIMIT 1) last
                     FROM threads t WHERE t.id=$1 AND t.archived_at IS NULL FOR UPDATE OF t""",
                call.thread_id,
            )
            if thread is None:
                return GONE
            if thread["active"]:
                return RUN_ACTIVE
            try:
                await check(work)
            except Exception:  # noqa: BLE001 - any doubt about the call's standing ends it.
                return GONE
            last = thread["last"]
            parent, position = (last[0], int(last[1])) if last is not None else (None, 0)
            for role, text in said:
                message = uuid7()
                position += 1
                await db.execute(
                    """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                         author_user_id,author_bot_id,parts,parent_id,model)
                       VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)""",
                    message,
                    call.space_id,
                    thread["audience_user_id"],
                    call.thread_id,
                    position,
                    role,
                    call.user_id if role == "user" else None,
                    call.bot_id if role == "assistant" else None,
                    json.dumps([{"type": "text", "text": text}]),
                    parent,
                    call.model if role == "assistant" else None,
                )
                parent = message
            title = person.strip()[:80] if person and person.strip() else None
            await db.execute(
                """UPDATE threads SET last_activity_at=clock_timestamp(),
                     title=CASE WHEN is_main THEN title ELSE coalesce(title,$2) END WHERE id=$1""",
                call.thread_id,
                title,
            )
            owner = thread["owner_user_id"]
            await work.commit()
        await self._changed(call, owner)
        return WRITTEN

    async def show_card(
        self,
        call: CallScope,
        call_id: str,
        name: str,
        arguments: str,
        earlier: int,
        check: Check,
    ) -> CardOutcome:
        """VoiceService.ShowCallCard: the bot's effective grant is read again at call time, and the
        validated card is stored in the conversation beside the spoken reply."""
        if name not in {CARD_TOOL, CARD_MODEL_NAME}:
            return CardOutcome(
                WRITTEN, _tool_error("That tool is not available on this call."), False
            )
        try:
            parsed = json.loads(arguments)
        except ValueError:
            return CardOutcome(
                WRITTEN, _tool_error("Card arguments must be a valid JSON object."), False
            )
        if not isinstance(parsed, dict):
            return CardOutcome(WRITTEN, _tool_error("Card arguments must be a JSON object."), False)
        async with self._scope(call).begin() as work:
            db = work.connection
            thread = await db.fetchrow(
                """SELECT t.audience_user_id,t.owner_user_id,b.status bot_status,
                          EXISTS(SELECT 1 FROM runs r WHERE r.thread_id=t.id
                                 AND r.status IN ('queued','running','waiting')) active,
                          EXISTS(SELECT 1 FROM tools o JOIN effective_grants(t.bot_id) g
                                   ON g.tool_id=o.id AND g.effect='allow'
                                  WHERE o.name=$2 AND o.source_kind='builtin'
                                    AND o.state='available') granted,
                          (SELECT row(m.id,m.position) FROM messages m WHERE m.thread_id=t.id
                             AND m.position IS NOT NULL AND m.shelved_at IS NULL
                           ORDER BY m.position DESC LIMIT 1) last
                     FROM threads t JOIN bots b ON b.id=t.bot_id
                    WHERE t.id=$1 AND t.archived_at IS NULL AND t.bot_id=$3 FOR UPDATE OF t""",
                call.thread_id,
                CARD_TOOL,
                call.bot_id,
            )
            if thread is None:
                return CardOutcome(
                    GONE, _tool_error("This conversation is no longer available."), False
                )
            if thread["active"]:
                return CardOutcome(RUN_ACTIVE, _tool_error(BOT_IS_WORKING), False)
            if thread["bot_status"] != "active":
                return CardOutcome(
                    WRITTEN,
                    _tool_error("This bot is paused or removed, so it cannot show a card."),
                    False,
                )
            if not thread["granted"]:
                return CardOutcome(
                    WRITTEN, _tool_error("This bot is not allowed to show cards."), False
                )
            try:
                await check(work)
            except Exception:  # noqa: BLE001 - any doubt about the call's standing ends it.
                return CardOutcome(
                    GONE, _tool_error("This conversation is no longer available."), False
                )
            most = limit(self._policy, "MaxCardsPerReply")
            if earlier >= most:
                # ConversationCards.Write, which VoiceService runs for a call's cards too.
                return CardOutcome(
                    WRITTEN, _tool_error(f"A reply can show at most {most} cards."), False
                )
            try:
                shown = card(parsed, self._policy)
            except (KeyError, ValueError, TypeError, OverflowError):
                return CardOutcome(
                    WRITTEN,
                    _tool_error("Check the kind, labels, fields and limits for this card."),
                    False,
                )
            tool_call = uuid7()
            normalized = call_id.strip()[:_MAX_CALL_ID] if call_id.strip() else tool_call.hex
            last = thread["last"]
            parent, position = (last[0], int(last[1])) if last is not None else (None, 0)
            asked, answered = uuid7(), uuid7()
            rows = (
                (
                    asked,
                    "assistant",
                    call.bot_id,
                    {
                        "type": "tool_call",
                        "tool_call_id": str(tool_call),
                        "call_id": normalized,
                        "tool_name": CARD_MODEL_NAME,
                        "arguments": parsed,
                    },
                    parent,
                    call.model,
                ),
                (
                    answered,
                    "tool",
                    None,
                    {
                        "type": "tool_result",
                        "tool_call_id": str(tool_call),
                        "call_id": normalized,
                        "is_error": False,
                        "result": shown,
                    },
                    asked,
                    None,
                ),
            )
            for offset, (message, role, author, part, parent_id, model) in enumerate(rows, 1):
                await db.execute(
                    """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,
                         author_bot_id,parts,parent_id,model)
                       VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
                    message,
                    call.space_id,
                    thread["audience_user_id"],
                    call.thread_id,
                    position + offset,
                    role,
                    author,
                    json.dumps([part]),
                    parent_id,
                    model,
                )
            await db.execute(
                "UPDATE threads SET last_activity_at=clock_timestamp() WHERE id=$1", call.thread_id
            )
            owner = thread["owner_user_id"]
            await work.commit()
        await self._changed(call, owner)
        _LOG.info("A live call showed an inline card in thread %s", call.thread_id)
        return CardOutcome(WRITTEN, json.dumps(shown, separators=(",", ":")), True)

    async def do_work(self, call: CallScope, asked: str | None) -> AsyncIterator[str]:
        """VoiceService.DoWork: each item is something for the voice to tell the person.

        That the bot waits for them, that the work goes on (at most one note every
        ``PROGRESS_EVERY``, none before ``PROGRESS_AFTER``), and at the end what the bot replied or
        why there is no reply. Stopping the wait does not stop the run.
        """
        if asked is None or not asked.strip():
            yield NOTHING_ASKED
            return
        try:
            run, posted = await Threads(self._pool, call.space_id, call.user_id).send(
                call.thread_id, _clip(asked), True, policy=self._policy, summary=False
            )
        except Problem as refused:
            _LOG.warning("A live call could not hand its work to the bot: %s", refused.status)
            yield refused.title or WORK_NOT_SENT
            return
        except (asyncpg.PostgresError, OSError) as failed:
            _LOG.warning(
                "A live call could not hand its work to the bot: %s", type(failed).__name__
            )
            yield WORK_NOT_SENT
            return
        # The person's words join the thread's top-level run, which is its own root.
        seen = posted.get("lastEventSeq")
        if not isinstance(seen, int):
            yield WORK_NOT_SENT
            return
        _LOG.info("A live call handed work to run %s in thread %s", run, call.thread_id)
        notes = _Notes(self._clock)
        watched: tuple[UUID, int] | None = (run, seen)
        # A message sent while the bot works can be answered by a run that follows the one it joined.
        while watched is not None:
            run, seen = watched
            async for note in self._watch(call, run, seen, notes):
                yield note
            watched = await self._active_run(call)
        yield await self._outcome(call, run)

    async def _watch(
        self, call: CallScope, root: UUID, seen: int, notes: _Notes
    ) -> AsyncIterator[str]:
        async with self._notifications.run(root) as wake:
            last_read = self._clock()
            read = True
            while True:
                if read:
                    wake.clear()
                    events, ended, _ = await self._runs.tree_page(
                        call.space_id, call.user_id, root, seen
                    )
                    last_read = self._clock()
                    for event, _ in events:
                        seen = event.seq
                        note = notes.happened(event.type, event.data, event.runId == root)
                        if note is not None:
                            yield note
                    if len(events) == EVENT_PAGE_SIZE:
                        continue
                    if ended:
                        return
                note = notes.heartbeat()
                if note is not None:
                    yield note
                try:
                    await asyncio.wait_for(wake.wait(), self._heartbeat)
                    read = True
                except TimeoutError:
                    # A notification can be lost; the table cannot.
                    read = self._clock() - last_read >= self._poll

    async def _active_run(self, call: CallScope) -> tuple[UUID, int] | None:
        async with self._scope(call).begin() as work:
            row = await work.connection.fetchrow(
                """SELECT id,last_event_seq FROM runs WHERE thread_id=$1 AND parent_run_id IS NULL
                     AND status IN ('queued','running','waiting') ORDER BY id LIMIT 1""",
                call.thread_id,
            )
            await work.commit()
        return None if row is None else (row["id"], int(row["last_event_seq"]))

    async def _outcome(self, call: CallScope, run: UUID) -> str:
        """What the run came to, for the voice to say: the reply made plain for speech, or one sentence."""
        async with self._scope(call).begin() as work:
            db = work.connection
            row = await db.fetchrow(
                """SELECT r.status,
                          (SELECT row(m.run_id,m.parts::text) FROM messages m
                            WHERE m.thread_id=r.thread_id AND m.role='assistant'
                              AND m.position IS NOT NULL AND m.shelved_at IS NULL
                            ORDER BY m.position DESC LIMIT 1) reply,
                          ARRAY(SELECT c.result::text FROM tool_calls c
                                 WHERE c.run_id=r.id AND c.status='completed' AND NOT c.is_error
                                   AND c.tool_name IN ($2,$3) AND c.result IS NOT NULL
                                 ORDER BY c.finished_at,c.id) cards
                     FROM runs r WHERE r.id=$1""",
                run,
                CARD_TOOL,
                CARD_MODEL_NAME,
            )
            await work.commit()
        if row is None or row["status"] != "completed":
            return WORK_STOPPED if row is not None and row["status"] == "cancelled" else WORK_FAILED
        reply = row["reply"]
        text = plain(_text_of(reply[1])).strip() if reply is not None and reply[0] == run else ""
        return spoken_outcome(text, [json.loads(value) for value in row["cards"]])

    async def _changed(self, call: CallScope, owner: UUID) -> None:
        for person in dict.fromkeys((call.user_id, owner)):
            with suppress(asyncpg.PostgresError, OSError):
                await publish_user_signal(
                    self._pool,
                    call.space_id,
                    person,
                    UserSignal(kind="thread.changed", threadId=call.thread_id),
                )


class _Notes:
    """When a note that the work goes on is due, and what it names."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._last = clock()
        self._next = PROGRESS_AFTER
        self._doing: str | None = None
        self._waits = False

    def happened(self, kind: str, data: str, at_root: bool) -> str | None:
        if kind == "run.waiting" and at_root:
            why = _waiting(data)
            if why is not None:
                self._waits = True
                return why
        if self._waits:
            # Anything after the wait was told means the work is moving again.
            self._waits = False
            self._last = self._clock()
            self._next = PROGRESS_EVERY
        if kind == "tool.requested":
            self._doing = _progress_title(data)
        return self.heartbeat()

    def heartbeat(self) -> str | None:
        if self._waits or self._clock() - self._last < self._next:
            return None
        note = STILL_WORKING if self._doing is None else progress(self._doing)
        self._last = self._clock()
        self._next = PROGRESS_EVERY
        self._doing = None
        return note


@dataclass(slots=True)
class CallWords:
    """VoiceCallSession's words: what is written to the conversation, when, and the work and cards
    the call starts. Used for calls whose model hands work over or may show a card."""

    work: CallWork
    call: CallScope
    check: Check
    hands_over: bool
    wire: ToolResultWire | None = None
    failure: str | None = None
    exchanges: int = 0
    _person: str | None = None
    _bot: str | None = None
    _speaking_of_work: bool = False
    _cards_in_turn: int = 0
    _works: list[asyncio.Task[None]] = field(default_factory=list)

    async def person_started(self) -> bool:
        """A reply still waiting for the words it answered is written now: they are not coming."""
        self._cards_in_turn = 0
        return await self._write(None, _take(self, "_bot"))

    async def person_said(self, text: str) -> bool:
        self._cards_in_turn = 0
        if self.hands_over:
            return await self._next_exchange(text)
        if self._bot is not None:
            return await self._write(text, _take(self, "_bot"))
        self._person = text if self._person is None else f"{self._person} {text}"
        return True

    async def bot_said(self, text: str) -> bool:
        if self.hands_over:
            # What the model says about handed-over work is the run's reply in other words, and
            # that is already written.
            if not self._speaking_of_work:
                self._bot = text if self._bot is None else f"{self._bot} {text}"
            return True
        if self._person is not None:
            return await self._write(_take(self, "_person"), text)
        # An earlier reply that never got its words is written before this one takes its place.
        written = await self._write(None, _take(self, "_bot"))
        self._bot = text
        return written

    def handed_over(self, work_id: str) -> None:
        """What the person said since the last exchange is what they asked. Work handed over a
        second time for the same words adds nothing while the first is still being done."""
        asked = _take(self, "_person")
        self._bot = None
        self._speaking_of_work = True
        self._works = [task for task in self._works if not task.done() or task.cancelled()]
        if asked is not None or not self._works:
            self._works.append(asyncio.create_task(self._do(work_id, asked)))

    async def tool_requested(self, call_id: str, name: str, arguments: str) -> bool:
        if self._person is not None and not await self._write(_take(self, "_person"), None):
            return False
        outcome = await self.work.show_card(
            self.call, call_id, name, arguments, self._cards_in_turn, self.check
        )
        if outcome.write != WRITTEN:
            self.failure = RUN_STARTED if outcome.write == RUN_ACTIVE else CONVERSATION_GONE
            return False
        if outcome.shown:
            self._cards_in_turn += 1
        if self.wire is not None:
            await self.wire.send(
                {
                    "type": "conversation.item.create",
                    "item": {
                        "type": "function_call_output",
                        "call_id": call_id,
                        "output": outcome.output,
                    },
                }
            )
            await self.wire.send({"type": "response.create"})
        return True

    async def finish(self) -> None:
        """Waiting for a run stops with the call; the run goes on and its reply is in the
        conversation. What the person said last is still theirs to keep."""
        for task in self._works:
            task.cancel()
        await asyncio.gather(*self._works, return_exceptions=True)
        person, bot = _take(self, "_person"), _take(self, "_bot")
        if person is None and bot is None:
            return
        with suppress(asyncpg.PostgresError, OSError, TimeoutError):
            async with asyncio.timeout(_CLOSE_SECONDS):
                if await self.work.record_exchange(self.call, person, bot, self.check) == WRITTEN:
                    self.exchanges += 1

    async def _next_exchange(self, text: str) -> bool:
        """With a model that hands work over, an exchange is only known to be small talk once the
        next one begins, so it is written when the person speaks again."""
        self._speaking_of_work = False
        if self._bot is None:
            self._person = text if self._person is None else f"{self._person} {text}"
            return True
        written = await self._write(_take(self, "_person"), _take(self, "_bot"))
        self._person = text
        return written

    async def _do(self, work_id: str, asked: str | None) -> None:
        wire = self.wire
        try:
            async for outcome in self.work.do_work(self.call, asked):
                if isinstance(wire, ReportingWire):
                    await wire.report(work_id, outcome)
        except (asyncpg.PostgresError, OSError, ValueError) as failed:
            _LOG.warning("Handed-over work on a live call stopped: %s", type(failed).__name__)

    async def _write(self, person: str | None, bot: str | None) -> bool:
        """False when the conversation can no longer take the call's words, which ends the call."""
        if person is None and bot is None:
            return True
        written = await self.work.record_exchange(self.call, person, bot, self.check)
        if written == WRITTEN:
            self.exchanges += 1
            return True
        # The bot is working on what the call handed it: small talk meanwhile is said, not kept.
        if written == RUN_ACTIVE and self.hands_over:
            return True
        self.failure = RUN_STARTED if written == RUN_ACTIVE else CONVERSATION_GONE
        return False


def spoken_outcome(text: str, cards: list[object]) -> str:
    """VoiceService.FormatSpokenOutcome."""
    if not cards:
        if not text:
            return NO_REPLY
        if len(text) > MAX_SPOKEN_REPLY:
            return f"{text[:MAX_SPOKEN_REPLY]}\n\n{REST_IS_WRITTEN}"
        return text
    spoken = (
        text
        or plain(
            "\n\n".join(
                fallback.strip()
                for shown in cards
                if isinstance(shown, dict) and isinstance(fallback := shown.get("fallback"), str)
                if fallback.strip()
            )
        ).strip()
    )
    if not spoken:
        return CARD_SHOWN
    if len(spoken) > MAX_SPOKEN_REPLY:
        return f"{spoken[:MAX_SPOKEN_REPLY]}\n\n{REST_IS_WRITTEN}\n\n{CARD_SHOWN}"
    return f"{spoken}\n\n{CARD_SHOWN}"


def _take(words: CallWords, name: str) -> str | None:
    taken: str | None = getattr(words, name)
    setattr(words, name, None)
    return taken


def _waiting(data: str) -> str | None:
    reason = _field(data, "reason")
    if reason == "awaiting_approval":
        return WAITING_FOR_APPROVAL
    if reason == "awaiting_takeover":
        return WAITING_FOR_TAKEOVER
    return None


def _progress_title(data: str) -> str | None:
    """A tool's title can come from a server outside DroverHand: one short line of it is passed
    on, as a fact."""
    title = _field(data, "title")
    if not isinstance(title, str) or not title.strip():
        title = _field(data, "toolName")
    if not isinstance(title, str):
        return None
    line = " ".join(title.split()).rstrip(".")
    return line[:_MAX_PROGRESS_TITLE] or None


def _field(data: str, name: str) -> object:
    try:
        value = json.loads(data)
    except ValueError:
        return None
    return value.get(name) if isinstance(value, dict) else None


def _text_of(parts: str) -> str:
    try:
        values = json.loads(parts or "[]")
    except ValueError:
        return ""
    return "\n\n".join(
        part["text"].strip()
        for part in values
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
        and part["text"].strip()
    )


def _clip(text: str, length: int = _MAX_MESSAGE) -> str:
    return text.strip()[:length]


def _tool_error(message: str) -> str:
    return json.dumps({"error": message})
