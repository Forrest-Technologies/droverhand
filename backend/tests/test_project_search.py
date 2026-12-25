"""Projects and project files found by name, beside the messages of a search."""

from contextlib import aclosing
from pathlib import Path
from uuid import UUID

import asyncpg
import pytest
from search_world import START, World

from drover.data import DatabasePool
from drover.ids import uuid7

_NONE = {"projects", "projectFiles", "projectTotal", "projectFileTotal"}


@pytest.fixture
async def world(database: asyncpg.Connection, app_pool: DatabasePool) -> World:
    return await World.create(database, app_pool)


async def test_finds_projects_and_files_by_name_and_treats_wildcards_as_text(world: World) -> None:
    names = ("Budget 100%", "Budget 100 dollars", "snake_case", "snakeXcase", "back\\slash")
    projects = {name: await world.add_project(name) for name in names}
    home = projects["Budget 100%"]
    files = {
        name: await world.add_file(home, name)
        for name in ("Report 100%.txt", "report 1000.txt", "my_notes.md", "myXnotes.md")
    }

    async def found(query: str) -> tuple[set[UUID], set[UUID]]:
        page = await world.find(query)
        assert page["projectTotal"] == len(page["projects"])
        assert page["projectFileTotal"] == len(page["projectFiles"])
        return (
            {hit["projectId"] for hit in page["projects"]},
            {hit["fileId"] for hit in page["projectFiles"]},
        )

    assert await found("100%") == ({home}, {files["Report 100%.txt"]})
    assert await found("e_c") == ({projects["snake_case"]}, set())
    assert await found("my_") == (set(), {files["my_notes.md"]})
    assert await found("k\\s") == ({projects["back\\slash"]}, set())
    assert await found("BUDGET") == ({home, projects["Budget 100 dollars"]}, set())
    assert await found("nowhere") == (set(), set())
    (hit,) = (await world.find("my_"))["projectFiles"]
    at = await world.database.fetchval("SELECT created_at FROM files WHERE id=$1", hit["fileId"])
    assert hit == {
        "fileId": files["my_notes.md"],
        "projectId": home,
        "projectName": "Budget 100%",
        "fileName": "my_notes.md",
        "sizeBytes": 12,
        "uploadedAt": at,
    }


async def test_pages_to_the_end_without_repeating_or_skipping(world: World) -> None:
    # Pairs of one name, so a page can break between two rows only their ids tell apart.
    projects = [await world.add_project(f"Plan {place // 2:03d}") for place in range(120)]
    home = await world.add_project("Files")
    files = [await world.add_file(home, f"plan-{place // 2:03d}.txt") for place in range(65)]
    first = await world.find("plan")
    assert (first["projectTotal"], first["projectFileTotal"]) == (120, 65)
    assert (len(first["projects"]), len(first["projectFiles"])) == (10, 10)
    for section, key, known, everything in (
        ("projects", "projects", "projectId", projects),
        ("project-files", "projectFiles", "fileId", files),
    ):
        found = [hit[known] for hit in first[key]]
        while page := (await world.find("plan", more=section, skip=len(found)))[key]:
            assert len(page) <= 50
            found += [hit[known] for hit in page]
        # Within one name the ids decide, and ids made in one millisecond are in no order.
        assert found == sorted(everything, key=lambda made: (everything.index(made) // 2, made))
        past = await world.find("plan", more=section, skip=1000)
        total = "projectTotal" if key == "projects" else "projectFileTotal"
        assert (past[key], past[total]) == ([], len(everything))


async def test_never_returns_another_spaces_projects_or_files(world: World) -> None:
    space = await world.add_space(uuid7())
    stranger = await world.add_person(space)
    theirs = await world.add_project("Secret plan", space)
    await world.add_file(theirs, "secret-plan.txt", space)
    mine = await world.find("secret")
    assert (mine["projects"], mine["projectTotal"]) == ([], 0)
    assert (mine["projectFiles"], mine["projectFileTotal"]) == ([], 0)
    for section in ("projects", "project-files"):
        page = await world.find("secret", more=section, projectId=str(theirs))
        assert not page.get("projects") and not page.get("projectFiles")
    there = await world.find("secret", person=stranger, space=space)
    assert (there["projectTotal"], there["projectFileTotal"]) == (1, 1)


async def test_a_project_filter_keeps_both_sections_to_that_project(world: World) -> None:
    one, two = await world.add_project("Plan one"), await world.add_project("Plan two")
    kept = await world.add_file(one, "plan.txt")
    await world.add_file(two, "plan.txt")
    page = await world.find("plan", projectId=str(one))
    assert [hit["projectId"] for hit in page["projects"]] == [one]
    assert [hit["fileId"] for hit in page["projectFiles"]] == [kept]
    assert (page["projectTotal"], page["projectFileTotal"]) == (1, 1)


async def test_returns_project_and_file_hits_on_the_first_page_only(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, world = await World.signed_in(database, app_pool, tmp_path)
    path = f"/api/spaces/{world.space}/threads/search"
    await world.add_file(await world.add_project("Lantern"), "lantern.txt")
    thread = await world.add_thread()
    for _ in range(31):
        await world.say(thread, "A lantern")
    async with aclosing(client):
        for indexed in (True, False):
            if not indexed:
                await world.use_window()
            first = (await client.post(path, json={"query": "lantern"})).json()
            assert first["indexed"] is indexed
            assert (first["projectTotal"], first["projectFileTotal"]) == (1, 1)
            assert first["projects"][0]["name"] == "Lantern" and len(first["hits"]) == 30
            hit = first["hits"][-1]
            older = first["older"] or {key: hit[key] for key in ("sentAt", "messageId")}
            later = await client.post(path, json={"query": "lantern", "before": older})
            assert later.status_code == 200 and not _NONE & later.json().keys()


async def test_more_returns_one_section_and_no_messages(
    database: asyncpg.Connection, app_pool: DatabasePool, tmp_path: Path
) -> None:
    client, world = await World.signed_in(database, app_pool, tmp_path)
    path = f"/api/spaces/{world.space}/threads/search"
    await world.add_file(await world.add_project("Lantern"), "lantern.txt")
    await world.say(await world.add_thread(), "A lantern")
    async with aclosing(client):
        for section, shown, hidden in (
            ("projects", "projects", "projectFiles"),
            ("project-files", "projectFiles", "projects"),
        ):
            body = {"query": "lantern", "more": section, "skip": 0}
            page = (await client.post(path, json=body)).json()
            assert (page["hits"], page["older"], page["window"]) == ([], None, 0)
            assert len(page[shown]) == 1 and hidden not in page
        wrong = await client.post(path, json={"query": "lantern", "more": "messages"})
        assert wrong.status_code == 400


async def test_mine_only_returns_no_project_hits(world: World) -> None:
    thread = await world.add_thread()
    await world.add_file(await world.add_project("Lantern"), "lantern.txt")
    await world.say(thread, "A lantern")
    for only_messages in (
        {"mineOnly": True},
        {"botIds": [str(world.bot)]},
        {"threadId": str(thread)},
        {"since": START},
        {"until": START.replace(year=2030)},
        {"from": "Person"},
    ):
        page = await world.find("lantern", **only_messages)
        assert len(page["hits"]) == 1 and not _NONE & page.keys(), only_messages
        assert "conversationFiles" in page
