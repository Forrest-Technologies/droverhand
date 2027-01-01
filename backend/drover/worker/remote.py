"""Prepare externally executed calls under the durable run lease."""

import json
import os
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import cast
from uuid import UUID

from drover.agents import ToolCallRequest, ToolOutcome
from drover.agents.governance import JsonValue
from drover.catalog import Builtin, builtins
from drover.connectors.broker import ConnectorBroker
from drover.connectors.execution import ConnectorCall, ConnectorExecution
from drover.connectors.pilot import LocalPilot, PilotContext
from drover.connectors.pilot_plan import PilotPlanError
from drover.connectors.previews import ScreenPreviews
from drover.data import DatabasePool, TenantWork
from drover.files.settings import FileSettings
from drover.http import Problem
from drover.knowledge import tools as knowledge
from drover.mcp import GovernedMcp, McpCallStamp, McpError, McpRunContext
from drover.mcp.names import names
from drover.meaning import search as meaning
from drover.models.embeddings import EmbeddingOptions, EmbeddingService
from drover.policy import Policy
from drover.sandboxes import (
    ALL_SANDBOX_NAMES,
    GovernedSandbox,
    SandboxAuthorizationError,
    SandboxBroker,
    SandboxCallStamp,
    SandboxInvocationResult,
    SandboxRunContext,
)
from drover.sandboxes.transcript import OnOutput
from drover.skills.contents import SkillContents
from drover.skills.service import LOAD_IMPORTED, RUN_SCRIPT
from drover.vault import Vault
from drover.voice.providers import BlandPhoneProvider
from drover.voice.relay import CellularRelayClient
from drover.voice.tools import PHONE_TOOL_NAMES, PhoneToolContext, PhoneToolError, PhoneToolHandlers
from drover.websearch import tool as web_search
from drover.worker import imported_skills
from drover.worker.browser_pilot import is_browser_pilot, prepare_browser_pilot
from drover.worker.image import ImageTool
from drover.worker.ledger import Claim
from drover.worker.publication import PendingFile
from drover.worker.tool_output import LiveToolOutput
from drover.worker.web import fetch

LOCAL = {t.name for t in builtins() if t.name.startswith("local.")}
SCREEN = LOCAL - {
    "local.run",
    "local.agent",
    "local.read_file",
    "local.write_file",
    "local.list_files",
}
EXTERNAL = (
    set(ALL_SANDBOX_NAMES)
    | LOCAL
    | {"web.fetch", web_search.NAME, meaning.NAME, knowledge.SEARCH, "image.create"}
    | imported_skills.NAMES
    | set(PHONE_TOOL_NAMES)
)
type Operation = Callable[[], Awaitable[ToolOutcome | PendingFile]]


async def connected(work: TenantWork, c: Claim) -> list[tuple[UUID, str, Builtin, str, str]]:
    """Each ready connection tool the bot may call: id, model name, tool, effect, connection name."""
    rows = await work.connection.fetch(
        """SELECT t.*,conn.slug,conn.name AS connection_name,g.effect,
            NOT EXISTS (SELECT FROM tool_grants x JOIN bot_ancestors a ON a.ancestor_bot_id=x.bot_id
              WHERE a.descendant_bot_id=$1 AND x.tool_id=t.id AND x.review_state<>'current') AS reviewed
            FROM tools t JOIN tool_connections conn ON conn.id=t.tool_connection_id
            JOIN bots b ON b.id=$1 AND b.space_id=t.space_id AND NOT b.is_chat_host AND b.status='active'
            JOIN memberships m ON m.space_id=b.space_id AND m.user_id=$2
            JOIN threads h ON h.id=$3 AND h.bot_id=b.id
            LEFT JOIN effective_grants($1) g ON g.tool_id=t.id
            WHERE t.source_kind IN ('mcp', 'openapi') AND conn.status='ready'
            ORDER BY conn.slug,t.first_seen_at,t.name COLLATE "C" """,
        c.bot,
        c.user,
        c.thread,
    )
    labels = names((r["id"], r["slug"], r["name"]) for r in rows)
    found = []
    for r in rows:
        if (
            not r["reviewed"]
            or r["reviewed_definition"]
            or r["state"] != "available"
            or r["effect"] not in {"ask", "allow"}
        ):
            continue
        tool = Builtin(
            name=r["name"],
            title=r["title"] or r["name"],
            description=r["description"] or "",
            inputSchema=json.loads(r["input_schema"]),
            definitionHash=r["definition_hash"],
            alwaysAsks=False,
            isIdempotent=False,
            holdsForAPerson=False,
            risk="External",
            sensitivity=r["sensitivity"].title(),
            defaultAllow=False,
            topAsk=False,
        )
        found.append((r["id"], labels[r["id"]], tool, r["effect"], r["connection_name"]))
    return found


def phone_failure(error: Exception) -> str:
    # Only fixed local setup messages may enter a tool result. Never echo provider errors.
    if isinstance(error, PhoneToolError) and str(error) in {
        "The call was placed, but its result is unavailable. Do not redial.",
        "More than one phone provider can place calls. Name one.",
        "The requested phone provider is not ready in this space.",
        "This space has no ready phone provider that can place calls.",
        "That is not a phone number DroverHand can dial. Numbers are E.164.",
        "That number is an emergency or premium-rate number, and DroverHand does not dial it.",
        "This phone's SIM is available only in a private conversation.",
        "Cellular calling is not connected to this worker.",
        "This phone tool is no longer authorized.",
        "The phone provider connection changed before the call.",
        "The phone provider connection is no longer ready.",
        "Enable cellular calling on one paired Android phone.",
        "This bot cannot use the selected phone.",
        "Choose a cellular live voice under Voice settings first.",
        "The selected cellular live voice is no longer available.",
        "The cellular API relay is unavailable.",
        "This cellular call is unavailable or its transcript expired.",
        "This phone's cellular call history is no longer available.",
        "This cellular relay request is no longer authorized.",
    }:
        return str(error)
    return "The phone request could not be completed."


class Remote:
    def __init__(
        self,
        pool: DatabasePool,
        policy: Policy,
        vault: Vault | None,
        sandbox: SandboxBroker | None = None,
    ) -> None:
        self.sandbox = sandbox
        # Whether the result of the prepared call holds content an untrusted party wrote. Each
        # operation settles it when it returns. It never depends on the result's error flag,
        # and it is cleared only when the result is a sentence this server wrote itself.
        self.taints = True
        # Whether a command's output may go to the log as it comes, and whether it did.
        self.live = False
        self.streamed = False
        # Whether an action on a computer may answer with the screen it left.
        self.shows_screen = False
        # Whether that may be a picture, for a model that sees them.
        self.shows_picture = False
        # The run's own model key, held back and removed from the live output like the command's.
        self.secrets: Sequence[str] = ()
        self.pool = pool
        self.policy = policy
        self.vault = vault

    def _embeddings(self) -> EmbeddingService:
        return EmbeddingService(
            self.pool, self.vault, self.policy, EmbeddingOptions.load(os.environ)
        )

    async def prepare(
        self,
        work: TenantWork,
        c: Claim,
        tool: Builtin,
        request: ToolCallRequest,
        call: UUID,
        source: UUID,
        *,
        mcp: bool,
    ) -> Operation:
        if mcp:
            if self.vault is None:
                raise ValueError("Tool credentials unavailable")
            bridge = GovernedMcp(self.vault, self.policy, self.pool)
            prepared = await bridge.prepare(
                work,
                McpRunContext(c.run, c.bot, c.thread, c.space, c.user, c.owner, c.attempt),
                McpCallStamp(
                    call,
                    UUID(request.tool_id),
                    tool.name,
                    tool.definitionHash,
                    dict(request.arguments),
                    request.approved,
                ),
            )

            async def invoke() -> ToolOutcome:
                try:
                    answer = await bridge.invoke(prepared)
                    self.taints = answer.taints_run
                    return ToolOutcome(cast("JsonValue", answer.result), answer.is_error)
                except (McpError, ValueError, OSError):
                    self.taints = False
                    return ToolOutcome(
                        {"error": "The tool server could not complete this call."}, True
                    )

            return invoke
        if tool.name in ALL_SANDBOX_NAMES:
            if not self.sandbox:
                raise SandboxAuthorizationError("Sandbox unavailable")
            executor = GovernedSandbox(self.sandbox)
            job = await executor.prepare(
                work,
                SandboxRunContext(c.run, c.bot, c.thread, c.space, c.user, c.owner, c.attempt),
                SandboxCallStamp(
                    call,
                    UUID(request.tool_id),
                    tool.name,
                    tool.definitionHash,
                    dict(request.arguments),
                    request.approved,
                ),
            )

            async def execute_sandbox() -> ToolOutcome | PendingFile:
                if tool.name == "sandbox.run":
                    answer = await self._with_output(
                        c, call, lambda output: executor.invoke(job, output, self.secrets)
                    )
                else:
                    answer = await executor.invoke(job)
                # The sandbox layer marks a failure that carries what the sandbox printed.
                self.taints = answer.taints_run
                if answer.file or answer.picture:
                    from drover.sandboxes.publication import stage

                    return await stage(self.pool, self.policy, c, call, source, answer)
                return ToolOutcome(cast("JsonValue", answer.result), answer.is_error)

            return execute_sandbox
        if tool.name in imported_skills.NAMES:
            return await self._skill(work, c, tool.name, request, call)
        if tool.name == "image.create":
            self.taints = False
            image = ImageTool(self.pool, self.vault, FileSettings.from_environment(), self.policy)
            return lambda: image.create(c, call, source, request.arguments)
        if tool.name in PHONE_TOOL_NAMES:
            if not self.vault:
                raise PhoneToolError("Phone credentials unavailable.")
            provider = BlandPhoneProvider()
            socket_path = os.getenv("DROVER_CELLULAR_SOCKET")
            cellular = CellularRelayClient(Path(socket_path)) if socket_path else None
            handlers = PhoneToolHandlers(
                self.pool, self.vault, self.policy, {provider.kind: provider}, cellular
            )
            try:
                phone = await handlers.prepare(
                    work,
                    PhoneToolContext(
                        c.space,
                        c.user,
                        c.audience,
                        c.bot,
                        c.thread,
                        c.run,
                        call,
                        c.owner,
                        c.attempt,
                    ),
                    tool.name,
                    request.arguments,
                )
            except BaseException:
                await provider.close()
                raise

            async def dial() -> ToolOutcome:
                try:
                    reply = await handlers.invoke(phone)
                    self.taints = reply.taints_run
                    return ToolOutcome(cast("JsonValue", reply.value))
                except (PhoneToolError, ValueError, OSError) as error:
                    self.taints = False
                    return ToolOutcome({"error": phone_failure(error)}, True)
                finally:
                    await provider.close()

            return dial
        if tool.name in LOCAL:
            await c.lock(work)
            root = await work.connection.fetchrow(
                """SELECT r.trigger,r.thread_id,h.audience_user_id FROM runs r JOIN threads h ON h.id=r.thread_id
                   WHERE r.id=$1 AND r.principal_user_id=$2""",
                c.root or c.run,
                c.user,
            )
            if not root:
                raise PilotPlanError("The root conversation is no longer available.")
            if tool.name == "local.pilot" or (
                tool.name == "local.browser" and is_browser_pilot(request.arguments)
            ):
                pilot = LocalPilot(
                    self.pool,
                    ConnectorBroker(self.pool, ScreenPreviews(), self.policy),
                    self.policy,
                    self.vault,
                )
                context = PilotContext(
                    c.space,
                    c.user,
                    c.audience,
                    c.bot,
                    c.thread,
                    c.run,
                    call,
                    c.owner,
                    c.attempt,
                    unattended=root["trigger"] != "message",
                    shared=root["audience_user_id"] != c.user,
                    root_thread=root["thread_id"],
                    root_run=c.root or c.run,
                )
                if tool.name == "local.pilot":
                    plan = await pilot.prepare(work, context, request.arguments)
                else:
                    plan = await prepare_browser_pilot(
                        work, context, request.arguments, self.policy
                    )
                return lambda: pilot.invoke(plan)
            local = ConnectorCall(
                c.space,
                c.user,
                c.audience,
                c.run,
                c.thread,
                c.bot,
                call,
                tool.name,
                request.arguments,
                unattended=root["trigger"] != "message",
                shared=root["audience_user_id"] != c.user,
                root_thread=root["thread_id"],
                root_run=c.root or c.run,
                shows_screen=self.shows_screen,
                shows_picture=self.shows_screen and self.shows_picture,
            )

            async def dispatch() -> ToolOutcome:
                self.taints = False
                try:
                    broker = ConnectorBroker(self.pool, ScreenPreviews(), self.policy)
                    execution = ConnectorExecution(self.pool, broker, self.policy)
                    outcome = await execution.execute(local)
                    # What the computer answered is its own text, an error it reports included.
                    self.taints = execution.answered
                    return outcome
                except (Problem, ValueError, OSError):
                    return ToolOutcome(
                        {"error": "The computer could not complete this call."}, True
                    )

            return dispatch
        if tool.name == "web.fetch":

            async def read_page() -> ToolOutcome:
                outcome = await fetch(request.arguments.get("url"), self.policy)
                # Every failure of a page read is one fixed sentence; only a read page is web text.
                self.taints = not outcome.is_error
                return outcome

            return read_page
        if tool.name == knowledge.SEARCH:
            self.taints = False
            lookup = await knowledge.prepare(work, c, self.policy, request.arguments)
            reader = self._embeddings()

            async def search_knowledge() -> ToolOutcome:
                if isinstance(lookup, ToolOutcome):
                    return lookup
                outcome, self.taints = await knowledge.find(self.pool, reader, c, lookup)
                return outcome

            return search_knowledge
        if tool.name == meaning.NAME:
            self.taints = False
            search = await meaning.prepare(work, c, self.policy, request.arguments)
            embeddings = self._embeddings()

            async def search_memory() -> ToolOutcome:
                if isinstance(search, ToolOutcome):
                    return search
                outcome, self.taints = await meaning.run(self.pool, embeddings, c, search)
                return outcome

            return search_memory
        if tool.name == web_search.NAME:

            async def search_web() -> ToolOutcome:
                outcome, self.taints = await web_search.run(
                    web_search.configured(), request.arguments, self.policy
                )
                return outcome

            return search_web
        raise ValueError("Unknown external tool")

    async def _with_output(
        self,
        c: Claim,
        call: UUID,
        run: Callable[[OnOutput | None], Awaitable[SandboxInvocationResult]],
    ) -> SandboxInvocationResult:
        """Runs a command with its output going to the log as it comes, where that is allowed."""
        if not self.live:
            return await run(None)
        output = LiveToolOutput(self.pool, c, call)
        try:
            answer = await run(output.take)
        except BaseException:
            output.cancel()
            raise
        await output.close()
        self.streamed = True
        return answer

    async def _skill(
        self, work: TenantWork, c: Claim, tool: str, request: ToolCallRequest, call: UUID
    ) -> Operation:
        sandbox = GovernedSandbox(self.sandbox) if self.sandbox else None
        found = await imported_skills.find(work, c, sandbox, tool, request.arguments)
        if sandbox is not None and tool == RUN_SCRIPT:
            await sandbox.check_screen_free(work, c.run, call)

        async def use() -> ToolOutcome:
            self.taints = False
            if isinstance(found, str):
                return imported_skills.refused(found)
            contents = SkillContents(self.pool, FileSettings.from_environment(), c.space)
            try:
                if tool != RUN_SCRIPT:
                    outcome = (
                        imported_skills.loaded(found)
                        if tool == LOAD_IMPORTED
                        else await imported_skills.read(found, contents)
                    )
                    # A refusal is this server's own sentence. Everything else is outside text.
                    self.taints = not outcome.is_error
                    return outcome
                script = await imported_skills.script(found, contents)
            except imported_skills.SkillFilesMissing as missing:
                return imported_skills.refused(str(missing))
            if sandbox is None:
                raise SandboxAuthorizationError("Sandbox unavailable")
            where = SandboxRunContext(c.run, c.bot, c.thread, c.space, c.user, c.owner, c.attempt)
            answer = await self._with_output(
                c, call, lambda output: sandbox.run_script(where, script, output, self.secrets)
            )
            self.taints = answer.taints_run
            return ToolOutcome(cast("JsonValue", answer.result), answer.is_error)

        return use
