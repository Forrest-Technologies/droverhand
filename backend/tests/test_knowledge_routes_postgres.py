"""The knowledge routes: who may use them, and what goes out in an export and comes in with one."""

import io
import json
import posixpath
import re
import secrets
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet
from embedding_space import add_bot, add_connection, add_member, add_space

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem
from drover.knowledge import exchange, markdown
from drover.knowledge.pages import Author, editing
from drover.policy import DEFAULT, Policy
from drover.vault import Vault


@dataclass
class Site:
    database: asyncpg.Connection
    pool: DatabasePool
    # An owner, a member, and a person who is not in the space.
    owner: httpx.AsyncClient
    member: httpx.AsyncClient
    stranger: httpx.AsyncClient
    owner_id: UUID
    member_id: UUID
    space: UUID
    bot: UUID

    @property
    def at(self) -> str:
        return f"/api/spaces/{self.space}/knowledge"

    async def base(self, name: str = "Team") -> str:
        made = await self.owner.post(self.at, json={"name": name})
        assert made.status_code == 201, made.text
        assert made.headers["location"] == f"{self.at}/{made.json()['id']}"
        return str(made.json()["id"])

    async def page(self, base: str, path: str, text: str, title: str | None = None) -> Any:
        made = await self.member.post(
            f"{self.at}/{base}/pages", json={"path": path, "title": title or path, "text": text}
        )
        assert made.status_code == 201, made.text
        return made.json()["page"]


@asynccontextmanager
async def _site(
    database: asyncpg.Connection, pool: DatabasePool, policy: Policy = DEFAULT
) -> AsyncIterator[Site]:
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(pool, tickets, vault=Vault([secrets.token_bytes(32)]), policy=policy)
    accounts = Accounts(pool)
    people = [
        await accounts.create_first(f"{uuid4()}@example.test", "A", secrets.token_urlsafe(24)),
        *[
            await accounts._create(
                f"{uuid4()}@example.test", "B", secrets.token_urlsafe(24), first=False, terms=None
            )
            for _ in range(2)
        ],
    ]
    space = await add_space(database, people[0].user_id)
    await add_member(database, space, people[1].user_id)
    connection = await add_connection(database, space, "http://model.test")
    bot = await add_bot(database, space, connection, people[0].user_id)
    clients = [
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
            headers={"authorization": "Bearer " + tickets.issue("access", person)},
        )
        for person in people
    ]
    async with clients[0] as owner, clients[1] as member, clients[2] as stranger:
        yield Site(
            database,
            pool,
            owner,
            member,
            stranger,
            people[0].user_id,
            people[1].user_id,
            space,
            bot,
        )


def _refusal(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json().get("title", "")


async def test_an_admin_makes_a_shared_base_and_a_member_fills_it(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _site(database, app_pool) as site:
        at, owner, member = site.at, site.owner, site.member
        assert (await member.get(at)).json() == {
            "bases": [],
            "pages": 0,
            "maxPages": None,
            "maxPageCharacters": None,
        }
        assert (await member.post(at, json={"name": "Mine"})).status_code == 403
        assert _refusal(await owner.post(at, json={"name": "  "})) == (
            400,
            "Give the knowledge base a name of up to 100 characters.",
        )
        base = await site.base()
        assert _refusal(await owner.post(at, json={"name": "team"})) == (
            409,
            "There is already a knowledge base with this name.",
        )
        stranger = {"name": "Team", "bots": [{"botId": str(uuid4())}]}
        assert _refusal(await owner.put(f"{at}/{base}", json=stranger)) == (
            400,
            "Choose bots that are still in this space.",
        )
        shared = {"name": "Office", "bots": [{"botId": str(site.bot), "canWrite": True}]}
        changed = (await owner.put(f"{at}/{base}", json=shared)).json()
        assert (changed["name"], changed["bots"], changed["botId"]) == (*shared.values(), None)
        await site.page(base, "a", "A.")

        # A bot's own base is made once, by whoever opens it first. It keeps its own bot.
        own_url = f"/api/spaces/{site.space}/bots/{site.bot}/knowledge"
        own = (await member.post(own_url)).json()
        assert (await owner.post(own_url)).json() == own
        assert (own["botId"], own["name"]) == (str(site.bot), None)
        kept = (await owner.put(f"{at}/{own['id']}", json={"name": "Other", "bots": []})).json()
        assert kept["bots"] == [{"botId": str(site.bot), "canWrite": True}]
        assert kept["name"] is None
        gone = f"/api/spaces/{site.space}/bots/{uuid4()}/knowledge"
        assert (await owner.post(gone)).status_code == 404

        listed = (await member.get(at)).json()
        assert [(b["name"], b["pages"], b["unchecked"]) for b in listed["bases"]] == [
            ("Office", 1, 0),
            (None, 0, 0),
        ]
        assert listed["pages"] == 1
        assert (await member.delete(f"{at}/{base}")).status_code == 403
        assert (await owner.delete(f"{at}/{base}")).status_code == 204
        assert (await owner.delete(f"{at}/{base}")).status_code == 404
        assert await database.fetchval("SELECT count(*) FROM knowledge_pages") == 0
        audited = await database.fetch(
            "SELECT action,data FROM audit_log WHERE target_kind='knowledge_base' ORDER BY created_at"
        )
        assert [row["action"].partition(".")[2] for row in audited] == [
            "created",
            "updated",
            "removed",
        ]
        assert json.loads(audited[1]["data"])["changes"] == {
            "name": {"before": "Team", "after": "Office"},
            "bots": {"before": [], "after": [{"id": str(site.bot), "can_write": True}]},
        }


async def test_a_person_can_edit_any_page_and_undo_every_change(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _site(database, app_pool) as site:
        base = await site.base()
        at, member = f"{site.at}/{base}", site.member
        # What a bot wrote in a run that read a web page.
        async with TenantScope(
            app_pool.raw_pool, TenantContext(site.space, site.owner_id)
        ).begin() as work:
            async with editing(
                work, site.space, UUID(base), Author(bot=site.bot, tainted=True), DEFAULT
            ) as editor:
                await editor.write(None, "concepts/net", "Net", "Two [routers](./router.md).")
                await editor.write(None, "concepts/router", "Router", "A box.")
            await work.commit()
        listed = (await member.get(f"{at}/pages")).json()
        assert [(p["path"], p["tainted"]) for p in listed] == [
            ("concepts/net", True),
            ("concepts/router", True),
        ]
        net, router = (f"{at}/pages/{p['id']}" for p in listed)
        page = (await member.get(net)).json()
        assert page["links"] == [
            {"path": "concepts/router", "id": listed[1]["id"], "title": "Router"}
        ]
        assert (page["source"], page["linkedFrom"], page["baseId"]) == (None, [], base)
        assert (await member.get(router)).json()["linkedFrom"] == [
            {"id": page["id"], "path": "concepts/net", "title": "Net"}
        ]
        assert (await member.get(site.at)).json()["bases"][0]["unchecked"] == 2

        def saved(**changes: object) -> dict[str, object]:
            kept = {name: page[name] for name in ("path", "title", "text")}
            return {**kept, "expectedUpdatedAt": page["updatedAt"], **changes}

        # An approval says the text is right as it is. An edit makes the text the person's own.
        approved = await member.post(
            f"{net}/approve", json={"expectedUpdatedAt": page["updatedAt"]}
        )
        assert approved.json()["page"] == {
            **page,
            "tainted": False,
            "updatedAt": approved.json()["page"]["updatedAt"],
        }
        stale = (409, "This page has changed since you opened it.")
        assert _refusal(await member.put(net, json=saved(text="Mine."))) == stale
        assert _refusal(await member.post(f"{net}/approve", json=saved())) == stale
        page = approved.json()["page"]
        moved = (
            await member.put(
                router,
                json={
                    "path": "entities/router",
                    "title": "The router",
                    "text": "A box on the wall.",
                    "expectedUpdatedAt": listed[1]["updatedAt"],
                },
            )
        ).json()
        assert (moved["page"]["path"], moved["page"]["tainted"]) == ("entities/router", False)
        # The page that links to it follows it there.
        now = (await member.get(net)).json()
        assert now["text"] == "Two [routers](entities/router.md)."
        assert now["links"][0]["id"] == listed[1]["id"]
        assert _refusal(
            await member.post(f"{at}/pages", json={"path": "Entities/Router", "title": "X"})
        ) == (409, "There is already a page at this path.")

        history = (await member.get(f"{at}/changes")).json()
        assert history["older"] is None
        assert [(c["kind"], c["path"], c["userId"], c["botId"]) for c in history["changes"]] == [
            ("relinked", "concepts/net", str(site.member_id), None),
            ("changed", "entities/router", str(site.member_id), None),
            ("approved", "concepts/net", str(site.member_id), None),
            ("created", "concepts/router", None, str(site.bot)),
            ("created", "concepts/net", None, str(site.bot)),
        ]
        assert history["changes"][0]["operationId"] == history["changes"][1]["operationId"]
        assert history["changes"][1]["id"] == moved["changeId"]
        of_page = await member.get(f"{at}/changes", params={"page": listed[1]["id"]})
        assert [c["kind"] for c in of_page.json()["changes"]] == ["changed", "created"]
        detail = (await member.get(f"{at}/changes/{moved['changeId']}")).json()
        assert detail["before"] == {
            "path": "concepts/router",
            "title": "Router",
            "text": "A box.",
            "tainted": True,
        }
        assert detail["after"]["text"] == "A box on the wall."
        first = (await member.get(f"{at}/changes/{history['changes'][-1]['id']}")).json()
        assert first["before"] is None and first["after"]["tainted"] is True

        undone = (await member.post(f"{at}/changes/{moved['changeId']}/undo")).json()
        assert (undone["page"]["path"], undone["page"]["tainted"]) == ("concepts/router", True)
        assert (await member.get(net)).json()["text"] == "Two [routers](concepts/router.md)."
        assert _refusal(await member.post(f"{at}/changes/{moved['changeId']}/undo")) == (
            409,
            "There is nothing to undo. The page is already as it was before.",
        )

        removed = (await member.delete(net)).json()
        assert removed["page"] is None
        assert (await member.get(net)).status_code == 404
        gone = (await member.get(f"{at}/changes/{removed['changeId']}")).json()
        assert gone["after"] is None and gone["before"]["path"] == "concepts/net"
        back = (await member.post(f"{at}/changes/{removed['changeId']}/undo")).json()["page"]
        assert (back["id"], back["createdAt"] > page["createdAt"]) == (page["id"], True)
        assert back["text"] == "Two [routers](concepts/router.md)."

        # The history is read a page of lines at a time.
        for number in range(51):
            await site.page(base, f"n/{number}", "N.")
        newest = (await member.get(f"{at}/changes")).json()
        assert len(newest["changes"]) == 50
        older = await member.get(f"{at}/changes", params={"before": newest["older"]})
        assert older.json()["changes"][0]["number"] == newest["older"] - 1
        assert older.json()["older"] is None


async def test_nobody_reads_or_changes_a_base_of_another_space(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _site(database, app_pool) as site:
        base = await site.base()
        page = await site.page(base, "a", "A.")
        change = (await site.member.get(f"{site.at}/{base}/changes")).json()["changes"][0]["id"]
        elsewhere = await add_space(database, site.owner_id)
        body = {"path": "a", "title": "A", "text": "", "expectedUpdatedAt": page["updatedAt"]}
        for client, at in (
            (site.stranger, f"{site.at}/{base}"),
            (site.owner, f"/api/spaces/{elsewhere}/knowledge/{base}"),
        ):
            one = f"{at}/pages/{page['id']}"
            for method, url, options in (
                ("GET", f"{at}/pages", {}),
                ("POST", f"{at}/pages", {"json": body}),
                ("GET", one, {}),
                ("PUT", one, {"json": body}),
                ("POST", f"{one}/approve", {"json": body}),
                ("DELETE", one, {}),
                ("GET", f"{at}/changes", {}),
                ("GET", f"{at}/changes/{change}", {}),
                ("POST", f"{at}/changes/{change}/undo", {}),
                ("POST", f"{at}/search", {"json": {"query": "a"}}),
                ("GET", f"{at}/graph", {}),
                ("GET", f"{at}/export", {}),
                ("POST", f"{at}/import-file/review", {"content": _zip({"a.md": "A"})}),
                ("POST", f"{at}/import-file?reviewed=x", {"content": _zip({"a.md": "A"})}),
                ("PUT", at, {"json": {"name": "X"}}),
                ("DELETE", at, {}),
            ):
                answered = await client.request(method, url, **options)
                assert answered.status_code == 404, (method, url, answered.text)
        assert (await site.stranger.get(site.at)).status_code == 404
        assert (await site.member.get(f"{site.at}/{base}/pages/{page['id']}")).json() == page


async def test_a_person_searches_as_they_type(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _site(database, app_pool) as site:
        base = await site.base()
        await site.page(base, "concepts/net", "The office has two routers.", "Office network")
        await site.page(base, "concepts/pump", "Oil it in May.", "Pump")

        async def found(query: str) -> list[Any]:
            answered = await site.member.post(f"{site.at}/{base}/search", json={"query": query})
            assert answered.status_code == 200, answered.text
            return list(answered.json())

        (hit,) = await found("office rout")
        assert (hit["path"], hit["title"]) == ("concepts/net", "Office network")
        marked = [hit["snippet"][m["start"] : m["start"] + m["length"]] for m in hit["matches"]]
        assert "routers" in marked
        assert await found("office pump") == [] == await found("  ")
        assert [hit["path"] for hit in await found("pump")] == ["concepts/pump"]
        assert (
            await site.member.post(f"{site.at}/{base}/search", json={"query": "x" * 1001})
        ).status_code == 400


def _zip(files: dict[str, str | bytes]) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    return packed.getvalue()


async def test_exported_links_resolve_as_relative_paths(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _site(database, app_pool) as site:
        base = await site.base()
        pages = {
            "index": "[Net](concepts/net.md) and [the ISP](entities/people/isp.md#who)",
            "concepts/net": "See [the index](../index.md), [the ISP](../entities/people/isp.md) and\n"
            "[a site](https://example.test/a.md).\n\n```\n[x](y.md)\n```",
            "entities/people/isp": 'Back to [Net](concepts/net.md "Net") and [here](./isp.md).',
        }
        for path, text in pages.items():
            await site.page(base, path, text, f"Title of {path}")
        exported = await site.member.get(f"{site.at}/{base}/export")
        assert exported.status_code == 200
        assert exported.headers["content-type"] == "application/zip"
        assert exported.headers["content-disposition"] == 'attachment; filename="knowledge.zip"'
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            files = {name: archive.read(name).decode() for name in archive.namelist()}
        assert set(files) == {f"{path}.md" for path in pages}
        led = {}
        for name, text in files.items():
            assert text.startswith(f"# Title of {name[:-3]}\n")
            words = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
            targets = [
                target
                for target in re.findall(r"\]\(([^)\s#]+)", words)
                if not target.startswith("https:")
            ]
            led[name] = {
                posixpath.normpath(posixpath.join(posixpath.dirname(name), t)) for t in targets
            }
        # Each link leads to the file it means, from the folder its own file is in.
        assert led == {
            "index.md": {"concepts/net.md", "entities/people/isp.md"},
            "concepts/net.md": {"index.md", "entities/people/isp.md"},
            "entities/people/isp.md": {"concepts/net.md", "entities/people/isp.md"},
        }
        assert "https://example.test/a.md" in files["concepts/net.md"]
        assert "[x](y.md)" in files["concepts/net.md"]

        # Brought into another base it is the same pages again.
        other = await site.base("Copy")
        at = f"{site.at}/{other}/import-file"
        review = (await site.member.post(f"{at}/review", content=exported.content)).json()
        assert [page["change"] for page in review["pages"]] == ["new"] * 3
        kept = await site.member.post(
            at, params={"reviewed": review["reviewed"]}, content=exported.content
        )
        assert kept.json()["created"] == 3
        rows = await database.fetch(
            "SELECT path,title,text FROM knowledge_pages ORDER BY base_id,path"
        )
        assert rows[:3] == rows[3:]


async def test_an_import_is_reviewed_before_it_is_kept(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    async with _site(database, app_pool) as site:
        base = await site.base()
        await site.page(base, "notes/plan", "The old plan.", "Plan")
        await site.page(base, "notes/same", "Same.", "Same")
        at = f"{site.at}/{base}/import-file"
        folder: dict[str, str | bytes] = {
            "vault/Notes/Plan.md": "# Plan\n\nThe new plan, see [[Old Idea]].",
            "vault/Notes/Same.md": "# Same\n\nSame.",
            "vault/Old Idea.md": "From [the plan](Notes/Plan.md).",
            "vault/photo.png": b"\x89PNG",
            "vault/.obsidian/app.json": "{}",
        }
        content = _zip(folder)
        reviewed = await site.member.post(f"{at}/review", content=content)
        assert reviewed.status_code == 200, reviewed.text
        review = reviewed.json()
        shown = {page["path"]: page for page in review["pages"]}
        assert {path: page["change"] for path, page in shown.items()} == {
            "notes/plan": "replaces",
            "notes/same": "same",
            "old-idea": "new",
        }
        assert shown["notes/plan"]["text"] == "The new plan, see [Old Idea](old-idea.md)."
        assert shown["old-idea"]["title"] == "Old Idea"
        assert (review["otherFiles"], review["problem"]) == (2, None)
        # The review keeps nothing.
        assert await database.fetchval("SELECT count(*) FROM knowledge_pages") == 2

        async def keep(
            what: bytes, reviewed: str = review["reviewed"], **more: str
        ) -> httpx.Response:
            return await site.member.post(at, params={"reviewed": reviewed, **more}, content=what)

        # Another file than the one reviewed, and one page changed meanwhile, are not kept.
        changed = (409, "This import is not what you reviewed. Review it again.")
        assert _refusal(await keep(_zip({**folder, "vault/New.md": "More."}))) == changed
        kept = await keep(content)
        assert kept.status_code == 200, kept.text
        counts = {name: kept.json()[name] for name in ("created", "replaced", "leftOut")}
        assert counts == {"created": 1, "replaced": 0, "leftOut": 2}
        rows = await database.fetch("SELECT path,text,tainted FROM knowledge_pages ORDER BY path")
        assert [tuple(row) for row in rows] == [
            ("notes/plan", "The old plan.", False),
            ("notes/same", "Same.", False),
            ("old-idea", "From [the plan](notes/plan.md).", True),
        ]
        assert _refusal(await keep(content)) == changed
        # One Undo takes the import back, and replacing is a choice of the person's.
        await site.member.post(f"{site.at}/{base}/changes/{kept.json()['changeId']}/undo")
        assert await database.fetchval("SELECT count(*) FROM knowledge_pages") == 2
        kept = await keep(content, replace="true")
        assert (kept.json()["created"], kept.json()["replaced"]) == (1, 1)
        assert await database.fetchval("SELECT count(*) FROM knowledge_pages WHERE tainted") == 2

        # A client that cannot pack a folder sends its files.
        sent = {"files": [{"path": "a/One.md", "text": "One."}, {"path": "a/x.txt", "text": ""}]}
        review = (await site.member.post(f"{at}/review", json=sent)).json()
        assert [(p["path"], p["change"]) for p in review["pages"]] == [("a/one", "new")]
        assert review["otherFiles"] == 1
        for bad, title in (
            (b"plain", "Choose a .zip archive or a folder of Markdown files."),
            (b"{", "This folder cannot be read."),
        ):
            assert _refusal(await site.member.post(f"{at}/review", content=bad)) == (400, title)
        empty = (await site.member.post(f"{at}/review", content=_zip({"a.txt": "A"}))).json()
        assert empty["problem"] == "There is no Markdown file in this import."
        assert _refusal(await keep(_zip({"a.txt": "A"}), empty["reviewed"])) == (
            409,
            empty["problem"],
        )


async def test_an_import_larger_than_a_json_body_is_taken_and_one_over_the_file_limit_is_not(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    policy = Policy.resolve(overrides={"MaxFileBytes": str(2 * 1024 * 1024)})
    async with _site(database, app_pool, policy) as site:
        base = await site.base()
        at = f"{site.at}/{base}/import-file/review"
        large = _zip({"a.md": secrets.token_hex(700_000)})
        assert len(large) > 1024 * 1024
        review = await site.member.post(at, content=large)
        assert review.status_code == 200, review.text
        assert review.json()["pages"][0]["cut"] and len(review.json()["pages"][0]["text"]) == 2000
        too_large = _zip({"a.md": secrets.token_hex(1_100_000)})
        assert (await site.member.post(at, content=too_large)).status_code == 413


async def test_an_import_stays_within_the_limits_of_the_space(
    database: asyncpg.Connection, app_pool: DatabasePool
) -> None:
    policy = Policy.resolve(
        overrides={"MaxKnowledgePageCharacters": "10", "MaxKnowledgePagesPerSpace": "2"}
    )
    async with _site(database, app_pool, policy) as site:
        limits = (await site.member.get(site.at)).json()
        assert (limits["maxPages"], limits["maxPageCharacters"]) == (2, 10)
        base = await site.base()
        await site.page(base, "a", "A.")
        at = f"{site.at}/{base}/import-file"
        long = _zip({"b.md": "B.", "c.md": "x" * 11, "B.MD": "Twice."})
        review = (await site.member.post(f"{at}/review", content=long)).json()
        assert {p["problem"] for p in review["pages"]} == {
            None,
            "A page may hold at most 10 characters.",
            "Another file of this import becomes the same page.",
        }
        kept = await site.member.post(at, params={"reviewed": review["reviewed"]}, content=long)
        assert (kept.json()["created"], kept.json()["leftOut"]) == (1, 2)
        full = (await site.member.post(f"{at}/review", content=_zip({"d.md": "D."}))).json()
        assert full["problem"] == ("This import has 1 new page. This space has 2 and may have 2.")


@pytest.mark.parametrize(
    "path", ["../up.md", "/etc/x.md", "a/../../b.md", "C:/x.md", "a\\..\\..\\b.md"]
)
def test_a_file_that_points_out_of_its_folder_becomes_no_page_outside_the_base(path: str) -> None:
    folder = json.dumps({"files": [{"path": path, "text": "X"}]}).encode()
    for content in (_zip({path: "X", "ok.md": "OK"}), folder):
        try:
            package = exchange.read(content, 1 << 20, DEFAULT)
        except Problem as refused:
            assert refused.status == 400
            continue
        for page in package.pages:
            assert markdown.page_path(page.path) == page.path
            assert ".." not in page.path and not page.path.startswith("/")
