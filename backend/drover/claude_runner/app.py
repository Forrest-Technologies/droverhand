"""Authenticated HTTP surface for the isolated Claude runner."""

import hashlib
import hmac
import json
import logging
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from drover.claude_runner.installer import Installer
from drover.claude_runner.options import RunnerOptions
from drover.claude_runner.process import (
    ClaudeCli,
    OutputTooLargeError,
    ProcessLauncher,
    SubprocessLauncher,
    ToolNotStartedError,
)
from drover.claude_runner.profiles import Profiles
from drover.claude_runner.signins import SignInKind, SignIns
from drover.claude_runner.turns import TurnClosedError, TurnRequest, Turns, read_models, read_usage


def create_app(
    options: RunnerOptions,
    launcher: ProcessLauncher | None = None,
) -> FastAPI:
    if options.secret is None or len(options.secret) < 32:
        raise ValueError(
            "The runner needs a shared secret of at least 32 characters in CLAUDE_RUNNER_SECRET "
            "or CLAUDE_RUNNER_SECRET_FILE (or the .NET runner's ClaudeRunner__Secret or "
            "ClaudeRunner__SecretFile)."
        )
    profiles = Profiles(options.profiles_path)
    cli = ClaudeCli(options, profiles, launcher or SubprocessLauncher())
    installer = Installer(cli, options.install_retry_after)
    sign_ins = SignIns(options, profiles, cli, installer)
    turns = Turns(options, cli)
    expected = hashlib.sha256(options.secret.encode()).digest()
    logger = logging.getLogger(__name__)
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def require_secret(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path == "/health":
            return await call_next(request)
        header = request.headers.get("authorization", "")
        given = header[7:] if header.startswith("Bearer ") else ""
        if not hmac.compare_digest(hashlib.sha256(given.encode()).digest(), expected):
            return Response(status_code=401)
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {
            "installed": installer.is_installed,
            "installing": installer.is_installing,
        }

    @app.post("/v1/sign-ins")
    async def start_sign_in() -> Response:
        result = await sign_ins.start()
        if result.kind is SignInKind.BEGUN:
            return JSONResponse({"profile": result.profile, "address": result.address})
        messages = {
            SignInKind.INSTALLING: (
                "installing",
                "The command line tool is being installed. Try again in a minute or two.",
            ),
            SignInKind.INSTALL_FAILED: (
                "install_failed",
                "The command line tool could not be installed. The runner's log shows the installer's last output.",
            ),
            SignInKind.BUSY: (
                "busy",
                "Too many sign-ins are waiting. Try again in a few minutes.",
            ),
        }
        if result.kind in messages:
            state, error = messages[result.kind]
            return JSONResponse({"error": error, "state": state}, status_code=503)
        return JSONResponse(
            {"error": "The command line tool did not start a sign-in."}, status_code=502
        )

    @app.post("/v1/sign-ins/{profile}/code")
    async def finish_sign_in(profile: str, request: Request) -> Response:
        body = await _json(request)
        code = body.get("code") if isinstance(body, dict) else None
        code = code.strip() if isinstance(code, str) else None
        if not SignIns.looks_whole(code):
            return JSONResponse(
                {
                    "error": "That does not look like the whole code. Copy all of it, including the # in the middle."
                },
                status_code=400,
            )
        result = await sign_ins.finish(profile, code if code is not None else "")
        if result is None:
            return Response(status_code=404)
        if not result:
            return JSONResponse({"error": "The code was not accepted."}, status_code=422)
        return JSONResponse({"signedIn": True})

    @app.get("/v1/profiles/{profile}")
    async def read_profile(profile: str) -> Response:
        if not profiles.exists(profile):
            return Response(status_code=404)
        try:
            _, output = await cli.run(profile, ("auth", "status", "--json"))
            try:
                status = json.loads(output)
            except (UnicodeDecodeError, json.JSONDecodeError):
                status = None
            return JSONResponse(
                {"signedIn": isinstance(status, dict) and status.get("loggedIn") is True}
            )
        except ToolNotStartedError:
            return JSONResponse(
                {"error": "The command line tool could not be started."}, status_code=502
            )

    @app.get("/v1/profiles/{profile}/models")
    async def models(profile: str) -> Response:
        if not profiles.exists(profile):
            return Response(status_code=404)
        try:
            result = await read_models(cli, profile, options.work_path, options.command_timeout)
        except (OSError, TimeoutError, OutputTooLargeError):
            return JSONResponse(
                {"error": "The command line tool did not list its models in time."},
                status_code=504,
            )
        except ToolNotStartedError:
            return JSONResponse(
                {"error": "The command line tool could not be started."}, status_code=502
            )
        if result is None:
            return JSONResponse(
                {"error": "The command line tool did not list its models."}, status_code=502
            )
        return JSONResponse({"models": result})

    @app.get("/v1/profiles/{profile}/usage")
    async def usage(profile: str) -> Response:
        if not profiles.exists(profile):
            return Response(status_code=404)
        lease, closed = await turns.enter(profile)
        if lease is None:
            return Response(status_code=404 if closed else 503)
        try:
            if lease.stopped or not profiles.exists(profile):
                return Response(status_code=404)
            return JSONResponse(await read_usage(cli, lease, options.work_path))
        except (OSError, TimeoutError, OutputTooLargeError, ToolNotStartedError):
            return Response(status_code=502)
        finally:
            await lease.leave()

    @app.delete("/v1/profiles/{profile}")
    async def delete_profile(profile: str) -> Response:
        if not Profiles.is_valid_id(profile):
            return Response(status_code=404)
        await turns.close(profile)
        await sign_ins.abandon(profile)
        if not profiles.exists(profile):
            return Response(status_code=404)
        try:
            await cli.run(profile, ("auth", "logout"))
        except (OSError, TimeoutError, OutputTooLargeError, ToolNotStartedError):
            logger.warning("A profile's sign-out did not finish; its folder is removed")
        profiles.delete(profile)
        return Response(status_code=204)

    @app.post("/v1/profiles/{profile}/turns")
    async def run_turn(profile: str, request: Request) -> Response:
        parsed, problem = TurnRequest.read(await _json(request))
        if parsed is None:
            return JSONResponse({"error": problem}, status_code=400)
        if not profiles.exists(profile):
            return Response(status_code=404)
        lease, closed = await turns.enter(profile)
        if lease is None:
            if closed:
                return Response(status_code=404)
            return JSONResponse(
                {"error": "Too many turns are running. Try again shortly.", "state": "busy"},
                status_code=503,
            )
        if not profiles.exists(profile):
            await lease.leave()
            return Response(status_code=404)
        transferred = False
        try:
            try:
                body = await turns.stream(lease, parsed)
            except TurnClosedError:
                return Response(status_code=404)
            except ToolNotStartedError:
                return JSONResponse(
                    {"error": "The command line tool could not be started."}, status_code=502
                )
            transferred = True
            return StreamingResponse(body, media_type="application/x-ndjson")
        finally:
            if not transferred:
                await lease.leave()

    app.state.profiles = profiles
    app.state.installer = installer
    app.state.sign_ins = sign_ins
    app.state.turns = turns
    return app


async def _json(request: Request) -> object:
    try:
        return await request.json()
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
