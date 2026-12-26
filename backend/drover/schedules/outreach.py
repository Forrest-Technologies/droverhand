"""A bot reaching out to a person first (OutreachService.cs).

A planning pass's answer becomes outreach rows, each held until its time and then posted in the person's main
conversation with the bot, marked as the bot's own initiative. Everything here runs in the person's own tenant
scope, as them, on the caller's connection: the caller owns the transaction.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import asyncpg

from drover.awareness import checks, items, log
from drover.awareness.evidence import CONVERSATION, MESSAGE
from drover.awareness.sources import Kind
from drover.catalog import stored_names
from drover.ids import uuid7
from drover.memory.service import flatten
from drover.policy import Policy
from drover.runs.contracts import UserSignal
from drover.runs.signals import USER_CHANNEL, user_signal_payload
from drover.schedules import budget
from drover.schedules import initiative as words
from drover.schedules.lead import Handover

type Connection = asyncpg.Connection[Any] | asyncpg.pool.PoolConnectionProxy[Any]

_LOG = logging.getLogger(__name__)
_SAY_AGAIN_AFTER = timedelta(days=7)
_MOST_DRAFTS = 5
_MOST_BRIEF_LINES = 5
_TOPIC_LENGTH = 100
_TOOL_CALL_REF = "tool-call:"
# Either name a row may hold for them (ComputerTools.HoldsScreen takes both).
_HOLDS_SCREEN = tuple(stored_names("computer.handover", "computer.ask_secret"))
_KIND_WORDS = {
    "heads_up": "heads-ups",
    "prep": "preparation notes",
    "draft_ready": "drafts",
    "open_loop": "open loop reminders",
    "idea": "ideas",
}


_LEFT_WORDS = {
    "removed": "was removed",
    "paused": "is paused",
    "not_allowed": "had initiative turned off",
}
INTRODUCTION = "introduction"
WATCHING = "watching:"
_OPEN = ("open", "waiting")
_FROM = {"mail": "your mail", "calendar": "your calendar", CONVERSATION: "your chat"}


@dataclass(frozen=True, slots=True)
class Delivery:
    """What a transaction posted, for the caller to announce once it committed. Never what it says."""

    space_id: UUID
    user_id: UUID
    bot_id: UUID
    thread_id: UUID | None
    push: bool


@dataclass(frozen=True, slots=True)
class _Saying:
    kind: str
    text: str
    ref: str | None
    when: datetime | None
    tainted: bool
    run_id: UUID | None
    draft_thread_id: UUID | None
    matter: _Matter | None = None


@dataclass(frozen=True, slots=True)
class _Matter:
    """One of the person's open matters, as it is now."""

    id: UUID
    kind: str
    title: str
    state: str
    due_at: datetime | None
    evidence: list[dict[str, Any]]
    tainted: bool
    changed_at: datetime
    raised_at: datetime | None
    related_item_ids: list[UUID]

    @classmethod
    def of(cls, row: asyncpg.Record) -> _Matter:
        return cls(**{**dict(row), "evidence": json.loads(row["evidence"])})

    @property
    def is_news(self) -> bool:
        """Whether the person was not told yet, or its evidence or due time changed since."""
        return self.raised_at is None or self.changed_at > self.raised_at


_MATTER = """SELECT id,kind,title,state,due_at,evidence::text AS evidence,tainted,changed_at,raised_at,
    related_item_ids
  FROM awareness_items WHERE audience_user_id=$1"""


def say_fingerprint(text: str, reference: str | None) -> str:
    raw = f"{text.strip().lower()}|{reference.strip().lower() if reference is not None else ''}"
    return hashlib.sha256(raw.encode()).hexdigest().upper()


def is_muted(muted: list[str], text: str, reference: str | None) -> bool:
    folded = text.casefold()
    return any(
        (reference is not None and topic.casefold() == reference.casefold())
        or topic.casefold() in folded
        for topic in muted
    )


def _titled(title: str | None, tool_name: str) -> str:
    return flatten(tool_name if title is None or not title.strip() else title)


class Outreach:
    """What is said to one person first, by their lead. Load it with :meth:`open`, then call one entry point."""

    def __init__(
        self,
        db: Connection,
        policy: Policy,
        settings: dict[str, Any],
        bot: asyncpg.Record,
        items: list[dict[str, Any]],
    ) -> None:
        self.db = db
        self.policy = policy
        self.settings = settings
        self.bot = bot
        self.items = items
        self.user: UUID = settings["audience_user_id"]
        self.quiet = words.json_value(settings["quiet_hours"], {})
        self.zone = words.zone_of(
            self.quiet.get("time_zone", "UTC") if isinstance(self.quiet, dict) else "UTC"
        )
        kinds = words.json_value(settings["kinds"], {})
        self.kinds: dict[str, Any] = kinds if isinstance(kinds, dict) else {}
        muted = words.json_value(settings["muted_topics"], [])
        self.muted = [str(topic) for topic in muted] if isinstance(muted, list) else []
        self.brief: tuple[datetime, bool] | None = None

    @classmethod
    async def open(cls, db: Connection, policy: Policy, user_id: UUID) -> Outreach | None:
        settings = await db.fetchrow(
            "SELECT * FROM person_initiative WHERE audience_user_id=$1 FOR UPDATE", user_id
        )
        if settings is None:
            return None
        bot = await db.fetchrow(
            "SELECT id,space_id,name,status,initiative_allowed FROM bots WHERE id=$1",
            settings["lead_bot_id"],
        )
        if bot is None:
            return None
        items = await db.fetch(
            """SELECT * FROM initiative_outreach WHERE audience_user_id=$1
               AND (state='held' OR state='sent' AND push_at IS NOT NULL)
               ORDER BY created_at FOR UPDATE""",
            user_id,
        )
        return cls(db, policy, dict(settings), bot, [dict(item) for item in items])

    # --- entry points ---------------------------------------------------------------------------

    async def pass_ended(
        self,
        run: asyncpg.Record,
        pass_thread: UUID,
        status: str,
        tainted: bool,
        now: datetime,
        answer: str | None = None,
    ) -> Delivery | None:
        """A planning pass ended or began to wait, in this transaction."""
        if status == "waiting":
            await self._hold_drafts(run, pass_thread, tainted, now)
        else:
            await self._archive(pass_thread, now)
            if status == "completed":
                await self._receive(run, pass_thread, tainted, now, answer)
            else:
                await checks.pass_failed(
                    self.db, self.user, run["id"], now + checks.gap(self.policy)
                )
        return await self.settle(now)

    async def settle(self, now: datetime) -> Delivery | None:
        """Posts what is due, says which pushes are due, and writes the next moment anything waits."""
        main: UUID | None = None
        earlier: tuple[UUID, UUID] | None = None
        push = False
        if await self._may_reach_out(now):
            if self.settings["introduced_at"] is None:
                await self._introduce_itself(now)
            await self._drop_closed(now)
            for item in [i for i in self.items if i["state"] == "held" and i["send_at"] <= now]:
                # A reminder may have waited through a settings change. Fixed notices
                # (new lead, new source) have no run and always reach the person.
                if item["run_id"] and item["kind"] != "morning_brief":
                    muted = is_muted(self.muted, item["text"], item["ref"])
                    if muted or self.kinds.get("morning_only"):
                        await self._withdraw(item, now)
                        await log.note(
                            self.db,
                            self.bot["space_id"],
                            self.user,
                            "muted" if muted else "kind_off",
                            now,
                            item=item["item_id"],
                            bot=self.bot["id"],
                            run=item["run_id"],
                        )
                        continue
                main = main or await main_thread(self.db, self.bot["id"], self.user, now)
                await self._post(item, main, now)
            for item in self.items:
                if (
                    item["state"] == "sent"
                    and item["push_at"] is not None
                    and item["push_at"] <= now
                ):
                    bot = item["bot_id"]
                    if bot == self.bot["id"]:
                        main = main or await main_thread(self.db, self.bot["id"], self.user, now)
                    elif main is None:
                        # Said by the lead before this one: the push opens that conversation.
                        said = await self.db.fetchval(
                            "SELECT thread_id FROM messages WHERE id=$1", item["message_id"]
                        )
                        earlier = (bot, said) if said is not None else earlier
                    item["push_at"] = None
                    push = True
                    await self.db.execute(
                        "UPDATE initiative_outreach SET push_at=NULL WHERE id=$1", item["id"]
                    )
        moments = [
            item["send_at"] if item["state"] == "held" else item["push_at"] for item in self.items
        ]
        waiting = [moment for moment in moments if moment is not None]
        brief_at, brief_sent = self.brief or (None, None)
        await self.db.execute(
            """UPDATE person_initiative SET next_outreach_at=$2,
               last_brief_at=coalesce($3,last_brief_at),
               last_brief_sent=coalesce($4,last_brief_sent)
               WHERE audience_user_id=$1""",
            self.user,
            min(waiting) if waiting else None,
            brief_at,
            brief_sent,
        )
        if main is None and not push:
            return None
        bot_id, thread = earlier if main is None and earlier else (self.bot["id"], main)
        return Delivery(self.bot["space_id"], self.user, bot_id, thread, push)

    async def introduce(self, handover: Handover, now: datetime) -> None:
        """Fixed words, whatever the person muted: which bot speaks to them first is theirs to know."""
        before = f"{flatten(handover.before)} {_LEFT_WORDS[handover.left]}"
        await self._queue(
            _Saying(
                "heads_up",
                f"{before}, so I'm your lead now. I have your plan and settings. "
                "You can pick a different lead under Initiative.",
                # Each handover is said, also when the role goes back and forth within a week.
                f"lead since {now.isoformat(timespec='seconds')}",
                None,
                False,
                None,
                None,
            ),
            now,
        )
        await self._plan_delivery()

    async def watching(self, kinds: Sequence[Kind], now: datetime) -> None:
        """Fixed words, once for each source that begins to be looked at: what is read and what is kept.
        No push, because there is nothing to do about it."""
        text, ref = words.watching(kinds), WATCHING + ",".join(kinds)
        fingerprint = say_fingerprint(text, ref)
        if await self.db.fetchval(
            """SELECT true FROM initiative_outreach
               WHERE audience_user_id=$1 AND fingerprint=$2 AND created_at>=$3 LIMIT 1""",
            self.user,
            fingerprint,
            now - _SAY_AGAIN_AFTER,
        ):
            return
        await self._hold(
            _Saying("heads_up", text, ref, None, False, None, None), fingerprint, now, now, None
        )
        await self._plan_delivery()

    async def _plan_delivery(self) -> None:
        await self.db.execute(
            """UPDATE person_initiative SET next_outreach_at=(SELECT min(coalesce(send_at,push_at))
                 FROM initiative_outreach WHERE audience_user_id=$1
                 AND (state='held' OR state='sent' AND push_at IS NOT NULL))
               WHERE audience_user_id=$1""",
            self.user,
        )

    async def _introduce_itself(self, now: datetime) -> None:
        """The first thing a person's lead says, once: what it does by itself. No push and no quiet
        hours, because the person is in this conversation or finds it there."""
        space = await self.db.fetchval(
            """SELECT settings->'max_initiative_daily_cost_cents' FROM spaces
               WHERE id=sys.current_space()"""
        )
        limit = budget.limit_of(
            self.policy,
            json.loads(self.settings["daily_budget"], parse_float=Decimal),
            budget.most(self.policy, space),
        )
        text = words.introduction(
            self.settings["level"],
            self.settings["brief_time"]
            if self.settings["next_brief_at"] and self.kinds.get("morning_brief", True)
            else None,
            limit.cost,
            limit.tokens,
        )
        await self._hold(
            _Saying("heads_up", text, INTRODUCTION, None, False, None, None),
            say_fingerprint(text, INTRODUCTION),
            now,
            now,
            None,
        )
        await self.db.execute(
            "UPDATE person_initiative SET introduced_at=$2 WHERE audience_user_id=$1",
            self.user,
            now,
        )

    # --- what a pass said -----------------------------------------------------------------------

    async def _receive(
        self,
        run: asyncpg.Record,
        pass_thread: UUID,
        tainted: bool,
        now: datetime,
        answer: str | None,
    ) -> None:
        if answer is None:
            # The final reply already stored for the run (MessageRepository.FindFinalReplyForRun).
            reply = await self.db.fetchval(
                """SELECT parts::text FROM messages WHERE thread_id=$1 AND run_id=$2
                   AND role='assistant' AND position IS NOT NULL AND shelved_at IS NULL AND NOT withheld
                   ORDER BY position DESC,created_at DESC,id DESC LIMIT 1""",
                pass_thread,
                run["id"],
            )
            answer = _text(reply) if reply is not None else None
        unread = await self._unread(await self._not_seen(run["id"]), run["id"], now)
        for missing in unread:
            await self._note("not_read", now, missing, run["id"])
            await checks.look_later(self.db, self.user, missing.id, now + checks.gap(self.policy))
        for candidate in words.read_candidates(answer):
            matter = await self._matter(candidate.ref)
            # A pattern belongs only in the brief on the day it matters.
            if matter is not None and matter.kind == "watch":
                continue
            quiet = self._stays_quiet(candidate, matter)
            if quiet is None and (
                # What names nothing may be about what was not read.
                unread and not candidate.ref
                if matter is None
                else await self._unread([matter], run["id"], now)
            ):
                quiet = "not_read"
            if quiet is not None:
                await self._note(quiet, now, matter, run["id"])
                continue
            await self._queue(
                _Saying(
                    candidate.kind,
                    candidate.text,
                    candidate.ref,
                    candidate.when,
                    tainted,
                    run["id"],
                    None,
                    matter,
                ),
                now,
            )
        if await self._started_for_brief(run):
            await self._brief(run, tainted, words.read_brief(answer), now)

    def _stays_quiet(self, candidate: words.Candidate, matter: _Matter | None) -> log.Reason | None:
        """Why this is not said, or None when it is."""
        if self.kinds.get("morning_only"):
            return "kind_off"
        if candidate.kind in {"heads_up", "prep"}:
            on = bool(self.kinds.get("heads_up", True))
        elif candidate.kind == "draft_ready":
            on = bool(self.kinds.get("ready_draft", True)) and self.settings["level"] != "suggest"
        else:
            on = True
        if not on:
            return "kind_off"
        if is_muted(self.muted, candidate.text, candidate.ref):
            return "muted"
        if matter is None:
            # An open loop is one of the person's matters, or nothing shows that it is one.
            return "no_evidence" if candidate.kind == "open_loop" else None
        return self._settled(matter)

    def _settled(self, matter: _Matter) -> log.Reason | None:
        if matter.state not in _OPEN:
            return "dismissed" if matter.state == "dismissed" else "closed"
        return None if matter.is_news else "already_raised"

    async def _not_seen(self, run: UUID) -> list[_Matter]:
        """What this pass was started for because it was expected and not seen, and is still open."""
        rows = await self.db.fetch(
            f"""{_MATTER} AND state=ANY($2::text[]) AND id::text IN (
                  SELECT e.reference FROM awareness_events e
                  WHERE e.audience_user_id=$1 AND e.run_id=$3 AND e.kind=$4)""",  # noqa: S608 - fixed text.
            self.user,
            list(_OPEN),
            run,
            checks.NOT_SEEN,
        )
        return [_Matter.of(row) for row in rows]

    async def _unread(self, matters: Sequence[_Matter], run: UUID, now: datetime) -> list[_Matter]:
        """Those that are late although this pass did not read where they would arrive. Nobody is
        told that something is missing on such a guess."""
        late = [
            matter
            for matter in matters
            if matter.kind == "expectation" and matter.due_at is not None and matter.due_at <= now
        ]
        if not late:
            return []
        watched = await self.db.fetch(
            "SELECT kind FROM watched_sources WHERE audience_user_id=$1 AND stopped_at IS NULL",
            self.user,
        )
        read = await checks.sources_read(self.db, self.user, run)
        return [
            matter
            for matter in late
            if checks.needed(
                [str(entry["source"]) for entry in matter.evidence if entry.get("source")],
                [row["kind"] for row in watched],
            )
            - read
        ]

    async def _matter(self, ref: str | None) -> _Matter | None:
        """The matter a pass named, by its id or by what shows it."""
        if not ref:
            return None
        named = ref.removeprefix(MESSAGE)
        row = await self.db.fetchrow(
            f"""{_MATTER} AND (id::text=$2
                  OR evidence @> jsonb_build_array(jsonb_build_object('ref',$2::text)))
                ORDER BY kind='watch',state IN ('open','waiting') DESC,updated_at DESC LIMIT 1""",
            self.user,
            named,
        )
        return _Matter.of(row) if row else None

    async def _note(
        self, reason: log.Reason, now: datetime, matter: _Matter | None, run: UUID | None
    ) -> None:
        await log.note(
            self.db,
            self.bot["space_id"],
            self.user,
            reason,
            now,
            item=matter.id if matter else None,
            bot=self.bot["id"],
            run=run,
        )

    async def _told(
        self, matters: Sequence[_Matter], reason: log.Reason, now: datetime, run: UUID | None
    ) -> None:
        """The person hears about these now. No bot says it again until something changes."""
        await self.db.execute(
            # What a dream linked to it is the same matter.
            """UPDATE awareness_items SET raised_at=$3 WHERE audience_user_id=$1
               AND (id=ANY($2::uuid[]) OR related_item_ids && $2::uuid[])""",
            self.user,
            [matter.id for matter in matters],
            now,
        )
        for matter in matters:
            await self._note(reason, now, matter, run)

    async def _drop_closed(self, now: datetime) -> None:
        """What was closed while a message about it waited is not said anymore."""
        held = {
            item["item_id"]: item
            for item in self.items
            if item["state"] == "held" and item["item_id"] is not None
        }
        if not held:
            return
        for row in await self.db.fetch(
            f"{_MATTER} AND id=ANY($2::uuid[]) AND NOT state=ANY($3::text[])",
            self.user,
            list(held),
            list(_OPEN),
        ):
            matter = _Matter.of(row)
            item = held[matter.id]
            await self._withdraw(item, now)
            await self._note(
                "dismissed" if matter.state == "dismissed" else "closed",
                now,
                matter,
                item["run_id"],
            )

    async def _withdraw(self, item: dict[str, Any], now: datetime) -> None:
        await self.db.execute(
            """UPDATE initiative_outreach SET state='dismissed',dismissed_at=$2,send_at=NULL,
               push_at=NULL WHERE id=$1""",
            item["id"],
            now,
        )
        self.items.remove(item)

    def _day(self, moment: datetime) -> str:
        local = moment.astimezone(self.zone)
        return f"{local:%A} {local.day} {local:%B}"

    def _where_from(self, matter: _Matter) -> str:
        """Where the matter began, as one line under a message about it."""
        shown = next(
            (e for e in reversed(matter.evidence) if e.get("ref") and e.get("source") in _FROM),
            None,
        )
        if shown is None:
            return ""
        title = f': "{flatten(shown["title"])}"' if shown.get("title") else ""
        on = f" on {self._day(datetime.fromisoformat(shown['at']))}" if shown.get("at") else ""
        return f"\n\nFrom {_FROM[shown['source']]}{on}{title}."

    async def _started_for_brief(self, run: asyncpg.Record) -> bool:
        if run["trigger_message_id"] is None:
            return False
        parts = await self.db.fetchval(
            "SELECT parts::text FROM messages WHERE id=$1", run["trigger_message_id"]
        )
        return parts is not None and any(
            words.is_brief_start(part["text"])
            for part in json.loads(parts)
            if isinstance(part, dict) and part.get("type") == "text"
        )

    # --- the morning brief ----------------------------------------------------------------------

    async def _brief(
        self, run: asyncpg.Record, tainted: bool, found: words.PassBrief | None, now: datetime
    ) -> None:
        if not self.kinds.get("morning_brief", True):
            return
        since = self.settings["last_brief_at"] or now - timedelta(days=1)
        end_of_day = words.next_midnight(self.zone, now)
        found_due = [
            matter
            for row in await self.db.fetch(
                # What somebody else owes is raised by the look at its due time, once it is late.
                f"""{_MATTER} AND kind IN ('promise','watch') AND state=ANY($2::text[])
                    AND due_at<$3 AND (kind='promise' OR due_at>=$4) ORDER BY due_at,id""",
                self.user,
                list(_OPEN),
                end_of_day,
                now.astimezone(self.zone).replace(hour=0, minute=0, second=0, microsecond=0),
            )
            if (matter := _Matter.of(row)).is_news and not is_muted(self.muted, matter.title, None)
        ]
        due: list[_Matter] = []
        for matter in found_due:
            # What a dream linked is one matter, so it is one line.
            if all(matter.id not in other.related_item_ids for other in due):
                due.append(matter)
        due = due[:_MOST_BRIEF_LINES]
        approvals = await self.db.fetch(
            """SELECT c.tool_name,t.title,r.waiting_since FROM tool_calls c
               JOIN runs r ON r.id=c.run_id JOIN tools t ON t.id=c.tool_id
               WHERE c.status='pending_approval' AND r.principal_user_id=$1
               ORDER BY r.waiting_since NULLS FIRST LIMIT $2""",
            self.user,
            _MOST_BRIEF_LINES,
        )
        drafts = await self.db.fetch(
            """SELECT text FROM initiative_outreach WHERE audience_user_id=$1
               AND kind='draft_ready' AND state<>'held' AND created_at>=$2
               ORDER BY created_at LIMIT $3""",
            self.user,
            since,
            _MOST_BRIEF_LINES,
        )
        notes = await self.db.fetchval(
            """SELECT count(*) FROM memories m WHERE bot_id IS NOT NULL AND audience_user_id=$1
               AND updated_at>=$2 AND NOT EXISTS(SELECT FROM person_initiative i
                 WHERE i.audience_user_id=$1 AND m.bot_id=ANY(i.private_bot_ids))
               AND NOT EXISTS(SELECT FROM dreams d
                 WHERE d.audience_user_id=$1 AND d.bot_id=m.bot_id AND d.decided_at=m.updated_at)""",
            self.user,
            since,
        )
        needs_you = [
            f"Approve {_titled(call['title'], call['tool_name'])}, "
            f"waiting {words.waited(now - (call['waiting_since'] or now))}"
            for call in approvals
        ] + [f"Due: {matter.title}" for matter in due if matter.kind == "promise"]
        prepared = [
            draft["text"] for draft in drafts if not is_muted(self.muted, draft["text"], None)
        ]
        if notes:
            prepared.append(f"Updated {notes} {'note' if notes == 1 else 'notes'} about you")
        text = words.compose_brief(
            [line for line in found.calendar if not is_muted(self.muted, line, None)]
            if found
            else [],
            needs_you,
            prepared,
            [matter.title for matter in due if matter.kind == "watch"]
            + (
                [line for line in found.suggestions if not is_muted(self.muted, line, None)]
                if found
                else []
            ),
        )
        self.brief = (now, text is not None)
        if text is not None:
            await self._queue(
                _Saying(
                    "morning_brief",
                    text,
                    None,
                    None,
                    tainted or any(matter.tainted for matter in due),
                    run["id"],
                    None,
                ),
                now,
            )
            await self._told(due, "raised_in_brief", now, run["id"])

    # --- a draft waiting for an approval --------------------------------------------------------

    async def _hold_drafts(
        self, run: asyncpg.Record, pass_thread: UUID, tainted: bool, now: datetime
    ) -> None:
        waiting = await self.db.fetch(
            """SELECT c.id,c.tool_name,t.title,c.arguments::text AS arguments FROM tool_calls c JOIN tools t ON t.id=c.tool_id
               WHERE c.thread_id=$1 AND c.status='pending_approval' AND NOT c.tool_name=ANY($2::text[])
               ORDER BY c.id LIMIT $3""",
            pass_thread,
            list(_HOLDS_SCREEN),
            _MOST_DRAFTS,
        )
        if not waiting or self.kinds.get("morning_only") or not self.kinds.get("ready_draft", True):
            return
        await self.db.execute(
            """UPDATE threads SET archived_at=NULL,last_activity_at=$2,
               title='Prepared by '||(SELECT name FROM bots WHERE id=threads.bot_id) WHERE id=$1""",
            pass_thread,
            now,
        )
        matters = [
            _Matter.of(row)
            for row in await self.db.fetch(
                f"""{_MATTER} AND kind IN ('promise','expectation') AND state=ANY($2::text[])
                    ORDER BY due_at NULLS LAST,id""",
                self.user,
                list(_OPEN),
            )
        ]
        for call in waiting:
            matter = _drafted_for(call["arguments"], matters, now)
            quiet = self._settled(matter) if matter else None
            if quiet is None and matter and await self._unread([matter], run["id"], now):
                quiet = "not_read"
            if quiet is not None:
                await self._note(quiet, now, matter, run["id"])
                continue
            prepared = f"I prepared {_titled(call['title'], call['tool_name'])}"
            await self._queue(
                _Saying(
                    "draft_ready",
                    f"{self._still_open(matter, now)} {prepared} for you to check."
                    if matter
                    else f"{prepared}.",
                    f"{_TOOL_CALL_REF}{call['id']}",
                    None,
                    tainted,
                    run["id"],
                    pass_thread,
                    matter,
                ),
                now,
            )

    def _still_open(self, matter: _Matter, now: datetime) -> str:
        said = f"Still open: {matter.title.rstrip('.')}."
        if matter.due_at is None:
            return said
        return (
            f"{said} It {'was' if matter.due_at <= now else 'is'} due {self._day(matter.due_at)}."
        )

    # --- holding and posting --------------------------------------------------------------------

    async def _queue(self, saying: _Saying, now: datetime) -> None:
        """Holds one thing to say unless it was said in seven days, is held, or was put down."""
        matter = saying.matter
        fingerprint = say_fingerprint(
            saying.text,
            # The same words are news again once the matter changed.
            f"{matter.id} {matter.changed_at.isoformat()}" if matter else saying.ref,
        )
        if any(item["fingerprint"] == fingerprint for item in self.items) or await self.db.fetchval(
            """SELECT true FROM initiative_outreach WHERE audience_user_id=$1
               AND fingerprint=$2 AND (state='dismissed' OR created_at>=$3) LIMIT 1""",
            self.user,
            fingerprint,
            now - _SAY_AGAIN_AFTER,
        ):
            return
        if matter:
            # What waited to be said about it is out of date.
            for item in [
                i for i in self.items if i["state"] == "held" and i["item_id"] == matter.id
            ]:
                await self._withdraw(item, now)
        ready = saying.when if saying.when is not None and saying.when > now else now
        held_until = (
            words.quiet_end(self.quiet, self.zone, ready) if isinstance(self.quiet, dict) else None
        )
        await self._hold(
            saying,
            fingerprint,
            now,
            (held_until or ready) if saying.kind in {"heads_up", "prep"} else ready,
            held_until or ready,
        )
        if matter:
            reason: log.Reason = "raised_with_draft" if saying.draft_thread_id else "raised"
            await self._told([matter], reason, now, saying.run_id)

    async def _hold(
        self,
        saying: _Saying,
        fingerprint: str,
        now: datetime,
        send_at: datetime,
        push_at: datetime | None,
    ) -> None:
        matter = saying.matter
        row = await self.db.fetchrow(
            """INSERT INTO initiative_outreach(id,space_id,bot_id,audience_user_id,kind,text,ref,
               fingerprint,state,send_at,push_at,draft_thread_id,run_id,tainted,created_at,item_id)
               VALUES($1,$2,$3,$4,$5,$6,$7,$8,'held',$9,$10,$11,$12,$13,$14,$15) RETURNING *""",
            uuid7(),
            self.bot["space_id"],
            self.bot["id"],
            self.user,
            saying.kind,
            (saying.text + (self._where_from(matter) if matter else ""))[:4000],
            saying.ref[:400] if saying.ref is not None else None,
            fingerprint,
            send_at,
            push_at,
            saying.draft_thread_id,
            saying.run_id,
            saying.tainted or matter is not None and matter.tainted,
            now,
            matter.id if matter else None,
        )
        if row is not None:
            self.items.append(dict(row))

    async def _post(self, item: dict[str, Any], main: UUID, now: datetime) -> None:
        message = await post(
            self.db,
            self.bot["id"],
            self.user,
            main,
            json.dumps([{"type": "text", "text": item["text"]}]),
            item["tainted"],
            now,
            mark="initiative",
        )
        await self.db.execute(
            """UPDATE initiative_outreach SET state='sent',message_id=$2,sent_at=$3,send_at=NULL,
               bot_id=$4 WHERE id=$1""",
            item["id"],
            message,
            now,
            self.bot["id"],
        )
        item.update(
            state="sent", bot_id=self.bot["id"], message_id=message, sent_at=now, send_at=None
        )
        _LOG.info(
            "Bot %s reached out first with a %s message in thread %s",
            self.bot["id"],
            item["kind"],
            main,
        )

    async def _may_reach_out(self, now: datetime) -> bool:
        paused = self.settings["paused_until"]
        return bool(
            self.policy.enabled("AllowInitiative")
            and self.settings["level"] != "off"
            and not (paused is not None and paused > now)
            and self.bot["status"] == "active"
            and self.bot["initiative_allowed"]
            and await self.db.fetchval(
                "SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2",
                self.bot["space_id"],
                self.user,
            )
        )

    async def _archive(self, pass_thread: UUID, now: datetime) -> None:
        await self.db.execute(
            "UPDATE threads SET archived_at=coalesce(archived_at,$2) WHERE id=$1", pass_thread, now
        )


def _drafted_for(arguments: str, matters: Sequence[_Matter], now: datetime) -> _Matter | None:
    """The matter a prepared call is about: the one whose source the call names, such as the mail
    thread it answers, or else the only one that is overdue and not raised yet."""
    named = [
        matter
        for matter in matters
        if any(
            json.dumps(entry["ref"].partition(":")[2] or entry["ref"], ensure_ascii=False)
            in arguments
            for entry in matter.evidence
            if entry.get("ref")
        )
    ]
    if named:
        return next((matter for matter in named if matter.is_news), named[0])
    overdue = [m for m in matters if m.is_news and m.due_at is not None and m.due_at <= now]
    return overdue[0] if len(overdue) == 1 else None


async def main_thread(db: Connection, bot: UUID, user: UUID, now: datetime) -> UUID:
    """The person's main conversation with the bot, made if there is none, locked."""
    await db.execute(
        """INSERT INTO threads(id,space_id,bot_id,owner_user_id,audience_user_id,origin,
           last_activity_at,is_main)
           VALUES($1,sys.current_space(),$2,$3,$3,'chat',$4,true)
           ON CONFLICT (space_id,bot_id,owner_user_id) WHERE is_main DO NOTHING""",
        uuid7(),
        bot,
        user,
        now,
    )
    main: UUID | None = await db.fetchval(
        "SELECT id FROM threads WHERE bot_id=$1 AND owner_user_id=$2 AND is_main FOR UPDATE",
        bot,
        user,
    )
    if main is None:
        raise RuntimeError(f"The main conversation of bot {bot} could not be made.")
    return main


async def post(
    db: Connection,
    bot: UUID,
    user: UUID,
    main: UUID,
    parts: str,
    tainted: bool,
    now: datetime,
    *,
    mark: str | None = None,
    schedule: UUID | None = None,
    model: str | None = None,
    run: UUID | None = None,
    results: str | None = None,
) -> UUID:
    """Adds what the bot says without being asked to the end of a main conversation the caller locked.

    ``results`` answers the calls in ``parts``, in a tool message that follows, both of ``run``.
    """
    message = uuid7()
    await db.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,
           parts,parent_id,mark,schedule_id,model,tainted,created_at,run_id)
           SELECT $1,sys.current_space(),$2,$3,coalesce(last.position,0)+1,'assistant',$4,$5::jsonb,last.id,
           $6,$7,$8,$9,$10,$11 FROM (SELECT 1) seed
           LEFT JOIN LATERAL (SELECT position,id FROM messages WHERE thread_id=$3 AND position IS NOT NULL
             AND shelved_at IS NULL ORDER BY position DESC LIMIT 1) last ON true""",
        message,
        user,
        main,
        bot,
        parts,
        mark,
        schedule,
        model,
        tainted,
        now,
        run,
    )
    if results is not None:
        await db.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,run_id,parts,
               parent_id,created_at)
               SELECT $1,space_id,audience_user_id,thread_id,position+1,'tool',run_id,$3::jsonb,id,$4
                 FROM messages WHERE id=$2""",
            uuid7(),
            message,
            results,
            now,
        )
    await db.execute("UPDATE threads SET last_activity_at=$2 WHERE id=$1", main, now)
    return message


def _text(parts: str) -> str:
    return "\n".join(
        part["text"]
        for part in json.loads(parts)
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
    )


async def pass_ended(
    db: Connection,
    policy: Policy,
    run: asyncpg.Record,
    pass_thread: UUID,
    status: str,
    tainted: bool,
    now: datetime,
    *,
    answer: str | None = None,
) -> Delivery | None:
    """The run-end hook for a planning pass: accept the plan, then turn the answer into outreach."""
    await accept_plan(db, run["principal_user_id"], now)
    found = await Outreach.open(db, policy, run["principal_user_id"])
    if found is None:
        await db.execute(
            "UPDATE threads SET archived_at=coalesce(archived_at,$2) WHERE id=$1", pass_thread, now
        )
        return None
    return await found.pass_ended(run, pass_thread, status, tainted, now, answer)


async def deliver_due(
    db: Connection, policy: Policy, user_id: UUID, now: datetime
) -> Delivery | None:
    """Posts what has come due for one claimed person, in their own scope."""
    found = await Outreach.open(db, policy, user_id)
    return None if found is None else await found.settle(now)


async def introduce(
    db: Connection, policy: Policy, user_id: UUID, handover: Handover, now: datetime
) -> None:
    """Holds the new lead's one message that it took over, for the next delivery after quiet hours."""
    found = await Outreach.open(db, policy, user_id)
    if found is not None:
        await found.introduce(handover, now)


async def watching(
    db: Connection, policy: Policy, user_id: UUID, kinds: Sequence[Kind], now: datetime
) -> None:
    """Holds the lead's one message that these sources are looked at from now on."""
    found = await Outreach.open(db, policy, user_id)
    if found is not None:
        await found.watching(kinds, now)


async def accept_plan(db: Connection, user_id: UUID, now: datetime) -> None:
    """The plan a pass leaves is the one it saw (InitiativeService.AcceptPlan)."""
    settings = await db.fetchrow(
        "SELECT last_pass_at FROM person_initiative WHERE audience_user_id=$1 FOR UPDATE", user_id
    )
    if settings is None:
        return
    plan, plan_at = await items.read_plan(db, user_id)
    seen = words.plan_version(plan_at, plan, settings["last_pass_at"] or now)
    await db.execute(
        "UPDATE person_initiative SET plan_seen_at=$2 WHERE audience_user_id=$1",
        user_id,
        seen,
    )


async def feedback_words(db: Connection, user_id: UUID) -> str | None:
    """The person's answers to what was sent to them first, as one sentence of counts, or None before any."""
    rows = await db.fetch(
        """SELECT kind,count(*) FILTER (WHERE feedback='useful') useful,
           count(*) FILTER (WHERE feedback='less_of_this') less FROM initiative_outreach
           WHERE audience_user_id=$1 AND feedback IS NOT NULL GROUP BY kind""",
        user_id,
    )
    order = (*words.KINDS, "morning_brief")
    return (
        "; ".join(
            f"{_KIND_WORDS.get(row['kind'], 'morning briefs')}: {row['useful']} useful, "
            f"{row['less']} less of this"
            for row in sorted(rows, key=lambda row: order.index(row["kind"]))
        )
        if rows
        else None
    )


async def announce(db: Connection, delivery: Delivery, pass_thread: UUID | None = None) -> None:
    """Tells the person's open views what changed; delivered by PostgreSQL only when the transaction commits."""
    threads = [thread for thread in (pass_thread, delivery.thread_id) if thread is not None]
    for thread in threads:
        await db.execute(
            "SELECT pg_notify($1,$2)",
            USER_CHANNEL,
            user_signal_payload(
                delivery.space_id,
                delivery.user_id,
                UserSignal(kind="thread.changed", threadId=thread),
            ),
        )
