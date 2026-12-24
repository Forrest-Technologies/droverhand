"""Importing a skill: every source, the review before anything is kept, and the limits."""

import io
import json
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import Any

import asyncpg
import httpx
import pytest
from skill_host import SkillHost, skill_host
from skill_packages import COMMIT, DOCUMENT, FILES, tarred, zipped
from skill_samples import Studio, studio

from drover.data import DatabasePool
from drover.policy import Policy
from drover.providers import transport

LOCAL = {"AllowPrivateAddresses": "true"}
ONE = {"SKILL.md": DOCUMENT.encode()}
FOLDER = "https://github.com/acme/skills/tree/main/export"


@dataclass
class Import:
    studio: Studio
    host: SkillHost
    files: Path

    async def post(self, path: str, **asked: Any) -> httpx.Response:
        return await self.studio.owner.post(f"{self.studio.path}/skills/{path}", **asked)

    async def review(self, link: str, **more: Any) -> dict[str, Any]:
        reply = await self.post("import/review", json={"link": link, **more})
        assert reply.status_code == 200, reply.text
        found: dict[str, Any] = reply.json()
        return found

    async def refused(self, link: str, **more: Any) -> str:
        reply = await self.post("import/review", json={"link": link, **more})
        assert reply.status_code == 400, reply.text
        return str(reply.json()["title"])

    async def take(self, link: str, **more: Any) -> dict[str, Any]:
        reviewed = (await self.review(link, **more))["reviewed"]
        reply = await self.post("import", json={"link": link, "reviewed": reviewed, **more})
        assert reply.status_code == 200, reply.text
        [skill] = reply.json()["skills"]
        return dict(skill)

    async def take_file(self, content: bytes, name: str) -> dict[str, Any]:
        asked = {"params": {"name": name}, "content": content}
        review = await self.post("import-file/review", **asked)
        assert review.status_code == 200, review.text
        asked["params"] = {"name": name, "reviewed": review.json()["reviewed"]}
        reply = await self.post("import-file", **asked)
        assert reply.status_code == 200, reply.text
        [skill] = reply.json()["skills"]
        return dict(skill)

    def stored(self) -> list[Path]:
        return [path for path in self.files.rglob("*") if path.is_file()]


@asynccontextmanager
async def _imports(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    **rules: str,
) -> AsyncIterator[Import]:
    files = tmp_path / "files"
    monkeypatch.setenv("Files__Root", str(files))
    policy = Policy.resolve("self_hosted", LOCAL | rules)
    async with (
        skill_host(monkeypatch, tmp_path / "host") as host,
        studio(database, app_pool, policy) as s,
    ):
        yield Import(s, host, files)


def _repository(files: dict[str, bytes], folder: str = "export/") -> bytes:
    inside = {folder + path: content for path, content in files.items()}
    return zipped({"README.md": b"Read me", **inside}, top="skills-main/", commit=COMMIT)


async def test_every_source_stores_the_same_hash(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async with _imports(database, app_pool, monkeypatch, tmp_path) as i:
        archive = "github.com/acme/skills/archive/main.zip"
        i.host.pages["skills.example/export/SKILL.md"] = ONE["SKILL.md"]
        hashes: dict[int, set[str]] = {}
        for files in (ONE, FILES):
            i.host.pages |= {
                archive: "https://codeload.github.com/acme/skills/zip/main",
                "codeload.github.com/acme/skills/zip/main": _repository(files),
                "gitlab.com/acme/deep/skills/-/archive/v1/skills.zip": _repository(files),
                "skills.example/export.zip": zipped(files, top="export-report/"),
                "skills.example/export.tar.gz": tarred(files),
            }
            for link in (
                FOLDER,
                "https://github.com/acme/skills/blob/main/export/SKILL.md",
                "https://gitlab.com/acme/deep/skills/-/tree/v1/export",
                "https://skills.example/export.zip",
                "https://skills.example/export.tar.gz",
                *(["https://skills.example/export/SKILL.md"] if files is ONE else []),
            ):
                skill = await i.take(link)
                assert [f["path"] for f in skill["files"]] == sorted(set(files) - {"SKILL.md"})
                assert skill["document"] == DOCUMENT and not skill["trusted"]
                assert skill["origin"]["cameFrom"] == link.removeprefix("https://")
                row = await database.fetchrow("SELECT * FROM skills")
                assert row is not None
                hashes.setdefault(len(files), set()).add(row["content_hash"])
                assert row["origin_commit"] == (None if "example" in link else COMMIT)
                assert (row["source"], row["trust"]) == ("import", "untrusted")
                # One archive for the skill there is now, counted against the space.
                stored = await database.fetch("SELECT id,size FROM files")
                assert len(stored) == (len(files) > 1)
                counted = await database.fetchval(
                    "SELECT sum(stored_file_bytes)::bigint FROM spaces"
                )
                assert counted == sum(file["size"] for file in stored)
            packed = zipped(files) if files is FILES else ONE["SKILL.md"]
            skill = await i.take_file(packed, "folder/mine.zip")
            assert skill["origin"]["cameFrom"] == "mine.zip"
            hashes[len(files)].add(await database.fetchval("SELECT content_hash FROM skills"))
        assert [len(found) for found in hashes.values()] == [1, 1]
        log = await database.fetch("SELECT data::text FROM audit_log WHERE action='skill.imported'")
        assert len(log) == 13
        first = json.loads(log[0][0])
        assert (first["source"], first["commit"]) == (
            "github.com/acme/skills/tree/main/export",
            COMMIT,
        )
        assert first["content_hash"] in hashes[1]


async def test_nothing_is_stored_before_the_review_is_confirmed(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async with _imports(database, app_pool, monkeypatch, tmp_path) as i:
        document = DOCUMENT.replace(
            "---\n\n",
            "license: MIT\ncompatibility: Needs python\nallowed-tools: Bash(git:*) Read\n"
            "metadata:\n  requires: REPORT_KEY\n---\n\nHid\u200bden. ",
        )
        files = FILES | {"SKILL.md": document.encode(), "references/a.md": b"More"}
        i.host.pages["github.com/acme/skills/archive/main.zip"] = _repository(files)

        review = await i.review(FOLDER)

        assert (review["commit"], review["found"]) == (COMMIT, [])
        [skill] = review["skills"]
        assert skill["document"] == document.replace("\u200b", "[U+200B]")
        assert skill["hiddenCharacters"] == 1
        assert skill["files"] == [
            {"path": "assets/logo.bin", "size": 2, "text": None},
            {"path": "references/a.md", "size": 4, "text": "More"},
            {"path": "scripts/export.py", "size": 41, "text": FILES["scripts/export.py"].decode()},
        ]
        assert (skill["license"], skill["compatibility"]) == ("MIT", "Needs python")
        assert (skill["asksFor"], skill["needs"]) == (["Bash(git:*)", "Read"], ["REPORT_KEY"])
        assert skill["replaces"] is None
        for table in ("skills", "files", "audit_log"):
            assert await database.fetchval(f"SELECT count(*) FROM {table}") == 0  # noqa: S608
        assert i.stored() == []

        confirm = {"link": FOLDER, "reviewed": review["reviewed"]}
        for path, body in (("import/review", {"link": FOLDER}), ("import", confirm)):
            url = f"{i.studio.path}/skills/{path}"
            assert (await i.studio.member.post(url, json=body)).status_code == 403
        for path in ("import-file/review", "import-file"):
            url = f"{i.studio.path}/skills/{path}?reviewed=x"
            assert (await i.studio.member.post(url, content=b"x")).status_code == 403
        assert await database.fetchval("SELECT count(*) FROM skills") == 0

        kept = await i.post("import", json=confirm)
        assert kept.json()["review"] is None
        [saved] = kept.json()["skills"]
        assert await database.fetchval("SELECT document FROM skills") == document
        assert saved["missingKeys"] == ["REPORT_KEY"]
        assert len(i.stored()) == 1


async def test_a_source_changed_after_review_is_reviewed_again(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async with _imports(database, app_pool, monkeypatch, tmp_path) as i:
        archive = "github.com/acme/skills/archive/main.zip"
        i.host.pages[archive] = _repository(FILES)
        first = await i.review(FOLDER)
        # Only a file beside the SKILL.md differs.
        changed = {**FILES, "scripts/export.py": b"print('other')", "extra.txt": b"x"}
        i.host.pages[archive] = _repository(changed)

        reply = await i.post("import", json={"link": FOLDER, "reviewed": first["reviewed"]})

        assert reply.json()["skills"] == []
        again = reply.json()["review"]
        assert again["skills"][0]["contentHash"] != first["skills"][0]["contentHash"]
        assert await database.fetchval("SELECT count(*) FROM skills") == 0 and i.stored() == []
        reply = await i.post("import", json={"link": FOLDER, "reviewed": again["reviewed"]})
        assert len(reply.json()["skills"]) == 1

        # The same source again shows what is different before it replaces anything.
        i.host.pages[archive] = _repository(FILES | {"SKILL.md": DOCUMENT.encode() + b"More.\n"})
        third = await i.review(FOLDER)
        replaces = third["skills"][0]["replaces"]
        assert replaces["document"] == DOCUMENT
        assert replaces["changes"] == [
            {"path": "SKILL.md", "change": "changed"},
            {"path": "extra.txt", "change": "removed"},
            {"path": "scripts/export.py", "change": "changed"},
        ]
        # An edit in the library after the review is not written over unseen.
        skill = replaces["id"]
        body = {"name": "export-report", "description": "Mine", "steps": "Mine too."}
        edited = await i.studio.owner.put(f"{i.studio.path}/skills/{skill}", json=body)
        assert edited.status_code == 200 and not edited.json()["trusted"]
        assert [f["path"] for f in edited.json()["files"]] == sorted(set(changed) - {"SKILL.md"})
        reply = await i.post("import", json={"link": FOLDER, "reviewed": third["reviewed"]})
        assert reply.json()["skills"] == []
        assert "Mine too." in await database.fetchval("SELECT document FROM skills")


async def test_private_addresses_and_redirects_follow_the_server_rule(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    refused = "This server does not allow requests to private addresses."
    link = "https://skills.example/export/SKILL.md"
    async with _imports(
        database, app_pool, monkeypatch, tmp_path, AllowPrivateAddresses="false"
    ) as i:
        i.host.pages["skills.example/export/SKILL.md"] = ONE["SKILL.md"]
        for address in (link, "https://127.0.0.1/SKILL.md", "https://[::1]/SKILL.md"):
            assert await i.refused(address) == refused
        assert i.host.asked == []


async def test_every_redirect_is_checked_again(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    refused = "This server does not allow requests to private addresses."
    link = "https://skills.example/export/SKILL.md"
    async with _imports(
        database, app_pool, monkeypatch, tmp_path, AllowPrivateAddresses="false"
    ) as i:
        # The local server stands in for a public one, and only 10.0.0.0/8 counts as private.
        monkeypatch.setattr(transport, "is_refused_address", lambda a: str(a).startswith("10."))
        i.host.pages["skills.example/export/SKILL.md"] = "https://10.0.0.7/SKILL.md"
        assert await i.refused(link) == refused
        i.host.pages["skills.example/export/SKILL.md"] = "http://skills.example/SKILL.md"
        assert "does not use https" in await i.refused(link)
        i.host.pages["skills.example/export/SKILL.md"] = "/export/SKILL.md"
        assert "redirects too many times" in await i.refused(link)
        i.host.pages["skills.example/export/SKILL.md"] = "/moved"
        i.host.pages["skills.example/moved"] = ONE["SKILL.md"]
        assert (await i.review(link))["skills"][0]["name"] == "export-report"


async def test_each_limit_refuses_while_unpacking(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    rules = {"MaxSkillImportBytes": "2000", "MaxSkillFiles": "3"}
    async with _imports(database, app_pool, monkeypatch, tmp_path, **rules) as i:
        big = "https://skills.example/big.zip"
        i.host.pages["skills.example/big.zip"] = zipped(FILES | {"assets/logo.bin": bytes(9000)})
        assert await i.refused(big) == (
            "This skill is larger once unpacked than this server lets a skill import be "
            "(2,000 bytes)."
        )
        i.host.pages["skills.example/big.zip"] = b"---" + bytes(2000)
        assert (await i.refused(big)).startswith("This is larger than this server lets")
        i.host.pages["skills.example/big.zip"] = zipped(FILES | {"a": b"", "b": b""})
        assert await i.refused(big) == (
            "This skill has 5 files. This server lets a skill have at most 3."
        )
        reply = await i.post("import-file/review?name=a.zip", content=bytes(2001))
        assert reply.status_code == 400
        assert reply.json()["title"].startswith("This file is larger than")
        assert await database.fetchval("SELECT count(*) FROM skills") == 0 and i.stored() == []


async def test_an_upload_may_be_as_large_as_the_servers_limit(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async with _imports(database, app_pool, monkeypatch, tmp_path) as i:
        picture = Random(1).randbytes(3 << 20)  # noqa: S311 - bytes that do not compress.
        skill = await i.take_file(zipped(FILES | {"assets/map.bin": picture}), "export.zip")
        assert {"path": "assets/map.bin", "size": 3 << 20} in skill["files"]


async def test_a_file_that_is_no_skill_is_refused_with_a_sentence(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async with _imports(database, app_pool, monkeypatch, tmp_path) as i:
        page = "skills.example/page"
        for content, sentence in (
            (b"<html>", "No SKILL.md found at this address."),
            (zipped({"README.md": b"x"}), "No SKILL.md found at this address."),
            (404, "Nothing public was found at this address."),
            (500, "This address answered with an error (500)."),
            (
                b"---\nname: Export Report\ndescription: x\n---\n\nGo.\n",
                "The name in this SKILL.md cannot be used. Give the skill a name of up to 64 lower"
                + "case letters, numbers and single hyphens, such as export-report.",
            ),
            (
                b"---\nname: export-report\n---\n\nGo.\n",
                "The description in this SKILL.md cannot be used. Say when to use this skill.",
            ),
        ):
            i.host.pages[page] = content
            assert await i.refused(f"https://{page}") == sentence
        for link, sentence in (
            ("http://skills.example/page", "Use a link that starts with https://."),
            ("https://me:pw@skills.example/page", "Use a link without a user name or password"),
            ("https://skills.example/acme/skills.git", "This host offers no archive"),
        ):
            assert (await i.refused(link)).startswith(sentence)
        i.host.pages["github.com/acme/skills/archive/main.zip"] = b"<html>"
        assert (await i.refused(FOLDER)).startswith("This host offers no archive")


async def test_a_repository_with_several_skills_offers_each_one(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async with _imports(database, app_pool, monkeypatch, tmp_path) as i:
        other = DOCUMENT.replace("export-report", "send-report")
        i.host.pages["github.com/acme/skills/archive/HEAD.zip"] = zipped(
            {
                **{f"a/{path}": content for path, content in FILES.items()},
                "b/SKILL.md": other.encode(),
                "c/SKILL.md": b"No frontmatter",
            },
            top="skills-main/",
            commit=COMMIT,
        )
        link = "https://github.com/acme/skills"
        review = await i.review(link)
        assert review["skills"] == []
        assert [(f["folder"], f["name"], f["problem"] is None) for f in review["found"]] == [
            ("a", "export-report", True),
            ("b", "send-report", True),
            ("c", None, False),
        ]
        reply = await i.post("import", json={"link": link, "reviewed": review["reviewed"]})
        assert (reply.status_code, reply.json()["title"]) == (400, "Choose the skills to import.")

        both = {"folders": ["a", "b"]}
        review = await i.review(link, **both)
        assert [skill["folder"] for skill in review["skills"]] == ["a", "b"]
        reply = await i.post("import", json={"link": link, "reviewed": review["reviewed"], **both})
        assert [skill["name"] for skill in reply.json()["skills"]] == [
            "export-report",
            "send-report",
        ]
        assert await i.refused(link, folders=["d"]) == "No SKILL.md found at this address."


async def test_the_whole_folder_is_downloaded_and_its_bytes_leave_with_the_skill(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async with _imports(database, app_pool, monkeypatch, tmp_path) as i:
        skill = await i.take_file(zipped(FILES), "a.zip")
        one = f"{i.studio.path}/skills/{skill['id']}"
        body = {"name": "new-name", "description": "Mine", "steps": "Mine."}
        assert (await i.studio.owner.put(one, json=body)).status_code == 200

        packed = await i.studio.member.get(one + "/download")

        with zipfile.ZipFile(io.BytesIO(packed.content)) as folder:
            inside = {name: folder.read(name) for name in folder.namelist()}
        assert inside.pop("new-name/SKILL.md").endswith(b"\n\nMine.\n")
        assert inside == {
            f"new-name/{path}": content for path, content in FILES.items() if path != "SKILL.md"
        }
        assert await database.fetchval("SELECT sum(stored_file_bytes)::bigint FROM spaces") > 0
        assert (await i.studio.owner.delete(one)).status_code == 204
        assert await database.fetchval("SELECT sum(stored_file_bytes)::bigint FROM spaces") == 0
        assert await database.fetchval("SELECT count(*) FROM files") == 0
        # The upload cleanup removes the bytes of each of these from the disk.
        assert await database.fetchval("SELECT count(*) FROM pending_upload_deletions") == 1


async def test_a_full_space_keeps_nothing(
    database: asyncpg.Connection,
    app_pool: DatabasePool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async with _imports(database, app_pool, monkeypatch, tmp_path, MaxSpaceFileMegabytes="1") as i:
        await database.execute("UPDATE spaces SET stored_file_bytes=(1<<20)-10")
        review = await i.post("import-file/review?name=a.zip", content=zipped(FILES))
        params = {"name": "a.zip", "reviewed": review.json()["reviewed"]}
        reply = await i.post("import-file", params=params, content=zipped(FILES))
        assert reply.status_code == 400
        assert reply.json()["title"] == (
            "This space keeps at most 1 MB of files, and the files of export-report would take "
            "it past that."
        )
        assert await database.fetchval("SELECT count(*) FROM skills") == 0 and i.stored() == []
        # A skill of one SKILL.md takes no file room.
        assert (await i.take_file(ONE["SKILL.md"], "SKILL.md"))["name"] == "export-report"
