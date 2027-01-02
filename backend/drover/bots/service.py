from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

import asyncpg

from drover.approvals import bot_limit
from drover.approvals import name as approval_name
from drover.bots.contracts import (
    BotAvatarBody,
    BotDetail,
    BotPin,
    BotSummary,
    BotToolEntry,
    BotVoiceBody,
    BuildLimitsBody,
    CreateBotRequest,
    MemoryServiceBody,
    MemorySettingsBody,
    ModelSettingsBody,
    RunLimitsBody,
    SandboxSettingsBody,
    ToolDefinitionSnapshot,
    ToolGrantChange,
    UpdateBotRequest,
)
from drover.catalog import builtins, sync_builtins_if_changed
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.settings import FileSettings
from drover.files.store import FileStore
from drover.ids import uuid7
from drover.memory.registry import lead_recalls_all, service_name
from drover.memory.watch import MemoryWatch
from drover.models.fallbacks import validate_fallbacks
from drover.policy import DEFAULT, Policy
from drover.sandboxes import (
    SandboxProvider,
    ensure_sandbox_tools,
    retire_live_for_owners,
    sandbox_tools,
)
from drover.sandboxes.sizes import refused_size
from drover.tool_reviews import accepted_definition
from drover.websearch.tool import configured as web_search_configured
from drover.websearch.tool import ensure_search_tool, search_tools

_TREE_LOCK_SEED = 0x44524F5645520005
_HANDLE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,98}[a-z0-9])?")
_EFFECT_RANK = {"deny": 0, "ask": 1, "allow": 2}

type DbConnection = (
    asyncpg.Connection[asyncpg.Record] | asyncpg.pool.PoolConnectionProxy[asyncpg.Record]
)


class BotProblem(Exception):
    def __init__(self, title: str, status: int = 400) -> None:
        super().__init__(title)
        self.title = title
        self.status = status


@dataclass(frozen=True, slots=True)
class Access:
    space_id: UUID
    user_id: UUID


def _request_id(space_id: UUID, user_id: UUID, request_id: UUID) -> UUID:
    digest = bytearray(
        hashlib.sha256(
            space_id.bytes_le + user_id.bytes_le + UUID(int=0).bytes_le + request_id.bytes_le
        ).digest()[:16]
    )
    digest[6] = (digest[6] & 0x0F) | 0x80
    digest[8] = (digest[8] & 0x3F) | 0x80
    return UUID(bytes=bytes(digest))


def _json(value: str | None) -> dict[str, object]:
    if value is None:
        return {}
    parsed = json.loads(value)
    return parsed if isinstance(parsed, dict) else {}


def _camel(name: str) -> str:
    head, *tail = name.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in tail)


def _check_skill_review(settings: MemorySettingsBody) -> None:
    minutes, turns = settings.skillReviewMinutes, settings.skillReviewTurns
    if minutes is not None and not 1 <= minutes <= 1440:
        raise BotProblem("Choose from 1 minute to 1,440 minutes of quiet before a skill review.")
    if turns is not None and not 1 <= turns <= 200:
        raise BotProblem("Choose from 1 to 200 messages before a skill review.")


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _keys(value: object, transform: Callable[[str], str]) -> object:
    if isinstance(value, dict):
        return {transform(str(key)): _keys(item, transform) for key, item in value.items()}
    if isinstance(value, list):
        return [_keys(item, transform) for item in value]
    return value


def _api_json(raw: str | None, defaults: dict[str, object]) -> dict[str, object]:
    converted = _keys(_json(raw), _camel)
    if not isinstance(converted, dict):
        raise TypeError("Bot JSON must be an object.")
    return {**defaults, **converted}


def _stored(value: dict[str, object]) -> str:
    return json.dumps(_keys(value, _snake), separators=(",", ":"))


def _avatar(raw: str | None) -> dict[str, object]:
    avatar = _api_json(
        raw,
        {"emoji": None, "fileId": None, "sheetFileId": None, "sheet": None},
    )
    avatar["liveFace"] = bool(avatar.get("simliFaceId") or avatar.get("talkingAvatarId"))
    avatar.pop("simliFaceId", None)
    avatar.pop("talkingAvatarId", None)
    return avatar


def _summary(row: asyncpg.Record) -> BotSummary:
    return BotSummary(
        id=row["id"],
        name=row["name"],
        handle=row["handle"],
        instructions=row["instructions"],
        modelConnectionId=row["model_connection_id"],
        model=row["model"],
        status=row["status"],
        parentBotId=row["parent_bot_id"],
        madeByBotId=row["created_by_bot_id"],
        pinnedAt=row.get("pinned_at"),
        descriptionForBots=row["description_for_bots"],
        avatar=BotAvatarBody.model_validate(
            _avatar(row["avatar_text"]), strict=False, extra="ignore"
        ),
    )


def _detail(
    row: asyncpg.Record, shares: list[UUID], memory_service: MemoryServiceBody | None
) -> BotDetail:
    summary = _summary(row)
    face = _json(row["avatar_text"])
    return BotDetail(
        simliFaceId=UUID(str(face["simli_face_id"])) if face.get("simli_face_id") else None,
        talkingAvatarId=str(face["talking_avatar_id"]) if face.get("talking_avatar_id") else None,
        **summary.model_dump(exclude={"madeByBotId", "pinnedAt"}),
        modelSettings=ModelSettingsBody.model_validate(
            _api_json(
                row["model_settings_text"],
                {
                    "temperature": None,
                    "maxOutputTokens": None,
                    "reasoningEffort": None,
                    "webSearch": "off",
                    "structuredOutput": False,
                    "fallbacks": [],
                    "useSpaceFallbacks": True,
                },
            ),
            strict=False,
            extra="ignore",
        ),
        memorySettings=MemorySettingsBody.model_validate(
            _api_json(
                row["memory_settings_text"],
                {
                    "enabled": False,
                    "compaction": "summarization",
                    "compactAtTokens": None,
                    "keepRecentMessages": None,
                    "maxNoteCharacters": None,
                    "maxNotesCharacters": None,
                    "compactAtPercent": None,
                    "useMemoryService": True,
                    "maxSearchResults": None,
                    "maxSearchCharacters": None,
                    "skillReviewMinutes": None,
                    "skillReviewTurns": None,
                },
            ),
            strict=False,
            extra="ignore",
        ),
        memoryService=memory_service,
        sandboxPolicy=row["sandbox_policy"],
        sandboxSettings=SandboxSettingsBody.model_validate(
            _api_json(
                row["sandbox_settings_text"],
                {
                    "network": "off",
                    "allowedHosts": [],
                    "idleTimeoutMinutes": None,
                    "desktop": False,
                    "screenReader": None,
                    "size": None,
                    "cpu": None,
                    "memoryMb": None,
                },
            ),
            strict=False,
            extra="ignore",
        ),
        sandboxSharedWith=shares,
        depth=row["depth"],
        buildLimits=BuildLimitsBody.model_validate(
            _api_json(row["build_limits_text"], {"maxChildren": None, "maxDepthBelow": None}),
            strict=False,
            extra="ignore",
        ),
        runLimits=RunLimitsBody.model_validate(
            _api_json(
                row["run_limits_text"],
                {
                    "maxSteps": None,
                    "maxTokens": None,
                    "maxDelegations": None,
                    "maxJudgedChecks": None,
                },
            ),
            strict=False,
            extra="ignore",
        ),
        createdByUserId=row["created_by_user_id"],
        createdByBotId=row["created_by_bot_id"],
        handleChosen=row["handle_chosen"],
        acceptsBotRequests=row["accepts_bot_requests"],
        suggestRules=row["suggest_rules"],
        initiativeAllowed=row["initiative_allowed"],
        voice=(
            BotVoiceBody.model_validate(
                _api_json(row["voice_text"], {}), strict=False, extra="ignore"
            )
            if row["voice_text"] is not None
            else None
        ),
        ignoresSpaceInstructions=row["ignores_space_instructions"],
        approvalLevel=approval_name(row["approval_level"]),
    )


# What `_summary` reads. Include the short description for mentions, leaving settings out of lists.
_ROSTER = """
    SELECT b.id, b.name, b.handle, b.description_for_bots, b.instructions, b.model_connection_id, b.model, b.status,
    b.parent_bot_id, b.created_by_bot_id, b.avatar::text AS avatar_text, p.pinned_at
    FROM bots b
    LEFT JOIN bot_pins p ON (p.space_id, p.bot_id) = (b.space_id, b.id)
        AND p.audience_user_id = sys.current_user_id()
    WHERE NOT b.is_chat_host AND b.status <> 'removed'
"""
_BOT_COLUMNS = """
    b.*, b.avatar::text AS avatar_text, b.model_settings::text AS model_settings_text,
    b.memory_settings::text AS memory_settings_text,
    b.sandbox_settings::text AS sandbox_settings_text,
    b.build_limits::text AS build_limits_text, b.run_limits::text AS run_limits_text,
    b.voice::text AS voice_text
"""


class Bots:
    def __init__(
        self,
        pool: DatabasePool,
        policy: Policy = DEFAULT,
        files: FileSettings | None = None,
        sandbox: SandboxProvider | None = None,
        memory: MemoryWatch | None = None,
    ) -> None:
        self.sandbox = sandbox
        self._memory = memory
        self.files = files
        self._pool = pool
        self.policy = policy
        self._memory_service = service_name(policy)
        self._lead_recalls = lead_recalls_all(policy) and policy.enabled("AllowInitiative")

    def _scope(self, access: Access) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(access.space_id, access.user_id))

    async def list_bots(self, access: Access) -> list[BotSummary]:
        async with self._scope(access).begin() as work:
            rows = await work.connection.fetch(_ROSTER + " ORDER BY b.name, b.id")
            await work.commit()
        return [_summary(row) for row in rows]

    async def set_pin(self, access: Access, bot_id: UUID, pinned: bool) -> BotPin:
        async with self._scope(access).begin() as work:
            conn = work.connection
            if pinned:
                stamp = await conn.fetchval(
                    """INSERT INTO bot_pins (space_id, audience_user_id, bot_id)
                       SELECT space_id, $2, id FROM bots
                       WHERE id=$1 AND NOT is_chat_host AND status <> 'removed'
                       ON CONFLICT (space_id,audience_user_id,bot_id) DO UPDATE
                       SET pinned_at=bot_pins.pinned_at RETURNING pinned_at""",
                    bot_id,
                    access.user_id,
                )
                if stamp is None:
                    raise BotProblem("Bot not found.", 404)
            else:
                await conn.execute(
                    "DELETE FROM bot_pins WHERE bot_id=$1 AND audience_user_id=$2",
                    bot_id,
                    access.user_id,
                )
                stamp = None
            await work.commit()
        return BotPin(pinnedAt=stamp)

    async def get(self, access: Access, bot_id: UUID) -> BotSummary | None:
        async with self._scope(access).begin() as work:
            row = await work.connection.fetchrow(
                _ROSTER + " AND b.id=$1",
                bot_id,
            )
            await work.commit()
        return _summary(row) if row is not None else None

    async def detail(self, access: Access, bot_id: UUID) -> BotDetail | None:
        # Asked before the tenant scope opens: no transaction is held across the service's answer.
        seen = await self._memory.state() if self._memory else None
        async with self._scope(access).begin() as work:
            row = await work.connection.fetchrow(
                f"""SELECT {_BOT_COLUMNS}, ARRAY(
                       SELECT s.shared_with_bot_id FROM bot_sandbox_shares s
                       JOIN bots peer ON peer.id=s.shared_with_bot_id AND peer.status <> 'removed'
                       WHERE s.bot_id=b.id ORDER BY s.shared_with_bot_id
                    ) AS shares,
                    EXISTS(SELECT 1 FROM memory_service_status
                      WHERE failed_at > now()-interval '1 hour') AS memory_service_failed
                    FROM bots b WHERE b.id=$1 AND NOT b.is_chat_host AND b.status <> 'removed'""",  # noqa: S608
                bot_id,
            )
            await work.commit()
        if row is None:
            return None
        service = None
        if self._memory_service:
            # What it says of itself now is newer than the last call a bot made.
            failed = row["memory_service_failed"] if seen is None else seen == "unreachable"
            service = MemoryServiceBody(
                name=self._memory_service,
                working=not failed,
                waiting=seen == "waiting",
                leadRecalls=self._lead_recalls,
            )
        return _detail(row, row["shares"], service)

    async def create(
        self,
        access: Access,
        request: CreateBotRequest,
        *,
        description: str = "",
        paused: bool = False,
    ) -> BotSummary:
        async with self._scope(access).begin() as work:
            await self._lock_tree(work.connection, access.space_id)
            identifier = (
                _request_id(access.space_id, access.user_id, request.requestId)
                if request.requestId is not None
                else uuid7()
            )
            if request.requestId is not None and not request.requestId.int:
                raise BotProblem("Choose a request id that is not empty.")
            replay = await work.connection.fetchrow(
                f"SELECT {_BOT_COLUMNS} FROM bots b WHERE b.id=$1 AND NOT b.is_chat_host",  # noqa: S608
                identifier,
            )
            if replay is not None:
                if replay["status"] == "removed":
                    raise BotProblem(
                        "That request was already used for a bot that was removed. Start the bot again."
                    )
                await work.commit()
                return _summary(replay)

            name = (request.name or "").strip()
            instructions = request.instructions or ""
            self._validate_text(name, description, instructions)
            settings = _json(
                await work.connection.fetchval(
                    "SELECT settings::text FROM spaces WHERE id=$1", access.space_id
                )
            )
            defaults = settings.get("bot_defaults")
            defaults = defaults if isinstance(defaults, dict) else {}
            connection_id, requested_model = request.modelConnectionId, request.model
            if not connection_id.int:
                configured = defaults.get("model_connection_id")
                if isinstance(configured, str):
                    connection_id = UUID(configured)
                    requested_model = (
                        defaults.get("model")
                        if isinstance(defaults.get("model"), str)
                        else requested_model
                    )
                else:
                    first = await work.connection.fetchrow(
                        "SELECT id, default_model FROM model_connections ORDER BY name, id LIMIT 1"
                    )
                    if first is not None:
                        connection_id = first["id"]
            connection = await work.connection.fetchrow(
                "SELECT id, default_model FROM model_connections WHERE id=$1 AND (NOT $2 OR status<>'disabled') FOR SHARE",
                connection_id,
                paused,
            )
            if connection is None:
                raise BotProblem("Choose a model connection of this space.")
            model = (requested_model or connection["default_model"] or "").strip()
            if not model or len(model) > 200:
                raise BotProblem("Choose a model for the bot.")

            cap = settings.get("max_bots")
            maximum = self._bot_limit(cap)
            live = await work.connection.fetchval(
                "SELECT count(*) FROM bots WHERE NOT is_chat_host AND status <> 'removed'"
            )
            if live >= maximum:
                raise BotProblem(f"This space may have at most {maximum} bots.")

            parent = None
            if request.parentBotId is not None:
                parent = await work.connection.fetchrow(
                    "SELECT * FROM bots WHERE NOT is_chat_host AND id=$1 AND status <> 'removed' FOR UPDATE",
                    request.parentBotId,
                )
                if parent is None:
                    raise BotProblem("Choose a parent bot of this space.")
                await self._check_tree_room(work.connection, parent, settings)

            handle = await self._free_handle(work.connection, name)
            memory = {"enabled": bool(defaults.get("memory_enabled", False))}
            from drover.bots.defaults import Defaults

            initial = Defaults.from_storage(json.dumps(defaults))
            sandbox_policy = initial.sandboxPolicy
            sandbox = {
                "network": initial.sandboxNetwork,
                "desktop": bool(defaults.get("sandbox_desktop", False)),
            }
            run_limits = {
                key: defaults[key]
                for key in ("max_steps", "max_tokens", "max_delegations")
                if key in defaults
            }
            await work.connection.execute(
                """
                INSERT INTO bots
                    (id, space_id, parent_bot_id, name, handle, description_for_bots,
                     instructions, model_connection_id, model, memory_settings,
                     sandbox_policy, sandbox_settings, status, depth, run_limits,
                     created_by_user_id,voice)
                VALUES
                    ($1,$2,$3,$4,$5,$16,$6,$7,$8,$9::jsonb,$10,$11::jsonb,$17,$12,
                     $13::jsonb,$14,$15::jsonb)
                """,
                identifier,
                access.space_id,
                parent["id"] if parent else None,
                name,
                handle,
                instructions,
                connection_id,
                model,
                json.dumps(memory),
                sandbox_policy,
                json.dumps(sandbox),
                parent["depth"] + 1 if parent else 0,
                json.dumps(run_limits),
                access.user_id,
                json.dumps(defaults["voice"]) if defaults.get("voice") else None,
                description,
                "paused" if paused else "active",
            )
            await self._add_tree(work.connection, access.space_id, identifier, parent)
            await self._grant_defaults(work.connection, access, identifier, parent)
            await self._audit(work.connection, access, "bot.created", identifier)
            created = await work.connection.fetchrow(
                f"SELECT {_BOT_COLUMNS} FROM bots b WHERE b.id=$1 AND NOT b.is_chat_host",  # noqa: S608
                identifier,
            )
            await work.commit()
        if created is None:
            raise RuntimeError("The created bot could not be read.")
        return _summary(created)

    async def set_status(
        self, access: Access, bot_id: UUID, status: Literal["active", "paused"]
    ) -> BotDetail | None:
        async with self._scope(access).begin() as work:
            row = await work.connection.fetchrow(
                """UPDATE bots SET status=$2 WHERE id=$1 AND status <> 'removed'
                   RETURNING *""",
                bot_id,
                status,
            )
            if row is not None:
                await self._audit(
                    work.connection,
                    access,
                    "bot.resumed" if status == "active" else "bot.paused",
                    bot_id,
                )
            await work.commit()
        return await self.detail(access, bot_id) if row is not None else None

    async def duplicate(self, access: Access, bot_id: UUID) -> BotDetail | None:
        async with self._scope(access).begin() as work:
            await self._lock_tree(work.connection, access.space_id)
            source = await work.connection.fetchrow(
                "SELECT * FROM bots WHERE NOT is_chat_host AND id=$1 AND status <> 'removed' FOR UPDATE",
                bot_id,
            )
            if source is None:
                await work.commit()
                return None
            await self._require_bot_room(work.connection, access.space_id)
            identifier = uuid7()
            name = f"{source['name'][:195]} copy"
            handle = await self._free_handle(work.connection, name)
            await work.connection.execute(
                """
                INSERT INTO bots
                    (id, space_id, parent_bot_id, name, handle, handle_chosen, avatar,
                     description_for_bots, instructions, model_connection_id, model,
                     model_settings, memory_settings, sandbox_policy, sandbox_settings,
                     status, depth, build_limits, run_limits, created_by_user_id,
                     accepts_bot_requests, suggest_rules, initiative_allowed, voice,
                     ignores_space_instructions, approval_level)
                SELECT $2, space_id, NULL, $3, $4, false,
                       avatar - 'simli_face_id' - 'talking_avatar_id',
                       description_for_bots, instructions, model_connection_id, model,
                       model_settings, memory_settings, sandbox_policy, sandbox_settings,
                       status, 0, build_limits, run_limits, $5,
                       accepts_bot_requests, suggest_rules, initiative_allowed, voice,
                       ignores_space_instructions, approval_level
                  FROM bots WHERE NOT is_chat_host AND id=$1
                """,
                bot_id,
                identifier,
                name,
                handle,
                access.user_id,
            )
            await self._add_tree(work.connection, access.space_id, identifier, None)
            await work.connection.execute(
                """
                INSERT INTO tool_grants
                    (space_id, bot_id, tool_id, effect, review_state, granted_by_user_id)
                SELECT g.space_id, $2, g.tool_id,
                       CASE WHEN e.effect='ask' AND g.effect='allow' THEN 'ask' ELSE g.effect END,
                       g.review_state, $3
                  FROM tool_grants g
                  JOIN effective_grants($1) e ON e.tool_id=g.tool_id
                 WHERE g.bot_id=$1
                """,
                bot_id,
                identifier,
                access.user_id,
            )
            await work.connection.execute(
                """INSERT INTO bot_skills(space_id, bot_id, skill_id)
                   SELECT space_id, $2, skill_id FROM bot_skills WHERE bot_id=$1""",
                bot_id,
                identifier,
            )
            await self._audit(work.connection, access, "bot.duplicated", identifier)
            await work.commit()
        return await self.detail(access, identifier)

    async def move(
        self, access: Access, bot_id: UUID, new_parent_id: UUID | None
    ) -> BotDetail | None:
        if not await self._move(access, bot_id, new_parent_id):
            return None
        return await self.detail(access, bot_id)

    async def _move(self, access: Access, bot_id: UUID, new_parent_id: UUID | None) -> bool:
        """Whether the space has the bot, which is then beneath the asked parent."""
        async with self._scope(access).begin() as work:
            settings = _json(
                await work.connection.fetchval(
                    "SELECT settings::text FROM spaces WHERE id=$1", access.space_id
                )
            )
            await self._lock_tree(work.connection, access.space_id)
            bot = await work.connection.fetchrow(
                "SELECT * FROM bots WHERE NOT is_chat_host AND id=$1 AND status <> 'removed' FOR UPDATE",
                bot_id,
            )
            if bot is None:
                await work.commit()
                return False
            if bot["parent_bot_id"] == new_parent_id:
                await work.commit()
                return True
            parent = None
            if new_parent_id is not None:
                if new_parent_id == bot_id or await work.connection.fetchval(
                    """SELECT EXISTS(SELECT 1 FROM bot_ancestors
                                        WHERE ancestor_bot_id=$1 AND descendant_bot_id=$2
                                          AND distance>0)""",
                    bot_id,
                    new_parent_id,
                ):
                    raise BotProblem(f"{bot['name']} cannot go beneath itself or a bot beneath it.")
                parent = await work.connection.fetchrow(
                    "SELECT * FROM bots WHERE NOT is_chat_host AND id=$1 AND status <> 'removed' FOR UPDATE",
                    new_parent_id,
                )
                if parent is None:
                    raise BotProblem("Choose a parent bot of this space.")
                await self._check_tree_room(work.connection, parent, settings)
                relative_depth = await work.connection.fetchval(
                    """SELECT coalesce(max(b.depth),$2)-$2 FROM bots b
                          JOIN bot_ancestors a ON a.descendant_bot_id=b.id
                         WHERE a.ancestor_bot_id=$1""",
                    bot_id,
                    bot["depth"],
                )
                depth_cap = settings.get("max_bot_depth")
                if isinstance(depth_cap, int) and parent["depth"] + 1 + relative_depth > depth_cap:
                    raise BotProblem(f"This space allows bots at most {depth_cap} levels deep.")
                parent_build = _json(parent["build_limits"])
                beneath = parent_build.get("max_depth_below")
                if isinstance(beneath, int) and relative_depth + 1 > beneath:
                    raise BotProblem(
                        f"{parent['name']} allows bots at most {beneath} levels beneath it."
                    )
            effective_before = {
                row["tool_id"]: row["effect"]
                for row in await work.connection.fetch(
                    "SELECT tool_id, effect FROM effective_grants($1)", bot_id
                )
            }
            branch = await work.connection.fetch(
                """SELECT descendant_bot_id, distance FROM bot_ancestors
                     WHERE ancestor_bot_id=$1""",
                bot_id,
            )
            branch_ids = [row["descendant_bot_id"] for row in branch]
            await work.connection.execute(
                """DELETE FROM bot_ancestors
                     WHERE descendant_bot_id=ANY($1::uuid[])
                       AND NOT (ancestor_bot_id=ANY($1::uuid[]))""",
                branch_ids,
            )
            if parent is not None:
                await work.connection.executemany(
                    """INSERT INTO bot_ancestors
                           (space_id, ancestor_bot_id, descendant_bot_id, distance)
                       SELECT space_id, ancestor_bot_id, $2, distance+$3
                         FROM bot_ancestors WHERE descendant_bot_id=$1""",
                    [
                        (parent["id"], row["descendant_bot_id"], row["distance"] + 1)
                        for row in branch
                    ],
                )
            new_depth = parent["depth"] + 1 if parent is not None else 0
            shift = new_depth - bot["depth"]
            await work.connection.execute(
                "UPDATE bots SET depth=depth+$2 WHERE id=ANY($1::uuid[])", branch_ids, shift
            )
            await work.connection.execute(
                "UPDATE bots SET parent_bot_id=$2 WHERE id=$1", bot_id, new_parent_id
            )
            await self._constrain_grants(work.connection, bot_id, effective_before)
            await self._audit(work.connection, access, "bot.moved", bot_id)
            await work.commit()
        return True

    async def remove(
        self, access: Access, bot_id: UUID, beneath: Literal["remove", "keep"] | None
    ) -> bool:
        async with self._scope(access).begin() as work:
            await self._lock_tree(work.connection, access.space_id)
            bot = await work.connection.fetchrow(
                "SELECT * FROM bots WHERE NOT is_chat_host AND id=$1 AND status <> 'removed' FOR UPDATE",
                bot_id,
            )
            if bot is None:
                await work.commit()
                return False
            children = await work.connection.fetch(
                """SELECT * FROM bots WHERE NOT is_chat_host AND parent_bot_id=$1 AND status <> 'removed'
                     ORDER BY name, id FOR UPDATE""",
                bot_id,
            )
            if children and beneath is None:
                noun = "bot" if len(children) == 1 else "bots"
                raise BotProblem(
                    f"{bot['name']} has {len(children)} {noun} directly beneath it. "
                    "Choose whether they are removed with it or kept and moved up."
                )
            if beneath == "remove":
                descendants = await work.connection.fetch(
                    """SELECT descendant_bot_id FROM bot_ancestors
                         WHERE ancestor_bot_id=$1 AND distance>0""",
                    bot_id,
                )
                removed = [bot_id, *[row["descendant_bot_id"] for row in descendants]]
                await work.connection.execute(
                    "UPDATE bots SET status='removed' WHERE id=ANY($1::uuid[])", removed
                )
                await work.connection.execute(
                    """DELETE FROM bot_sandbox_shares
                         WHERE bot_id=ANY($1::uuid[]) OR shared_with_bot_id=ANY($1::uuid[])""",
                    removed,
                )
            else:
                ceilings = {
                    row["tool_id"]: row["effect"]
                    for row in await work.connection.fetch(
                        "SELECT tool_id, effect FROM effective_grants($1)", bot_id
                    )
                }
                for child in children:
                    branch = await work.connection.fetch(
                        """SELECT descendant_bot_id FROM bot_ancestors
                             WHERE ancestor_bot_id=$1""",
                        child["id"],
                    )
                    branch_ids = [row["descendant_bot_id"] for row in branch]
                    await self._constrain_grants(work.connection, child["id"], ceilings)
                    await work.connection.execute(
                        """DELETE FROM bot_ancestors
                             WHERE ancestor_bot_id=$1 AND descendant_bot_id=ANY($2::uuid[])""",
                        bot_id,
                        branch_ids,
                    )
                    await work.connection.execute(
                        """UPDATE bot_ancestors SET distance=distance-1
                             WHERE descendant_bot_id=ANY($1::uuid[])
                               AND ancestor_bot_id IN (
                                   SELECT ancestor_bot_id FROM bot_ancestors
                                    WHERE descendant_bot_id=$2 AND distance>0)""",
                        branch_ids,
                        bot_id,
                    )
                    await work.connection.execute(
                        "UPDATE bots SET depth=depth-1 WHERE id=ANY($1::uuid[])", branch_ids
                    )
                    await work.connection.execute(
                        "UPDATE bots SET parent_bot_id=$2 WHERE id=$1",
                        child["id"],
                        bot["parent_bot_id"],
                    )
                await work.connection.execute(
                    "UPDATE bots SET status='removed' WHERE id=$1", bot_id
                )
                await work.connection.execute(
                    "DELETE FROM bot_sandbox_shares WHERE bot_id=$1 OR shared_with_bot_id=$1",
                    bot_id,
                )
            await retire_live_for_owners(
                work, removed if beneath == "remove" else [bot_id], self.policy
            )
            await self._audit(work.connection, access, "bot.removed", bot_id)
            await work.commit()
        return True

    async def update(
        self, access: Access, bot_id: UUID, request: UpdateBotRequest
    ) -> BotDetail | None:
        async with self._scope(access).begin() as work:
            await self._lock_tree(work.connection, access.space_id)
            row = await work.connection.fetchrow(
                "SELECT * FROM bots WHERE NOT is_chat_host AND id=$1 AND status <> 'removed' FOR UPDATE",
                bot_id,
            )
            if row is None:
                await work.commit()
                return None
            name = (request.name if request.name is not None else row["name"]).strip()
            description = (
                request.descriptionForBots
                if request.descriptionForBots is not None
                else row["description_for_bots"]
            )
            instructions = (
                request.instructions if request.instructions is not None else row["instructions"]
            )
            self._validate_text(name, description, instructions)
            handle = request.handle if request.handle is not None else row["handle"]
            if not _HANDLE.fullmatch(handle):
                raise BotProblem(
                    "A handle is up to 100 lower-case letters, digits, and hyphens, and starts and ends with a letter or digit."
                )
            if handle != row["handle"] and await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM bots WHERE NOT is_chat_host AND handle=$1 AND id<>$2)",
                handle,
                bot_id,
            ):
                raise BotProblem(
                    f"Another bot already uses the handle {handle}. Choose a different one."
                )
            connection_id = request.modelConnectionId or row["model_connection_id"]
            if not await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM model_connections WHERE id=$1)", connection_id
            ):
                raise BotProblem("Choose a model connection of this space.")
            model = (request.model if request.model is not None else row["model"]).strip()
            if not model or len(model) > 200:
                raise BotProblem("Choose a model for the bot.")
            policy = request.sandboxPolicy or row["sandbox_policy"]
            if policy not in {"none", "private", "subtree", "named"}:
                raise BotProblem("Choose how the sandbox is shared.")
            if policy == "named" and row["sandbox_policy"] != "named":
                await self._refuse_listed(work.connection, bot_id)
            approval = request.approvalLevel
            if approval is not None and approval not in {
                "space",
                "writes",
                "risky",
                "never",
                "ask_before_writes",
                "ask_before_risky",
                "never_ask",
            }:
                raise BotProblem("Choose space, writes, risky, or never for approval.")
            if approval is None:
                stored_approval = row["approval_level"]
            else:
                stored_approval = {
                    "space": None,
                    "writes": "ask_before_writes",
                    "risky": "ask_before_risky",
                    "never": "never_ask",
                }.get(approval, approval)
                if stored_approval is not None:
                    await bot_limit(work, bot_id, self.policy, requested=stored_approval)
            avatar = _api_json(row["avatar"], {})
            previous = avatar.get("fileId")
            if request.avatar is not None:
                picture = request.avatar.fileId
                if len((request.avatar.emoji or "").encode("utf-16-le")) > 32:
                    raise BotProblem("Keep the avatar symbol to 16 characters.")
                if picture and not await work.connection.fetchval(
                    """SELECT true FROM files WHERE id=$1 AND bot_id IS NOT NULL
                    AND content_type IN ('image/png','image/jpeg','image/webp') AND width=height AND width>0 FOR SHARE""",
                    picture,
                ):
                    raise BotProblem("The avatar picture must be a square PNG, JPEG, or WebP file.")
                avatar.update(emoji=request.avatar.emoji, fileId=str(picture) if picture else None)
                # Older editors never send character. Only an explicit null restores the default.
                if "character" in request.avatar.model_fields_set:
                    if request.avatar.character is None:
                        avatar.pop("character", None)
                    else:
                        avatar["character"] = request.avatar.character.model_dump()
            if request.simliFaceId is not None:
                face = request.simliFaceId.strip().lower()
                if face:
                    try:
                        identifier = UUID(face)
                    except ValueError:
                        raise BotProblem(
                            "Paste the face ID from Simli, or leave it empty."
                        ) from None
                    if not identifier.int or str(identifier) != face:
                        raise BotProblem("Paste the face ID from Simli, or leave it empty.")
                    avatar["talkingAvatarId"] = None
                avatar["simliFaceId"] = face or None
            if request.talkingAvatarId is not None:
                talking = request.talkingAvatarId.strip()
                if not re.fullmatch(r"[a-zA-Z0-9_-]{0,100}", talking):
                    raise BotProblem("Enter a Talking Avatar ID, such as ava4, or leave it empty.")
                avatar["talkingAvatarId"] = talking or None
                if talking:
                    avatar["simliFaceId"] = None
            model_settings = (
                request.modelSettings.model_dump(mode="json")
                if request.modelSettings is not None
                else _json(row["model_settings"])
            )
            if request.modelSettings is not None:
                if "imageReader" not in request.modelSettings.model_fields_set:
                    previous_reader = _api_json(row["model_settings"], {}).get("imageReader")
                    if previous_reader is not None:
                        model_settings["imageReader"] = previous_reader
                elif reader := request.modelSettings.imageReader:
                    reader_model = reader.model.strip()
                    kind = await work.connection.fetchval(
                        """SELECT c.kind FROM model_connections c
                           JOIN model_catalog m ON m.model_connection_id=c.id
                           WHERE c.id=$1 AND m.model=$2 AND c.status='ready' AND m.state='available'
                             AND coalesce((m.operator_capabilities->>'vision')::boolean,
                                          (m.capabilities->>'vision')::boolean,false)""",
                        reader.connectionId,
                        reader_model,
                    )
                    if not kind or not self.policy.offers(kind):
                        raise BotProblem(
                            "Choose an available image reader with vision in this space."
                        )
                    model_settings["imageReader"] = {
                        "connectionId": str(reader.connectionId),
                        "model": reader_model,
                    }
                validated = await validate_fallbacks(
                    work, request.modelSettings.fallbacks or [], (connection_id, model)
                )
                model_settings["fallbacks"] = [item.model_dump(mode="json") for item in validated]
            memory_settings = _json(row["memory_settings"])
            if request.memorySettings is not None:
                _check_skill_review(request.memorySettings)
                kept = memory_settings.get("use_memory_service", True)
                memory_settings = request.memorySettings.model_dump(mode="json")
                if "useMemoryService" not in request.memorySettings.model_fields_set:
                    # A client that does not know the switch leaves it as it was.
                    memory_settings["useMemoryService"] = kept
                for name in (
                    "maxSearchResults",
                    "maxSearchCharacters",
                    "skillReviewMinutes",
                    "skillReviewTurns",
                ):
                    if name not in request.memorySettings.model_fields_set:
                        memory_settings[name] = _json(row["memory_settings"]).get(_snake(name))
            sandbox_settings = (
                request.sandboxSettings.model_dump(mode="json")
                if request.sandboxSettings is not None
                else _json(row["sandbox_settings"])
            )
            if (
                request.sandboxSettings is not None
                and "screenReader" not in request.sandboxSettings.model_fields_set
            ):
                previous_sandbox = _api_json(row["sandbox_settings"], {})
                sandbox_settings["screenReader"] = previous_sandbox.get("screenReader")
            build_limits = (
                request.buildLimits.model_dump(mode="json")
                if request.buildLimits is not None
                else _json(row["build_limits"])
            )
            run_limits = (
                request.runLimits.model_dump(mode="json")
                if request.runLimits is not None
                else _json(row["run_limits"])
            )
            from drover.bots.defaults import Defaults
            from drover.limits import Limits
            from drover.policy import UNLIMITED

            configuration = await work.connection.fetchrow(
                "SELECT settings, settings->'bot_defaults' FROM spaces WHERE id=$1", access.space_id
            )
            if not configuration:
                raise BotProblem("Space not found.", 404)
            settings, raw_defaults = configuration
            if request.runLimits and request.runLimits.maxJudgedChecks is not None:
                maximum = Limits.resolve(self.policy, settings).judged
                if not 0 <= request.runLimits.maxJudgedChecks <= maximum:
                    raise BotProblem(
                        "The limit on rule checks is a whole number of 0 or more."
                        if maximum == UNLIMITED
                        else f"The limit on rule checks is a whole number from 0 to {maximum}, the most this space allows."
                    )
            defaults = Defaults.from_storage(raw_defaults)
            if (
                memory_settings.get("enabled")
                and not defaults.memoryChangeable
                and not defaults.memoryEnabled
            ):
                raise BotProblem("The space has disabled bot memory.")
            network = str(sandbox_settings.get("network", "off"))
            desktop = bool(sandbox_settings.get("desktop"))
            if network not in {"off", "allowlist", "open"}:
                raise BotProblem("Choose a valid sandbox network.")
            if policy != "none":
                if defaults.sandbox(policy, network, desktop) != (policy, network, desktop):
                    raise BotProblem("The sandbox exceeds the space defaults.")
                if (network == "open" and not self.policy.enabled("AllowOpenSandboxNetwork")) or (
                    desktop and not self.policy.enabled("AllowDesktopSandboxes")
                ):
                    raise BotProblem("This server does not allow those sandbox settings.")
            if request.sandboxSettings is not None:
                idle = request.sandboxSettings.idleTimeoutMinutes
                maximum_idle = self.policy.limit("MaxSandboxIdleMinutes")
                if idle is not None and not 1 <= idle <= maximum_idle:
                    raise BotProblem(f"Choose an idle time from 1 to {maximum_idle} minutes.")
                refused = refused_size(
                    sandbox_settings,
                    self.sandbox.capabilities if self.sandbox else None,
                    self.policy,
                )
                if refused:
                    raise BotProblem(refused)
            voice = row["voice"]
            if "voice" in request.model_fields_set:
                voice = None
                if request.voice and (request.voice.speak or request.voice.live):
                    for slot in (request.voice.speak, request.voice.live):
                        if slot and (
                            not slot.model.strip()
                            or len(slot.model) > 200
                            or not await work.connection.fetchval(
                                "SELECT true FROM model_connections WHERE id=$1", slot.connectionId
                            )
                        ):
                            raise BotProblem("Choose a voice model connection of this space.")
                    voice = _stored(request.voice.model_dump(mode="json"))
            await work.connection.execute(
                """
                UPDATE bots SET name=$2, handle=$3, handle_chosen=$4, avatar=$5::jsonb,
                    description_for_bots=$6, instructions=$7, model_connection_id=$8,
                    model=$9, model_settings=$10::jsonb, memory_settings=$11::jsonb,
                    sandbox_policy=$12, sandbox_settings=$13::jsonb,
                    build_limits=$14::jsonb, run_limits=$15::jsonb,
                    accepts_bot_requests=coalesce($16, accepts_bot_requests),
                    suggest_rules=coalesce($17, suggest_rules),
                    initiative_allowed=coalesce($18, initiative_allowed),
                    ignores_space_instructions=coalesce($19, ignores_space_instructions),
                    approval_level=$20,voice=$21::jsonb
                WHERE id=$1
                """,
                bot_id,
                name,
                handle,
                row["handle_chosen"]
                if request.handleFollowsName is True
                else row["handle_chosen"] or handle != row["handle"],
                _stored(avatar),
                description,
                instructions,
                connection_id,
                model,
                _stored(model_settings),
                _stored(memory_settings),
                policy,
                _stored(sandbox_settings),
                _stored(build_limits),
                _stored(run_limits),
                request.acceptsBotRequests,
                request.suggestRules,
                request.initiativeAllowed,
                request.ignoresSpaceInstructions,
                stored_approval,
                voice,
            )
            was_named = row["sandbox_policy"] == "named"
            if policy == "named" and (request.sandboxSharedWith is not None or not was_named):
                await self._replace_shares(
                    work.connection, access.space_id, bot_id, request.sandboxSharedWith or []
                )
            elif policy != "named" and was_named:
                await work.connection.execute(
                    "DELETE FROM bot_sandbox_shares WHERE bot_id=$1", bot_id
                )
            released = None
            if previous and previous != avatar.get("fileId"):
                await work.connection.fetchval(
                    "SELECT id FROM files WHERE id=$1 FOR UPDATE", UUID(str(previous))
                )
                released = await work.connection.fetchrow(
                    """DELETE FROM files WHERE id=$1 AND bot_id IS NOT NULL AND
                    NOT EXISTS(SELECT FROM bots WHERE avatar->>'file_id'=$2 OR avatar->>'sheet_file_id'=$2)
                    RETURNING size,storage_key""",
                    UUID(str(previous)),
                    str(previous),
                )
                if released:
                    await work.connection.execute(
                        "UPDATE spaces SET stored_file_bytes=stored_file_bytes-$2 WHERE id=$1",
                        access.space_id,
                        released["size"],
                    )
            await self._audit(work.connection, access, "bot.updated", bot_id)
            await work.commit()
        if released:
            store = FileStore(self._pool, self.files or FileSettings.from_environment())
            await store.delete(access.space_id, released["storage_key"])
        return await self.detail(access, bot_id)

    async def list_tools(self, access: Access, bot_id: UUID) -> list[BotToolEntry] | None:
        async with self._scope(access).begin() as work:
            bot = await work.connection.fetchrow(
                "SELECT id, parent_bot_id FROM bots WHERE NOT is_chat_host AND id=$1 AND status <> 'removed'",
                bot_id,
            )
            if bot is None:
                await work.commit()
                return None
            settings = await work.connection.fetchval(
                "SELECT settings FROM spaces WHERE id=sys.current_space()"
            )
            from drover.projects import boards_allowed

            await sync_builtins_if_changed(
                work,
                access.space_id,
                boards=bool(settings and boards_allowed(self.policy, settings)),
            )
            if self.sandbox:
                await ensure_sandbox_tools(work, access.space_id, self.sandbox, self.policy)
            await ensure_search_tool(work, access.space_id, web_search_configured())
            tools = await self._tool_rows(work.connection, bot_id, bot["parent_bot_id"])
            await work.commit()
        return [self._tool(row) for row in tools]

    async def set_grants(
        self, access: Access, bot_id: UUID, changes: list[ToolGrantChange]
    ) -> list[BotToolEntry] | None:
        async with self._scope(access).begin() as work:
            bot = await work.connection.fetchrow(
                "SELECT * FROM bots WHERE NOT is_chat_host AND id=$1 AND status <> 'removed' FOR UPDATE",
                bot_id,
            )
            if bot is None:
                await work.commit()
                return None
            identifiers = [change.toolId for change in changes]
            rows = await work.connection.fetch(
                """SELECT t.* FROM tools t
                     LEFT JOIN tool_connections c ON c.id=t.tool_connection_id
                    WHERE t.id=ANY($1::uuid[]) AND c.status IS DISTINCT FROM 'disabled'
                    ORDER BY t.id FOR UPDATE OF t""",
                identifiers,
            )
            by_id = {row["id"]: row for row in rows}
            if len(by_id) != len(set(identifiers)):
                await work.commit()
                return None
            ceilings: dict[UUID, str] = {}
            if bot["parent_bot_id"] is not None:
                ceilings = {
                    row["tool_id"]: row["effect"]
                    for row in await work.connection.fetch(
                        "SELECT tool_id, effect FROM effective_grants($1)",
                        bot["parent_bot_id"],
                    )
                }
                parent_name = await work.connection.fetchval(
                    "SELECT name FROM bots WHERE NOT is_chat_host AND id=$1", bot["parent_bot_id"]
                )
                for change in changes:
                    tool = by_id[change.toolId]
                    if tool["tool_connection_id"] is not None or change.grant in {None, "off"}:
                        continue
                    ceiling = ceilings.get(change.toolId)
                    if ceiling is None or ceiling == "deny":
                        raise BotProblem(
                            f"{parent_name} does not have this tool. Give it to {parent_name} first.",
                            409,
                        )
                    if change.grant == "allow" and ceiling == "ask":
                        raise BotProblem(
                            f"{parent_name} has this tool set to ask. Raise it on {parent_name} first.",
                            409,
                        )
            for change in changes:
                tool = by_id[change.toolId]
                if change.grant in {None, "off"}:
                    await work.connection.execute(
                        "DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id=$2",
                        bot_id,
                        change.toolId,
                    )
                else:
                    needs_review = tool[
                        "reviewed_definition"
                    ] is not None or await work.connection.fetchval(
                        """SELECT EXISTS(SELECT 1 FROM tool_grants
                                            WHERE tool_id=$1 AND review_state='needs_review')""",
                        change.toolId,
                    )
                    await work.connection.execute(
                        """
                        INSERT INTO tool_grants
                            (space_id, bot_id, tool_id, effect, review_state,
                             granted_by_user_id, is_direct)
                        VALUES ($1,$2,$3,$4,$5,$6,$7)
                        ON CONFLICT (space_id, bot_id, tool_id) DO UPDATE
                        SET effect=excluded.effect, granted_by_user_id=excluded.granted_by_user_id,
                            granted_by_bot_id=NULL, is_direct=excluded.is_direct
                        """,
                        access.space_id,
                        bot_id,
                        change.toolId,
                        change.grant,
                        "needs_review" if needs_review else "current",
                        access.user_id,
                        bot["parent_bot_id"] is not None and tool["tool_connection_id"] is not None,
                    )
                await self._audit(work.connection, access, "grant.changed", bot_id)
            views = await self._tool_rows(
                work.connection, bot_id, bot["parent_bot_id"], only=identifiers
            )
            if len(views) != len(set(identifiers)):
                return None
            await work.commit()
        indexed = {row["id"]: self._tool(row) for row in views}
        return [indexed[identifier] for identifier in identifiers]

    @staticmethod
    async def _lock_tree(connection: DbConnection, space_id: UUID) -> None:
        await connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, $2))",
            str(space_id),
            _TREE_LOCK_SEED,
        )

    def _bot_limit(self, cap: object) -> int:
        server = self.policy.limit("MaxBotsPerSpace")
        return min(cap, server) if type(cap) is int and cap > 0 else server

    async def _require_bot_room(self, connection: DbConnection, space_id: UUID) -> None:
        settings = _json(
            await connection.fetchval("SELECT settings::text FROM spaces WHERE id=$1", space_id)
        )
        cap = settings.get("max_bots")
        maximum = self._bot_limit(cap)
        live = await connection.fetchval(
            "SELECT count(*) FROM bots WHERE NOT is_chat_host AND status <> 'removed'"
        )
        if live >= maximum:
            raise BotProblem(
                f"This space allows at most {maximum} bots, and already has {live}. "
                "Remove a bot to make room for another."
            )

    @staticmethod
    async def _constrain_grants(
        connection: DbConnection, bot_id: UUID, ceilings: dict[UUID, str]
    ) -> None:
        grants = await connection.fetch(
            "SELECT tool_id, effect FROM tool_grants WHERE bot_id=$1 AND NOT is_direct",
            bot_id,
        )
        for grant in grants:
            ceiling = ceilings.get(grant["tool_id"])
            if ceiling is None or ceiling == "deny":
                await connection.execute(
                    "DELETE FROM tool_grants WHERE bot_id=$1 AND tool_id=$2",
                    bot_id,
                    grant["tool_id"],
                )
            elif _EFFECT_RANK[grant["effect"]] > _EFFECT_RANK[ceiling]:
                await connection.execute(
                    "UPDATE tool_grants SET effect=$3 WHERE bot_id=$1 AND tool_id=$2",
                    bot_id,
                    grant["tool_id"],
                    ceiling,
                )

    @staticmethod
    def _validate_text(name: str, description: str, instructions: str) -> None:
        if not name or len(name) > 200:
            raise BotProblem("Give the bot a name of up to 200 characters.")
        if len(description) > 2000:
            raise BotProblem("Keep what this bot is for under 2000 characters.")
        if len(instructions) > 32000:
            raise BotProblem("Keep the instructions under 32000 characters.")

    @staticmethod
    async def _free_handle(connection: DbConnection, name: str) -> str:
        stem = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")[:92].rstrip("-")
        stem = stem or "bot"
        handle, suffix = stem, 2
        while await connection.fetchval(
            "SELECT EXISTS(SELECT 1 FROM bots WHERE NOT is_chat_host AND handle=$1)", handle
        ):
            handle, suffix = f"{stem}-{suffix}", suffix + 1
        return handle

    @staticmethod
    async def _check_tree_room(
        connection: DbConnection, parent: asyncpg.Record, settings: dict[str, object]
    ) -> None:
        depth_cap = settings.get("max_bot_depth")
        if isinstance(depth_cap, int) and parent["depth"] + 1 > depth_cap:
            raise BotProblem(f"This space allows bots at most {depth_cap} levels deep.")
        child_cap = settings.get("max_children_per_bot")
        build = _json(parent["build_limits"])
        own_cap = build.get("max_children")
        caps = [cap for cap in (child_cap, own_cap) if isinstance(cap, int)]
        if caps:
            count = await connection.fetchval(
                "SELECT count(*) FROM bots WHERE NOT is_chat_host AND parent_bot_id=$1 AND status <> 'removed'",
                parent["id"],
            )
            if count >= min(caps):
                raise BotProblem(
                    f"{parent['name']} may have at most {min(caps)} bots directly beneath it."
                )

    @staticmethod
    async def _add_tree(
        connection: DbConnection,
        space_id: UUID,
        bot_id: UUID,
        parent: asyncpg.Record | None,
    ) -> None:
        await connection.execute("INSERT INTO bot_ancestors VALUES ($1,$2,$2,0)", space_id, bot_id)
        if parent is not None:
            await connection.execute(
                """INSERT INTO bot_ancestors(space_id, ancestor_bot_id, descendant_bot_id, distance)
                   SELECT space_id, ancestor_bot_id, $1, distance+1 FROM bot_ancestors
                    WHERE descendant_bot_id=$2""",
                bot_id,
                parent["id"],
            )

    @staticmethod
    async def _grant_defaults(
        connection: DbConnection,
        access: Access,
        bot_id: UUID,
        parent: asyncpg.Record | None,
    ) -> None:
        metadata = {item.name: item for item in builtins()}
        rows = await connection.fetch("SELECT id, name FROM tools WHERE source_kind='builtin'")
        ceilings = (
            {
                row["tool_id"]: row["effect"]
                for row in await connection.fetch(
                    "SELECT tool_id, effect FROM effective_grants($1)", parent["id"]
                )
            }
            if parent is not None
            else None
        )
        values: list[tuple[object, ...]] = []
        for row in rows:
            item = metadata.get(row["name"])
            wanted = (
                "allow" if item and item.defaultAllow else "ask" if item and item.topAsk else None
            )
            if wanted is None:
                continue
            if ceilings is not None:
                ceiling = ceilings.get(row["id"])
                if ceiling is None or ceiling == "deny":
                    continue
                wanted = min((wanted, ceiling), key=lambda effect: _EFFECT_RANK[effect])
            values.append((access.space_id, bot_id, row["id"], wanted, "current", access.user_id))
        if values:
            await connection.executemany(
                """INSERT INTO tool_grants
                       (space_id, bot_id, tool_id, effect, review_state, granted_by_user_id)
                   VALUES ($1,$2,$3,$4,$5,$6)""",
                values,
            )

    @staticmethod
    async def _refuse_listed(connection: DbConnection, bot_id: UUID) -> None:
        """A bot works in one sandbox: one that uses another bot's cannot share its own."""
        owner = await connection.fetchval(
            """SELECT o.name FROM bot_sandbox_shares s JOIN bots o ON o.id=s.bot_id
                WHERE s.shared_with_bot_id=$1 AND o.sandbox_policy='named'
                  AND o.status <> 'removed' ORDER BY o.id LIMIT 1""",
            bot_id,
        )
        if owner is not None:
            raise BotProblem(
                f"This bot uses {owner}'s sandbox. Take it off {owner}'s list before it shares its own."
            )

    @staticmethod
    async def _replace_shares(
        connection: DbConnection, space_id: UUID, bot_id: UUID, shared: list[UUID]
    ) -> None:
        unique: list[UUID] = sorted(set(shared))
        if bot_id in unique:
            raise BotProblem("A bot cannot share a sandbox with itself.")
        found = await connection.fetchval(
            "SELECT count(*) FROM bots WHERE NOT is_chat_host AND id=ANY($1::uuid[]) AND status <> 'removed'",
            unique,
        )
        if found != len(unique):
            raise BotProblem("Choose bots of this space for sandbox sharing.")
        taken = await connection.fetchrow(
            """SELECT b.name, o.name AS owner FROM bots b
                 LEFT JOIN LATERAL (
                   SELECT o.name FROM bot_sandbox_shares s JOIN bots o ON o.id=s.bot_id
                    WHERE s.shared_with_bot_id=b.id AND s.bot_id<>$2
                      AND o.sandbox_policy='named' AND o.status <> 'removed'
                    ORDER BY o.id LIMIT 1) o ON true
                WHERE b.id=ANY($1::uuid[]) AND (b.sandbox_policy='named' OR o.name IS NOT NULL)
                ORDER BY b.name, b.id LIMIT 1""",
            unique,
            bot_id,
        )
        if taken is not None:
            raise BotProblem(
                f"{taken['name']} chooses which bots share its own sandbox. "
                "Change its sandbox policy before it uses this one."
                if taken["owner"] is None
                else f"{taken['name']} already uses {taken['owner']}'s sandbox. "
                f"Take it off {taken['owner']}'s list first."
            )
        await connection.execute("DELETE FROM bot_sandbox_shares WHERE bot_id=$1", bot_id)
        await connection.executemany(
            "INSERT INTO bot_sandbox_shares VALUES ($1,$2,$3)",
            [(space_id, bot_id, identifier) for identifier in unique],
        )

    async def _tool_rows(
        self,
        connection: DbConnection,
        bot_id: UUID,
        parent_id: UUID | None,
        *,
        only: list[UUID] | None = None,
    ) -> list[_ViewRecord]:
        parent_name = None
        ceilings: dict[UUID, str] = {}
        if parent_id is not None:
            parent_name = await connection.fetchval(
                "SELECT name FROM bots WHERE NOT is_chat_host AND id=$1", parent_id
            )
            ceilings = {
                row["tool_id"]: row["effect"]
                for row in await connection.fetch(
                    "SELECT tool_id, effect FROM effective_grants($1)", parent_id
                )
            }
        rows = await connection.fetch(
            """
            SELECT t.*, t.id, t.reviewed_definition::text AS reviewed_text,
                   g.effect AS own_effect, g.review_state,
                   c.name AS connection_name
              FROM tools t
              LEFT JOIN tool_grants g ON g.tool_id=t.id AND g.bot_id=$1
              LEFT JOIN tool_connections c ON c.id=t.tool_connection_id
             WHERE ($2::uuid[] IS NULL OR t.id=ANY($2::uuid[]))
               AND c.status IS DISTINCT FROM 'disabled'
               AND NOT (t.source_kind='builtin' AND t.name='local.pilot')
               AND (t.source_kind<>'builtin' OR t.name NOT LIKE 'board.%' OR
                    ($3 AND EXISTS (SELECT FROM spaces s
                        WHERE s.id=sys.current_space()
                        AND coalesce(s.settings->'allow_project_boards','true'::jsonb)='true'::jsonb)))
             ORDER BY t.source_kind, t.name, t.id
            """,
            bot_id,
            only,
            self.policy.enabled("AllowProjectBoards"),
        )
        result: list[_ViewRecord] = []
        for row in rows:
            ceiling = (
                "allow"
                if parent_id is None or row["tool_connection_id"] is not None
                else ceilings.get(row["id"], "off")
            )
            result.append(_ViewRecord(row, ceiling=ceiling, parent_name=parent_name))
        return result

    def _tool(self, row: _ViewRecord) -> BotToolEntry:
        metadata = {item.name: item for item in builtins(boards=True)}
        metadata.update({t.name: t for t in sandbox_tools(self.sandbox, self.policy)})
        metadata.update({t.name: t for t in search_tools(web_search_configured())})
        reviewed = accepted_definition(row["reviewed_text"])
        snapshot = None
        if reviewed:
            schema = reviewed.get("inputSchema")
            hint = reviewed.get("serverHint")
            title = reviewed.get("title")
            snapshot = ToolDefinitionSnapshot(
                title=title if isinstance(title, str) else None,
                description=str(reviewed.get("description", "")),
                inputSchema=schema if isinstance(schema, str) else "",
                serverHint=hint if isinstance(hint, str) else None,
            )
        own = row["own_effect"]
        return BotToolEntry(
            toolId=row["id"],
            name=row["name"],
            title=row["title"] or row["name"],
            description=row["description"],
            source="builtin" if row["source_kind"] == "builtin" else "connection",
            connectionId=row["tool_connection_id"],
            connectionName=row["connection_name"],
            sensitivity=row["sensitivity"],
            grant=own if own in {"ask", "allow"} else "off",
            ceiling=row["ceiling"],
            ceilingBotName=(row["parent_name"] if row["tool_connection_id"] is None else None),
            state=row["state"],
            alwaysAsks=bool(metadata.get(row["name"]) and metadata[row["name"]].alwaysAsks),
            needsReview=row["review_state"] == "needs_review",
            definitionHash=row["definition_hash"],
            reviewed=snapshot,
        )

    @staticmethod
    async def _audit(
        connection: DbConnection, access: Access, action: str, target_id: UUID
    ) -> None:
        await connection.execute(
            """INSERT INTO audit_log
                   (id, space_id, actor_kind, actor_id, action, target_kind, target_id)
               VALUES ($1,$2,'user',$3,$4,'bot',$5)""",
            uuid7(),
            access.space_id,
            access.user_id,
            action,
            target_id,
        )


class _ViewRecord(dict[str, Any]):
    def __init__(self, row: asyncpg.Record, *, ceiling: str, parent_name: str | None) -> None:
        super().__init__(row)
        self["ceiling"] = ceiling
        self["parent_name"] = parent_name
