from __future__ import annotations

import hashlib
import json
import secrets
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg

from drover import audit
from drover.connectors.auth import ConnectorIdentity
from drover.connectors.broker import connector_job_allowed
from drover.connectors.contracts import (
    ConnectorBot,
    ConnectorBotsRequest,
    ConnectorFolder,
    ConnectorPairingResponse,
    ConnectorScreen,
    ConnectorStateRequest,
    ConnectorSummary,
    PairConnectorRequest,
)
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.data.wakes import JOB_CHANNEL
from drover.http import Problem
from drover.ids import uuid7
from drover.policy import Policy

MAX_PAIRED = 10
PAIRING_LIFETIME = timedelta(minutes=10)
CONNECTED_WINDOW = timedelta(seconds=60)
LAST_SEEN_WRITE_INTERVAL = timedelta(seconds=20)
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# After a deletion ``gone``: the calls that wait for those jobs end now, not at their next poll.
_TELL_GONE = "SELECT pg_notify($2,replace(id::text,'-','')) FROM gone"


@dataclass(frozen=True, slots=True)
class PairedConnector:
    identity: ConnectorIdentity
    name: str
    account_name: str
    space_name: str


class Connectors:
    def __init__(self, pool: DatabasePool, policy: Policy) -> None:
        self._pool = pool
        self._policy = policy

    def _scope(self, space_id: UUID, user_id: UUID | None) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(space_id, user_id))

    async def list_paired(self, space_id: UUID, user_id: UUID) -> list[ConnectorSummary]:
        async with self._scope(space_id, user_id).begin() as work:
            rows = await work.connection.fetch(
                """SELECT c.*,c.folders::text folders_text,c.agents::text agents_text,
                          c.screen::text screen_text,
                          coalesce(jsonb_agg(jsonb_build_object('id',b.id,'name',b.name)
                            ORDER BY b.name,b.id) FILTER (WHERE b.id IS NOT NULL),'[]')::text chosen
                     FROM connectors c LEFT JOIN connector_bots cb ON cb.connector_id=c.id
                       AND cb.audience_user_id=c.audience_user_id
                     LEFT JOIN bots b ON b.id=cb.bot_id
                    WHERE c.paired_at IS NOT NULL GROUP BY c.id ORDER BY c.name,c.id"""
            )
            await work.commit()
        return [self._summary(row) for row in rows]

    async def create_pairing(self, space_id: UUID, user_id: UUID) -> ConnectorPairingResponse:
        if not self._policy.enabled("AllowLocalConnectors"):
            raise Problem(400, "Local connectors are turned off on this server.")
        async with self._scope(space_id, user_id).begin() as work:
            membership = await work.connection.fetchval(
                "SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2 FOR UPDATE",
                space_id,
                user_id,
            )
            if not membership:
                raise Problem(404)
            await work.connection.execute(
                "DELETE FROM connectors WHERE paired_at IS NULL",
            )
            paired = await work.connection.fetchval(
                "SELECT count(*) FROM connectors WHERE paired_at IS NOT NULL"
            )
            if paired >= MAX_PAIRED:
                raise Problem(
                    400, "You can pair at most 10 computers in a space. Remove one first."
                )
            raw = "".join(secrets.choice(_ALPHABET) for _ in range(12))
            connector_id = uuid7()
            expires = datetime.now(UTC) + PAIRING_LIFETIME
            await work.connection.execute(
                """INSERT INTO connectors(id,space_id,audience_user_id,credential_stamp,
                       pairing_code_hash,pairing_expires_at,created_at)
                   VALUES($1,$2,$3,$4,$5,$6,now())""",
                connector_id,
                space_id,
                user_id,
                uuid7(),
                self._code_hash(raw),
                expires,
            )
            await work.commit()
        return ConnectorPairingResponse(
            connectorId=connector_id,
            code=f"{raw[:4]}-{raw[4:8]}-{raw[8:]}",
            expiresAt=expires,
        )

    async def pair(self, request: PairConnectorRequest) -> PairedConnector:
        if not self._policy.enabled("AllowLocalConnectors"):
            raise Problem(400, "Local connectors are turned off on this server.")
        name, platform, version = self._validate_pair(request)
        code_hash = self._code_hash(self._normalize_code(request.code))
        async with TenantScope(self._pool.raw_pool, TenantContext()).begin() as lookup:
            target = await lookup.connection.fetchrow(
                "SELECT * FROM sys.connector_for_pairing_code($1)", code_hash
            )
            await lookup.commit()
        if target is None:
            raise Problem(401)
        space_id, user_id, connector_id = (
            target["space_id"],
            target["user_id"],
            target["connector_id"],
        )
        async with self._scope(space_id, user_id).begin() as work:
            await work.connection.fetchval(
                "SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2 FOR UPDATE",
                space_id,
                user_id,
            )
            if not await work.connection.fetchval(
                "SELECT true FROM memberships WHERE space_id=$1 AND user_id=$2",
                space_id,
                user_id,
            ):
                raise Problem(401)
            if (
                await work.connection.fetchval(
                    "SELECT count(*) FROM connectors WHERE paired_at IS NOT NULL"
                )
                >= MAX_PAIRED
            ):
                raise Problem(
                    400, "You can pair at most 10 computers in a space. Remove one first."
                )
            existing = await work.connection.fetch(
                "SELECT name FROM connectors WHERE paired_at IS NOT NULL"
            )
            assigned = self._unique_name({row["name"].casefold() for row in existing}, name)
            stamp = uuid7()
            row = await work.connection.fetchrow(
                """UPDATE connectors SET name=$1,platform=$2,version=$3,credential_stamp=$4,
                       paired_at=now(),last_seen_at=now(),pairing_code_hash=NULL,pairing_expires_at=NULL
                     WHERE id=$5 AND pairing_code_hash=$6 AND pairing_expires_at>now()
                       AND paired_at IS NULL RETURNING id""",
                assigned,
                platform,
                version,
                stamp,
                connector_id,
                code_hash,
            )
            if row is None:
                raise Problem(401)
            account_name = await work.connection.fetchval(
                """SELECT coalesce(p.display_name,u.user_name,'') FROM users u
                     LEFT JOIN user_profiles p ON p.user_id=u.id WHERE u.id=$1""",
                user_id,
            )
            space_name = await work.connection.fetchval(
                "SELECT name FROM spaces WHERE id=$1", space_id
            )
            await self._audit(
                work.connection,
                space_id,
                user_id,
                "connector.paired",
                connector_id,
                {"name": assigned, "platform": platform, "version": version},
            )
            await work.commit()
        return PairedConnector(
            ConnectorIdentity(space_id, user_id, connector_id, stamp),
            assigned,
            str(account_name or ""),
            str(space_name or ""),
        )

    async def update_state(
        self, identity: ConnectorIdentity, request: ConnectorStateRequest
    ) -> None:
        folders, agents, version, screen = self._validate_state(request)
        async with self._scope(identity.space_id, identity.user_id).begin() as work:
            row = await work.connection.fetchrow(
                "SELECT platform,screen,last_seen_at FROM connectors WHERE id=$1 AND paired_at IS NOT NULL AND credential_stamp=$2 FOR UPDATE",
                identity.connector_id,
                identity.credential_stamp,
            )
            if row is None:
                raise Problem(401)
            browser = row["platform"] == "browser"
            if (
                browser
                and (folders or agents or screen or request.allowRoutines or request.allowShared)
            ) or (not browser and request.browserEnabled):
                raise Problem(400, "A paired browser can only offer its browser tabs.")
            if row["screen"] is not None and screen is None:
                await work.connection.execute(
                    "DELETE FROM connector_thread_approvals WHERE connector_id=$1 AND scope='screen'",
                    identity.connector_id,
                )
            now = datetime.now(UTC)
            last_seen = row["last_seen_at"]
            write_seen = last_seen is None or now - last_seen >= LAST_SEEN_WRITE_INTERVAL
            if browser and not request.browserEnabled:
                # Withdrawal can race the extension's last acknowledgement. Preserve any
                # completed reply and never infer how many unacknowledged inputs landed.
                await work.connection.execute(
                    """WITH stopped AS (
                           UPDATE connector_jobs SET status='done',lease_expires_at=NULL,
                             result='{"isError":true,"result":{"reason":"paused",
                               "note":"Browser sharing stopped. Check the tab before repeating any action."}}'::jsonb
                           WHERE connector_id=$1 AND kind='browser' AND request->>'action'='pilot'
                             AND status<>'done' RETURNING id
                       ) SELECT pg_notify($2,replace(id::text,'-','')) FROM stopped""",
                    identity.connector_id,
                    JOB_CHANNEL,
                )
                await work.connection.execute(
                    f"""WITH gone AS (DELETE FROM connector_jobs
                            WHERE connector_id=$1 AND status<>'done' RETURNING id)
                        {_TELL_GONE}""",  # noqa: S608 - fixed text.
                    identity.connector_id,
                    JOB_CHANNEL,
                )
                seen: datetime | None = None
            else:
                seen = now if write_seen else last_seen
            await work.connection.execute(
                """UPDATE connectors SET folders=$1::jsonb,agents=$2::jsonb,version=$3,
                       allow_routines=$4,allow_shared=$5,screen=$6::jsonb,last_seen_at=$7 WHERE id=$8""",
                json.dumps([item.model_dump() for item in folders]),
                json.dumps(agents),
                version,
                request.allowRoutines,
                request.allowShared,
                json.dumps(screen.model_dump()) if screen else None,
                seen,
                identity.connector_id,
            )
            current = await work.connection.fetchrow(
                "SELECT * FROM connectors WHERE id=$1", identity.connector_id
            )
            if current is None:
                raise Problem(401)
            jobs = await work.connection.fetch(
                """SELECT * FROM connector_jobs WHERE connector_id=$1 AND status<>'done'
                     FOR UPDATE""",
                identity.connector_id,
            )
            incompatible = [job["id"] for job in jobs if not connector_job_allowed(current, job)]
            if incompatible:
                await work.connection.execute(
                    f"""WITH gone AS (DELETE FROM connector_jobs
                            WHERE id=ANY($1::uuid[]) RETURNING id)
                        {_TELL_GONE}""",  # noqa: S608 - fixed text.
                    incompatible,
                    JOB_CHANNEL,
                )
            await work.commit()

    async def set_bots(
        self,
        space_id: UUID,
        user_id: UUID,
        connector_id: UUID,
        request: ConnectorBotsRequest,
    ) -> ConnectorSummary:
        wanted = set(request.botIds)
        async with self._scope(space_id, user_id).begin() as work:
            connector = await work.connection.fetchrow(
                """SELECT only_chosen_bots FROM connectors
                   WHERE id=$1 AND paired_at IS NOT NULL FOR UPDATE""",
                connector_id,
            )
            if connector is None:
                raise Problem(404)
            known = await work.connection.fetch(
                "SELECT id FROM bots WHERE NOT is_chat_host AND id=ANY($1::uuid[])", list(wanted)
            )
            if {row["id"] for row in known} != wanted:
                raise Problem(
                    400, "One of those bots is not in this space. Load the list again and choose."
                )
            # The bots chosen before come back with their removal, for the audit entry.
            former = await work.connection.fetch(
                "DELETE FROM connector_bots WHERE connector_id=$1 RETURNING bot_id", connector_id
            )
            if wanted:
                await work.connection.executemany(
                    """INSERT INTO connector_bots(space_id,audience_user_id,connector_id,bot_id)
                       VALUES($1,$2,$3,$4)""",
                    [(space_id, user_id, connector_id, bot_id) for bot_id in wanted],
                )
            await work.connection.execute(
                "UPDATE connectors SET only_chosen_bots=$1 WHERE id=$2",
                request.onlyChosenBots,
                connector_id,
            )
            await audit.record(
                work.connection,
                space_id,
                user_id,
                "connector.bots_changed",
                "connector",
                connector_id,
                {
                    "only_chosen_bots": connector["only_chosen_bots"],
                    "bot_ids": sorted(str(row["bot_id"]) for row in former),
                },
                {
                    "only_chosen_bots": request.onlyChosenBots,
                    "bot_ids": sorted(str(bot_id) for bot_id in wanted),
                },
            )
            if request.onlyChosenBots:
                await work.connection.execute(
                    f"""WITH gone AS (DELETE FROM connector_jobs j USING tool_calls c,runs r
                            WHERE j.connector_id=$1 AND j.tool_call_id=c.id AND c.run_id=r.id
                              AND NOT (r.bot_id=ANY($3::uuid[])) RETURNING j.id)
                        {_TELL_GONE}""",  # noqa: S608 - fixed text.
                    connector_id,
                    JOB_CHANNEL,
                    list(wanted),
                )
            await work.commit()
        summaries = await self.list_paired(space_id, user_id)
        return next(item for item in summaries if item.id == connector_id)

    async def remove(
        self,
        space_id: UUID,
        user_id: UUID,
        connector_id: UUID,
        *,
        stamp: UUID | None = None,
    ) -> bool:
        async with self._scope(space_id, user_id).begin() as work:
            row = await work.connection.fetchrow(
                "SELECT name,platform,version,credential_stamp FROM connectors WHERE id=$1 FOR UPDATE",
                connector_id,
            )
            if row is None or (stamp is not None and row["credential_stamp"] != stamp):
                return False
            await work.connection.execute(
                f"""WITH gone AS (DELETE FROM connector_jobs WHERE connector_id=$1 RETURNING id)
                    {_TELL_GONE}""",  # noqa: S608 - fixed text.
                connector_id,
                JOB_CHANNEL,
            )
            await work.connection.execute("DELETE FROM connectors WHERE id=$1", connector_id)
            await self._audit(
                work.connection,
                space_id,
                user_id,
                "connector.removed",
                connector_id,
                {"name": row["name"], "platform": row["platform"], "version": row["version"]},
            )
            await work.commit()
        return True

    @staticmethod
    async def _audit(
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        space_id: UUID,
        user_id: UUID,
        action: str,
        target_id: UUID,
        data: dict[str, object],
    ) -> None:
        await connection.execute(
            """INSERT INTO audit_log(id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
               VALUES($1,$2,'user',$3,$4,'connector',$5,$6::jsonb)""",
            uuid7(),
            space_id,
            user_id,
            action,
            target_id,
            json.dumps(data),
        )

    @staticmethod
    def _validate_pair(request: PairConnectorRequest) -> tuple[str, str, str | None]:
        name = Connectors._text(request.name, "Computer name", 64, required=True)
        platform = Connectors._text(request.platform, "Platform", 64, required=False)
        version = (
            Connectors._text(request.version, "Version", 64, required=False)
            if request.version is not None
            else None
        )
        return name, platform, version or None

    @staticmethod
    def _validate_state(
        request: ConnectorStateRequest,
    ) -> tuple[list[ConnectorFolder], list[str], str | None, ConnectorScreen | None]:
        if len(request.folders) > 16:
            raise Problem(400, "A computer can offer at most 16 folders.")
        if len(request.agents) > 16:
            raise Problem(400, "A computer can report at most 16 agents.")
        folders = [
            ConnectorFolder(
                name=Connectors._text(item.name, "Each folder name", 64, required=True),
                path=Connectors._text(item.path, "Each folder path", 1024, required=True),
            )
            for item in request.folders
        ]
        agents = [
            Connectors._text(item, "Each agent name", 64, required=True) for item in request.agents
        ]
        version = (
            Connectors._text(request.version, "Version", 64, required=False) or None
            if request.version is not None
            else None
        )
        screen = request.screen
        if screen and not (1 <= screen.width <= 16384 and 1 <= screen.height <= 16384):
            raise Problem(
                400, "The screen's width and height must each be between 1 and 16384 pixels."
            )
        return folders, agents, version, screen

    @staticmethod
    def _text(value: str, title: str, maximum: int, *, required: bool) -> str:
        if any(unicodedata.category(character) == "Cc" for character in value):
            raise Problem(400, f"{title} must not contain control characters.")
        trimmed = value.strip()
        if len(trimmed) > maximum or (required and not trimmed):
            minimum = 1 if required else 0
            raise Problem(400, f"{title} must be between {minimum} and {maximum} characters.")
        return trimmed

    @staticmethod
    def _normalize_code(code: str) -> str:
        return code.replace("-", "").strip().upper()

    @staticmethod
    def _code_hash(code: str) -> str:
        return hashlib.sha256(code.encode()).hexdigest()

    @staticmethod
    def _unique_name(taken: set[str], requested: str) -> str:
        if requested.casefold() not in taken:
            return requested
        number = 2
        while True:
            suffix = f" {number}"
            candidate = f"{requested[: 64 - len(suffix)].rstrip()}{suffix}"
            if candidate.casefold() not in taken:
                return candidate
            number += 1

    @staticmethod
    def _summary(row: asyncpg.Record) -> ConnectorSummary:
        get = row.__getitem__
        folders = [
            ConnectorFolder.model_validate(item, strict=False, extra="ignore")
            for item in json.loads(get("folders_text"))
        ]
        agents = json.loads(get("agents_text"))
        screen_text = get("screen_text")
        chosen = [
            ConnectorBot.model_validate(item, strict=False, extra="ignore")
            for item in json.loads(get("chosen"))
        ]
        last_seen = get("last_seen_at")
        return ConnectorSummary(
            id=get("id"),
            name=get("name"),
            platform=get("platform"),
            version=get("version"),
            folders=folders,
            agents=agents,
            allowRoutines=get("allow_routines"),
            allowShared=get("allow_shared"),
            connected=last_seen is not None and datetime.now(UTC) - last_seen <= CONNECTED_WINDOW,
            lastSeenAt=last_seen,
            pairedAt=get("paired_at"),
            screen=(
                ConnectorScreen.model_validate(
                    json.loads(screen_text), strict=False, extra="ignore"
                )
                if screen_text
                else None
            ),
            onlyChosenBots=get("only_chosen_bots"),
            chosenBots=chosen,
        )
