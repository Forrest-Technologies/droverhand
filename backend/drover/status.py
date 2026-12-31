"""Admin-only status from local state and stored observations.

The live questions are the sandbox provider's readiness and how the memory service is. Both are
answered from what was heard seconds ago.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Request

from drover.accounts.mail import AccountMail
from drover.accounts.routes import Authentication
from drover.data import (
    DatabasePool,
    MigrationVerdict,
    TenantContext,
    TenantScope,
    inspect_database_role,
    read_migration_state,
)
from drover.data.wakes import RECONNECT_SECONDS, gone
from drover.http import Problem
from drover.meaning.index import IndexState, read_state
from drover.memory.registry import service_name
from drover.memory.watch import MemoryWatch, Seen
from drover.policy import Policy
from drover.schema import MIGRATION_IDS, PYTHON_MIGRATIONS

CHANNEL = "drover_scheduler_pass"
_LOG = logging.getLogger(__name__)


class SchedulerStatus:
    last: datetime | None = None

    def receive(
        self,
        connection: asyncpg.Connection[asyncpg.Record]
        | asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        pid: int,
        channel: str,
        payload: object,
    ) -> None:
        if channel == CHANNEL and payload == "ok":
            self.last = datetime.now(UTC)

    async def listen(self, pool: DatabasePool) -> None:
        """Hear of every scheduler pass until cancelled, on a new connection when one drops."""
        while True:
            dropped = asyncio.Event()

            def ended(connection: object, dropped: asyncio.Event = dropped) -> None:
                del connection
                dropped.set()

            try:
                async with pool.acquire() as connection:
                    connection.add_termination_listener(ended)
                    await connection.add_listener(CHANNEL, self.receive)
                    try:
                        await dropped.wait()
                    finally:
                        if not gone(connection):
                            connection.remove_termination_listener(ended)
                            await connection.remove_listener(CHANNEL, self.receive)
                _LOG.warning("The scheduler status connection dropped; reconnecting")
            except Exception as error:  # noqa: BLE001 - the listener reconnects after any failure.
                _LOG.warning(
                    "Listening for scheduler passes failed (%s); reconnecting",
                    type(error).__name__,
                )
            await asyncio.sleep(RECONNECT_SECONDS)


def _row(
    name: str, state: str, summary: str, checked: datetime | None = None, *, area: str = "server"
) -> dict[str, object]:
    return {"name": name, "area": area, "state": state, "summary": summary, "checkedAt": checked}


def _connection(row: asyncpg.Record, *, tool: bool) -> dict[str, object]:
    state, summary = {
        "ready": (
            "ok",
            "Listed its tools when last asked." if tool else "Answered when last checked.",
        ),
        "failed": (
            "problem",
            "Did not list its tools when last asked. See Tools for what it said."
            if tool
            else "Did not answer when last checked. Test it again, or replace its key.",
        ),
        "disabled": ("off", "Turned off."),
    }.get(
        row["status"], ("warning", "Has not listed its tools yet." if tool else "Not checked yet.")
    )
    return _row(row["name"], state, summary, row["checked"], area="space")


def _search_index(index: IndexState) -> dict[str, object]:
    state = {"up_to_date": "ok", "waiting": "ok", "filling": "ok", "no_extension": "warning"}.get(
        index.state, "off"
    )
    row = _row("Search by meaning", state, index.sentence, area="space")
    if index.failing:
        row["state"] = "problem"
    if index.state == "no_extension":
        # The heading of the self-hosting guide that says what to do.
        row["guide"] = "search-by-meaning"
    return row


def _email(mail: AccountMail | None) -> dict[str, object]:
    if mail is None or mail.sender is None:
        return _row(
            "Email",
            "off",
            "Not set up. Set Drover__Email__Smtp__Host and Drover__Email__Smtp__From "
            "for SMTP or configure Resend. Until then an operator resets a password "
            "with --reset-password.",
        )
    if mail.last_failure:
        provider = "SMTP" if mail.sender.provider == "smtp" else "Resend"
        return _row(
            "Email",
            "warning",
            f"The last message could not be sent ({mail.last_failure}). "
            f"Check the {provider} settings and the server log.",
        )
    return _row("Email", "ok", f"Sending as {mail.sender.domain}.")


def _sandboxes(configured: bool, problem: str | None) -> dict[str, object]:
    # StatusEndpoints.Sandboxes: a provider that cannot make a sandbox right now is a problem.
    if configured and problem is not None:
        return _row(
            "Sandboxes",
            "problem",
            f"Configured, but a sandbox cannot be made right now. {problem}",
        )
    return _row(
        "Sandboxes", "ok" if configured else "off", "Configured." if configured else "Turned off."
    )


def _memory(name: str | None, seen: Seen) -> dict[str, object]:
    state, summary = {
        "working": ("ok", f"{name} is working."),
        "waiting": (
            "warning",
            f"{name} is waiting for models. The server owner chooses them in Settings, Memory models.",
        ),
        "unreachable": ("problem", f"{name} can't be reached. Bots still answer without it."),
    }[seen]
    return _row("Memory service", state if name else "off", summary if name else "Turned off.")


def status_routes(
    auth: Authentication,
    pool: DatabasePool,
    policy: Policy,
    scheduler: SchedulerStatus,
    *,
    mail: AccountMail | None = None,
    sandbox: bool,
    keys: bool,
    push: bool,
    sandbox_problem: Callable[[], Awaitable[str | None]] | None = None,
    memory: MemoryWatch | None = None,
) -> APIRouter:
    router = APIRouter()
    memory_name = service_name(policy)

    @router.get("/api/spaces/{space_id:uuid}/status")
    async def status(request: Request, space_id: UUID) -> dict[str, object]:
        identity, held = await auth.require_member(request, space_id)
        if held not in {"owner", "admin"}:
            raise Problem(403)
        server = policy.enabled("SpaceAdminsSeeServerStatus")
        rows = []
        # Asked before the tenant scope opens: no transaction is held across the engine's answer.
        problem = await sandbox_problem() if server and sandbox and sandbox_problem else None
        seen: Seen | None = await memory.state() if server and memory else None
        scope = TenantScope(pool.raw_pool, TenantContext(space_id, identity.user_id))
        async with scope.begin() as work:
            db = work.connection
            if server:
                role = await inspect_database_role(db)
                state = await read_migration_state(db, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS)
                health = await db.fetchrow("SELECT * FROM sys.health()")
                if not health:
                    raise Problem(503)
                public = os.getenv("DROVER_PUBLIC_URL", "").startswith("https://")
                current = state.verdict == MigrationVerdict.UP_TO_DATE
                last = scheduler.last
                if seen is None:
                    # A service that does not say how it is: what this space's last call found.
                    failed = await db.fetchval(
                        """SELECT EXISTS(SELECT FROM memory_service_status
                            WHERE failed_at > now()-interval '1 hour')"""
                    )
                    seen = "unreachable" if failed else "working"
                recent = last and datetime.now(UTC) - last <= timedelta(seconds=90)
                expired = health["expired_leases"]
                rows.extend(
                    [
                        _row(
                            "Database",
                            "ok" if role.is_application_role else "problem",
                            "Row isolation enforced."
                            if role.is_application_role
                            else "Check the application role.",
                        ),
                        _row(
                            "Migrations",
                            "ok" if current else "problem",
                            f"Up to date at {state.applied}."
                            if current
                            else "Check the database migration version.",
                        ),
                        _row(
                            "Key ring",
                            "ok" if keys else "problem",
                            "Ticket and vault keys loaded." if keys else "Vault unavailable.",
                        ),
                        _row(
                            "Public address",
                            "ok" if public else "warning",
                            "HTTPS address configured."
                            if public
                            else "Check the public HTTPS address.",
                        ),
                        _row(
                            "Background work",
                            "warning" if expired else "ok",
                            f"{expired} expired worker leases."
                            if expired
                            else f"{health['queued_runs']} queued, {health['running_runs']} running, {health['waiting_runs']} waiting for an answer.",
                        ),
                        _row(
                            "Scheduler",
                            "ok" if recent else ("problem" if last else "warning"),
                            "Working."
                            if recent
                            else "No recent scheduler pass observed. Check the worker.",
                            last,
                        ),
                        _email(mail),
                        _sandboxes(sandbox, problem),
                        _memory(memory_name, seen),
                        _row(
                            "Notifications",
                            "ok" if push else "off",
                            "Push delivery enabled."
                            if push
                            else "Push delivery is not configured.",
                        ),
                    ]
                )
            models = await db.fetch(
                "SELECT name,status,last_checked_at AS checked FROM model_connections ORDER BY name,id"
            )
            rows.extend(_connection(item, tool=False) for item in models)
            if policy.enabled("AllowToolConnections"):
                tools = await db.fetch(
                    """SELECT name,status,last_listed_at AS checked FROM tool_connections
                        WHERE status<>'disabled' ORDER BY name,id"""
                )
                rows.extend(_connection(item, tool=True) for item in tools)
            rows.append(_search_index(await read_state(work, space_id, policy)))
        return {"serverRowsShown": server, "rows": rows}

    return router
