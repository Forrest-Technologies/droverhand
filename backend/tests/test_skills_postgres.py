"""The skill library over HTTP: who may read and change it, its limits, and what is audited."""

import asyncio
import io
import json
import zipfile
from uuid import uuid4

import asyncpg
import pytest
from skill_samples import add_bot, studio

from drover.data import DatabasePool
from drover.policy import Policy
from drover.skills.document import read

BODY = {"name": "export-report", "description": "When the report is asked.", "steps": "1. Do it."}


async def test_a_skill_is_stored_as_one_skill_md(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with studio(database, app_pool) as s:
        empty = (await s.member.get(s.path + "/skills")).json()
        assert empty == {
            "skills": [],
            "maxCharacters": 20000,
            "maxSkills": None,
            "botsMayPropose": False,
            "botsMayProposeAllowed": True,
        }

        made = await s.owner.post(s.path + "/skills", json=BODY)

        assert made.status_code == 201
        skill = made.json()
        assert made.headers["location"] == f"{s.path}/skills/{skill['id']}"
        assert skill["document"] == (
            "---\nname: export-report\ndescription: When the report is asked.\n---\n\n1. Do it.\n"
        )
        row = await database.fetchrow("SELECT * FROM skills")
        assert row is not None
        found = read(row["document"])
        assert (row["name"], row["description"]) == (found.name, found.description)
        assert (row["source"], row["trust"]) == ("person", "trusted")

        # What only the file holds outlives an edit made with the three fields.
        await database.execute(
            "UPDATE skills SET document=replace(document, E'---\\n\\n', E'license: MIT\\n---\\n\\n')"
        )
        changed = await s.owner.put(
            f"{s.path}/skills/{skill['id']}", json=BODY | {"name": "send-report"}
        )
        assert changed.status_code == 200 and "license: MIT" in changed.json()["document"]
        assert await database.fetchval("SELECT name FROM skills") == "send-report"


async def test_member_reads_and_cannot_change(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with studio(database, app_pool) as s:
        skill = await s.skill()
        one = f"{s.path}/skills/{skill['id']}"
        on = f"{s.path}/bots/{s.bot}/skills/{skill['id']}"
        assert (await s.switch(s.bot, skill)).status_code == 204

        [listed] = (await s.member.get(s.path + "/skills")).json()["skills"]
        assert listed["botCount"] == 1
        assert (await s.member.get(one)).json() == (await s.owner.get(one)).json()
        assert (await s.member.get(one)).json()["botIds"] == [str(s.bot)]
        assert (await s.member.get(f"{s.path}/bots/{s.bot}/skills")).json() == {
            "skills": [
                {k: skill[k] for k in ("id", "name", "description")}
                | {"trusted": True, "missingKeys": [], "missingTools": []}
            ],
            "maxSkills": None,
        }
        packed = await s.member.get(one + "/download")
        assert packed.headers["content-type"] == "application/zip"
        assert packed.headers["content-disposition"] == 'attachment; filename="export-report.zip"'
        with zipfile.ZipFile(io.BytesIO(packed.content)) as folder:
            assert folder.read("export-report/SKILL.md").decode() == skill["document"]

        before = await database.fetch("SELECT * FROM skills")
        for method, path, body in (
            ("POST", s.path + "/skills", BODY | {"name": "other"}),
            ("PUT", one, BODY),
            ("DELETE", one, None),
            ("PUT", on, None),
            ("DELETE", on, None),
        ):
            assert (await s.member.request(method, path, json=body)).status_code == 403, method
        assert await database.fetch("SELECT * FROM skills") == before
        assert await database.fetchval("SELECT count(*) FROM bot_skills") == 1


async def test_another_spaces_skill_is_404(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with studio(database, app_pool) as s:
        mine = await s.skill()
        elsewhere, theirs = uuid4(), uuid4()
        await database.execute(
            "INSERT INTO spaces(id,kind,name,slug,settings) VALUES($1,'shared','B',$2,'{}')",
            elsewhere,
            elsewhere.hex,
        )
        await database.execute(
            """INSERT INTO skills(id,space_id,name,description,document,content_hash,source,trust)
               SELECT $1,$2,'secret-skill',description,document,content_hash,source,trust FROM skills""",
            theirs,
            elsewhere,
        )
        their_bot = await add_bot(database, elsewhere, s.user, "Theirs")

        names = [x["name"] for x in (await s.owner.get(s.path + "/skills")).json()["skills"]]
        assert names == ["export-report"]
        for method, path, body in (
            ("GET", f"/skills/{theirs}", None),
            ("GET", f"/skills/{theirs}/download", None),
            ("PUT", f"/skills/{theirs}", BODY | {"name": "taken-over"}),
            ("DELETE", f"/skills/{theirs}", None),
            ("PUT", f"/bots/{s.bot}/skills/{theirs}", None),
            ("DELETE", f"/bots/{s.bot}/skills/{theirs}", None),
            ("GET", f"/bots/{their_bot}/skills", None),
            ("PUT", f"/bots/{their_bot}/skills/{mine['id']}", None),
        ):
            reply = await s.owner.request(method, s.path + path, json=body)
            assert reply.status_code == 404, (method, path)
        assert (await s.owner.get(f"/api/spaces/{elsewhere}/skills")).status_code == 404
        assert await database.fetchval("SELECT count(*) FROM bot_skills") == 0
        # The same name in another space is no obstacle.
        assert (await s.skill("secret-skill"))["name"] == "secret-skill"


async def test_each_limit_refuses_with_a_sentence(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    policy = Policy.resolve(
        "self_hosted",
        {"MaxSkillCharacters": "200", "MaxSkillsPerBot": "3", "MaxSkillsPerSpace": "3"},
    )
    async with studio(database, app_pool, policy) as s:

        async def title(steps: str, name: str = "long") -> str:
            reply = await s.owner.post(
                s.path + "/skills", json=BODY | {"name": name, "steps": steps}
            )
            assert reply.status_code == 400
            return str(reply.json()["title"])

        overhead = len("---\nname: long\ndescription: When the report is asked.\n---\n\n\n")
        assert await title("x" * (201 - overhead)) == (
            "A skill can have up to 200 characters. This one has 201."
        )
        exact = await s.skill("long", description=BODY["description"], steps="x" * (200 - overhead))
        assert len(exact["document"]) == 200
        # A space may lower a limit, and never raise one.
        await database.execute(
            """UPDATE spaces SET settings=settings||'{"max_skills_per_bot":1,
               "max_skills_per_space":2,"max_skill_characters":100000}'"""
        )
        second = await s.skill("second")
        assert await title("x") == (
            "This space allows at most 2 skills, and already has 2. "
            "Remove a skill to make room for another."
        )
        library = (await s.owner.get(s.path + "/skills")).json()
        assert (library["maxCharacters"], library["maxSkills"]) == (200, 2)
        assert (await s.switch(s.bot, exact)).status_code == 204
        refused = await s.switch(s.bot, second)
        assert refused.status_code == 400
        assert refused.json()["title"] == (
            "A bot in this space can have at most 1 skill, and Scout already has 1. "
            "Switch one off first."
        )
        # The one it has may be asked for again.
        assert (await s.switch(s.bot, exact)).status_code == 204
        assert (await s.owner.get(f"{s.path}/bots/{s.bot}/skills")).json()["maxSkills"] == 1


async def test_two_changes_at_once_cannot_pass_a_limit(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    policy = Policy.resolve("self_hosted", {"MaxSkillsPerBot": "1", "MaxSkillsPerSpace": "2"})
    async with studio(database, app_pool, policy) as s:
        made = await asyncio.gather(
            *(s.owner.post(s.path + "/skills", json=BODY | {"name": f"s{i}"}) for i in range(4))
        )
        assert sorted(r.status_code for r in made) == [201, 201, 400, 400]
        skills = [r.json() for r in made if r.status_code == 201]
        on = await asyncio.gather(*(s.switch(s.bot, skill) for skill in skills))
        assert sorted(r.status_code for r in on) == [204, 400]


NAME_RULE = (
    "Give the skill a name of up to 64 lowercase letters, numbers and single hyphens, "
    "such as export-report."
)


@pytest.mark.parametrize(
    ("change", "status", "title"),
    [
        ({"name": "Export Report"}, 400, NAME_RULE),
        ({"description": " "}, 400, "Say when to use this skill."),
        ({"steps": ""}, 400, "Write the steps of this skill."),
        ({"name": "taken"}, 409, "Another skill is already named taken."),
    ],
)
async def test_a_skill_that_cannot_be_saved_says_why(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    change: dict[str, str],
    status: int,
    title: str,
) -> None:
    async with studio(database, app_pool) as s:
        await s.skill("taken")
        skill = await s.skill()
        for reply in (
            await s.owner.post(s.path + "/skills", json=BODY | change),
            await s.owner.put(f"{s.path}/skills/{skill['id']}", json=BODY | change),
        ):
            assert (reply.status_code, reply.json()["title"]) == (status, title)
        assert (await s.owner.get(f"{s.path}/skills/{skill['id']}")).json() == skill


async def test_every_change_is_audited(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with studio(database, app_pool) as s:
        skill = await s.skill()
        one = f"{s.path}/skills/{skill['id']}"
        for _ in range(2):  # Saying the same thing again changes nothing, so it writes nothing.
            assert (await s.switch(s.bot, skill)).status_code == 204
            assert (
                await s.owner.put(
                    one,
                    json={"name": "new-name", "description": skill["description"], "steps": "New."},
                )
            ).status_code == 200
        for _ in range(2):
            assert (await s.switch(s.bot, skill, on=False)).status_code == 204
        assert (await s.owner.delete(one)).status_code == 204
        assert (await s.owner.delete(one)).status_code == 404

        log = [
            (r["action"], r["target_kind"], str(r["target_id"]), json.loads(r["data"]))
            for r in await database.fetch(
                "SELECT *,data::text data FROM audit_log WHERE action LIKE 'skill.%' ORDER BY ctid"
            )
        ]
        assert [entry[:3] for entry in log] == [
            ("skill.created", "skill", skill["id"]),
            ("skill.enabled", "bot", str(s.bot)),
            ("skill.updated", "skill", skill["id"]),
            ("skill.disabled", "bot", str(s.bot)),
            ("skill.removed", "skill", skill["id"]),
        ]
        assert log[1][3]["skill_name"] == "export-report"
        assert set(log[2][3]["changes"]) == {"name", "content_hash"}
        assert log[2][3]["changes"]["name"] == {"before": "export-report", "after": "new-name"}


async def test_removing_a_skill_takes_it_from_every_bot_and_a_copy_keeps_its_skills(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with studio(database, app_pool) as s:
        skill, kept = await s.skill(), await s.skill("kept")
        for one in (skill, kept):
            assert (await s.switch(s.bot, one)).status_code == 204
        copy = await s.owner.post(f"{s.path}/bots/{s.bot}/duplicate")
        assert copy.status_code == 201, copy.text
        path = f"{s.path}/bots/{copy.json()['id']}/skills"
        assert [x["name"] for x in (await s.owner.get(path)).json()["skills"]] == [
            "export-report",
            "kept",
        ]
        assert (await s.owner.delete(f"{s.path}/skills/{skill['id']}")).status_code == 204
        assert [x["name"] for x in (await s.owner.get(path)).json()["skills"]] == ["kept"]
        # A removed bot is not counted, and its skills cannot be read or changed.
        await database.execute("UPDATE bots SET status='removed' WHERE id=$1", s.bot)
        [listed] = (await s.owner.get(s.path + "/skills")).json()["skills"]
        assert listed["botCount"] == 1
        assert (await s.owner.get(f"{s.path}/bots/{s.bot}/skills")).status_code == 404
        assert (await s.switch(s.bot, kept)).status_code == 404
