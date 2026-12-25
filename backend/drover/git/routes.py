from __future__ import annotations

from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response

from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.git.contracts import (
    CheckGitTokenRequest,
    ConnectGitAccountRequest,
    ExchangedFilePage,
    GitSignInAccount,
    GitSignInProgress,
    GitSignInStarted,
    GitTokenChecked,
    SetGitAccessRequest,
    StartGitSignInRequest,
)
from drover.git.github import GitHubHost
from drover.git.hosts import GitHost, GitHostError
from drover.git.service import Access, GitAccounts
from drover.git.signins import GitSignIns
from drover.http import Problem
from drover.policy import DEFAULT, Policy
from drover.vault import Vault


def git_routes(
    auth: Authentication,
    pool: DatabasePool,
    vault: Vault | None,
    policy: Policy = DEFAULT,
    *,
    hosts: tuple[GitHost, ...] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/spaces/{space_id:uuid}")
    signins = GitSignIns(hosts if hosts is not None else (GitHubHost(),))
    service = GitAccounts(pool, vault, policy, signins)

    async def authorize(request: Request, space_id: UUID, *, admin: bool) -> Access:
        identity, role = await auth.require_member(request, space_id)
        if admin and role not in {"owner", "admin"}:
            raise Problem(403)
        return Access(space_id, identity.user_id, role)

    @router.get("/git")
    async def overview(request: Request, space_id: UUID) -> object:
        return await service.overview(await authorize(request, space_id, admin=True))

    @router.post("/git/sign-in")
    async def start_sign_in(
        request: Request, space_id: UUID, body: StartGitSignInRequest
    ) -> GitSignInStarted:
        access = await authorize(request, space_id, admin=True)
        try:
            attempt = await signins.begin(access.space, access.user, body.host or "")
        except GitHostError as error:
            raise Problem(503 if error.unavailable else 400, str(error)) from error
        except ValueError as error:
            raise Problem(400, str(error)) from error
        return GitSignInStarted(
            attemptId=attempt.id,
            verificationAddress=attempt.verification_address,
            userCode=attempt.user_code,
            expiresAt=attempt.expires,
            intervalSeconds=int(attempt.interval.total_seconds()),
        )

    @router.get("/git/sign-in/{attempt_id:uuid}")
    async def check_sign_in(
        request: Request, space_id: UUID, attempt_id: UUID
    ) -> GitSignInProgress:
        access = await authorize(request, space_id, admin=True)
        attempt = await signins.check(access.space, access.user, attempt_id)
        if attempt is None:
            raise Problem(404)
        connected = await service.connected_ids(access, attempt.host.kind)
        state = "waiting" if attempt.state == "slow_down" else attempt.state
        if state not in {"waiting", "done", "refused", "expired"}:
            state = "waiting"
        return GitSignInProgress(
            state=cast(Literal["waiting", "done", "refused", "expired"], state),
            accounts=[
                GitSignInAccount(
                    id=account.id,
                    login=account.login,
                    kind=account.kind,
                    connected=account.id in connected,
                )
                for account in attempt.accounts
            ],
            problem=attempt.problem,
        )

    @router.post("/git/token")
    async def check_token(
        request: Request, space_id: UUID, body: CheckGitTokenRequest
    ) -> GitTokenChecked:
        access = await authorize(request, space_id, admin=True)
        try:
            attempt = await signins.check_token(
                access.space, access.user, body.host or "", body.token
            )
        except GitHostError as error:
            raise Problem(503 if error.unavailable else 400, str(error)) from error
        except ValueError as error:
            raise Problem(400, str(error)) from error
        connected = await service.connected_ids(access, attempt.host.kind)
        return GitTokenChecked(
            attemptId=attempt.id,
            accounts=[
                GitSignInAccount(
                    id=account.id,
                    login=account.login,
                    kind=account.kind,
                    connected=account.id in connected,
                )
                for account in attempt.accounts
            ],
        )

    @router.post("/git/accounts", status_code=201)
    async def connect(
        request: Request,
        response: Response,
        space_id: UUID,
        body: ConnectGitAccountRequest,
    ) -> object:
        access = await authorize(request, space_id, admin=True)
        account = await service.connect(access, body)
        response.headers["location"] = f"/api/spaces/{space_id}/git/accounts/{account.id}"
        return account

    @router.delete("/git/accounts/{account_id:uuid}", status_code=204)
    async def disconnect(request: Request, space_id: UUID, account_id: UUID) -> None:
        await service.disconnect(await authorize(request, space_id, admin=True), account_id)

    @router.put("/git/accounts/{account_id:uuid}/access")
    async def set_access(
        request: Request,
        space_id: UUID,
        account_id: UUID,
        body: SetGitAccessRequest,
    ) -> object:
        return await service.set_access(
            await authorize(request, space_id, admin=True), account_id, body
        )

    @router.get("/git/accounts/{account_id:uuid}/repositories")
    async def repositories(request: Request, space_id: UUID, account_id: UUID) -> object:
        return await service.repositories(
            await authorize(request, space_id, admin=True), account_id
        )

    @router.get("/bots/{bot_id:uuid}/git")
    async def bot_access(request: Request, space_id: UUID, bot_id: UUID) -> object:
        found = await service.access_for_bot(
            await authorize(request, space_id, admin=False), bot_id
        )
        if found is None:
            raise Problem(404)
        return found

    @router.get("/bots/{bot_id:uuid}/files")
    async def exchanged_files(
        request: Request,
        space_id: UUID,
        bot_id: UUID,
        after: str | None = None,
        limit: int | None = None,
    ) -> ExchangedFilePage:
        found = await service.exchanged_files(
            await authorize(request, space_id, admin=False),
            bot_id,
            after=after,
            limit=limit,
        )
        if found is None:
            raise Problem(404)
        return found

    return router
