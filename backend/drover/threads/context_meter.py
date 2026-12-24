"""How full the bot's context was on a conversation's last run, what filled it, and Shorten now."""

import json
import logging
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel

from drover.accounts.routes import Authentication
from drover.agents.context import PARTS, ContextPart
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.policy import Policy
from drover.signins.protocols import SignInEndedError, SignInUnreachableError
from drover.threads.service import HANDOFF_READ_ONLY
from drover.vault import Vault
from drover.worker.ledger import Claim
from drover.worker.meter import BOT_UNAVAILABLE, MODEL_UNAVAILABLE
from drover.worker.summaries import ConversationSummarizer

_LOG = logging.getLogger(__name__)

SIDE_CHAT = "Only your main conversation with a bot can be shortened. Start a new chat instead."
NOT_OFFERED = "This server writes no conversation summaries, so it cannot shorten a conversation."
BUSY = "The bot is working. Try again when it finishes."
NOTHING = (
    "There is nothing to shorten yet. The bot already reads only the latest messages and a summary "
    "of any before them."
)
SIGN_IN_NOT_RENEWED = "The provider could not renew your sign-in just now. Try again shortly."
NOT_WRITTEN = "The summary could not be written just now. Try again."


class ContextPartUse(BaseModel):
    part: ContextPart
    tokens: int


class ContextRing(BaseModel):
    """How much of the model's context the last run filled."""

    contextSize: int
    percent: int


class ConversationContext(BaseModel):
    """The last run's reported input tokens and the parts they add up from. ``ring`` is null when
    no run has reported any, or when the size of the model's context is not known."""

    tokens: int
    parts: list[ContextPartUse]
    ring: ContextRing | None


class ShortenedConversation(BaseModel):
    """Whether older messages are still left to shorten, which another request goes on with."""

    more: bool


def _reported(raw: str | None) -> ConversationContext:
    if raw is None:
        return ConversationContext(tokens=0, parts=[], ring=None)
    stored = json.loads(raw)
    tokens, size = stored["tokens"], stored["size"]
    return ConversationContext(
        tokens=tokens,
        parts=[
            ContextPartUse(part=part, tokens=stored["parts"][part])
            for part in PARTS
            if stored["parts"].get(part)
        ],
        ring=ContextRing(contextSize=size, percent=min(100, round(100 * tokens / size)))
        if size
        else None,
    )


async def read_context(scope: TenantScope, thread: UUID) -> ConversationContext:
    async with scope.begin() as work:
        row = await work.connection.fetchrow(
            """SELECT last.context_use::text FROM threads t LEFT JOIN LATERAL (
                 SELECT context_use FROM runs WHERE thread_id=t.id AND bot_id=t.bot_id
                   AND context_use IS NOT NULL
                 ORDER BY started_at DESC NULLS LAST,id DESC LIMIT 1) last ON true
               WHERE t.id=$1""",
            thread,
        )
    if row is None:
        raise Problem(404)
    return _reported(row["context_use"])


async def _shortening(scope: TenantScope, policy: Policy, user: UUID, thread: UUID) -> Claim:
    """The person's last finished run in the conversation, or why it cannot be shortened."""
    async with scope.begin() as work:
        row = await work.connection.fetchrow(
            """SELECT t.space_id,t.bot_id,t.audience_user_id,t.owner_user_id,t.origin,t.is_main,
                 b.status AS bot_status,c.kind,c.status AS connection_status,
                 EXISTS(SELECT 1 FROM runs WHERE thread_id=t.id
                   AND status IN ('queued','running','waiting')) AS busy,
                 (SELECT id FROM runs WHERE thread_id=t.id AND bot_id=t.bot_id
                   AND parent_run_id IS NULL AND status='completed' AND principal_user_id=$2
                   ORDER BY finished_at DESC,id DESC LIMIT 1) AS run
               FROM threads t JOIN bots b ON b.id=t.bot_id
               LEFT JOIN model_connections c ON c.id=b.model_connection_id WHERE t.id=$1""",
            thread,
            user,
        )
    if row is None:
        raise Problem(404)
    if row["origin"] in {"delegation", "initiative"}:
        raise Problem(409, HANDOFF_READ_ONLY)
    if row["owner_user_id"] != user:
        raise Problem(403)
    if not row["is_main"]:
        raise Problem(409, SIDE_CHAT)
    if not policy.enabled("AllowConversationSummaries"):
        raise Problem(409, NOT_OFFERED)
    if row["busy"]:
        raise Problem(409, BUSY)
    if row["bot_status"] != "active":
        raise Problem(409, BOT_UNAVAILABLE[1])
    if row["connection_status"] in {None, "disabled"} or not policy.offers(row["kind"]):
        raise Problem(409, MODEL_UNAVAILABLE[1])
    if row["run"] is None:
        raise Problem(409, NOTHING)
    return Claim(
        row["run"],
        row["space_id"],
        user,
        "",
        0,
        thread,
        row["bot_id"],
        row["audience_user_id"],
    )


async def shorten(
    scope: TenantScope,
    policy: Policy,
    summarizer: ConversationSummarizer,
    user: UUID,
    thread: UUID,
) -> ShortenedConversation:
    claim = await _shortening(scope, policy, user, thread)
    try:
        result = await summarizer.shorten(claim)
    except SignInEndedError:
        raise Problem(409, "Your sign-in to the bot's model has ended. Sign in again.") from None
    except SignInUnreachableError:
        raise Problem(502, SIGN_IN_NOT_RENEWED) from None
    except (RuntimeError, ValueError, OSError, KeyError, TypeError) as error:
        _LOG.warning("A conversation was not shortened after %s", type(error).__name__)
        raise Problem(502, NOT_WRITTEN) from None
    if result == "nothing":
        raise Problem(409, NOTHING)
    if result == "changed":
        raise Problem(409, NOT_WRITTEN)
    return ShortenedConversation(more=result == "partly")


def context_meter_routes(
    auth: Authentication, pool: DatabasePool, policy: Policy, vault: Vault
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}/threads/{thread_id:uuid}/context")
    summarizer = ConversationSummarizer(pool, vault, policy)

    async def access(request: Request, space: UUID) -> tuple[TenantScope, UUID]:
        identity, _ = await auth.require_member(request, space)
        scope = TenantScope(pool.raw_pool, TenantContext(space, identity.user_id))
        return scope, identity.user_id

    @router.get("")
    async def read(request: Request, space_id: UUID, thread_id: UUID) -> ConversationContext:
        scope, _ = await access(request, space_id)
        return await read_context(scope, thread_id)

    @router.post("/shorten")
    async def shorten_now(
        request: Request, space_id: UUID, thread_id: UUID
    ) -> ShortenedConversation:
        scope, user = await access(request, space_id)
        return await shorten(scope, policy, summarizer, user, thread_id)

    return router
