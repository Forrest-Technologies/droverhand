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

from drover.awareness import items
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
        return await self.settle(now)

    async def settle(self, now: datetime) -> Delivery | None:
        """Posts what is due, says which pushes are due, and writes the next moment anything waits."""
        main: UUID | None = None
        earlier: tuple[UUID, UUID] | None = None
        push = False
        if await self._may_reach_out(now):
            if self.settings["introduced_at"] is None:
                await self._introduce_itself(now)
            for item in [i for i in self.items if i["state"] == "held" and i["send_at"] <= now]:
                main = main or await self._main_thread(now)
                await self._post(item, main, now)
            for item in self.items:
                if (
                    item["state"] == "sent"
                    and item["push_at"] is not None
                    and item["push_at"] <= now
                ):
                    bot = item["bot_id"]
                    if bot == self.bot["id"]:
                        main = main or await self._main_thread(now)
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
        candidates = words.read_candidates(answer)
        recent: list[asyncpg.Record] = []
        if any(candidate.kind == "open_loop" for candidate in candidates):
            recent = await self.db.fetch(
                """SELECT ref,sent_at FROM initiative_outreach WHERE audience_user_id=$1
                   AND kind='open_loop' AND ref IS NOT NULL AND sent_at>=$2""",
                self.user,
                now - timedelta(hours=1),
            )
        for candidate in candidates:
            if self._wanted(candidate) and not self._repeats_loop(candidate, recent, now):
                await self._queue(
                    _Saying(
                        candidate.kind,
                        candidate.text,
                        candidate.ref,
                        candidate.when,
                        tainted,
                        run["id"],
                        None,
                    ),
                    now,
                )
        if await self._started_for_brief(run):
            await self._brief(run, tainted, words.read_brief(answer), now)

    def _wanted(self, candidate: words.Candidate) -> bool:
        if candidate.kind in {"heads_up", "prep"}:
            on = bool(self.kinds.get("heads_up", True))
        elif candidate.kind == "draft_ready":
            on = bool(self.kinds.get("ready_draft", True)) and self.settings["level"] != "suggest"
        else:
            on = True
        return on and not is_muted(self.muted, candidate.text, candidate.ref)

    def _repeats_loop(
        self, candidate: words.Candidate, recent: list[asyncpg.Record], now: datetime
    ) -> bool:
        reference = candidate.ref
        if candidate.kind != "open_loop" or not reference:
            return False
        due = candidate.when if candidate.when is not None and candidate.when > now else now
        folded = reference.casefold()
        return any(
            row["sent_at"] > due - timedelta(hours=1) and row["ref"].casefold() == folded
            for row in recent
        ) or any(
            item["kind"] == "open_loop"
            and item["state"] == "held"
            and item["send_at"] is not None
            and abs(item["send_at"] - due) < timedelta(hours=1)
            and (item["ref"] or "").casefold() == folded
            and item["ref"] is not None
            for item in self.items
        )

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
        plan, _ = await items.read_plan(self.db, self.user)
        loops = plan["loops"] if plan else []
        due: list[dict[str, Any]] = []
        for entry in loops:
            at = words._parse_moment(entry.get("due")) if isinstance(entry, dict) else None
            if (
                at is not None
                and at <= end_of_day
                and not is_muted(self.muted, str(entry.get("text", "")), entry.get("source_ref"))
            ):
                due.append(entry)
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
            """SELECT count(*) FROM memories WHERE bot_id IS NOT NULL AND audience_user_id=$1
               AND updated_at>=$2""",
            self.user,
            since,
        )
        needs_you = [
            f"Approve {_titled(call['title'], call['tool_name'])}, "
            f"waiting {words.waited(now - (call['waiting_since'] or now))}"
            for call in approvals
        ] + [f"Due: {entry.get('text', '')}" for entry in due]
        prepared = [draft["text"] for draft in drafts]
        if notes:
            prepared.append(f"Updated {notes} {'note' if notes == 1 else 'notes'} about you")
        text = words.compose_brief(
            found.calendar if found else [],
            needs_you,
            prepared,
            found.suggestions if found else [],
        )
        self.brief = (now, text is not None)
        if text is not None:
            await self._queue(
                _Saying(
                    "morning_brief",
                    text,
                    None,
                    None,
                    tainted or any(bool(entry.get("tainted")) for entry in due),
                    run["id"],
                    None,
                ),
                now,
            )

    # --- a draft waiting for an approval --------------------------------------------------------

    async def _hold_drafts(
        self, run: asyncpg.Record, pass_thread: UUID, tainted: bool, now: datetime
    ) -> None:
        waiting = await self.db.fetch(
            """SELECT c.id,c.tool_name,t.title FROM tool_calls c JOIN tools t ON t.id=c.tool_id
               WHERE c.thread_id=$1 AND c.status='pending_approval' AND NOT c.tool_name=ANY($2::text[])
               ORDER BY c.id LIMIT $3""",
            pass_thread,
            list(_HOLDS_SCREEN),
            _MOST_DRAFTS,
        )
        if not waiting or not self.kinds.get("ready_draft", True):
            return
        await self.db.execute(
            """UPDATE threads SET archived_at=NULL,last_activity_at=$2,
               title='Prepared by '||(SELECT name FROM bots WHERE id=threads.bot_id) WHERE id=$1""",
            pass_thread,
            now,
        )
        for call in waiting:
            await self._queue(
                _Saying(
                    "draft_ready",
                    f"I prepared {_titled(call['title'], call['tool_name'])}.",
                    f"{_TOOL_CALL_REF}{call['id']}",
                    None,
                    tainted,
                    run["id"],
                    pass_thread,
                ),
                now,
            )

    # --- holding and posting --------------------------------------------------------------------

    async def _queue(self, saying: _Saying, now: datetime) -> None:
        """Holds one thing to say unless it was said in seven days, is held, or was put down."""
        fingerprint = say_fingerprint(saying.text, saying.ref)
        if any(item["fingerprint"] == fingerprint for item in self.items) or await self.db.fetchval(
            """SELECT true FROM initiative_outreach WHERE audience_user_id=$1
               AND fingerprint=$2 AND (state='dismissed' OR created_at>=$3) LIMIT 1""",
            self.user,
            fingerprint,
            now - _SAY_AGAIN_AFTER,
        ):
            return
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

    async def _hold(
        self,
        saying: _Saying,
        fingerprint: str,
        now: datetime,
        send_at: datetime,
        push_at: datetime | None,
    ) -> None:
        row = await self.db.fetchrow(
            """INSERT INTO initiative_outreach(id,space_id,bot_id,audience_user_id,kind,text,ref,
               fingerprint,state,send_at,push_at,draft_thread_id,run_id,tainted,created_at)
               VALUES($1,$2,$3,$4,$5,$6,$7,$8,'held',$9,$10,$11,$12,$13,$14) RETURNING *""",
            uuid7(),
            self.bot["space_id"],
            self.bot["id"],
            self.user,
            saying.kind,
            saying.text[:4000],
            saying.ref[:400] if saying.ref is not None else None,
            fingerprint,
            send_at,
            push_at,
            saying.draft_thread_id,
            saying.run_id,
            saying.tainted,
            now,
        )
        if row is not None:
            self.items.append(dict(row))

    async def _post(self, item: dict[str, Any], main: UUID, now: datetime) -> None:
        message = uuid7()
        await self.db.execute(
            """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,
               parts,parent_id,mark,tainted,created_at)
               SELECT $1,$2,$3,$4,coalesce(last.position,0)+1,'assistant',$5,$6::jsonb,last.id,
               'initiative',$7,$8 FROM (SELECT 1) seed
               LEFT JOIN LATERAL (SELECT position,id FROM messages WHERE thread_id=$4 AND position IS NOT NULL
                 AND shelved_at IS NULL ORDER BY position DESC LIMIT 1) last ON true""",
            message,
            self.bot["space_id"],
            self.user,
            main,
            self.bot["id"],
            json.dumps([{"type": "text", "text": item["text"]}]),
            item["tainted"],
            now,
        )
        await self.db.execute("UPDATE threads SET last_activity_at=$2 WHERE id=$1", main, now)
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

    async def _main_thread(self, now: datetime) -> UUID:
        await self.db.execute(
            """INSERT INTO threads(id,space_id,bot_id,owner_user_id,audience_user_id,origin,
               last_activity_at,is_main)
               VALUES($1,sys.current_space(),$2,$3,$3,'chat',$4,true)
               ON CONFLICT (space_id,bot_id,owner_user_id) WHERE is_main DO NOTHING""",
            uuid7(),
            self.bot["id"],
            self.user,
            now,
        )
        main: UUID | None = await self.db.fetchval(
            "SELECT id FROM threads WHERE bot_id=$1 AND owner_user_id=$2 AND is_main FOR UPDATE",
            self.bot["id"],
            self.user,
        )
        if main is None:
            raise RuntimeError(f"The main conversation of bot {self.bot['id']} could not be made.")
        return main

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
