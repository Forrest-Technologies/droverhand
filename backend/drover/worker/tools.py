"""Resolve effective grants and bind each approval to one exact call and run."""

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import cast
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg

from drover import board_runs
from drover.agents import (
    ApprovalRequested,
    ApprovalResponse,
    ToolCallDecision,
    ToolCallRequest,
    ToolDefinition,
    ToolOutcome,
)
from drover.agents.events import ApprovalRule
from drover.agents.governance import ChildWaiting, JsonValue, RunEnded
from drover.agents.history import _tool_call_id
from drover.agents.lookup import LOOKUP_NAMES, VIA, lookup_title
from drover.approvals import bot_limit, effect
from drover.catalog import Builtin, builtins, catalog_name
from drover.connectors import consent
from drover.connectors.browser import valid_command
from drover.connectors.execution import without_screen
from drover.connectors.pilot import offered_decision_kinds
from drover.connectors.pilot_plan import PilotPlanError
from drover.data import DatabasePool, TenantWork, storable
from drover.decisions.judge import judgments
from drover.decisions.service import Decisions
from drover.ids import uuid7
from drover.knowledge import tools as knowledge
from drover.limits import Selection
from drover.mcp import McpAuthorizationError
from drover.meaning import search as meaning
from drover.meaning.index import EXTENSION
from drover.policy import DEFAULT, Policy
from drover.private_input import scope as private_input
from drover.redaction import redact, redact_json
from drover.rules.runtime import RuleRuntime, RuleSet
from drover.rules.store import RuleStore
from drover.rules.tools import RULE_TOOL_NAMES, RuleToolHandlers
from drover.rules.types import Rule, RuleDecision, RuleSubject, ToolKind
from drover.sandboxes import (
    ALL_SANDBOX_NAMES,
    GovernedSandbox,
    SandboxAuthorizationError,
    SandboxBroker,
    SandboxCallStamp,
    SandboxRunContext,
    sandbox_tools,
)
from drover.schedules.initiative import Gate, find_gate
from drover.skills import proposals
from drover.skills.service import MAY_PROPOSE, RUN_SCRIPT
from drover.threads.handoff import dotnet_json, find_note, reported_note
from drover.threads.host import CHAT_TOOLS
from drover.voice.tools import PhoneToolError
from drover.websearch.tool import configured as web_search_configured
from drover.websearch.tool import search_tools
from drover.worker import bot_lookup, delegation, imported_skills
from drover.worker.browser_pilot import browser_schema_for
from drover.worker.conversations import conversation
from drover.worker.crew import crew_change
from drover.worker.guardrails import (
    call_refusal,
    enabled,
    fired,
    stopped,
    tool_rule,
    withheld_result,
)
from drover.worker.ledger import Claim, announce, append, take_asked
from drover.worker.meter import Meter
from drover.worker.notes import NAMES, WRITES, approval_note, notes
from drover.worker.plans import crew, plan
from drover.worker.publication import PendingFile
from drover.worker.remote import EXTERNAL, LOCAL, SCREEN, Remote, connected, phone_failure
from drover.worker.replies import choose, show
from drover.worker.routines import ROUTINES, routine

ENABLED = (
    NAMES
    | EXTERNAL
    | delegation.NAMES
    | {"crew.add", "crew.change", "crew.remove"}
    | ROUTINES
    | set(RULE_TOOL_NAMES)
    | knowledge.NAMES
    | {
        "conversation.search",
        "conversation.show",
        private_input.NAME,
        "output.write",
        "conversation.reply_to",
        "conversation.read",
        "time.now",
        "crew.list",
        *board_runs.NAMES,
        "plan.read",
        "plan.update",
        "plan.look_again",
        "tools.suggest_connection",
        "tools.propose_connection",
    }
)
# A skill proposal is held here and answered by its own handler (drover.skills.decisions), so it
# is offered and is not in the names the general decision takes.
_CATALOG = {t.name: t for t in builtins(boards=True) if t.name in ENABLED | proposals.NAMES}
_PROPOSALS = frozenset(name.replace(".", "_") for name in proposals.NAMES)
_SANDBOX_MODEL_NAMES = frozenset(
    name.replace(".", "_") for name in (*ALL_SANDBOX_NAMES, RUN_SCRIPT)
)
# RunOptions.MaxToolOutputCharacters: what one call's output may add to the run's log.
MAX_TOOL_OUTPUT_CHARACTERS = 200_000


async def _output(work: TenantWork, c: Claim, call: UUID, result: object) -> None:
    """tool.output for a command's stdout and stderr, at most MAX_TOOL_OUTPUT_CHARACTERS a call.

    The sandbox hands its output back when the command ends, so it is written then, one event per
    stream, just before tool.completed (RunSession.ToolOutput streams it as it comes).
    """
    if not isinstance(result, dict):
        return
    room = MAX_TOOL_OUTPUT_CHARACTERS
    for stream in ("stdout", "stderr"):
        text = result.get(stream)
        if not isinstance(text, str) or not text:
            continue
        if room <= 0:
            break
        # As TakeOutput: output that reaches the limit exactly is also marked as cut.
        shown = text[:room]
        room -= len(shown)
        if room == 0:
            shown += (
                "\n[The rest of the output is not shown here: a call shows at most "
                f"{MAX_TOOL_OUTPUT_CHARACTERS} characters.]\n"
            )
        await append(work, c, "tool.output", {"toolCallId": call, "stream": stream, "text": shown})


@dataclass(frozen=True, slots=True)
class Grant:
    id: UUID
    tool: Builtin
    effect: str
    remote_name: str | None = None
    # The tool connection's display name, as tools_find groups a server's tools.
    connection: str | None = None
    # The framework must be able to hold a call if its arguments match an Ask rule
    # or if a planning pass later needs approval. Neither changes the underlying grant.
    later: bool = False
    # Follows what the run has read, not what the bot was granted, so it makes no other grant.
    timed_screen: bool = field(default=False, compare=False)
    auto_notes: bool = False

    @property
    def model_name(self) -> str:
        return self.remote_name or self.tool.name.replace(".", "_")


PREVIEW_LENGTH = 500
# The grants a bot must also hold for an action on a computer to answer with the screen it left.
_SHOWN_BY: Mapping[str, tuple[str, ...]] = {
    "local.browser": ("local_browser",),
    "local.click": ("local_look",),
    "local.type": ("local_look",),
    "local.key": ("local_look",),
    "local.scroll": ("local_look",),
    "local.open": ("local_windows", "local_look"),
}
_CARD_MODEL_NAMES = (
    frozenset(
        {
            "conversation_show",
            "tools_suggest_connection",
            "tools_propose_connection",
            meaning.MODEL_NAME,
        }
    )
    | knowledge.MODEL_NAMES
)

# RunExecutor.LoadRun: the answers an execution hands over. ReadLastApprovalRequests: the
# approval requests the run last went to wait on, those between its last two run.waiting events,
# in the order they were asked. ListAnsweredCalls: one whose call has a result in the conversation
# is done, and answering it again would put a second result after later messages. ToAnswers: a
# row a person has not answered yet gives none, a denied one a no, any other a yes. The session
# that holds the requests is saved again only when the run next stops, with its run.waiting in
# the same transaction, so an execution that takes over after a crash hands the same answers over.
# A call's id is derived from its run (ToolCallIds.For), so its result is a message of this run:
# reading the run's messages, not the whole conversation's, finds the same results.
_ANSWERS = """
WITH e AS MATERIALIZED (
  SELECT seq,type,data->>'toolCallId' AS call FROM run_events
  WHERE run_id=$1 AND type IN ('tool.approval_requested','run.waiting')),
waits AS (SELECT seq FROM e WHERE type='run.waiting' ORDER BY seq DESC LIMIT 2),
asked AS (
  SELECT seq,call::uuid AS id FROM e WHERE type='tool.approval_requested'
    AND seq<(SELECT max(seq) FROM waits)
    AND seq>coalesce((SELECT min(seq) FROM waits HAVING count(*)=2),0))
SELECT c.approval_request_id,c.status,c.model_call_id,c.tool_name,c.tool_id,
       CASE WHEN c.status='approved' AND c.space_id=(SELECT bot_id FROM runs WHERE id=$1) THEN c.arguments END AS read_args FROM asked a JOIN tool_calls c ON c.id=a.id
WHERE c.run_id=$1 AND c.approval_request_id IS NOT NULL
  AND c.status NOT IN ('pending_approval','claimed')
  AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.thread_id=$2 AND m.run_id=$1
    AND m.role='tool' AND m.position IS NOT NULL AND m.parts @> jsonb_build_array(
      jsonb_build_object('type','tool_result','tool_call_id',a.id::text)))
ORDER BY a.seq"""

# The run's held calls that are settled with a result its thread does not hold yet: refused
# before anyone was asked, or declined. A run resuming with answers gives the model each as its
# row says (ToolCallLedger.PreferRows), whatever the framework made for it.
_SETTLED = """
SELECT c.model_call_id,c.result::text AS result,c.is_error FROM tool_calls c
WHERE c.run_id=$1 AND c.approval_request_id IS NOT NULL AND c.model_call_id IS NOT NULL
  AND c.result IS NOT NULL
  AND NOT (c.status='approved' AND c.tool_name='conversation_request_input')
  AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.thread_id=$2 AND m.run_id=$1
    AND m.role='tool' AND m.position IS NOT NULL AND m.parts @> jsonb_build_array(
      jsonb_build_object('type','tool_result','tool_call_id',c.id::text)))"""


def preview(value: JsonValue, secrets: Sequence[str], model_name: str | None = None) -> str:
    """RunSession.Preview: a string as it is, anything else as its JSON as System.Text.Json
    writes it, redacted by the run (its key or sign-in tokens and every token shape), then cut
    to 500 UTF-16 units. A card is sent whole: it is already bounded, and a client cannot draw
    a card from half of its JSON."""
    if model_name == meaning.MODEL_NAME:
        value = cast("JsonValue", meaning.card(value))
    elif model_name in knowledge.MODEL_NAMES:
        value = cast("JsonValue", knowledge.card(value))
    text = redact(value if isinstance(value, str) else dotnet_json(value), secrets)
    if model_name in _CARD_MODEL_NAMES or len(text) <= PREVIEW_LENGTH // 2:
        return text
    # .NET cuts UTF-16 units. The first 500 characters hold at least 500 units.
    units = text[:PREVIEW_LENGTH].encode("utf-16-le", "surrogatepass")
    if len(units) == PREVIEW_LENGTH * 2:
        return text[:PREVIEW_LENGTH]
    cut = units[: PREVIEW_LENGTH * 2].decode("utf-16-le", "surrogatepass")
    # A pair cut in two leaves its first half, which System.Text.Json writes as U+FFFD.
    return cut[:-1] + "\ufffd" if "\ud800" <= cut[-1] <= "\udbff" else cut


def _iso(value: datetime) -> str:
    stamp = value.isoformat(timespec="microseconds")
    return stamp[:-6] + "0" + stamp[-6:]


def read_time(zone: object) -> ToolOutcome:
    now = datetime.now(UTC)
    utc = _iso(now)
    if not isinstance(zone, str) or not zone.strip():
        return ToolOutcome({"utc": utc})
    try:
        if len(zone) > 255 or not zone.isascii():
            raise ValueError
        local = now.astimezone(ZoneInfo(zone))
    except (ValueError, ZoneInfoNotFoundError, OSError):
        return ToolOutcome(
            {
                "utc": utc,
                "error": f"The time zone {zone} is not known. Use an IANA name such as Europe/Berlin.",
            }
        )
    return ToolOutcome({"utc": utc, "time_zone": zone, "local": _iso(local)})


def _outside_read(name: str, arguments: Mapping[str, JsonValue]) -> bool:
    return name in {"web_search", "web_fetch"} or (
        name in {"conversation_read", "conversation_search"}
        and arguments.get("include_tool_results") is True
    )


class Governor:
    def __init__(
        self,
        pool: DatabasePool,
        claim: Claim,
        policy: Policy = DEFAULT,
        service: Decisions | None = None,
        run_child: Callable[[Claim], Awaitable[None]] | None = None,
        *,
        sandbox: SandboxBroker | None = None,
    ) -> None:
        self.sandbox = sandbox
        self.catalog = (
            _CATALOG
            | {t.name: t for t in sandbox_tools(sandbox.provider if sandbox else None, policy)}
            | {t.name: t for t in search_tools(web_search_configured())}
        )
        self.service = service
        self.run_child = run_child
        self.scores: dict[str, tuple[str, str, tuple[Rule, ...], dict[UUID, float | None]]] = {}
        self.pool = pool
        self.claim = claim
        self.policy = policy
        # The tool servers' tools this execution does not list: their calls come through tools_use.
        self.unlisted: frozenset[str] = frozenset()
        # Settled calls of the held round the run resumes, by model call id (prepare).
        self.settled: dict[str, tuple[JsonValue, bool]] = {}
        # Calls whose output went to the log as it came, so it is not written again at the end.
        self.streamed: set[UUID] = set()
        # The run's own model key or sign-in tokens, removed from every result before it is
        # stored (Runtime sets it to the run's redaction.Secrets, which a renewed token joins).
        self.secrets: Sequence[str] = ()
        # The tools the run was offered when it was prepared (RunSession's tools), which name a
        # call in tool.requested even once its grant is gone.
        self.offered: dict[str, Grant] = {}
        # The arguments the model wrote for a call the gate refused, which the refusal leaves out
        # of the call itself: a held call's row keeps them (RecordPendingApproval runs first).
        self.refused_arguments: dict[str, Mapping[str, JsonValue]] = {}
        # Model call ids of cut-off calls this execution runs again (resume_reads).
        self.again: set[str] = set()
        self.batch_reads: dict[str, ToolCallRequest] = {}
        self.waiting_reads: set[str] = set()
        # Held calls a rule check let go on with no person (ToolCallLedger.Clear): their rows carry
        # cleared_at from the clear on, and they never count as a person's approval.
        self.cleared: set[UUID] = set()
        # What the rules said about each call the gate decided, by model call id, when a rule
        # applied that the gate writes down (RunGovernor.RuleOnCall: every effect but ask, which
        # is written when the person is asked): written to the log when the call is refused or
        # starts, with the call's id.
        self.ruled: dict[str, RuleDecision] = {}
        # The primary model's vision and the budget for a separate paired-screen reader.
        self.screen_vision = False
        self.screen_meter: Meter | None = None
        # Browsers the run may use right now, and whether fast computer use is ready for them.
        self.browser_vision = False
        self.browser_names: tuple[str, ...] = ()
        self.browser_pilot_ready = False
        # Whether the run looks something up for a person's lead, as its last read of grants found.
        self.looks_up = False

    async def _browsers(self, work: TenantWork, c: Claim) -> tuple[str, ...]:
        rows = await work.connection.fetch(
            """SELECT c.name FROM runs r JOIN runs root ON root.id=r.root_run_id
                 JOIN threads h ON h.id=root.thread_id
                 JOIN connectors c ON c.space_id=root.space_id
                   AND c.audience_user_id=root.principal_user_id AND c.platform='browser'
                WHERE r.id=$1 AND r.principal_user_id=$2 AND root.principal_user_id=$2
                  AND h.audience_user_id=$2 AND root.trigger='message'
                  AND c.paired_at IS NOT NULL
                  AND c.last_seen_at>now()-interval '60 seconds'
                  AND (NOT c.only_chosen_bots OR EXISTS(SELECT 1 FROM connector_bots cb
                       WHERE cb.connector_id=c.id AND cb.bot_id=r.bot_id))
                ORDER BY c.name,c.id""",
            c.run,
            c.user,
        )
        return tuple(str(row["name"]) for row in rows)

    async def _pilot_ready(self, work: TenantWork, c: Claim) -> bool:
        if not self.policy.enabled("AllowScreenPilot"):
            return False
        offered = offered_decision_kinds(self.policy)
        if not offered:
            return False
        ready = await work.connection.fetchval(
            """SELECT coalesce((s.settings->>'fast_computer_use')::boolean,false)
                   AND EXISTS(SELECT 1 FROM decision_connections d
                               WHERE d.space_id=s.id AND d.status='ready'
                                 AND d.kind=ANY($2::text[]))
                 FROM spaces s WHERE s.id=$1""",
            c.space,
            list(offered),
        )
        return bool(ready)

    async def grants(self, work: TenantWork) -> dict[str, Grant]:
        c = self.claim
        run = await c.lock(work)
        if run["cancel_requested_at"]:
            return {}
        # A missing parent call must never turn a restricted lookup into a normal run.
        if run["parent_tool_call_id"] is not None and run["started_by_tool"] is None:
            return {}
        board = run["board_number"] is not None
        if board and (
            run["board_reported"] or not await board_runs.current(work, run, self.policy)
        ):
            return {}
        self.looks_up = run["started_by_tool"] == bot_lookup.NAME
        level = await bot_limit(work, c.bot, self.policy)
        if run["trigger"] in {"schedule", "initiative"} and await work.connection.fetchval(
            """SELECT origin='daily_review' OR reviews_thread_id IS NOT NULL
                 OR EXISTS(SELECT FROM dreams WHERE thread_id=$1) FROM threads WHERE id=$1""",
            c.thread,
        ):
            # RunExecutor: a daily review is given no tools (reviewsConversation), nor is a skill
            # review or a dream.
            return {}
        gate = None
        if run["trigger"] == "initiative":
            gate = await self._gate(work, run)
            if gate is None:
                return {}
        rows = await work.connection.fetch(
            f"""SELECT t.id,t.name,t.definition_hash,g.effect,m.role,b.sandbox_policy,
            m.saves_chat_notes_without_asking,
            CASE WHEN $1::uuid=$6::uuid AND NOT m.saves_chat_notes_without_asking
                 THEN EXISTS(SELECT FROM runs WHERE thread_id=$3 AND tainted)
                 ELSE false END AS ask_for_note,
            o.sandbox_settings->'desktop'='true'::jsonb as desktop,
            (b.memory_settings->'enabled'='true'::jsonb AND h.audience_user_id=$2) AS memory,
            (b.initiative_allowed AND h.audience_user_id=$2 AND NOT EXISTS(SELECT 1 FROM person_initiative i
                WHERE i.audience_user_id=$2 AND (i.level='off' OR b.id=ANY(i.private_bot_ids)))) AS plans,
            (h.audience_user_id=$2 AND EXISTS(SELECT 1 FROM person_initiative i
                WHERE i.audience_user_id=$2 AND i.lead_bot_id=b.id)) AS leads,
            (SELECT settings->$5='true'::jsonb FROM spaces WHERE id=$6) AS proposals,
            ({EXTENSION} AND EXISTS(SELECT 1 FROM memory_indexes WHERE space_id=$6)) AS by_meaning,
            NOT EXISTS (SELECT 1 FROM tool_grants x JOIN bot_ancestors a ON a.ancestor_bot_id=x.bot_id
                WHERE a.descendant_bot_id=b.id AND x.tool_id=g.tool_id AND x.review_state<>'current') AS reviewed
            FROM effective_grants($1) g
            JOIN tools granted ON granted.id=g.tool_id AND granted.source_kind='builtin'
              AND granted.state='available' AND granted.name<>'local.pilot'
            JOIN tools t ON t.id=granted.id OR (
                granted.name='local.look' AND t.name='local.pilot' AND t.space_id=granted.space_id
                AND EXISTS(SELECT 1 FROM spaces s JOIN decision_connections d ON d.space_id=s.id
                    WHERE s.id=t.space_id AND d.status='ready'
                      AND s.settings->>'fast_computer_use'='true')
                AND EXISTS(SELECT 1 FROM connectors c WHERE c.space_id=t.space_id
                    AND c.audience_user_id=$2 AND c.screen IS NOT NULL
                    AND c.paired_at IS NOT NULL AND c.last_seen_at>now()-interval '60 seconds'
                    AND (NOT c.only_chosen_bots OR EXISTS(SELECT 1 FROM connector_bots cb
                         WHERE cb.connector_id=c.id AND cb.bot_id=$1))))
            JOIN bots b ON b.id=$1 AND b.status='active' AND b.space_id=t.space_id
            JOIN bots o ON o.id=sandbox_owner($1) AND o.space_id=b.space_id
            JOIN memberships m ON m.space_id=b.space_id AND m.user_id=$2
            JOIN threads h ON h.id=$3 AND h.bot_id=b.id
            WHERE t.name=ANY($4::text[]) AND t.source_kind='builtin' AND t.state='available'
            AND g.effect IN ('ask','allow') ORDER BY t.name""",  # noqa: S608 - fixed text.
            c.bot,
            c.user,
            c.thread,
            list(self.catalog.keys() & CHAT_TOOLS) if c.bot == c.space else list(self.catalog),
            MAY_PROPOSE,
            c.space,
        )
        self.browser_names = ()
        self.browser_pilot_ready = False
        if any(row["name"] == "local.browser" for row in rows):
            self.browser_names = await self._browsers(work, c)
            if self.browser_names and any(
                row["name"] == "local.browser" and row["effect"] == "allow" for row in rows
            ):
                self.browser_pilot_ready = await self._pilot_ready(work, c)
        rules = await RuleRuntime(self.policy).load(work, c.bot)
        ask = enabled(rules, "before_tool", ask=True) or any(
            rule.enabled
            and not rule.off_here
            and rule.checkpoint == "before_tool"
            and any(c.kind == "judged" for c in rule.conditions)
            for rule in rules.rules
        )
        grants = {}
        asks_for_commands = any(
            row["name"] == "sandbox.run" and row["effect"] == "ask" for row in rows
        )
        for row in rows:
            tool = self.catalog[row["name"]]
            if board and run["board_review"] and tool.name == "board.plan":
                continue
            if board != (tool.name in board_runs.NAMES):
                continue
            if tool.name in ALL_SANDBOX_NAMES and (
                row["sandbox_policy"] == "none"
                or not row["reviewed"]
                or (tool.name.startswith("computer.") and not row["desktop"])
            ):
                continue
            if row["definition_hash"] != tool.definitionHash or (
                tool.name in NAMES and not row["memory"]
            ):
                continue
            if tool.name == private_input.NAME and (
                c.root
                or c.audience != c.user
                or run["trigger"] != "message"
                or run["parent_run_id"]
                or not row["reviewed"]
            ):
                continue
            if tool.name.startswith("plan.") and not (
                row["plans"] and self.policy.enabled("AllowInitiative")
            ):
                continue
            if tool.name == "plan.look_again" and not row["leads"]:
                continue
            if (tool.name in ROUTINES or tool.name in RULE_TOOL_NAMES) and row["role"] not in {
                "admin",
                "owner",
            }:
                continue
            if tool.name in proposals.NAMES and not (
                # A planning pass has no person to read the text with.
                gate is None
                and row["proposals"]
                and self.policy.enabled("AllowBotsProposingSkills")
            ):
                continue
            if tool.name == meaning.NAME and not (
                row["by_meaning"] and self.policy.enabled("AllowMemorySearch")
            ):
                continue
            if tool.name == "image.create" and not self.policy.enabled("AllowImageGeneration"):
                continue
            if tool.name.startswith("phone.") and not self.policy.enabled("AllowPhoneCalls"):
                continue
            if tool.name in LOCAL and not self.policy.enabled("AllowLocalConnectors"):
                continue
            if tool.name == "local.browser" and not self.browser_names:
                continue
            if tool.name == "local.pilot" and not self.policy.enabled("AllowScreenPilot"):
                continue
            if tool.name in SCREEN and not self.policy.enabled("AllowLocalScreen"):
                continue
            if tool.name.startswith("web.") and not self.policy.enabled("AllowWebTools"):
                continue
            if tool.name in {
                "tools.suggest_connection",
                "tools.propose_connection",
            } and not self.policy.enabled("AllowToolConnections"):
                continue
            if tool.name.startswith("crew.") and not self.policy.enabled("AllowBotsBuildingBots"):
                continue
            if tool.name in {"message_bot", bot_lookup.NAME} and not self.policy.enabled(
                "AllowBotMessaging"
            ):
                continue
            if tool.name == bot_lookup.NAME and not (
                # Only a person's lead, talking with that person alone or thinking ahead for them.
                row["leads"] and not c.root and run["trigger"] in {"message", "initiative"}
            ):
                continue
            if self.looks_up and (
                tool.name not in bot_lookup.READS
                or (run["tainted"] and tool.name in bot_lookup.WEB)
            ):
                continue
            if c.root and tool.name in {
                "conversation.reply_to",
                "conversation.show",
                "output.write",
            }:
                continue
            if gate is not None and not gate.offers(tool.name, tool.sensitivity):
                continue
            current = effect(
                tool,
                row["effect"],
                level,
                reviewed=row["reviewed"],
                force=run["requires_call_approval"] or (run["tainted"] and row["effect"] == "ask"),
            )
            if tool.name in ALL_SANDBOX_NAMES and (
                row["effect"] == "ask" or run["requires_call_approval"] or tool.holdsForAPerson
            ):
                current = "ask"
            if tool.name == RUN_SCRIPT and asks_for_commands:
                # A script is a command, so it never runs with less asking than a command does.
                current = "ask"
            later = c.bot == c.space and tool.name in WRITES
            if later and row["ask_for_note"]:
                current = "ask"
            if gate is not None:
                current = gate.effect_for(
                    tool.name, tool.sensitivity, current, tainted=run["tainted"], connected=False
                )
                if current == "deny":
                    continue
                later = gate.may_ask_later(tool.name, tool.sensitivity)
            if self.looks_up and current != "allow":
                continue
            grant = Grant(
                row["id"],
                tool,
                "ask" if tool.name == "crew.change" else current,
                later=later or ask,
                auto_notes=c.bot == c.space
                and tool.name in WRITES
                and row["saves_chat_notes_without_asking"],
                timed_screen=(
                    tool.name
                    in {
                        "local.click",
                        "local.scroll",
                        "local.windows",
                        "local.look",
                        "local.show",
                        "local.key",
                        "local.type",
                    }
                    and current == "ask"
                    and row["effect"] == "ask"
                    and row["reviewed"]
                    and not tool.alwaysAsks
                    # Which computer's screen it was is compared where the computer is known.
                    and (not run["tainted"] or run["tainted_by_screen"] is not None)
                    and not run["requires_call_approval"]
                    and run["trigger"] == "message"
                    and not c.root
                    and c.user == c.audience
                ),
            )
            grants[grant.model_name] = grant
        # The internal pilot follows the live read-screen grant, including its approval level.
        if "local_pilot" in grants:
            look = grants.get("local_look")
            pilot = grants["local_pilot"]
            if look is None or look.effect != "allow" or pilot.effect != "allow":
                del grants["local_pilot"]
        if not board and self.policy.enabled("AllowToolConnections"):
            for key, label, tool, granted, connection in await connected(work, c):
                current = "ask" if run["requires_call_approval"] else granted
                later = False
                if gate is not None:
                    current = gate.effect_for(
                        tool.name, tool.sensitivity, current, tainted=run["tainted"], connected=True
                    )
                    if current == "deny":
                        continue
                    later = gate.may_ask_later(tool.name, tool.sensitivity)
                if self.looks_up and (tool.sensitivity != "Read" or current != "allow"):
                    continue
                if label in grants:
                    raise ValueError("Duplicate model tool name")
                grants[label] = Grant(key, tool, current, label, connection, later or ask)
        return grants

    async def _gate(self, work: TenantWork, run: asyncpg.Record) -> Gate | None:
        """A planning pass's gate (InitiativeService.FindGate), or None when no pass may run."""
        return await find_gate(
            work.connection,
            self.policy.enabled("AllowInitiative"),
            self.claim.bot,
            run["principal_user_id"],
            run["thread_id"],
        )

    def _schema(self, grant: Grant) -> dict[str, object]:
        if grant.remote_name or grant.tool.name != "local.browser":
            return grant.tool.inputSchema
        pilot = next(tool for tool in builtins() if tool.name == "local.pilot")
        return browser_schema_for(
            grant.tool.inputSchema,
            self.browser_names,
            pilot.inputSchema,
            fast_ready=self.browser_pilot_ready,
            vision=self.browser_vision,
        )

    async def prepare(self) -> tuple[list[ToolDefinition], list[ApprovalResponse]]:
        async with self.claim.begin(self.pool) as work:
            grants = await self.grants(work)
            offer = grants.get("tools_suggest_connection")
            if offer is not None:
                from drover.mcp.suggest import offered_description

                grants["tools_suggest_connection"] = replace(
                    offer,
                    tool=offer.tool.model_copy(
                        update={
                            "description": await offered_description(
                                work, self.policy, offer.tool.description
                            )
                        }
                    ),
                )
            lookup = grants.get(bot_lookup.NAME)
            if lookup is not None:
                bots = await bot_lookup.readers(work, self.policy, self.catalog, self.claim.run)
                described = bot_lookup.offered_description(lookup.tool.description, bots)
                grants[bot_lookup.NAME] = replace(
                    lookup, tool=lookup.tool.model_copy(update={"description": described})
                )
            self.offered = grants
            decisions = await work.connection.fetch(_ANSWERS, self.claim.run, self.claim.thread)
            if decisions:
                for call in decisions:
                    if call["read_args"] and _outside_read(
                        call["tool_name"], args := json.loads(call["read_args"])
                    ):
                        self.batch_reads[call["model_call_id"]] = ToolCallRequest(
                            str(self.claim.run),
                            call["model_call_id"],
                            str(call["tool_id"]),
                            call["tool_name"],
                            args,
                            True,
                        )
                # Read in the same transaction, only when the run resumes with answers.
                self.settled = {
                    row["model_call_id"]: (json.loads(row["result"]), row["is_error"])
                    for row in await work.connection.fetch(
                        _SETTLED, self.claim.run, self.claim.thread
                    )
                }
            tools = [
                ToolDefinition(
                    str(g.id),
                    g.model_name,
                    g.tool.description,
                    self._schema(g),
                    g.effect == "ask" or g.later or consent.scope_of(g.tool.name) is not None,
                    defined_by_server=g.remote_name is not None,
                    group=g.connection,
                    # Work given to other bots takes turns, so each sees what the last one spent.
                    read_only=g.tool.sensitivity == "Read"
                    and (g.remote_name is not None or g.tool.name not in delegation.NAMES),
                )
                for g in grants.values()
            ]
            return tools, [
                ApprovalResponse(r["approval_request_id"], r["status"] != "denied")
                for r in decisions
            ]

    async def decide(self, request: ToolCallRequest) -> ToolCallDecision:
        denied = ToolCallDecision("refuse", "This tool is no longer available.", {})
        if request.run_id != str(self.claim.run) or not 0 < len(request.call_id) <= 200:
            return denied
        args = dict(request.arguments)
        if self._answered(request) is not None:
            return ToolCallDecision("run")
        async with self.claim.begin(self.pool) as work:
            grant = (await self.grants(work)).get(request.tool_name)
            if not grant or str(grant.id) != request.tool_id:
                return self._asked(request, denied)
            rules = await RuleRuntime(self.policy).load(work, self.claim.bot)
            subject = RuleSubject(
                "before_tool",
                grant.tool.name,
                cast("ToolKind", grant.tool.sensitivity.lower()),
                args,
            )
            if not self.service or not rules.judgments_due(subject):
                decision = await tool_rule(work, self.claim, rules, grant.tool, args)
                self._note(request.call_id, decision)
                return self._asked(
                    request, await self._resolve(work, grant, request, decision), grant
                )
        scores = await judgments(self.service, rules, subject)
        async with self.claim.begin(self.pool) as work:
            if (await self.grants(work)).get(request.tool_name) != grant:
                return self._asked(request, denied, grant)
            live = await RuleRuntime(self.policy).load(work, self.claim.bot)
            if live.rules != rules.rules:
                return self._asked(request, denied, grant)
            decision = await tool_rule(work, self.claim, rules, grant.tool, args, scores=scores)
            self._note(request.call_id, decision)
            verdict = await self._resolve(work, grant, request, decision)
            if verdict.verdict == "run":
                encoded = json.dumps(
                    dict(verdict.arguments if verdict.arguments is not None else args),
                    sort_keys=True,
                    allow_nan=False,
                )
                self.scores[request.call_id] = (grant.model_name, encoded, live.rules, scores)
            return self._asked(request, verdict, grant)

    def _answered(self, request: ToolCallRequest) -> ToolOutcome | None:
        """The result of a proposal a person approved. The skill was saved with the answer, so
        nothing is left to run, whatever changed since."""
        if request.approved and request.tool_name in _PROPOSALS:
            settled = self.settled.get(request.call_id)
            return ToolOutcome(*settled) if settled is not None else None
        return None

    def _asked(
        self, request: ToolCallRequest, decision: ToolCallDecision, grant: Grant | None = None
    ) -> ToolCallDecision:
        """The model asked for this call: its tool.requested waits for the run's next write.

        A call a person approved was asked for when it was held, so it is not asked again.
        """
        if decision.verdict == "refuse":
            self.refused_arguments[request.call_id] = request.arguments
        if not request.approved:
            arguments = request.arguments
            if decision.verdict == "run" and decision.arguments is not None:
                arguments = decision.arguments
            # Until a sibling read is answered the note has no durable decision.
            # _record announces it when it is actually held or released, so a
            # resumed worker does not close it as an interrupted call.
            if not decision.after_batch:
                self._ask(request.call_id, request.tool_name, arguments, grant)
            if (
                self.claim.bot == self.claim.space
                and grant
                and decision.verdict == "run"
                and _outside_read(request.tool_name, arguments)
            ):
                if grant.effect == "ask" or decision.rule:
                    self.waiting_reads.add(request.call_id)
                else:
                    self.batch_reads[request.call_id] = replace(request, arguments=arguments)
        return decision

    async def _can_save_after_reads(self, allowed: bool, auto_notes: bool) -> bool | None:
        # The framework holds every call in a mixed batch until all approvals arrive.
        # Run allowed outside reads through the same gate first. Their ledger rows
        # supply their results when the framework releases the batch.
        for read in list(self.batch_reads.values()):
            await self.invoke(read)
        if self.waiting_reads:
            return None
        return allowed and (auto_notes or not self.claim.calls.read_outside)

    def _ask(
        self,
        call: str,
        model_name: str,
        arguments: object,
        grant: Grant | None = None,
        via: str | None = None,
    ) -> None:
        """RunSession.RequestTool: once a call, and not for a call an earlier execution asked."""
        if call in self.claim.calls.requested:
            return
        self.claim.calls.requested.add(call)
        row = _tool_call_id(self.claim.run, call)
        if row in self.claim.calls.before:
            return
        tool = grant or self.offered.get(model_name)
        redacted = redact_json(arguments, self.secrets)
        self.claim.calls.asked.append(
            {
                "toolCallId": row,
                "toolName": tool.tool.name if tool else model_name,
                "title": tool.tool.title if tool else lookup_title(model_name, redacted),
                # RunSession.RequestTool: redactor.Redact(arguments).GetRawText().
                "arguments": dotnet_json(redacted),
                # RunSession.Effect: a lookup tool is in no catalog and needs no grant; any
                # other name no run tool has is denied.
                "effect": tool.effect
                if tool
                else "allow"
                if model_name in LOOKUP_NAMES
                else "deny",
                "via": via or (VIA if model_name in self.unlisted else None),
            }
        )

    def asked(self, call: str, model_name: str, arguments: Mapping[str, JsonValue]) -> None:
        """CallRecorder: a lookup call, or a call to a name no run tool has, is requested as the
        model asks for it, as the gate's calls are (AgentEventTranslator)."""
        self._ask(call, model_name, arguments)

    async def _say_asked(self, work: TenantWork) -> None:
        """Writes the tool.requested events waiting, in the order the calls were asked for."""
        for data in take_asked(self.claim):
            await append(work, self.claim, "tool.requested", data)

    async def refused(
        self, call: str, model_name: str, reason: str, *, held: ApprovalRequested | None
    ) -> None:
        """RunSession.CompleteTool for a call the gate refused (MarkRefused): "refused", with the
        refusal as its result and no time, since it never started. A held call refused before a
        person is asked (RefusesBeforeAsking) ends as "failed", as the engine reports it, and
        keeps the row the engine wrote as it was held (ToolCallLedger.RecordPendingApproval),
        completed as failed with the refusal as its result (ToolCallLedger.RefuseHeld). Any other
        refused call of a catalog tool gets a failed row with the refusal as its result
        (ToolGate.Finish, ToolCallLedger.Finish), unless a rule stopped the run."""
        self._ask(call, model_name, {})
        if call in self.claim.calls.completed:
            return
        self.claim.calls.completed.add(call)
        if held is not None:
            # The framework would tell the model that a person rejected the call.
            self.settled[call] = ({"error": reason}, True)
        c = self.claim
        grant = self.offered.get(model_name)
        arguments = self.refused_arguments.pop(call, {})
        ruled = self._ruled(call, refused=reason)
        async with c.begin(self.pool) as work:
            if held is not None and grant is not None:
                await self._finish_refused(work, grant, call, arguments, {"error": reason}, held)
            if ruled is not None and held is not None:
                # RefusesBeforeAsking decides before the held call is requested.
                await append(
                    work, c, "rule.fired", fired(ruled, "before_tool", _tool_call_id(c.run, call))
                )
            await self._say_asked(work)
            if ruled is not None and held is None:
                # RunGovernor.Decide: the reply that asked is announced before the call's rule.
                await announce(work, c)
                await append(
                    work, c, "rule.fired", fired(ruled, "before_tool", _tool_call_id(c.run, call))
                )
            if ruled is not None and ruled.effect == "stop":
                # RunSession.EndByRule cancels the run: the refused call never started, so its
                # end is not written, and the run's end closes nothing for it.
                await work.commit()
                raise self._end(ruled)
            if held is None and grant is not None:
                await self._finish_refused(work, grant, call, arguments, {"error": reason})
            await append(
                work,
                c,
                "tool.completed",
                {
                    "toolCallId": _tool_call_id(c.run, call),
                    "outcome": "failed" if held else "refused",
                    "isError": True,
                    "preview": preview({"error": reason}, self.secrets, model_name),
                    "durationMs": 0,
                },
            )
            await work.commit()

    async def _finish_refused(
        self,
        work: TenantWork,
        grant: Grant,
        call: str,
        arguments: Mapping[str, JsonValue],
        result: JsonValue,
        held: ApprovalRequested | None = None,
    ) -> None:
        """A refused call's row, failed with the refusal as its result, started and finished
        now (ToolCallLedger.Finish and Complete; NewToolCallRow keeps the arguments redacted and
        the definition hash the run was offered). A row the call already has is ended whatever
        its status, as Finish ends it; a held call's row only while it still waits for a person,
        as RefuseHeld ends it. The model's call id is kept, as every row here keeps it, so
        tool_result_read finds the refusal by it (ToolResultReader reads the row by its id)."""
        if not 0 < len(call) <= 200:
            return
        c = self.claim
        await work.connection.execute(
            """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
               arguments,status,is_error,model_call_id,approval_request_id,tool_definition_hash,
               result,started_at,finished_at)
               VALUES($1,$2,$3,$4,$5,$6,$7,$8,'failed',true,$9,$10,$11,$12,now(),now())
               ON CONFLICT (id) DO UPDATE SET status='failed',is_error=true,result=EXCLUDED.result,
                 started_at=coalesce(tool_calls.started_at,now()),finished_at=now()
               WHERE $10::text IS NULL OR tool_calls.status='pending_approval'""",
            _tool_call_id(c.run, call),
            c.space,
            c.audience,
            c.run,
            c.thread,
            grant.id,
            grant.model_name,
            dotnet_json(redact_json(arguments, self.secrets)),
            call,
            held.request_id if held is not None else None,
            grant.tool.definitionHash,
            json.dumps(result),
        )

    async def _resolve(
        self,
        work: TenantWork,
        grant: Grant,
        request: ToolCallRequest,
        decision: RuleDecision | None,
    ) -> ToolCallDecision:
        verdict = self.verdict(decision)
        if (
            grant.tool.name == private_input.NAME
            and not grant.remote_name
            and verdict.verdict == "run"
        ):
            args = dict(request.arguments if verdict.arguments is None else verdict.arguments)
            if not private_input.question(args, self.policy):
                return ToolCallDecision("refuse", "Use a valid private input request.", {})
        if self.looks_up and verdict.rule is not None:
            return ToolCallDecision("refuse", bot_lookup.NEEDS_APPROVAL, {})
        if (
            grant.tool.name in proposals.NAMES
            and not grant.remote_name
            and verdict.verdict == "run"
        ):
            refusal = await proposals.refusal(
                work,
                self.policy,
                self.claim.space,
                self.claim.user,
                self.claim.bot,
                grant.tool.name,
                request.arguments if verdict.arguments is None else verdict.arguments,
            )
            return verdict if refusal is None else ToolCallDecision("refuse", refusal, {})
        if (
            grant.tool.name == "tools.propose_connection"
            and not grant.remote_name
            and verdict.verdict == "run"
        ):
            from drover.mcp.propose import refusal as propose_refusal

            refused = await propose_refusal(
                work,
                self.policy,
                self.claim.space,
                self.claim.user,
                dict(request.arguments if verdict.arguments is None else verdict.arguments),
            )
            return verdict if refused is None else ToolCallDecision("refuse", refused, {})
        if (
            grant.tool.name in imported_skills.NAMES
            and not grant.remote_name
            and verdict.verdict == "run"
        ):
            # Nobody is asked about a file that is not there, or a script that cannot run.
            found = await imported_skills.find(
                work,
                self.claim,
                GovernedSandbox(self.sandbox) if self.sandbox else None,
                grant.tool.name,
                request.arguments if verdict.arguments is None else verdict.arguments,
            )
            if isinstance(found, str):
                return ToolCallDecision("refuse", found, {})
        if (
            self.claim.bot == self.claim.space
            and grant.tool.name in WRITES
            and verdict.verdict == "run"
        ):
            allowed = grant.effect == "allow" and verdict.rule is None
            return replace(
                verdict, after_batch=lambda: self._can_save_after_reads(allowed, grant.auto_notes)
            )
        if (
            grant.later
            and grant.effect == "allow"
            and verdict.verdict == "run"
            and verdict.rule is None
            and not consent.scope_of(grant.tool.name)
        ):
            # The live grant allows this call and no rule asks about these arguments.
            return replace(verdict, reuse_consent=True)
        if grant.remote_name or not consent.scope_of(grant.tool.name) or verdict.verdict != "run":
            return verdict
        args = dict(request.arguments if verdict.arguments is None else verdict.arguments)
        if grant.tool.name == "local.browser" and args.get("action") != "pilot":
            if not valid_command(args):
                return ToolCallDecision(
                    "refuse", "Check the browser action, tab and arguments.", {}
                )
            if args.get("action") == "screenshot" and not self.browser_vision:
                return ToolCallDecision("refuse", "Use read for text and element references.", {})
        computer = await consent.resolve(
            work,
            self.claim.run,
            grant.tool.name,
            args,
            timed_tool=grant.id if grant.timed_screen and decision is None else None,
        )
        if not computer or (computer.routine and grant.effect != "allow"):
            return ToolCallDecision(
                "refuse", "No allowed connected computer can run this call.", {}
            )
        args["computer"] = computer.name
        return ToolCallDecision(
            "run",
            arguments=args,
            reuse_consent=computer.allowed
            and (grant.effect == "allow" or computer.recent_screen_action)
            and verdict.rule is None,
            rule=verdict.rule,
        )

    def _note(self, call: str, decision: RuleDecision | None) -> None:
        if decision is not None and decision.effect != "ask":
            self.ruled[call] = decision
        else:
            self.ruled.pop(call, None)

    def _ruled(self, call: str, *, refused: str | None = None) -> RuleDecision | None:
        """The rule the gate decided the call by, taken once. A refusal is the rule's only when
        it is the rule's own sentence: anything else refused the call before the rules."""
        ruled = self.ruled.pop(call, None)
        if ruled is None:
            return None
        if refused is None:
            return ruled if ruled.effect == "redact" else None
        return (
            ruled if ruled.effect in {"block", "stop"} and refused == call_refusal(ruled) else None
        )

    def _end(self, outcome: RuleDecision) -> RunEnded:
        """RunSession.EndByRule: the first rule to end the run is the one the run reports."""
        if self.claim.calls.ended is None:
            self.claim.calls.ended = stopped(outcome)
        return RunEnded(self.claim.calls.ended)

    @staticmethod
    def verdict(decision: RuleDecision | None) -> ToolCallDecision:
        if not decision:
            return ToolCallDecision("run")
        if decision.effect == "ask":
            return ToolCallDecision(
                "run", rule=ApprovalRule(decision.rule_id, decision.rule_name, decision.why)
            )
        if decision.effect == "redact" and isinstance(decision.redacted_json, dict):
            return ToolCallDecision("run", arguments=decision.redacted_json)
        return ToolCallDecision("refuse", call_refusal(decision), {})

    async def _record(
        self,
        work: TenantWork,
        grant: Grant,
        call: str,
        args: str,
        approval: str | None,
        via: str | None = None,
        value: object = None,
        *,
        cleared: bool = False,
    ) -> asyncpg.Record:
        """The call's row. ``cleared``: a rule check let a held call go on with no person, and
        the row records when (ToolCallLedger.Clear), before the call starts."""
        c = self.claim
        if (
            not 0 < len(call) <= 200
            or len(args) > 65536
            or (approval is not None and not 0 < len(approval) <= 200)
        ):
            raise ValueError("Invalid tool request")
        # The model may not have been asked through the gate's first look (a call a person
        # approves, or one invoked directly): it is requested here, before its row is used.
        self._ask(call, grant.model_name, json.loads(args) if value is None else value, grant, via)
        await self._say_asked(work)
        row = await work.connection.fetchrow(
            """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,tool_name,
               arguments,status,is_error,model_call_id,approval_request_id,tool_definition_hash,
               cleared_at)
               VALUES($1,$2,$3,$4,$5,$6,$12,$7,$8,false,$9,$10,$11,CASE WHEN $13 THEN now() END)
               RETURNING *""",
            # ToolCallIds.For: derived from the run and the model's call id, so every part of the
            # run, and every execution of it, finds the same row.
            _tool_call_id(c.run, call),
            c.space,
            c.audience,
            c.run,
            c.thread,
            grant.id,
            args,
            "pending_approval" if approval else "running",
            call,
            approval,
            grant.tool.definitionHash,
            # The name the model was given, as .NET keeps it (GovernedToolFunction: ToolName =
            # definition.Name, the RunTool's ModelName); readers accept either form.
            grant.model_name,
            cleared,
        )
        if not row:
            raise RuntimeError("Tool request was not recorded")
        return row

    async def wait(self, event: ApprovalRequested) -> dict[str, object]:
        """Hold the call for a person. Answers the call as the reply that asked keeps it
        (MessageParts.ToMessage: a ToolCallPart, its arguments redacted)."""
        c = self.claim
        async with c.begin(self.pool) as work:
            await work.connection.fetchval(
                "SELECT id FROM threads WHERE id=$1 FOR NO KEY UPDATE", c.thread
            )
            grant = (await self.grants(work)).get(event.tool_name)
            details, timed = None, False
            if grant and not grant.remote_name and consent.scope_of(grant.tool.name):
                arguments = json.loads(event.arguments)
                target = await consent.resolve(work, c.run, grant.tool.name, arguments)
                if not target or target.routine or arguments.get("computer") != target.name:
                    raise ValueError("The requested computer changed before approval")
                details = target.details()
                timed = grant.timed_screen and target.only_its_screen and not event.rule
            elif not grant or (grant.effect != "ask" and not (grant.later and event.rule)):
                raise ValueError("Grant changed during approval")
            if await work.connection.fetchval(
                "SELECT true FROM tool_calls WHERE run_id=$1 AND (model_call_id=$2 OR approval_request_id=$3)",
                c.run,
                event.call_id,
                event.request_id,
            ):
                raise ValueError("Duplicate tool request")
            row = await self._record(
                work, grant, event.call_id, event.arguments, event.request_id, event.via
            )
            about = None
            if c.bot == c.space and grant.tool.name in WRITES:
                about = await approval_note(
                    work, c, row["id"], grant.tool.name, event.arguments, self.secrets
                )
            if event.rule:
                await append(
                    work,
                    c,
                    "rule.fired",
                    {
                        "ruleId": event.rule.id,
                        "ruleName": event.rule.name,
                        "checkpoint": "before_tool",
                        "effect": "ask",
                        "why": event.rule.why,
                        "toolCallId": row["id"],
                    },
                )
            input_binding = {}
            if grant.tool.name == private_input.NAME and not grant.remote_name:
                from drover.private_input.service import binding

                scope = binding(await c.lock(work), row, self.policy)
                input_binding = {"inputBinding": scope.confirmation}
            if grant.tool.name == "computer.ask_secret":
                if not self.sandbox:
                    raise ValueError("Sandbox unavailable")
                await GovernedSandbox(self.sandbox).bind_pending_hold(
                    work,
                    SandboxRunContext(c.run, c.bot, c.thread, c.space, c.user, c.owner, c.attempt),
                    SandboxCallStamp(
                        row["id"],
                        grant.id,
                        grant.tool.name,
                        grant.tool.definitionHash,
                        json.loads(event.arguments),
                    ),
                )
            await append(
                work,
                c,
                "tool.approval_requested",
                {
                    "toolCallId": row["id"],
                    "requestId": event.request_id,
                    "callId": event.call_id,
                    "details": details,
                    **input_binding,
                    **({"aboutYou": about} if about is not None else {}),
                    **({"canApproveFor15Minutes": True} if timed else {}),
                },
            )
            await work.commit()
        return {
            "type": "tool_call",
            "tool_call_id": str(row["id"]),
            "call_id": event.call_id,
            "tool_name": event.tool_name,
            "arguments": redact_json(json.loads(event.arguments), self.secrets),
        }

    async def invoke(self, request: ToolCallRequest) -> ToolOutcome:
        self.batch_reads.pop(request.call_id, None)
        c = self.claim
        refused = ToolOutcome({"error": "This call is not authorized."}, True)
        if request.run_id != str(c.run):
            return refused
        if (answered := self._answered(request)) is not None:
            return answered
        async with c.begin(self.pool) as work:
            await work.connection.fetchval(
                "SELECT id FROM threads WHERE id=$1 FOR NO KEY UPDATE", c.thread
            )
            grants = await self.grants(work)
            grant = grants.get(request.tool_name)
            if not grant or str(grant.id) != request.tool_id:
                return await self._unauthorized(work, request, refused)
            db = work.connection
            rules = await RuleRuntime(self.policy).load(work, c.bot)
            stamp = self.scores.pop(request.call_id, None)
            scores = None
            if stamp and stamp[:3] == (
                grant.model_name,
                json.dumps(dict(request.arguments), sort_keys=True, allow_nan=False),
                rules.rules,
            ):
                scores = stamp[3]
            decision = await tool_rule(
                work, c, rules, grant.tool, dict(request.arguments), scores=scores
            )
            if decision and not (
                (decision.effect == "ask" and request.approved)
                or (
                    decision.effect == "redact"
                    and decision.redacted_json == dict(request.arguments)
                )
            ):
                return await self._unauthorized(work, request, refused)
            local = not grant.remote_name and consent.scope_of(grant.tool.name) is not None
            timed, screen = False, None
            if local:
                target = await consent.resolve(
                    work,
                    c.run,
                    grant.tool.name,
                    request.arguments,
                    timed_tool=grant.id
                    if grant.timed_screen and request.approved and decision is None
                    else None,
                )
                timed = bool(target and target.recent_screen_action)
                if (
                    not target
                    or not target.allowed
                    or request.arguments.get("computer") != target.name
                ):
                    return await self._unauthorized(work, request, refused)
                if grant.tool.name in consent.OWN_SCREEN:
                    screen = target.id
            args = json.dumps(dict(request.arguments), allow_nan=False)
            row = await db.fetchrow(
                """SELECT *,arguments=$3::jsonb AS same_args FROM tool_calls
                 WHERE run_id=$1 AND model_call_id=$2 FOR UPDATE""",
                c.run,
                request.call_id,
                args,
            )
            if row:
                if (
                    decision
                    and decision.effect == "ask"
                    and row["chat_note"]
                    and json.loads(row["chat_note"]).get("batch")
                ):
                    return refused
                if (
                    c.bot == c.space
                    and _outside_read(request.tool_name, request.arguments)
                    and row["same_args"]
                    and row["tool_id"] == grant.id
                    and row["tool_definition_hash"] == grant.tool.definitionHash
                    and row["status"] in {"completed", "failed"}
                    and row["result"] is not None
                ):
                    return ToolOutcome(json.loads(row["result"]), row["is_error"])
                if (
                    request.approved
                    and not grant.remote_name
                    and grant.tool.name == "computer.ask_secret"
                    and row["status"] == "completed"
                    and row["approval_request_id"]
                    and row["same_args"]
                    and row["tool_definition_hash"] == grant.tool.definitionHash
                    and row["tool_id"] == grant.id
                    and row["decided_by_user_id"] is not None
                ):
                    recorded = json.loads(row["result"])
                    return ToolOutcome(
                        {"typed": isinstance(recorded, dict) and recorded.get("typed") is True}
                    )
                again = (
                    request.call_id in self.again
                    and row["status"] == "running"
                    and row["same_args"]
                    and row["tool_definition_hash"] == grant.tool.definitionHash
                    and row["tool_id"] == grant.id
                )
                if not again and not (
                    request.approved
                    and row["status"] == "approved"
                    and row["approval_request_id"]
                    and row["same_args"]
                    and row["tool_definition_hash"] == grant.tool.definitionHash
                    and row["tool_id"] == grant.id
                    and row["decided_by_user_id"] is not None
                ):
                    return refused
            elif (
                timed
                or grant.effect == "allow"
                and (
                    not request.approved
                    or ((local or grant.later) and not (decision and decision.effect == "ask"))
                )
            ):
                row = await self._record(
                    work,
                    grant,
                    request.call_id,
                    args,
                    None,
                    value=dict(request.arguments),
                    cleared=request.approved,
                )
                if request.approved:
                    self.cleared.add(row["id"])
            else:
                return await self._unauthorized(work, request, refused)
            await self._say_asked(work)
            # RunGovernor.Decide: the reply that asked is announced before its call starts.
            await announce(work, c)
            ruled = self._ruled(request.call_id)
            if ruled is not None:
                # RunGovernor.RuleOnCall writes the rule that redacted the call at the gate.
                await append(work, c, "rule.fired", fired(ruled, "before_tool", row["id"]))
            await append(work, c, "tool.started", {"toolCallId": row["id"]})
            asked: dict[str, object] = {
                "type": "tool_call",
                "tool_call_id": str(row["id"]),
                "call_id": request.call_id,
                "tool_name": grant.model_name,
                # The history keeps the call with its arguments redacted
                # (PostgresChatHistoryProvider.WithRedactedArguments).
                "arguments": redact_json(dict(request.arguments), self.secrets),
            }
            # The call is in the history already, in the reply that asked for it, stored when
            # its model call returned (StoreChatHistoryAsync). One statement finds the reply of
            # a call an earlier execution asked for, or keeps the call when no reply holds it
            # (a run that waited under an earlier version).
            source = c.calls.stored.get(request.call_id) or await _store_once(work, c, asked)
            if not grant.remote_name and grant.tool.name in delegation.NAMES:
                if not self.run_child:
                    return refused
                child: Claim | ToolOutcome | None = None
                if grant.tool.name == bot_lookup.NAME:
                    child = await self._no_reader(work, request)
                child = child or await delegation.begin(
                    work, c, self.policy, row["id"], request, self.secrets
                )
                if isinstance(child, ToolOutcome):
                    return await self._complete(work, row["id"], request, child)
                await work.commit()
                await work.close()
                await self.run_child(child)
                return await self.report(grant, request, row["id"], child)
            if grant.remote_name or grant.tool.name in EXTERNAL:
                remote = Remote(
                    self.pool,
                    self.policy,
                    self.service.vault if self.service else None,
                    self.sandbox,
                )
                # Output is shown as it comes unless a rule may still change the result.
                remote.live = not any(
                    rule.enabled and rule.checkpoint == "after_tool" for rule in rules.rules
                )
                remote.secrets = self.secrets
                remote.shows_screen = self._shows_screen(grant, grants, rules, request.call_id)
                remote.shows_picture = self.browser_vision

                # The MCP bridge verifies the approval state before marking it dispatched.
                async def running() -> None:
                    await db.execute(
                        "UPDATE tool_calls SET status='running',started_at=now() WHERE id=$1",
                        row["id"],
                    )

                # A call a rule check cleared ran on its grant, never on a person's approval
                # (ToolCallLedger.WasApprovedByAPerson): the bridges check it as such.
                stamped = replace(request, approved=False) if row["id"] in self.cleared else request
                verify_first = grant.remote_name is not None or (
                    grant.tool.name in ALL_SANDBOX_NAMES and stamped.approved
                )
                if not verify_first:
                    await running()
                try:
                    operation = await remote.prepare(
                        work,
                        c,
                        grant.tool,
                        stamped,
                        row["id"],
                        source,
                        mcp=grant.remote_name is not None,
                    )
                except PhoneToolError as error:
                    failure = ToolOutcome({"error": phone_failure(error)}, True)
                    return await self._complete(work, row["id"], request, failure)
                except (
                    McpAuthorizationError,
                    SandboxAuthorizationError,
                    PilotPlanError,
                ):
                    return await self._complete(work, row["id"], request, refused)
                if verify_first:
                    await running()
                # A replay can no longer dispatch the same external effect.
                await work.commit()
                await work.close()
                answer = await operation()
                if remote.streamed:
                    self.streamed.add(row["id"])
                if isinstance(answer, PendingFile):
                    try:
                        return await self._external(
                            grant, request, row["id"], answer.outcome, remote.taints, pending=answer
                        )
                    finally:
                        await answer.cleanup()
                return await self._external(
                    grant,
                    request,
                    row["id"],
                    answer,
                    remote.taints,
                    shown=remote.shows_screen,
                    screen=screen,
                )
            pending_note = None
            if grant.tool.name == "time.now":
                result = read_time(request.arguments.get("time_zone"))
            elif grant.tool.name == "tools.suggest_connection":
                from drover.mcp.suggest import suggest

                result = ToolOutcome(await suggest(work, self.policy, c, dict(request.arguments)))
            elif grant.tool.name == "tools.propose_connection":
                from drover.mcp.propose import connect

                await work.commit()
                await work.close()
                vault = self.service.vault if self.service else None
                result = await connect(self.pool, vault, self.policy, c, dict(request.arguments))
                return await self._external(grant, request, row["id"], result, False)
            elif grant.tool.name in {"conversation.read", "conversation.search"}:
                result = await conversation(work, c, request, source)
            elif grant.tool.name == private_input.NAME:
                if not row["result"] or row["decided_by_user_id"] != c.user:
                    return await self._unauthorized(work, request, refused)
                result = ToolOutcome(json.loads(row["result"]))
            elif grant.tool.name == "conversation.show":
                result = await show(work, c, self.policy, dict(request.arguments))
            elif grant.tool.name == "output.write":
                from drover.pages.write import write

                result = await write(work, c, dict(request.arguments))
            elif grant.tool.name == "conversation.reply_to":
                result = await choose(work, c, dict(request.arguments))
            elif grant.tool.name == "crew.list":
                result = await crew(work, c)
            elif grant.tool.name.startswith("crew."):
                result = await crew_change(
                    work, self.pool, c, self.policy, grant.tool.name, dict(request.arguments)
                )
            elif grant.tool.name in board_runs.NAMES:
                from drover.worker.board_tools import call_board

                result = await call_board(work, c, self.policy, grant.tool.name, request, row)
            elif grant.tool.name.startswith("plan."):
                result = await plan(work, c, self.policy, request, source, self.secrets)
            elif grant.tool.name in ROUTINES:
                result = await routine(
                    work,
                    self.pool,
                    self.policy,
                    c.space,
                    c.user,
                    c.bot,
                    grant.tool.name,
                    dict(request.arguments),
                )
            elif grant.tool.name in RULE_TOOL_NAMES:
                handler = RuleToolHandlers(work, RuleStore(self.policy), c.bot, c.user)
                data = await handler.call(grant.tool.name, dict(request.arguments))
                result = ToolOutcome(cast("JsonValue", data))
            elif grant.tool.name in NAMES:
                if c.bot == c.space and grant.tool.name in WRITES and enabled(rules, "after_tool"):
                    # Do not keep an edit if the result rule would hide its receipt.
                    pending_note = work.connection.transaction()
                    await pending_note.start()
                result = await notes(work, c, self.policy, request, source, self.secrets, row)
            elif grant.tool.name in knowledge.NAMES:
                result = await knowledge.use(work, c, self.policy, request, source, self.secrets)
            else:
                raise ValueError("Unsupported tool")
            outcome = await tool_rule(work, c, rules, grant.tool, result.result, after=True)
            hidden_note = False
            if pending_note:
                hidden_note = bool(
                    outcome
                    and outcome.effect == "redact"
                    and isinstance(result.result, dict)
                    and "aboutYou" in result.result
                    and (
                        not isinstance(outcome.redacted_json, dict)
                        or outcome.redacted_json.get("aboutYou") != result.result["aboutYou"]
                    )
                )
                if outcome and (outcome.effect != "redact" or hidden_note):
                    await pending_note.rollback()
                else:
                    await pending_note.commit()
            if outcome:
                result = await self._rule_on_result(work, row["id"], outcome, result)
                if hidden_note:
                    result = ToolOutcome(
                        {"error": "A rule hid the change. No note was changed."}, True
                    )
            done = await self._complete(work, row["id"], request, result)
            if outcome and outcome.effect == "stop":
                raise self._end(outcome)
            return done

    def _shows_screen(
        self, grant: Grant, grants: Mapping[str, Grant], rules: RuleSet, call_id: str
    ) -> bool:
        """Whether this action may answer with the screen it left, which spares the bot a turn.

        A grant to act is not a grant to read, so the bot must hold both without being asked.
        A rule judges one tool's call or result, so with any such rule the reading stays a call
        of its own.
        """
        needed = _SHOWN_BY.get(grant.tool.name)
        if grant.remote_name or needed is None:
            return False
        if enabled(rules, "before_tool") or enabled(rules, "after_tool"):
            return False
        for name in needed:
            held = grants.get(name)
            if held is None or held.remote_name or held.effect != "allow":
                return False
        # Reading a screen numbers its elements anew. Actions asked for side by side all name
        # them by the old numbers, so only an action asked for on its own may read.
        replies = self.claim.calls.stored
        reply = replies.get(call_id)
        return reply is not None and list(replies.values()).count(reply) == 1

    async def _unauthorized(
        self, work: TenantWork, request: ToolCallRequest, refused: ToolOutcome
    ) -> ToolOutcome:
        """RunGovernor.InvokeTool: the call started, and what it hands back is the refusal, so the
        log ends it as failed (RunSession.StartTool and CompleteTool). The gate refused it, so its
        row, when the run was offered the tool, ends failed with the refusal (ToolGate.Finish)."""
        c = self.claim
        self._ask(request.call_id, request.tool_name, request.arguments)
        await self._say_asked(work)
        await announce(work, c)
        if request.call_id not in self.claim.calls.completed:
            self.claim.calls.completed.add(request.call_id)
            offered = self.offered.get(request.tool_name)
            if offered is not None and str(offered.id) == request.tool_id:
                await self._finish_refused(
                    work, offered, request.call_id, request.arguments, refused.result
                )
            call = _tool_call_id(c.run, request.call_id)
            await append(work, c, "tool.started", {"toolCallId": call})
            await append(
                work,
                c,
                "tool.completed",
                {
                    "toolCallId": call,
                    "outcome": "failed",
                    "isError": True,
                    "preview": preview(refused.result, self.secrets, request.tool_name),
                    "durationMs": 0,
                },
            )
        await work.commit()
        return refused

    async def _no_reader(self, work: TenantWork, request: ToolCallRequest) -> ToolOutcome | None:
        """Why the bot named cannot look anything up, by the grants it holds now, or None."""
        bots = await bot_lookup.readers(work, self.policy, self.catalog, self.claim.run)
        if not bots:
            return ToolOutcome(bot_lookup.NOBODY)
        if str(request.arguments.get("bot_id")).lower() in {str(bot.id) for bot in bots}:
            return None
        return ToolOutcome({"error": bot_lookup.NOT_LISTED}, True)

    async def report(
        self, grant: Grant, request: ToolCallRequest, call: UUID, child: Claim
    ) -> ToolOutcome:
        c = self.claim
        async with c.begin(self.pool) as work:
            await c.lock(work)
            row = await work.connection.fetchrow(
                """SELECT r.status,r.tainted,b.name,
                (SELECT parts FROM messages WHERE run_id=r.id AND role='assistant' AND NOT withheld
                 AND deleted_at IS NULL AND shelved_at IS NULL ORDER BY position DESC LIMIT 1) AS parts
                FROM runs r JOIN bots b ON b.id=r.bot_id WHERE r.id=$1 AND r.parent_run_id=$2 AND r.parent_tool_call_id=$3""",
                child.run,
                c.run,
                call,
            )
            if not row or row["status"] in {"running", "queued"}:
                raise RuntimeError("Child did not settle")
            if row["status"] == "waiting":
                raise ChildWaiting()
            text = "".join(
                p["text"] for p in json.loads(row["parts"] or "[]") if p["type"] == "text"
            )
            result = (
                ToolOutcome(text or f"{row['name']} finished without an answer.")
                if row["status"] == "completed"
                else ToolOutcome(
                    {
                        "error": f"{row['name']} could not finish the task.",
                        "outcome": row["status"],
                    },
                    True,
                )
            )
            if grant.tool.name == bot_lookup.NAME and row["status"] == "completed" and text:
                result = await bot_lookup.quoted_answer(work, child.run, row["name"], text)
        return await self._external(
            grant,
            request,
            call,
            result,
            # A child that did not finish hands back this server's own sentence, not its text.
            bool(row["tainted"]) and row["status"] == "completed",
            child=child,
            child_status=row["status"],
        )

    async def resume_children(self) -> None:
        if not self.run_child:
            return
        c = self.claim
        while True:
            async with c.begin(self.pool) as work:
                await c.lock(work)
                db = work.connection
                rec = await db.fetchrow(
                    """SELECT tc.*,r.status AS child_status,r.bot_id,r.thread_id AS child_thread
                    FROM tool_calls tc JOIN runs r ON r.id=tc.child_run_id AND r.parent_run_id=tc.run_id
                    WHERE tc.run_id=$1 AND tc.status='running'
                    ORDER BY tc.id LIMIT 1 FOR UPDATE OF tc,r""",
                    c.run,
                )
                if rec is None:
                    return
                child = Claim(
                    rec["child_run_id"],
                    c.space,
                    c.user,
                    c.owner,
                    c.attempt,
                    rec["child_thread"],
                    rec["bot_id"],
                    c.audience,
                    c.root or c.run,
                    c.stream,
                )
                tool = _CATALOG[catalog_name(rec["tool_name"])]
                grant = (await self.grants(work)).get(tool.name)
                request = ToolCallRequest(
                    str(c.run),
                    rec["model_call_id"],
                    str(rec["tool_id"]),
                    tool.name,
                    json.loads(rec["arguments"]),
                    bool(rec["decided_at"]),
                )
                # Resumed outside the model's turn: its result is stored by itself.
                self.again.add(request.call_id)
                if (
                    not grant
                    or grant.id != rec["tool_id"]
                    or grant.tool.definitionHash != rec["tool_definition_hash"]
                    or grant.effect == "ask"
                    and not request.approved
                    or tool.name == bot_lookup.NAME
                    and await self._no_reader(work, request) is not None
                ):
                    await db.execute(
                        "UPDATE runs SET status='cancelled',finished_at=now() WHERE id=$1 AND status IN ('running','waiting')",
                        child.run,
                    )
                    await self._complete(
                        work,
                        rec["id"],
                        request,
                        ToolOutcome({"error": "This delegation is no longer authorized."}, True),
                    )
                    continue
                active = rec["child_status"] in {"waiting", "running"}
                if active:
                    await db.execute(
                        """UPDATE runs SET status='running',status_reason=NULL,lease_owner=$2,attempt=$3,
                        lease_expires_at=now()+interval '45 seconds' WHERE id=$1""",
                        child.run,
                        c.owner,
                        c.attempt,
                    )
                await work.commit()
            if active:
                await self.run_child(child)
            await self.report(grant, request, rec["id"], child)

    async def resume_reads(self) -> None:
        """PostgresChatHistoryProvider.RunAgain: a call this run started, a stop cut off, and whose
        built-in tool may run again (recover notes it) runs once more before the model's turn. It
        passes the gate again with the arguments its row keeps, and its result is stored as any
        call's. One the bot may no longer make ends interrupted (RunGovernor.Decide), as a call
        that may not run again does."""
        c = self.claim
        while c.calls.rerun:
            call = c.calls.rerun.pop(0)
            async with c.begin(self.pool) as work:
                await c.lock(work)
                row = await work.connection.fetchrow(
                    "SELECT * FROM tool_calls WHERE id=$1 AND run_id=$2 AND status='running'",
                    call,
                    c.run,
                )
                if row is None:
                    continue
                grant = next(
                    (
                        g
                        for g in (await self.grants(work)).values()
                        if g.id == row["tool_id"]
                        and g.remote_name is None
                        and g.tool.definitionHash == row["tool_definition_hash"]
                    ),
                    None,
                )
                if grant is None:
                    await self._interrupt(work, call, row["model_call_id"])
                    continue
            request = ToolCallRequest(
                str(c.run),
                row["model_call_id"],
                str(grant.id),
                grant.model_name,
                json.loads(row["arguments"]),
                row["decided_by_user_id"] is not None,
            )
            decision = await self.decide(request)
            if decision.verdict != "run" or (decision.rule is not None and not request.approved):
                async with c.begin(self.pool) as work:
                    await c.lock(work)
                    await self._interrupt(work, call, row["model_call_id"])
                continue
            if decision.arguments is not None:
                request = replace(request, arguments=decision.arguments)
            self.again.add(request.call_id)
            await self.invoke(request)

    async def _interrupt(self, work: TenantWork, call: UUID, model_call: str | None) -> None:
        if model_call:
            self.claim.calls.completed.add(model_call)
        await append(work, self.claim, "tool.completed", {"toolCallId": call, **INTERRUPTED_END})
        await interrupt(work, self.claim, [(call, model_call)])
        await work.commit()

    async def _external(
        self,
        grant: Grant,
        request: ToolCallRequest,
        call: UUID,
        result: ToolOutcome,
        taints: bool,
        *,
        pending: PendingFile | None = None,
        child: Claim | None = None,
        child_status: str | None = None,
        shown: bool = False,
        screen: UUID | None = None,
    ) -> ToolOutcome:
        # `taints` says the result holds content an untrusted party wrote. An error flag does not
        # change that: a server chooses its own flag, and the text beside it still reaches the
        # model. The mark is dropped only where this method swaps the result for its own sentence.
        # `screen` is the computer whose own screen the result is, and nothing else.
        from drover.worker.image_reader import describe_screen, screen_reader_setting

        c = self.claim
        look = (
            grant.tool.name == "local.look" and not grant.remote_name and result.picture is not None
        )
        reader_setting = None
        subject = RuleSubject(
            "after_tool",
            grant.tool.name,
            cast("ToolKind", grant.tool.sensitivity.lower()),
            result.result,
        )
        judged: RuleSet | None = None
        scores = None
        # A judged rule asks a model, and no transaction stays open across that: everything is
        # read again after it, and rules changed meanwhile keep the result back.
        while True:
            if judged is not None and self.service:
                scores = await judgments(self.service, judged, subject, tool_call=call)
            async with c.begin(self.pool) as work:
                db = work.connection
                await db.fetchval("SELECT id FROM threads WHERE id=$1 FOR NO KEY UPDATE", c.thread)
                grants = await self.grants(work)
                current = grants.get(request.tool_name)
                live = await RuleRuntime(self.policy).load(work, c.bot)
                if not await db.fetchval(
                    """SELECT true FROM tool_calls WHERE id=$1 AND run_id=$2
                        AND status='running' FOR UPDATE""",
                    call,
                    c.run,
                ):
                    return ToolOutcome({"error": "The call is no longer active."}, True)
                if look and current == grant:
                    target = await consent.resolve(work, c.run, grant.tool.name, request.arguments)
                    if (
                        not target
                        or not target.allowed
                        or target.id != screen
                        or reader_setting is not None
                        and reader_setting != await screen_reader_setting(work, c.bot)
                    ):
                        current = None
                if (
                    judged is None
                    and current == grant
                    and not result.is_error
                    and self.service
                    and live.judgments_due(subject)
                ):
                    judged = live
                    continue
                decision: RuleDecision | None = None
                if (
                    current != grant
                    or judged is not None
                    and live.rules != judged.rules
                    or (
                        grant.tool.name == bot_lookup.NAME
                        and await self._no_reader(work, request) is not None
                    )
                ):
                    result = ToolOutcome({"error": "Authorization changed during the call."}, True)
                    taints = False
                else:
                    if shown and not self._shows_screen(grant, grants, live, request.call_id):
                        # The right to read was taken back while the computer worked.
                        result = without_screen(result)
                    decision = await tool_rule(
                        work, c, live, grant.tool, result.result, after=True, scores=scores
                    )
                    if decision:
                        result = await self._rule_on_result(work, call, decision, result)
                        taints = taints and decision.effect == "redact"
                    elif look and result.picture is not None:
                        screen_result: dict[str, JsonValue] = (
                            result.result
                            if isinstance(result.result, dict)
                            else {"result": result.result}
                        )
                        setting = await screen_reader_setting(work, c.bot)
                        vault = self.service.vault if self.service else None
                        meter = self.screen_meter
                        if setting is not None and meter is None and request.call_id in self.again:
                            meter = await self._replay_screen_meter(work)
                        if setting is not None and meter is not None and vault is not None:
                            # The grant, consent and rules allow the raw result. Apply them again
                            # to the returned description before giving it to the primary model.
                            reader_setting = setting
                            await work.commit()
                            await work.close()
                            result = await describe_screen(
                                meter,
                                vault,
                                setting,
                                screen_result,
                                result.picture,
                                request.arguments.get("question"),
                            )
                            subject = replace(subject, json=result.result)
                            judged, scores = None, None
                            continue
                        if setting is not None or not self.screen_vision:
                            reason = (
                                "The selected screen reader is unavailable."
                                if setting is not None
                                else "Use treeOnly with a window, or choose a screen reader."
                            )
                            result = ToolOutcome({**screen_result, "reader": reason})
                    elif pending and not result.is_error:
                        attached = await pending.attach(work)
                        if not attached:
                            result = ToolOutcome(
                                {"error": "This file could not be attached."}, True
                            )
                            taints = False
                        elif isinstance(attached, dict):
                            held: dict[str, JsonValue] = (
                                dict(result.result) if isinstance(result.result, dict) else {}
                            )
                            for key, value in attached.items():
                                if isinstance(value, str | int | float | bool) or value is None:
                                    held[key] = value
                            result = ToolOutcome(held, result.is_error)
                    if taints:
                        await db.execute(
                            """UPDATE runs SET tainted=true,tainted_by_screen=CASE WHEN NOT tainted
                                 THEN (SELECT id FROM connectors
                                        WHERE id=$2 AND platform<>'browser') END
                                WHERE id=$1 AND ($2::uuid IS NULL
                                                 OR tainted_by_screen IS DISTINCT FROM $2)""",
                            c.run,
                            screen,
                        )
                        c.calls.read_outside = True
                if child:
                    await append(
                        work,
                        c,
                        "delegation.completed",
                        {
                            "toolCallId": call,
                            "childRunId": child.run,
                            "childBotId": child.bot,
                            "outcome": child_status,
                            "summary": preview(bot_lookup.answer_of(result.result), self.secrets),
                            "handoffMessageId": await find_note(work, child.run)
                            if request.tool_name == bot_lookup.NAME
                            else await reported_note(work, child.run, c.bot, c.thread),
                        },
                    )
                done = await self._complete(work, call, request, result)
                if decision and decision.effect == "stop":
                    raise self._end(decision)
                return done

    async def _replay_screen_meter(self, work: TenantWork) -> Meter | None:
        """Recovered read calls run before the primary model is loaded for the next turn."""
        c = self.claim
        primary = await work.connection.fetchrow(
            """SELECT m.id,m.kind,coalesce(t.model,b.model) AS model
               FROM threads t JOIN bots b ON b.id=t.bot_id
               JOIN model_connections m ON m.id=coalesce(t.model_connection_id,b.model_connection_id)
               WHERE t.id=$1 AND b.id=$2 AND m.status<>'disabled'""",
            c.thread,
            c.bot,
        )
        if primary is None or not primary["model"] or not self.policy.offers(primary["kind"]):
            return None
        # The reader's model supplies the price when its usage is recorded.
        return Meter(
            self.pool, c, self.policy, Selection.create(primary["id"], primary["model"], {})
        )

    async def _rule_on_result(
        self, work: TenantWork, call: UUID, outcome: RuleDecision, result: ToolOutcome
    ) -> ToolOutcome:
        """RunGovernor.RuleOnResult: the rule is written to the run's log (RunRules.Check); a
        redaction hands on what is left, and anything else keeps what the tool answered from the
        model. The caller ends the run after the call's end when the rule stops it."""
        await append(work, self.claim, "rule.fired", fired(outcome, "after_tool", call))
        if outcome.effect == "redact":
            return ToolOutcome(cast("JsonValue", outcome.redacted_json), result.is_error)
        return ToolOutcome({"error": withheld_result(outcome)}, True)

    async def _complete(
        self, work: TenantWork, call: UUID, request: ToolCallRequest, result: ToolOutcome
    ) -> ToolOutcome:
        c = self.claim
        db = work.connection
        # RunGovernor.Run and CallServer: a result is redacted, by shape and of the run's key,
        # before it is stored, shown or handed back (session.Redactor.Redact).
        result = replace(result, result=cast("JsonValue", redact_json(result.result, self.secrets)))
        encoded = json.dumps(result.result)
        if (kept := storable(encoded)) != encoded:
            # What a file, a page or another server said can hold a NUL. The model is handed
            # what is stored.
            encoded, result = kept, replace(result, result=json.loads(kept))
        if request.call_id in self.again:
            # A call run outside the model's turn (run again, or a delegation resumed) has its
            # result stored by itself (PostgresChatHistoryProvider.RunAgain). The framework hands
            # every other result to the model, and the next reply's store keeps it.
            await self._message(
                work,
                "tool",
                {
                    "type": "tool_result",
                    "tool_call_id": str(call),
                    "call_id": request.call_id,
                    "is_error": result.is_error,
                    "result": result.result,
                },
            )
        if request.tool_name in _SANDBOX_MODEL_NAMES and call not in self.streamed:
            await _output(work, c, call, result.result)
        # RunSession.CompleteTool: "failed" for an error, and the time since the call started.
        # The row says the same (ToolGate.Finish: Failed for an error, Completed otherwise).
        duration = await db.fetchval(
            """UPDATE tool_calls SET status=CASE WHEN $3 THEN 'failed' ELSE 'completed' END,
            started_at=coalesce(started_at,now()),
            finished_at=clock_timestamp(),result=$2,is_error=$3
            WHERE id=$1 RETURNING (extract(epoch FROM finished_at-started_at)*1000)::bigint""",
            call,
            encoded,
            result.is_error,
        )
        self.claim.calls.completed.add(request.call_id)
        await append(
            work,
            c,
            "tool.completed",
            {
                "toolCallId": call,
                "outcome": "failed" if result.is_error else "completed",
                "isError": result.is_error,
                "preview": preview(result.result, self.secrets, request.tool_name),
                **(
                    {"aboutYou": result.result["aboutYou"]}
                    if c.bot == c.space
                    and isinstance(result.result, dict)
                    and "aboutYou" in result.result
                    else {}
                ),
                "durationMs": max(0, duration or 0),
            },
        )
        await work.commit()
        return result

    async def _message(self, work: TenantWork, role: str, part: dict[str, object]) -> UUID:
        return await _store(work, self.claim, role, [part])


async def _store_once(work: TenantWork, c: Claim, call: dict[str, object]) -> UUID:
    """The run's reply that holds the call, or a new message of the call at the thread's end."""
    message = await work.connection.fetchval(
        """WITH kept AS (
             SELECT id FROM messages WHERE space_id=$2 AND run_id=$6 AND role='assistant'
               AND parts @> $8::jsonb ORDER BY position DESC LIMIT 1),
           added AS (
             INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,
               run_id,parts,parent_id)
             SELECT $1,$2,$3,$4,coalesce(last.position,0)+1,'assistant',$5,$6,$7,last.id
             FROM (SELECT 1) seed
             LEFT JOIN LATERAL (SELECT position,id FROM messages WHERE thread_id=$4
               AND position IS NOT NULL AND shelved_at IS NULL ORDER BY position DESC LIMIT 1)
               last ON true
             WHERE NOT EXISTS(SELECT 1 FROM kept) RETURNING id)
           SELECT id FROM kept UNION ALL SELECT id FROM added""",
        uuid7(),
        c.space,
        c.audience,
        c.thread,
        c.bot,
        c.run,
        json.dumps([call]),
        json.dumps([{"type": "tool_call", "tool_call_id": call["tool_call_id"]}]),
    )
    if message is None:
        raise RuntimeError("The call was not kept in the conversation")
    return cast("UUID", message)


async def _store(work: TenantWork, c: Claim, role: str, parts: list[dict[str, object]]) -> UUID:
    """A message of the run's bot at the end of its thread."""
    message = uuid7()
    await work.connection.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_bot_id,run_id,parts,parent_id)
        SELECT $1,$2,$3,$4,coalesce(last.position,0)+1,$5,$6,$7,$8,last.id FROM (SELECT 1) seed
        LEFT JOIN LATERAL (SELECT position,id FROM messages WHERE thread_id=$4 AND position IS NOT NULL
            AND shelved_at IS NULL ORDER BY position DESC LIMIT 1) last ON true""",
        message,
        c.space,
        c.audience,
        c.thread,
        role,
        c.bot,
        c.run,
        json.dumps(parts),
    )
    return message


INTERRUPTED = "interrupted, outcome unknown"
# RunExecutor.Settled: how the log ends a call a stop cut off.
INTERRUPTED_END: dict[str, object] = {
    "outcome": "interrupted",
    "isError": True,
    "preview": INTERRUPTED,
    "durationMs": 0,
}
# RunTool.MayRunAgain: a built-in tool known to only read, or to do the same run twice as once.
# A tool server's word that its tool only reads is not enough (ToolDefinition.DefinedByServer).
RUNS_AGAIN = frozenset(
    t.name for t in builtins(boards=True) if t.sensitivity == "Read" or t.isIdempotent
)


async def interrupt(work: TenantWork, c: Claim, calls: Sequence[tuple[UUID, str | None]]) -> None:
    """ToolCallLedger.SettledOutcome for calls a stop cut off that may not run again: each row
    ends interrupted, and the model is told so in one tool message, as LoadAndRepair repairs the
    history. The log's tool.completed is the caller's, in the order it settles calls."""
    if not calls:
        return
    await work.connection.execute(
        """UPDATE tool_calls SET status='interrupted',result=$2::jsonb,is_error=true,
           started_at=coalesce(started_at,now()),finished_at=now()
           WHERE id=ANY($1::uuid[]) AND run_id=$3 AND status='running'""",
        [call for call, _ in calls],
        json.dumps(INTERRUPTED),
        c.run,
    )
    parts: list[dict[str, object]] = [
        {
            "type": "tool_result",
            "tool_call_id": str(call),
            "call_id": model_call,
            "is_error": True,
            "result": INTERRUPTED,
        }
        for call, model_call in calls
        if model_call
    ]
    if parts:
        await _store(work, c, "tool", parts)
