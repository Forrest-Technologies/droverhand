"""Starter templates: instructions, a skill, and a paused routine. Nothing connects itself."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg

from drover.bots.contracts import (
    CreateBotRequest,
    CreateFromTemplateResult,
    StarterListing,
    StarterPreview,
    StarterRoutine,
    StarterSkill,
)
from drover.bots.service import Access, BotProblem, Bots
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.policy import Policy
from drover.schedules.contracts import BotScheduleBody
from drover.schedules.service import Access as ScheduleAccess
from drover.schedules.service import ScheduleProblem, Schedules
from drover.skills.service import SkillBody, remove, save, switch

_CATALOG = Path(__file__).resolve().parents[1] / "catalog" / "bot-templates.json"
_ID = re.compile(r"^[a-z][a-z0-9-]{1,62}$")


def templates() -> list[dict[str, Any]]:
    loaded = json.loads(_CATALOG.read_text())
    if not isinstance(loaded, list):
        raise TypeError("The starter template catalog is not a list.")
    return [item for item in loaded if isinstance(item, dict) and _complete(item)]


def template_by_id(template_id: str) -> dict[str, Any]:
    if not _ID.fullmatch(template_id):
        raise LookupError("That starter template is not available.")
    for item in templates():
        if item.get("id") == template_id:
            return item
    raise LookupError("That starter template is not available.")


def listing() -> list[StarterListing]:
    return [
        StarterListing(id=str(item["id"]), name=str(item["name"]), purpose=str(item["purpose"]))
        for item in templates()
    ]


def preview(template_id: str) -> StarterPreview:
    item = template_by_id(template_id)
    skill = item["skill"]
    routine = item["routine"]
    return StarterPreview(
        id=str(item["id"]),
        name=str(item["name"]),
        purpose=str(item["purpose"]),
        instructions=str(item["instructions"]),
        skill=StarterSkill(
            name=str(skill["name"]),
            description=str(skill["description"]),
            steps=str(skill["steps"]),
        ),
        routine=StarterRoutine(
            cron=str(routine["cron"]),
            timeZone=str(routine["timeZone"]),
            prompt=str(routine["prompt"]),
            threadMode=str(routine["threadMode"]),
            enabled=False,
        ),
    )


class BotTemplates:
    def __init__(self, pool: DatabasePool, policy: Policy, bots: Bots) -> None:
        self._pool = pool
        self._policy = policy
        self._bots = bots
        self._schedules = Schedules(pool, policy)

    async def create(
        self,
        access: Access,
        template_id: str,
        *,
        name: str,
        model_connection_id: UUID,
        model: str | None,
        time_zone: str | None,
        parent_bot_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> CreateFromTemplateResult:
        item = template_by_id(template_id)
        bot_name = name.strip() or str(item["name"])
        created = await self._bots.create(
            access,
            CreateBotRequest(
                name=bot_name,
                instructions=str(item["instructions"]),
                modelConnectionId=model_connection_id,
                model=model,
                parentBotId=parent_bot_id,
                requestId=request_id,
            ),
        )
        skill_info = item["skill"]
        routine = item["routine"]
        replayed = await self._replay(access, created.id)
        if replayed is not None:
            return replayed
        skill_id: UUID | None = None
        try:
            async with TenantScope(
                self._pool.raw_pool, TenantContext(access.space_id, access.user_id)
            ).begin() as work:
                skill = await save(
                    work,
                    access.space_id,
                    access.user_id,
                    SkillBody(
                        name=await _free_skill_name(work.connection, str(skill_info["name"])),
                        description=str(skill_info["description"]),
                        steps=str(skill_info["steps"]),
                    ),
                    self._policy,
                    None,
                )
                skill_id = skill.id
                await switch(
                    work,
                    access.space_id,
                    access.user_id,
                    created.id,
                    skill.id,
                    self._policy,
                    on=True,
                )
                await work.commit()
            schedule = await self._schedules.create(
                ScheduleAccess(access.space_id, access.user_id, "admin"),
                created.id,
                BotScheduleBody(
                    cron=str(routine["cron"]),
                    timeZone=time_zone or str(routine["timeZone"]),
                    prompt=str(routine["prompt"]),
                    threadMode=str(routine["threadMode"]),
                    enabled=False,
                ),
            )
        except (Problem, BotProblem, ScheduleProblem):
            await self._undo(access, created.id, skill_id)
            raise
        if schedule is None or skill_id is None:
            await self._undo(access, created.id, skill_id)
            raise BotProblem("The paused routine could not be saved.")
        return CreateFromTemplateResult(
            bot=created,
            skillId=skill_id,
            scheduleId=schedule.id,
            scheduleEnabled=schedule.enabled,
        )

    async def _replay(self, access: Access, bot_id: UUID) -> CreateFromTemplateResult | None:
        async with TenantScope(
            self._pool.raw_pool, TenantContext(access.space_id, access.user_id)
        ).begin() as work:
            skill_id = await work.connection.fetchval(
                "SELECT skill_id FROM bot_skills WHERE bot_id=$1 LIMIT 1", bot_id
            )
            schedule = await work.connection.fetchrow(
                "SELECT id, enabled FROM bot_schedules WHERE bot_id=$1 LIMIT 1", bot_id
            )
        if skill_id is None or schedule is None:
            return None
        bot = await self._bots.get(access, bot_id)
        if bot is None:
            return None
        return CreateFromTemplateResult(
            bot=bot,
            skillId=skill_id,
            scheduleId=schedule["id"],
            scheduleEnabled=schedule["enabled"],
        )

    async def _undo(self, access: Access, bot_id: UUID, skill_id: UUID | None) -> None:
        await self._bots.remove(access, bot_id, None)
        if skill_id is None:
            return
        async with TenantScope(
            self._pool.raw_pool, TenantContext(access.space_id, access.user_id)
        ).begin() as work:
            await remove(work, access.space_id, access.user_id, skill_id)
            await work.commit()


def _complete(item: dict[str, Any]) -> bool:
    skill = item.get("skill")
    routine = item.get("routine")
    return (
        isinstance(item.get("id"), str)
        and _ID.fullmatch(str(item["id"])) is not None
        and isinstance(item.get("name"), str)
        and isinstance(item.get("purpose"), str)
        and isinstance(item.get("instructions"), str)
        and isinstance(skill, dict)
        and isinstance(skill.get("name"), str)
        and isinstance(skill.get("description"), str)
        and isinstance(skill.get("steps"), str)
        and isinstance(routine, dict)
        and isinstance(routine.get("cron"), str)
        and isinstance(routine.get("timeZone"), str)
        and isinstance(routine.get("prompt"), str)
        and isinstance(routine.get("threadMode"), str)
    )


async def _free_skill_name(
    connection: asyncpg.Connection[Any] | asyncpg.pool.PoolConnectionProxy[Any], base: str
) -> str:
    root = base[:64] or "starter"
    for index in range(1, 1000):
        name = root if index == 1 else f"{root[: 63 - len(str(index))]}-{index}"
        taken = await connection.fetchval("SELECT true FROM skills WHERE name=$1", name)
        if not taken:
            return name
    raise BotProblem("No free skill name is available.")
