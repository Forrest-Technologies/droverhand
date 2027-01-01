"""A member's plan through the personal and installed-app routes."""

from __future__ import annotations

from typing import Any

import asyncpg
from embedding_space import add_member
from test_knowledge_routes_postgres import _site

from drover.data import DatabasePool


async def test_a_members_plan_is_private_and_returns_when_they_rejoin(
    database: asyncpg.Connection[Any], app_pool: DatabasePool
) -> None:
    async with _site(database, app_pool) as site:
        space = f"/api/spaces/{site.space}"
        personal = f"{space}/me/plan"
        installed = f"{space}/bots/{site.bot}/plan"
        body = {"list": "loops", "text": "Confirm the shipment"}
        made = await site.member.post(installed, json=body)
        assert made.status_code == 201, made.text
        entry = made.json()
        assert (await site.member.get(personal)).json() == [entry]

        await database.execute(
            "DELETE FROM memberships WHERE space_id=$1 AND user_id=$2", site.space, site.member_id
        )
        for path in (personal, installed):
            assert (await site.member.get(path)).status_code == 404
            assert (await site.member.post(path, json=body)).status_code == 404
            assert (await site.owner.get(path)).json() == []
            assert (await site.owner.delete(f"{path}/{entry['id']}")).status_code == 404

        done = f"{personal}/{entry['id']}/done"
        assert (await site.member.post(done)).status_code == 404
        await add_member(database, site.space, site.member_id)
        for path in (personal, installed):
            assert (await site.member.get(path)).json() == [entry]
            assert (await site.owner.get(path)).json() == []
        assert (await site.member.post(done)).status_code == 204
        assert (await site.member.get(installed)).json() == []
