"""Transactional sandbox-secret service; plaintext exists only at the vault boundary."""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from uuid import UUID, uuid4

import asyncpg

from drover.data import DatabasePool, TenantContext, TenantScope, TenantWork
from drover.sandbox_secrets.contracts import (
    ChangeSandboxSecretBinding,
    ChangeSandboxSecretDescription,
    ChangeSandboxSecretScope,
    CreateSandboxSecret,
    RotateSandboxSecret,
)
from drover.sandbox_secrets.rules import (
    CONFIRM_RAW,
    MAX_BOTS,
    binding_problem,
    description_problem,
    name_problem,
    normalize_hosts,
    value_problem,
)
from drover.vault import Vault

_SHARED = UUID(int=0)
_KIND = "sandbox_environment"
_LOCK_SEED = 0x44524F564552000A


class SecretRefusal(ValueError):
    """A safe-to-display refusal that never contains a secret value."""


class SandboxSecrets:
    def __init__(
        self,
        pool: DatabasePool,
        vault: Vault,
        space_id: UUID,
        user_id: UUID,
        *,
        max_secrets: int,
    ) -> None:
        self._pool = pool
        self._vault = vault
        self._space = space_id
        self._user = user_id
        self._max = max_secrets

    def _scope(self) -> TenantScope:
        return TenantScope(self._pool.raw_pool, TenantContext(self._space, self._user))

    async def list(self) -> list[dict[str, object]]:
        async with self._scope().begin() as work:
            rows = await _list_rows(work)
            return [_view(row) for row in rows]

    async def create(self, request: CreateSandboxSecret) -> dict[str, object]:
        name = request.name.strip()
        description = (request.description or "").strip()
        value = request.value.get_secret_value()
        hosts = normalize_hosts(request.hosts)
        bots = list(dict.fromkeys(request.botIds or ()))
        _refuse(name_problem(name))
        _refuse(value_problem(value))
        _refuse(description_problem(description))
        _refuse(_bot_count_problem(bots))
        _refuse(binding_problem(request.mode, hosts, request.scope, request.confirmRawMode))
        async with self._scope().begin() as work:
            await _lock(work)
            await _validate_target(work, request.scope, bots, request.projectId)
            if await work.connection.fetchval("SELECT count(*) FROM sandbox_secrets") >= self._max:
                raise SecretRefusal(
                    f"A space on this server holds at most {self._max} sandbox secrets. Remove one first."
                )
            await _validate_clash(work, None, name, request.scope, bots, request.projectId)
            identifier = uuid4()
            secret_id = await self._vault.store(
                work, self._space, self._user, _KIND, value, private=False
            )
            row = await work.connection.fetchrow(
                """INSERT INTO sandbox_secrets
                (id,space_id,name,description,mode,hosts,allow_in_query,allow_in_body,scope,
                 project_id,secret_id,created_by_user_id)
                VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) RETURNING *""",
                identifier,
                self._space,
                name,
                description,
                request.mode,
                hosts if request.mode == "brokered" else [],
                request.mode == "brokered" and request.allowInQuery,
                request.mode == "brokered" and request.allowInBody,
                request.scope,
                request.projectId if request.scope == "project" else None,
                secret_id,
                self._user,
            )
            await _set_bots(work, identifier, name, bots if request.scope == "bots" else [])
            await _audit(work, self._space, self._user, "created", row, None, bots)
            await work.commit()
        return await self._view(identifier)

    async def rotate(
        self, identifier: UUID, request: RotateSandboxSecret
    ) -> dict[str, object] | None:
        value = request.value.get_secret_value()
        _refuse(value_problem(value))
        async with self._scope().begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM sandbox_secrets WHERE id=$1 FOR UPDATE", identifier
            )
            if row is None:
                return None
            ciphertext = self._vault.seal(self._space, row["secret_id"], _SHARED, _KIND, value)
            changed = await work.connection.fetchrow(
                """UPDATE sandbox_secrets SET rotated_by_user_id=$2,rotated_at=now()
                   WHERE id=$1 RETURNING *""",
                identifier,
                self._user,
            )
            result = await work.connection.execute(
                """UPDATE secrets SET ciphertext=$2 WHERE id=$1 AND kind=$3
                   AND audience_user_id=$4""",
                row["secret_id"],
                ciphertext,
                _KIND,
                _SHARED,
            )
            if result != "UPDATE 1" or changed is None:
                raise RuntimeError("Sandbox secret vault record is unavailable.")
            bots = await _bot_ids(work, identifier)
            await _audit(work, self._space, self._user, "rotated", changed, None, bots)
            await work.commit()
        return await self._view(identifier)

    async def change_scope(
        self, identifier: UUID, request: ChangeSandboxSecretScope
    ) -> dict[str, object] | None:
        bots = list(dict.fromkeys(request.botIds or ()))
        if request.scope not in {"space", "bots", "project"}:
            raise SecretRefusal(
                "Choose who may use the secret: every bot, chosen bots, or a project."
            )
        _refuse(_bot_count_problem(bots))
        async with self._scope().begin() as work:
            await _lock(work)
            old = await work.connection.fetchrow(
                "SELECT * FROM sandbox_secrets WHERE id=$1 FOR UPDATE", identifier
            )
            if old is None:
                return None
            _refuse(binding_problem(old["mode"], list(old["hosts"]), request.scope, True))
            await _validate_target(work, request.scope, bots, request.projectId)
            current = await _bot_ids(work, identifier)
            targets = bots if request.scope == "bots" else []
            if (
                old["mode"] == "raw"
                and not request.confirmRawMode
                and _widens(old["scope"], current, request.scope, targets)
            ):
                raise SecretRefusal(CONFIRM_RAW)
            await _validate_clash(
                work, identifier, old["name"], request.scope, targets, request.projectId
            )
            changed = await work.connection.fetchrow(
                """UPDATE sandbox_secrets SET scope=$2,project_id=$3 WHERE id=$1 RETURNING *""",
                identifier,
                request.scope,
                request.projectId if request.scope == "project" else None,
            )
            if changed is None:
                raise RuntimeError("Sandbox secret disappeared while changing scope.")
            await _set_bots(work, identifier, old["name"], targets)
            await _audit(work, self._space, self._user, "scope_changed", changed, old, targets)
            await work.commit()
        return await self._view(identifier)

    async def change_binding(
        self, identifier: UUID, request: ChangeSandboxSecretBinding
    ) -> dict[str, object] | None:
        hosts = normalize_hosts(request.hosts)
        async with self._scope().begin() as work:
            old = await work.connection.fetchrow(
                "SELECT * FROM sandbox_secrets WHERE id=$1 FOR UPDATE", identifier
            )
            if old is None:
                return None
            confirmed = request.confirmRawMode or old["mode"] == "raw"
            _refuse(binding_problem(request.mode, hosts, old["scope"], confirmed))
            changed = await work.connection.fetchrow(
                """UPDATE sandbox_secrets SET mode=$2,hosts=$3,allow_in_query=$4,
                   allow_in_body=$5 WHERE id=$1 RETURNING *""",
                identifier,
                request.mode,
                hosts if request.mode == "brokered" else [],
                request.mode == "brokered" and request.allowInQuery,
                request.mode == "brokered" and request.allowInBody,
            )
            if changed is None:
                raise RuntimeError("Sandbox secret disappeared while changing binding.")
            bots = await _bot_ids(work, identifier)
            await _audit(work, self._space, self._user, "binding_changed", changed, old, bots)
            await work.commit()
        return await self._view(identifier)

    async def change_description(
        self, identifier: UUID, request: ChangeSandboxSecretDescription
    ) -> dict[str, object] | None:
        description = (request.description or "").strip()
        _refuse(description_problem(description))
        async with self._scope().begin() as work:
            old = await work.connection.fetchrow(
                "SELECT * FROM sandbox_secrets WHERE id=$1 FOR UPDATE", identifier
            )
            if old is None:
                return None
            changed = await work.connection.fetchrow(
                "UPDATE sandbox_secrets SET description=$2 WHERE id=$1 RETURNING *",
                identifier,
                description,
            )
            if changed is None:
                raise RuntimeError("Sandbox secret disappeared while changing description.")
            bots = await _bot_ids(work, identifier)
            await _audit(work, self._space, self._user, "description_changed", changed, old, bots)
            await work.commit()
        return await self._view(identifier)

    async def delete(self, identifier: UUID) -> bool:
        async with self._scope().begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM sandbox_secrets WHERE id=$1 FOR UPDATE", identifier
            )
            if row is None:
                return False
            bots = await _bot_ids(work, identifier)
            await work.connection.execute("DELETE FROM sandbox_secrets WHERE id=$1", identifier)
            removed = await work.connection.execute(
                "DELETE FROM secrets WHERE id=$1 AND kind=$2", row["secret_id"], _KIND
            )
            if removed != "DELETE 1":
                raise RuntimeError("Sandbox secret vault record is unavailable.")
            await _audit(work, self._space, self._user, "deleted", None, row, bots)
            await work.commit()
            return True

    async def history(self, identifier: UUID) -> builtins.list[dict[str, object]] | None:
        async with self._scope().begin() as work:
            if not await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM sandbox_secrets WHERE id=$1)", identifier
            ):
                return None
            rows = await work.connection.fetch(
                """SELECT entry.action,entry.actor_kind,entry.actor_id,entry.created_at,
                   CASE WHEN entry.actor_kind='user' THEN profile.display_name
                        WHEN entry.actor_kind='bot' THEN bot.name END actor_name
                   FROM audit_log entry
                   LEFT JOIN user_profiles profile ON entry.actor_kind='user'
                     AND profile.user_id=entry.actor_id
                   LEFT JOIN bots bot ON entry.actor_kind='bot' AND bot.id=entry.actor_id
                   WHERE entry.target_id=$1 AND entry.target_kind='sandbox_secret'
                   ORDER BY entry.created_at DESC,entry.id DESC""",
                identifier,
            )
            return [
                {
                    "action": row["action"],
                    "actorKind": row["actor_kind"],
                    "actorId": row["actor_id"] or _SHARED,
                    "actorName": row["actor_name"],
                    "at": row["created_at"],
                }
                for row in rows
            ]

    async def names_for_bot(self, bot_id: UUID) -> builtins.list[dict[str, object]] | None:
        async with self._scope().begin() as work:
            if not await work.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM bots WHERE NOT is_chat_host AND id=$1)", bot_id
            ):
                return None
            rows = await work.connection.fetch(
                """SELECT secret.*,project.name project_name,
                   EXISTS(SELECT 1 FROM sandbox_secret_bots link
                          WHERE link.sandbox_secret_id=secret.id AND link.bot_id=$1) for_bot
                   FROM sandbox_secrets secret
                   LEFT JOIN projects project ON project.id=secret.project_id
                   WHERE secret.scope<>'bots' OR EXISTS(
                       SELECT 1 FROM sandbox_secret_bots link
                       WHERE link.sandbox_secret_id=secret.id AND link.bot_id=$1)
                   ORDER BY secret.name,secret.id""",
                bot_id,
            )
            bot_names = {row["name"] for row in rows if row["scope"] == "bots"}
            return [
                {
                    "name": row["name"],
                    "description": row["description"],
                    "mode": row["mode"],
                    "hosts": list(row["hosts"]),
                    "from": "bot" if row["scope"] == "bots" else row["scope"],
                    "projectName": row["project_name"],
                }
                for row in rows
                if row["scope"] != "space" or row["name"] not in bot_names
            ]

    async def _view(self, identifier: UUID) -> dict[str, object]:
        async with self._scope().begin() as work:
            row = await _one_row(work, identifier)
            if row is None:
                raise RuntimeError("Sandbox secret change was not persisted.")
            return _view(row)


def _refuse(problem: str | None) -> None:
    if problem is not None:
        raise SecretRefusal(problem)


def _bot_count_problem(bots: Sequence[UUID]) -> str | None:
    if len(bots) > MAX_BOTS:
        return f"A secret can be given to at most {MAX_BOTS} chosen bots. Give it to every bot instead."
    return None


async def _lock(work: TenantWork) -> None:
    await work.connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text, $1))",
        _LOCK_SEED,
    )


async def _validate_target(
    work: TenantWork, scope: str, bots: list[UUID], project: UUID | None
) -> None:
    if scope == "bots":
        if not bots:
            raise SecretRefusal("Choose at least one bot, or give the secret to every bot.")
        count = await work.connection.fetchval(
            "SELECT count(*) FROM bots WHERE NOT is_chat_host AND id=ANY($1::uuid[])", bots
        )
        if count != len(bots):
            raise SecretRefusal("Choose bots from this space.")
    elif bots:
        raise SecretRefusal("Bots are chosen only for a secret given to chosen bots.")
    if scope == "project":
        if project is None or not await work.connection.fetchval(
            "SELECT EXISTS(SELECT 1 FROM projects WHERE id=$1)", project
        ):
            raise SecretRefusal("Choose a project from this space.")
    elif project is not None:
        raise SecretRefusal("Choose a project only for a project secret.")


async def _validate_clash(
    work: TenantWork,
    identifier: UUID | None,
    name: str,
    scope: str,
    bots: list[UUID],
    project: UUID | None,
) -> None:
    except_id = identifier or _SHARED
    if scope == "bots":
        clash = await work.connection.fetchval(
            """SELECT EXISTS(SELECT 1 FROM sandbox_secret_bots
               WHERE name=$1 AND bot_id=ANY($2::uuid[]) AND sandbox_secret_id<>$3)""",
            name,
            bots,
            except_id,
        )
        if clash:
            raise SecretRefusal(
                f"One of these bots already has a secret called {name}. Replace its value, or choose other bots."
            )
        return
    clash = await work.connection.fetchval(
        """SELECT EXISTS(SELECT 1 FROM sandbox_secrets
           WHERE name=$1 AND scope=$2 AND project_id IS NOT DISTINCT FROM $3
             AND id<>$4)""",
        name,
        scope,
        project if scope == "project" else None,
        except_id,
    )
    if clash:
        target = "for every bot" if scope == "space" else "in this project"
        raise SecretRefusal(
            f"Another secret is already called {name} {target}. Replace its value instead."
        )


async def _set_bots(work: TenantWork, identifier: UUID, name: str, bots: list[UUID]) -> None:
    await work.connection.execute(
        "DELETE FROM sandbox_secret_bots WHERE sandbox_secret_id=$1", identifier
    )
    if bots:
        await work.connection.executemany(
            """INSERT INTO sandbox_secret_bots(space_id,sandbox_secret_id,bot_id,name)
               VALUES(sys.current_space(),$1,$2,$3)""",
            [(identifier, bot, name) for bot in bots],
        )


async def _bot_ids(work: TenantWork, identifier: UUID) -> list[UUID]:
    return list(
        await work.connection.fetchval(
            """SELECT coalesce(array_agg(bot_id ORDER BY bot_id),'{}'::uuid[])
               FROM sandbox_secret_bots WHERE sandbox_secret_id=$1""",
            identifier,
        )
    )


def _widens(old_scope: str, old_bots: list[UUID], new_scope: str, new_bots: list[UUID]) -> bool:
    return old_scope != "space" and (
        new_scope == "space" or old_scope != "bots" or any(bot not in old_bots for bot in new_bots)
    )


def _snapshot(row: asyncpg.Record | None, bots: Sequence[UUID]) -> dict[str, object] | None:
    if row is None:
        return None
    return {
        "name": row["name"],
        "description": row["description"],
        "mode": row["mode"],
        "hosts": ", ".join(row["hosts"]),
        "allowInQuery": row["allow_in_query"],
        "allowInBody": row["allow_in_body"],
        "scope": row["scope"],
        "botIds": ", ".join(map(str, sorted(bots))),
        "projectId": str(row["project_id"]) if row["project_id"] else None,
    }


async def _audit(
    work: TenantWork,
    space: UUID,
    user: UUID,
    action: str,
    new: asyncpg.Record | None,
    old: asyncpg.Record | None,
    bots: Sequence[UUID],
) -> None:
    source = new or old
    if source is None:
        raise RuntimeError("Audit needs a sandbox secret.")
    await work.connection.execute(
        """INSERT INTO audit_log
        (id,space_id,actor_kind,actor_id,action,target_kind,target_id,data)
        VALUES($1,$2,'user',$3,$4,'sandbox_secret',$5,$6)""",
        uuid4(),
        space,
        user,
        f"sandbox_secret.{action}",
        source["id"],
        json.dumps(
            {
                "before": _snapshot(old, bots),
                "after": _snapshot(new, bots),
                "about": {"name": source["name"]},
            }
        ),
    )


_SELECT = """SELECT secret.*,
    coalesce(array_agg(link.bot_id ORDER BY link.bot_id)
      FILTER (WHERE link.bot_id IS NOT NULL),'{}'::uuid[]) bot_ids,
    coalesce(array_agg(bot.name ORDER BY link.bot_id)
      FILTER (WHERE link.bot_id IS NOT NULL),'{}'::text[]) bot_names,
    project.name project_name
  FROM sandbox_secrets secret
  LEFT JOIN sandbox_secret_bots link ON link.sandbox_secret_id=secret.id
  LEFT JOIN bots bot ON bot.id=link.bot_id
  LEFT JOIN projects project ON project.id=secret.project_id"""


async def _list_rows(work: TenantWork) -> list[asyncpg.Record]:
    return list(
        await work.connection.fetch(
            _SELECT + " GROUP BY secret.id,project.name ORDER BY secret.name,secret.id"
        )
    )


async def _one_row(work: TenantWork, identifier: UUID) -> asyncpg.Record | None:
    return await work.connection.fetchrow(
        _SELECT + " WHERE secret.id=$1 GROUP BY secret.id,project.name", identifier
    )


def _view(row: asyncpg.Record) -> dict[str, object]:
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "mode": row["mode"],
        "hosts": list(row["hosts"]),
        "allowInQuery": row["allow_in_query"],
        "allowInBody": row["allow_in_body"],
        "scope": row["scope"],
        "bots": [
            {"id": identifier, "name": name}
            for identifier, name in zip(row["bot_ids"], row["bot_names"], strict=True)
        ],
        "projectId": row["project_id"],
        "projectName": row["project_name"],
        "createdByUserId": row["created_by_user_id"],
        "createdAt": row["created_at"],
        "rotatedAt": row["rotated_at"],
        "lastUsedAt": row["last_used_at"],
    }
