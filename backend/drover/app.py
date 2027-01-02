"""Composition root for the DroverHand API."""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import asyncpg
from fastapi import FastAPI, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import PlainTextResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from drover.accounts.credentials import Tickets
from drover.accounts.mail import AccountMail
from drover.accounts.preferences import preference_routes
from drover.accounts.routes import Authentication, account_routes
from drover.accounts.service import Accounts
from drover.approvals import approval_routes
from drover.boards import board_routes
from drover.bots import bot_routes
from drover.bots.defaults import default_routes
from drover.bots.looks import look_routes
from drover.captures import capture_routes
from drover.connectors import ScreenPreviews, connector_routes
from drover.connectors.auth import ConnectorAuthentication
from drover.connectors.pictures import serve_pictures
from drover.data import (
    DatabasePool,
    MigrationVerdict,
    inspect_database_role,
    read_migration_state,
    require_safe_runtime_role,
)
from drover.data.pool import PoolBusyError
from drover.decisions.routes import decision_routes
from drover.desk import desk_routes
from drover.extensions.routes import extension_routes
from drover.files import FileSettings, PreviewGrants, file_routes, preview_routes
from drover.files.storage_routes import storage_routes
from drover.git import git_routes
from drover.git.board import routes as repository_routes
from drover.git.command import GitCommands
from drover.http import Boundary, Problem, Stopping, problem_reply
from drover.knowledge.routes import knowledge_routes
from drover.mail import load_sender
from drover.mcp import mcp_routes
from drover.meaning.routes import meaning_routes
from drover.memory import memory_routes, shared_memory_routes
from drover.memory.dream_routes import dream_routes
from drover.memory.model_choice import memory_model_routes
from drover.memory.watch import MemoryWatch
from drover.models import price_cache
from drover.models.catalog import catalog_routes
from drover.models.connections import model_routes
from drover.models.discovery import discovery_routes
from drover.models.embeddings import EmbeddingOptions, EmbeddingService
from drover.models.fallbacks import fallback_routes
from drover.models.picker import picker_routes
from drover.pages import page_routes
from drover.policy import DEFAULT, Policy
from drover.precedence import refused_first
from drover.private_input.routes import input_routes
from drover.private_input.service import PrivateInputs
from drover.projects import project_routes
from drover.proxies import TrustedProxies
from drover.push.channel import Channel
from drover.push.routes import push_routes
from drover.rules.routes import rule_routes
from drover.runs.routes import MAX_STREAMS, run_routes
from drover.runs.usage import usage_routes
from drover.sandbox_secrets import sandbox_secret_routes
from drover.sandboxes import SandboxBroker, SandboxProvider, sandbox_routes
from drover.sandboxes.protocol import SandboxReadiness
from drover.sandboxes.terminal_routes import sandbox_terminal_routes
from drover.schedules import schedule_routes
from drover.schema import MIGRATION_IDS, PYTHON_MIGRATIONS
from drover.signins import signin_routes
from drover.skills.decisions import skill_decision_routes
from drover.skills.import_routes import skill_import_routes
from drover.skills.review_answers import skill_review_routes
from drover.skills.routes import skill_routes
from drover.spaces import space_routes
from drover.status import SchedulerStatus, status_routes
from drover.threads.activity import activity_routes
from drover.threads.context_meter import context_meter_routes
from drover.threads.exports import export_routes
from drover.threads.routes import thread_routes
from drover.threads.versions import version_routes
from drover.throttle import RateLimits
from drover.vault import Vault
from drover.voice.cellular import CellularQueue, cellular_routes
from drover.voice.phone import phone_routes
from drover.voice.providers import voice_providers_from_environment
from drover.voice.realtime import realtime_providers
from drover.voice.relay import CellularRelayServer
from drover.voice.routes import voice_routes
from drover.web import ClientFiles
from drover.worker.commands import command_routes


class SchemaGate:
    """Keep probes available while the operator brings the database up to date."""

    def __init__(self, app: ASGIApp, *, available: asyncio.Event) -> None:
        self.app = app
        self.available = available

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self.available.is_set():
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1013})
                return
            if scope["type"] == "http" and scope["path"] not in {"/health/live", "/health/ready"}:
                await Response(status_code=503)(scope, receive, send)
                return
        await self.app(scope, receive, send)


_LOG = logging.getLogger(__name__)


def create_app(
    pool: DatabasePool,
    tickets: Tickets,
    *,
    file_settings: FileSettings | None = None,
    policy: Policy = DEFAULT,
    vault: Vault | None = None,
    setup_code: str | None = None,
    schema_ready: bool = True,
    push: Channel | None = None,
    sandbox_provider: SandboxProvider | None = None,
    git_commands: GitCommands | None = None,
    proxies: TrustedProxies | None = None,
    limits: RateLimits | None = None,
    client_files: ClientFiles | None = None,
    max_streams: int = MAX_STREAMS,
    stopping: Stopping | None = None,
    memory_relay: bool = False,
    memory: MemoryWatch | None = None,
) -> FastAPI:
    limits = limits or RateLimits()
    stopping = stopping or Stopping()
    client = client_files or ClientFiles.from_environment()
    scheduler = SchedulerStatus()
    previews = ScreenPreviews()
    cellular = CellularQueue(policy)
    socket_path = os.getenv("DROVER_CELLULAR_SOCKET")
    relay = (
        CellularRelayServer(Path(socket_path), pool, cellular, policy=policy)
        if vault and socket_path and policy.enabled("AllowPhoneCalls")
        else None
    )
    realtime = (
        realtime_providers(pool, vault, policy, cellular_observer=cellular) if vault else None
    )
    voice = (
        replace(voice_providers_from_environment(), realtime=realtime.calls) if realtime else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            async with database_lifetime(), serve_pictures(previews):
                if schema_ready:
                    await price_cache.load(pool)
                if relay:
                    await relay.start()
                prices = asyncio.create_task(price_cache.follow(pool))
                try:
                    yield
                finally:
                    prices.cancel()
                    await inputs.close()
                    await asyncio.wait([prices])
                    if relay:
                        await relay.close()
        finally:
            if voice:
                await voice.close()

    @asynccontextmanager
    async def database_lifetime() -> AsyncIterator[None]:
        async with pool.acquire() as connection:
            require_safe_runtime_role(await inspect_database_role(connection))
        if not policy.enabled("SpaceAdminsSeeServerStatus") or pool.raw_pool.get_max_size() == 1:
            yield
            return
        listening = asyncio.create_task(scheduler.listen(pool))
        try:
            yield
        finally:
            listening.cancel()
            await asyncio.wait([listening])

    app = FastAPI(lifespan=lifespan, openapi_url=None, redirect_slashes=False)
    files = (
        file_settings
        or FileSettings.from_environment(
            sandbox_available=sandbox_provider is not None and vault is not None
        )
    ).constrained(policy)
    files = replace(files, storage_vault=vault)
    grants = PreviewGrants()
    app.add_middleware(
        Boundary,
        rate_limit_pool=pool,
        forge_events=policy.enabled("AllowProjectBoards") and policy.enabled("AllowGitHostEvents"),
        max_native_refreshes=policy.limit("MaxNativeRefreshesPerMinute"),
        max_voice_bytes=policy.limit("MaxVoiceRecordingBytes"),
        max_file_bytes=files.max_file_bytes,
        max_call_bytes=policy.limit("MaxCallBodyBytes")
        if policy.enabled("AllowCallRoutines")
        else 0,
        max_import_characters=policy.limit("MaxMemoryImportCharacters"),
        preview_origin=files.preview_origin,
        proxies=proxies,
        limits=limits,
    )
    app.state.stopping = stopping
    available = asyncio.Event()
    if schema_ready:
        available.set()
    app.add_middleware(SchemaGate, available=available)
    app.add_exception_handler(Problem, problem_reply)
    auth = Authentication(Accounts(pool), tickets)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(request: Request, error: RequestValidationError) -> Response:
        # A path value of the wrong kind never matched a route of the previous server's: each of
        # them is constrained there (reference/contracts.json), so the fallback answered.
        if any(found["loc"][:1] == ("path",) for found in error.errors()):
            return await unmapped(request, StarletteHTTPException(404))
        first = await refused_first(request, auth.require_member)
        return (
            first if isinstance(first, Response) else problem_reply(request, first or Problem(400))
        )

    @app.exception_handler(PoolBusyError)
    async def busy(request: Request | WebSocket, error: PoolBusyError) -> Response | None:
        _LOG.warning(
            "%s %s waited too long for a database connection",
            request.scope.get("method", "WebSocket"),
            getattr(request.scope.get("route"), "path", ""),
        )
        if isinstance(request, WebSocket):
            await request.close(code=1013)  # "Try again later", as the 503 says to a request.
            return None
        return problem_reply(request, Problem(503, "The server is busy. Try again in a moment."))

    @app.exception_handler(asyncpg.CharacterNotInRepertoireError)
    @app.exception_handler(asyncpg.UntranslatableCharacterError)
    async def unstorable_text(request: Request, error: asyncpg.PostgresError) -> Response:
        # PostgreSQL text holds no NUL, and JSON and addresses can carry one.
        _LOG.warning(
            "%s %s held text PostgreSQL cannot store (%s)",
            request.method,
            getattr(request.scope.get("route"), "path", ""),
            type(error).__name__,
        )
        return problem_reply(request, Problem(400))

    @app.exception_handler(StarletteHTTPException)
    async def unmapped(request: Request, error: StarletteHTTPException) -> Response:
        """Answers an address nothing is mapped at, and a method a mapped address does not take.

        The previous server mapped a fallback for every method: under /api, behind its antiforgery
        filter, one that answered an empty 404; everywhere else the client's page, which this
        server does not hold. Neither fallback matched an address whose last part looks like a
        file name, so only there is a wrong method answered 405.
        """
        if error.status_code not in {404, 405}:
            return Response(status_code=error.status_code, headers=error.headers)
        if error.status_code == 404 and (page := client.response(request)) is not None:
            return page
        path = request.scope["path"]
        if "." in path.rsplit("/", 1)[-1]:
            return Response(status_code=error.status_code, headers=error.headers)
        if path.lstrip("/").lower().split("/", 1)[0] == "api" and request.method not in {
            "GET",
            "HEAD",
            "OPTIONS",
        }:
            try:
                await auth.identify(request)
            except Problem:
                return problem_reply(
                    request, Problem(400, "The antiforgery token is missing or invalid.")
                )
        return Response(status_code=404)

    @app.get("/health/live")
    async def live() -> Response:
        return PlainTextResponse("Healthy")

    @app.get("/health/ready")
    async def ready() -> Response:
        try:
            async with asyncio.timeout(5), pool.acquire() as connection:
                state = await read_migration_state(
                    connection, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS
                )
                if state.verdict is MigrationVerdict.UP_TO_DATE:
                    available.set()
                    return PlainTextResponse("Healthy")
        except (asyncpg.PostgresError, OSError, TimeoutError):
            pass
        available.clear()
        return PlainTextResponse("Unhealthy", status_code=503)

    mail = AccountMail(auth.accounts, policy, load_sender(), os.getenv("DROVER_PUBLIC_URL"))
    app.include_router(account_routes(auth, setup_code, policy, mail))
    app.include_router(
        status_routes(
            auth,
            pool,
            policy,
            scheduler,
            mail=mail,
            sandbox=sandbox_provider is not None,
            keys=vault is not None,
            push=push is not None,
            sandbox_problem=(
                sandbox_provider.problem if isinstance(sandbox_provider, SandboxReadiness) else None
            ),
            memory=memory,
        )
    )
    app.include_router(push_routes(auth, pool, policy, push, vault))
    screens = (
        SandboxBroker(pool, vault, sandbox_provider, policy) if vault and sandbox_provider else None
    )
    app.include_router(
        connector_routes(
            auth,
            pool,
            tickets,
            policy,
            previews=previews,
            screens=screens,
            output_limit=limits.connector_output,
        )
    )
    app.include_router(space_routes(auth, pool))
    app.include_router(thread_routes(auth, pool, files, policy))
    app.include_router(version_routes(auth, pool))
    app.include_router(export_routes(auth, pool))
    app.include_router(schedule_routes(auth, pool, policy, vault=vault))
    app.include_router(run_routes(auth, pool, stopping=stopping, max_streams=max_streams))
    inputs = PrivateInputs(auth, pool, policy)
    app.state.private_inputs = inputs
    app.include_router(input_routes(inputs))
    app.include_router(command_routes(auth, pool, policy, inputs=inputs))
    app.include_router(model_routes(auth, pool, vault, policy))
    app.include_router(catalog_routes(auth, pool, policy))
    app.include_router(preference_routes(auth, pool))
    app.include_router(discovery_routes(auth, pool, vault, policy))
    app.include_router(decision_routes(auth, pool, policy, vault))
    app.include_router(rule_routes(auth, pool, policy, vault=vault))
    app.include_router(approval_routes(auth, pool, policy))
    app.include_router(default_routes(auth, pool, policy))
    app.include_router(bot_routes(auth, pool, policy, files, sandbox_provider, memory))
    app.include_router(look_routes(auth, pool, files, policy, vault))
    app.include_router(desk_routes(auth, pool, policy))
    app.include_router(capture_routes(auth, pool, policy))
    app.include_router(project_routes(auth, pool, files, policy))
    app.include_router(board_routes(auth, pool, policy))
    app.include_router(repository_routes(auth, pool, policy))
    app.include_router(skill_routes(auth, pool, policy, files))
    app.include_router(skill_decision_routes(auth, pool, policy))
    app.include_router(skill_import_routes(auth, pool, policy, files))
    app.include_router(skill_review_routes(auth, pool, policy))
    app.include_router(activity_routes(auth, pool, policy))
    app.include_router(git_routes(auth, pool, vault, policy))
    if vault is not None and voice is not None and realtime is not None:
        app.include_router(
            cellular_routes(
                ConnectorAuthentication(pool, tickets),
                cellular,
                realtime.cellular,
                policy,
            )
        )
        app.include_router(voice_routes(auth, pool, vault, policy, voice))
        app.include_router(
            phone_routes(auth, pool, vault, policy, {p.kind: p for p in voice.phone})
        )
    if vault is not None:
        app.include_router(storage_routes(auth, pool, vault, files.root))
        app.include_router(extension_routes(auth, pool, vault, policy))
        app.include_router(context_meter_routes(auth, pool, policy, vault))
        app.include_router(
            mcp_routes(auth, pool, vault, policy, public_base_url=os.getenv("DROVER_PUBLIC_URL"))
        )
        app.include_router(sandbox_secret_routes(auth, pool, vault, policy))
        app.include_router(
            sandbox_routes(
                auth,
                pool,
                vault,
                sandbox_provider,
                policy,
                git_commands if git_commands is not None else GitCommands(),
            )
        )
        app.include_router(sandbox_terminal_routes(auth, pool, vault, sandbox_provider, policy))
    app.include_router(file_routes(auth, pool, files, grants))
    app.include_router(preview_routes(pool, files, grants))
    app.include_router(memory_routes(auth, pool, tickets, policy))
    app.include_router(shared_memory_routes(auth, pool, policy))
    app.include_router(dream_routes(auth, pool, policy))
    app.include_router(meaning_routes(auth, pool, policy))
    app.include_router(knowledge_routes(auth, pool, policy, files))
    app.include_router(
        memory_model_routes(
            auth,
            pool,
            vault,
            policy,
            EmbeddingService(pool, vault, policy, EmbeddingOptions.load(os.environ)),
            listening=memory_relay,
        )
    )
    app.include_router(page_routes(auth, pool, policy))
    app.include_router(usage_routes(auth, pool, vault, policy))
    app.include_router(signin_routes(auth, pool, vault, policy))
    app.include_router(picker_routes(auth, pool, policy))
    app.include_router(fallback_routes(auth, pool))
    client.reserve(getattr(route, "path", "") for route in app.routes)
    return app
