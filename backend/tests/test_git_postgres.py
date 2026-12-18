from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

from drover.accounts.credentials import Identity
from drover.accounts.routes import Authentication
from drover.data import DatabasePool
from drover.git import GitHost, HostAccount, Repository, SignInPoll, SignInStep, git_routes
from drover.http import Problem
from drover.policy import DEFAULT
from drover.vault import Vault


def _test_credential() -> str:
    return "github_pat_test_value"


class SyntheticHost:
    kind: str = "github"
    display_name: str = "GitHub"
    git_host: str = "github.com"
    setup_problem: str | None = None
    install_address: str | None = "https://github.example.test/apps/drover/installations/new"
    accepts_tokens: bool = True

    def __init__(self) -> None:
        self.repository_tokens: list[str | None] = []

    async def begin_sign_in(self) -> SignInStep:
        return SignInStep(
            "https://github.example.test/login/device",
            "ABCD-EFGH",
            "server-only-device-code",
            timedelta(0),
            timedelta(minutes=10),
        )

    async def poll_sign_in(self, device_code: str) -> SignInPoll:
        assert device_code == "server-only-device-code"
        return SignInPoll("done", (HostAccount("42", "octo", "user"),))

    async def list_token_accounts(self, token: str) -> tuple[HostAccount, ...]:
        assert token == _test_credential()
        return (HostAccount("token:octo", "octo", "user"),)

    async def list_repositories(self, account_id: str, token: str | None) -> tuple[Repository, ...]:
        assert account_id in {"42", "token:octo"}
        self.repository_tokens.append(token)
        return (Repository("private-repo", True), Repository("public-repo", False))


class FixedAuthentication(Authentication):
    def __init__(self, identity: Identity) -> None:
        self._identity = identity

    async def require(self, request: Request) -> Identity:
        del request
        return self._identity


async def _problem(_: Request, error: Problem) -> JSONResponse:
    return JSONResponse(
        {"status": error.status, "title": error.title or "Problem"},
        status_code=error.status,
        media_type="application/problem+json",
    )


def _app(
    pool: DatabasePool,
    identity: Identity,
    vault: Vault,
    host: SyntheticHost,
) -> FastAPI:
    app = FastAPI(redirect_slashes=False)
    app.add_exception_handler(Problem, _problem)  # type: ignore[arg-type]

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            {"status": 400, "title": "Bad Request"},
            status_code=400,
            media_type="application/problem+json",
        )

    hosts: tuple[GitHost, ...] = (host,)
    app.include_router(git_routes(FixedAuthentication(identity), pool, vault, DEFAULT, hosts=hosts))
    return app


async def _seed(database: asyncpg.Connection[Any]) -> tuple[UUID, UUID, UUID, UUID, UUID]:
    space, owner, member, bot, connection = (uuid4() for _ in range(5))
    await database.executemany(
        """INSERT INTO users(id,user_name,normalized_user_name,email,normalized_email,email_confirmed,
           security_stamp,concurrency_stamp,phone_number_confirmed,two_factor_enabled,lockout_enabled,access_failed_count)
           VALUES($1,$2::varchar,upper($2::varchar),$3::varchar,upper($3::varchar),true,$4,$5,false,false,false,0)""",
        [
            (owner, "owner", "owner@git.test", uuid4().hex, uuid4().hex),
            (member, "member", "member@git.test", uuid4().hex, uuid4().hex),
        ],
    )
    await database.executemany(
        "INSERT INTO user_profiles(user_id,display_name) VALUES($1,$2)",
        [(owner, "Owner"), (member, "Member")],
    )
    await database.execute(
        "INSERT INTO spaces(id,kind,name,slug) VALUES($1,'shared','Git',$2)",
        space,
        f"git-{space.hex}",
    )
    await database.executemany(
        "INSERT INTO memberships(id,space_id,user_id,role) VALUES($1,$2,$3,$4)",
        [(uuid4(), space, owner, "owner"), (uuid4(), space, member, "member")],
    )
    await database.execute(
        """INSERT INTO model_connections(id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
           VALUES($1,$2,'Primary','openai','none','space','test','ready')""",
        connection,
        space,
    )
    await database.execute(
        """INSERT INTO bots(id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
           model,sandbox_policy,status,depth,created_by_user_id)
           VALUES($1,$2,'Builder','builder','','Build.',$3,'test','none','active',0,$4)""",
        bot,
        space,
        connection,
        owner,
    )
    return space, owner, member, bot, connection


async def test_token_account_access_repository_and_private_authority(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    space, owner, member, bot, _ = await _seed(database)
    vault = Vault([secrets.token_bytes(32)])
    host = SyntheticHost()
    owner_app = _app(app_pool, Identity(owner, uuid4(), "owner"), vault, host)
    member_app = _app(app_pool, Identity(member, uuid4(), "member"), vault, host)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="https://test"
    ) as client:
        checked = await client.post(
            f"/api/spaces/{space}/git/token",
            json={"host": "github", "token": _test_credential()},
        )
        attempt = checked.json()["attemptId"]
        connected = await client.post(
            f"/api/spaces/{space}/git/accounts",
            json={"attemptId": attempt, "accountId": "token:octo", "label": "Work token"},
        )
        account = UUID(connected.json()["id"])
        narrowed = await client.put(
            f"/api/spaces/{space}/git/accounts/{account}/access",
            json={"bots": [{"botId": str(bot), "access": "read", "repositories": []}]},
        )
        granted = await client.put(
            f"/api/spaces/{space}/git/accounts/{account}/access",
            json={"bots": [{"botId": str(bot), "access": "write", "repositories": []}]},
        )
        repositories = await client.get(f"/api/spaces/{space}/git/accounts/{account}/repositories")
        overview = await client.get(f"/api/spaces/{space}/git")

    assert checked.status_code == 200 and checked.json()["accounts"][0]["login"] == "octo"
    assert connected.status_code == 201 and "accessToken" not in connected.text
    assert narrowed.status_code == 400
    assert granted.status_code == 200
    assert repositories.status_code == 200 and repositories.json()[0]["name"] == "private-repo"
    assert host.repository_tokens == [_test_credential()]
    assert overview.json()["accounts"][0]["label"] == "Work token"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=member_app), base_url="https://test"
    ) as member_client:
        forbidden = await member_client.get(f"/api/spaces/{space}/git")
        bot_access = await member_client.get(f"/api/spaces/{space}/bots/{bot}/git")
        url = f"/api/spaces/{space}/git/accounts/{account}"
        assert (await member_client.delete(url)).status_code == 403
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="https://test"
    ) as admin:
        assert (await admin.delete(url)).status_code == 204
    assert forbidden.status_code == 403
    assert bot_access.status_code == 200 and bot_access.json()[0]["access"] == "write"


async def test_device_sign_in_is_owner_bound_and_connects_app_account(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    space, owner, member, _, _ = await _seed(database)
    vault = Vault([secrets.token_bytes(32)])
    host = SyntheticHost()
    owner_app = _app(app_pool, Identity(owner, uuid4(), "owner"), vault, host)
    member_app = _app(app_pool, Identity(member, uuid4(), "member"), vault, host)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="https://test"
    ) as client:
        begun = await client.post(f"/api/spaces/{space}/git/sign-in", json={"host": "github"})
        attempt = begun.json()["attemptId"]
        progress = await client.get(f"/api/spaces/{space}/git/sign-in/{attempt}")
        connected = await client.post(
            f"/api/spaces/{space}/git/accounts",
            json={"attemptId": attempt, "accountId": "42"},
        )

    assert begun.status_code == 200
    assert progress.json()["state"] == "done"
    assert connected.status_code == 201 and connected.json()["usesPersonalAccess"] is False
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=member_app), base_url="https://test"
    ) as client:
        assert (await client.get(f"/api/spaces/{space}/git/sign-in/{attempt}")).status_code == 403


async def test_exchanged_files_only_include_callers_conversations(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    space, owner, member, bot, _ = await _seed(database)
    own_thread, other_thread, own_message, other_message = (uuid4() for _ in range(4))
    await database.executemany(
        """INSERT INTO threads(id,space_id,audience_user_id,bot_id,owner_user_id,origin,
           last_activity_at,is_main) VALUES($1,$2,$3,$4,$3,'chat',now(),$5)""",
        [
            (own_thread, space, owner, bot, True),
            (other_thread, space, member, bot, False),
        ],
    )
    await database.executemany(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,role,parts,created_at)
           VALUES($1,$2,$3,$4,'user','[]',now())""",
        [
            (own_message, space, owner, own_thread),
            (other_message, space, member, other_thread),
        ],
    )
    await database.executemany(
        """INSERT INTO files(id,space_id,audience_user_id,storage_key,name,content_type,size,sha256,
           created_by_user_id,thread_id,message_id,created_at)
           VALUES($1,$2,$3,$4,$5,'text/plain',4,$6,$3,$7,$8,now())""",
        [
            (
                uuid4(),
                space,
                owner,
                f"{space.hex}/{uuid4().hex}",
                "own.txt",
                "a" * 64,
                own_thread,
                own_message,
            ),
            (
                uuid4(),
                space,
                member,
                f"{space.hex}/{uuid4().hex}",
                "other.txt",
                "b" * 64,
                other_thread,
                other_message,
            ),
        ],
    )
    app = _app(
        app_pool,
        Identity(owner, uuid4(), "owner"),
        Vault([secrets.token_bytes(32)]),
        SyntheticHost(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        response = await client.get(f"/api/spaces/{space}/bots/{bot}/files")

    assert response.status_code == 200
    assert [item["file"]["name"] for item in response.json()] == ["own.txt"]
    assert response.json()[0]["inMainConversation"] is True
