from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.library import LibraryEntry, LibraryQuery, list_bot_files, parse_limit
from drover.git.contracts import (
    BotGitAccessResponse,
    ConnectGitAccountRequest,
    ExchangedFilePage,
    ExchangedFileResponse,
    FileResponse,
    GitAccountResponse,
    GitBotAccessResponse,
    GitHostSummary,
    GitOverview,
    GitRepositoryResponse,
    SetGitAccessRequest,
)
from drover.git.hosts import GitHost, GitHostError
from drover.git.signins import GitSignIns
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy
from drover.vault import Vault

_REPOSITORY = re.compile(r"^[a-z0-9._-]{1,100}$")
_LOGIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38})$")
_SHARED = UUID(int=0)


def _personal_access_problem() -> str:
    return (
        "A personal access token cannot be narrowed for one bot: a bot given it gets everything "
        "the token allows. Give it as write to every repository, and limit the token itself at the host."
    )


@dataclass(frozen=True, slots=True)
class Access:
    space: UUID
    user: UUID
    role: str


class GitAccounts:
    def __init__(
        self,
        pool: DatabasePool,
        vault: Vault | None,
        policy: Policy,
        signins: GitSignIns,
    ) -> None:
        self._pool = pool
        self._vault = vault
        self._policy = policy
        self._signins = signins

    def _scope(self, access: Access) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(access.space, access.user))

    async def overview(self, access: Access) -> GitOverview:
        async with self._scope(access).begin() as work:
            accounts = await self._rows(work.connection)
            await work.commit()
        return GitOverview(
            hosts=[
                self._host_summary(host)
                for host in sorted(self._signins.hosts, key=lambda h: h.display_name)
            ],
            accounts=accounts,
            personalAccessIsPrivate=self._policy.values["GitTokens"] == "Person",
        )

    async def connected_ids(self, access: Access, host: str) -> set[str]:
        async with self._scope(access).begin() as work:
            rows = await work.connection.fetch(
                """SELECT external_id FROM git_accounts WHERE host=$1
                     AND (NOT token_is_personal OR connected_by_user_id=$2)""",
                host,
                access.user,
            )
            await work.commit()
        return {row["external_id"] for row in rows}

    async def connect(
        self, access: Access, request: ConnectGitAccountRequest
    ) -> GitAccountResponse:
        account_id = (request.accountId or "").strip()
        choice = self._signins.choice(access.space, access.user, request.attemptId, account_id)
        if choice is None:
            raise Problem(400, "That sign-in ended or could not find this account. Sign in again.")
        host, found, token = choice
        label = (request.label or "").strip() or None
        if label and (len(label) > 60 or any(unicodedata.category(char) == "Cc" for char in label)):
            raise Problem(
                400, "A token's name has at most 60 characters and is one line of plain text."
            )
        if not _LOGIN.fullmatch(found.login) or len(found.id) > 64:
            raise Problem(400, "The Git host returned an invalid account.")
        if token is not None and self._vault is None:
            raise Problem(
                400, "This server cannot store Git tokens until its secret vault is configured."
            )
        personal = token is not None and self._policy.values["GitTokens"] == "Person"
        identifier = uuid7()
        async with self._scope(access).begin() as work:
            await work.connection.fetchval(
                "SELECT true FROM spaces WHERE id=$1 FOR UPDATE", access.space
            )
            duplicate = await work.connection.fetchval(
                """SELECT true FROM git_accounts WHERE host=$1 AND external_id=$2
                     AND ($3::boolean=false OR connected_by_user_id=$4)""",
                host.kind,
                found.id,
                personal,
                access.user,
            )
            if duplicate:
                raise Problem(400, f"{found.login} is already connected.")
            maximum = self._limit("MaxGitAccountsPerSpace")
            count = await work.connection.fetchval("SELECT count(*) FROM git_accounts")
            if count >= maximum:
                raise Problem(
                    400,
                    f"This space can connect up to {maximum} Git accounts. Disconnect one first.",
                )
            secret: UUID | None = None
            if token is not None and self._vault is not None:
                secret = await self._vault.store(
                    work,
                    access.space,
                    access.user,
                    "git_token",
                    token,
                    private=personal,
                )
            await work.connection.execute(
                """INSERT INTO git_accounts(id,space_id,host,external_id,login,kind,
                       connected_by_user_id,connected_at,token_secret_id,label,token_is_personal)
                   VALUES($1,$2,$3,$4,$5,$6,$7,now(),$8,$9,$10)""",
                identifier,
                access.space,
                host.kind,
                found.id,
                found.login,
                found.kind,
                access.user,
                secret,
                label if token else None,
                personal,
            )
            await self._audit(
                work.connection,
                access,
                "git_account.connected",
                identifier,
                {"host": host.kind, "login": found.login},
            )
            row = await self._row(work.connection, identifier)
            await work.commit()
        if row is None:
            raise Problem(500)
        return row

    async def disconnect(self, access: Access, account_id: UUID) -> None:
        async with self._scope(access).begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM git_accounts WHERE id=$1 FOR UPDATE", account_id
            )
            if row is None:
                raise Problem(404)
            if row["token_is_personal"] and row["connected_by_user_id"] != access.user:
                raise Problem(
                    403,
                    "That token is private to the person who connected it, so only they can change or disconnect it.",
                )
            await work.connection.execute("DELETE FROM git_accounts WHERE id=$1", account_id)
            if row["token_secret_id"] is not None:
                await work.connection.execute(
                    "DELETE FROM secrets WHERE id=$1", row["token_secret_id"]
                )
            await self._audit(
                work.connection,
                access,
                "git_account.disconnected",
                account_id,
                {"host": row["host"], "login": row["login"]},
            )
            await work.commit()

    async def set_access(
        self, access: Access, account_id: UUID, request: SetGitAccessRequest
    ) -> GitAccountResponse:
        entries = request.bots or []
        if len(entries) > 200:
            raise Problem(400, "You can give an account to up to 200 bots.")
        identifiers = [entry.botId for entry in entries]
        if len(set(identifiers)) != len(identifiers):
            raise Problem(400, "List each bot only once.")
        async with self._scope(access).begin() as work:
            account = await work.connection.fetchrow(
                "SELECT * FROM git_accounts WHERE id=$1 FOR UPDATE", account_id
            )
            if account is None:
                raise Problem(404)
            if account["token_is_personal"] and account["connected_by_user_id"] != access.user:
                raise Problem(
                    403,
                    "That token is private to the person who connected it, so only they can change or disconnect it.",
                )
            known = await work.connection.fetch(
                "SELECT id FROM bots WHERE NOT is_chat_host AND id=ANY($1::uuid[]) AND status<>'removed'",
                identifiers,
            )
            if {row["id"] for row in known} != set(identifiers):
                raise Problem(400, "One of those bots is not in this space.")
            values: list[tuple[UUID, UUID, UUID, str, list[str], UUID]] = []
            for entry in entries:
                if entry.access not in {"read", "write"}:
                    raise Problem(400, "Choose read or write access.")
                repositories = sorted(
                    {self._repository(name) for name in (entry.repositories or []) if name.strip()}
                )
                if len(repositories) > 100:
                    raise Problem(400, "Choose at most 100 repositories, or give every repository.")
                invalid = next(
                    (name for name in repositories if not _REPOSITORY.fullmatch(name)), None
                )
                if invalid:
                    raise Problem(
                        400,
                        f"{invalid} is not a repository name. Use the name without the owner, such as website.",
                    )
                if account["token_secret_id"] is not None and (
                    entry.access != "write" or repositories
                ):
                    raise Problem(400, _personal_access_problem())
                values.append(
                    (access.space, account_id, entry.botId, entry.access, repositories, access.user)
                )
            if self._policy.enabled("AllowProjectBoards") and self._policy.enabled(
                "AllowGitHostEvents"
            ):
                # Preserve retained grants so an unrelated edit cannot revoke an active reviewer.
                await work.connection.execute(
                    "DELETE FROM git_access WHERE git_account_id=$1 AND NOT (bot_id=ANY($2::uuid[]))",
                    account_id,
                    identifiers,
                )
                if values:
                    await work.connection.executemany(
                        """INSERT INTO git_access(space_id,git_account_id,bot_id,access,repositories,
                               granted_by_user_id,granted_at) VALUES($1,$2,$3,$4,$5,$6,now())
                               ON CONFLICT(space_id,git_account_id,bot_id) DO UPDATE SET
                                 access=excluded.access,repositories=excluded.repositories,
                                 granted_by_user_id=excluded.granted_by_user_id,granted_at=excluded.granted_at
                               WHERE git_access.access<>excluded.access OR git_access.repositories<>excluded.repositories""",
                        values,
                    )
            else:
                await work.connection.execute(
                    "DELETE FROM git_access WHERE git_account_id=$1", account_id
                )
                if values:
                    await work.connection.executemany(
                        """INSERT INTO git_access(space_id,git_account_id,bot_id,access,repositories,
                               granted_by_user_id,granted_at) VALUES($1,$2,$3,$4,$5,$6,now())""",
                        values,
                    )
            await self._audit(
                work.connection,
                access,
                "git_account.access_changed",
                account_id,
                {"botIds": [str(item) for item in identifiers]},
            )
            response = await self._row(work.connection, account_id)
            await work.commit()
        if response is None:
            raise Problem(404)
        return response

    async def access_for_bot(
        self, access: Access, bot_id: UUID
    ) -> list[BotGitAccessResponse] | None:
        async with self._scope(access).begin() as work:
            if not await work.connection.fetchval(
                "SELECT true FROM bots WHERE NOT is_chat_host AND id=$1", bot_id
            ):
                return None
            rows = await work.connection.fetch(
                """SELECT a.host,a.login,g.access,g.repositories FROM git_access g
                     JOIN git_accounts a ON a.id=g.git_account_id WHERE g.bot_id=$1
                     AND (NOT a.token_is_personal OR a.connected_by_user_id=$2)
                     ORDER BY a.host,a.login""",
                bot_id,
                access.user,
            )
            await work.commit()
        return [
            BotGitAccessResponse(
                host=row["host"],
                hostName=self._host_name(row["host"]),
                login=row["login"],
                access=row["access"],
                repositories=list(row["repositories"]),
            )
            for row in rows
        ]

    async def repositories(self, access: Access, account_id: UUID) -> list[GitRepositoryResponse]:
        async with self._scope(access).begin() as work:
            account = await work.connection.fetchrow(
                "SELECT * FROM git_accounts WHERE id=$1", account_id
            )
            if account is None:
                raise Problem(404)
            if account["token_is_personal"] and account["connected_by_user_id"] != access.user:
                raise Problem(403, "That token is private to the person who connected it.")
            token: str | None = None
            if account["token_secret_id"] is not None:
                if self._vault is None:
                    raise Problem(503, "The secret vault is unavailable.")
                audience = access.user if account["token_is_personal"] else _SHARED
                token = await self._vault.reveal(
                    work,
                    access.space,
                    account["token_secret_id"],
                    "git_token",
                    audience=audience,
                )
            await work.commit()
        host = self._signins.host(account["host"])
        if host is None:
            raise Problem(502, "This server no longer offers that Git host.")
        try:
            found = await host.list_repositories(account["external_id"], token)
        except GitHostError as error:
            raise Problem(503 if error.unavailable else 502, str(error)) from error
        return [GitRepositoryResponse(name=item.name, isPrivate=item.private) for item in found]

    async def exchanged_files(
        self,
        access: Access,
        bot_id: UUID,
        *,
        after: str | None = None,
        limit: int | None = None,
    ) -> ExchangedFilePage | None:
        query = LibraryQuery(bot=bot_id, after=after, limit=parse_limit(limit))
        async with self._scope(access).begin() as work:
            page = await list_bot_files(work.connection, bot_id, query)
            await work.commit()
        if page is None:
            return None
        return ExchangedFilePage(
            entries=[self._library_entry(entry) for entry in page.entries],
            next=page.next,
        )

    async def _rows(
        self, connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record]
    ) -> list[GitAccountResponse]:
        rows = await connection.fetch("SELECT id FROM git_accounts ORDER BY connected_at,id")
        results: list[GitAccountResponse] = []
        for row in rows:
            account = await self._row(connection, row["id"])
            if account:
                results.append(account)
        return results

    async def _row(
        self,
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        identifier: UUID,
    ) -> GitAccountResponse | None:
        row = await connection.fetchrow(
            """SELECT a.*,coalesce(p.display_name,u.user_name) connected_by
                 FROM git_accounts a JOIN users u ON u.id=a.connected_by_user_id
                 LEFT JOIN user_profiles p ON p.user_id=u.id WHERE a.id=$1""",
            identifier,
        )
        if row is None:
            return None
        grants = await connection.fetch(
            """SELECT g.*,b.name bot_name FROM git_access g JOIN bots b ON b.id=g.bot_id
                 WHERE g.git_account_id=$1 ORDER BY lower(b.name),b.id""",
            identifier,
        )
        return GitAccountResponse(
            id=row["id"],
            host=row["host"],
            hostName=self._host_name(row["host"]),
            login=row["login"],
            kind=row["kind"],
            usesPersonalAccess=row["token_secret_id"] is not None,
            label=row["label"],
            isPersonal=row["token_is_personal"],
            connectedBy=row["connected_by"],
            connectedAt=row["connected_at"],
            bots=[
                GitBotAccessResponse(
                    botId=grant["bot_id"],
                    botName=grant["bot_name"],
                    access=grant["access"],
                    repositories=list(grant["repositories"]),
                )
                for grant in grants
            ],
        )

    async def _audit(
        self,
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        access: Access,
        action: str,
        target: UUID,
        data: dict[str, object],
    ) -> None:
        await connection.execute(
            """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
               VALUES($1,$2,'user',$3,$4,'git_account',$5,$6::jsonb)""",
            uuid7(),
            access.space,
            access.user,
            action,
            target,
            json.dumps(data),
        )

    def _host_name(self, kind: str) -> str:
        host = self._signins.host(kind)
        return host.display_name if host else kind

    @staticmethod
    def _host_summary(host: GitHost) -> GitHostSummary:
        return GitHostSummary(
            kind=host.kind,
            displayName=host.display_name,
            gitHost=host.git_host,
            setupProblem=host.setup_problem,
            installAddress=host.install_address,
            acceptsPersonalAccess=host.accepts_tokens,
        )

    def _limit(self, name: str) -> int:
        value = self._policy.values[name]
        return 2_147_483_647 if value == "No limit" else int(value)

    @staticmethod
    def _repository(name: str) -> str:
        normalized = name.strip().lower()
        return normalized.removesuffix(".git")

    @staticmethod
    def _library_entry(item: LibraryEntry) -> ExchangedFileResponse:
        file = item.file
        kind: Literal["image", "text", "other"] = (
            "image"
            if file.width is not None
            else (
                "text"
                if file.content_type.startswith("text/") or file.preview is not None
                else "other"
            )
        )
        return ExchangedFileResponse(
            file=FileResponse(
                id=file.id,
                name=file.name,
                contentType=file.content_type,
                kind=kind,
                size=file.size,
                width=file.width,
                height=file.height,
                preview=file.preview,
                caption=file.reading_note,
            ),
            threadId=item.thread_id,
            messageId=item.message_id,
            inMainConversation=item.in_main_conversation,
            fromBot=item.from_bot,
            sharedAt=item.shared_at,
            versionCount=item.version_count,
            botId=item.bot_id,
            botName=item.bot_name,
        )
