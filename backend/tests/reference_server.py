"""Opt-in side-by-side reads and writes against an already built, trusted reference server."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4
from xml.sax.saxutils import quoteattr

import asyncpg
import httpx
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.vault import Vault


def prepare(directory: Path) -> None:
    source = Path(os.environ["DROVER_REFERENCE_SERVER"]).resolve(strict=True)
    assemblies = source / "bin/Release/net11.0"
    if not (assemblies / "Drover.Server.dll").is_file():
        raise ValueError("Build the reference server in Release configuration first.")
    includes = quoteattr(str(assemblies / "*.dll"))
    (directory / "Reference.csproj").write_text(f"""<Project Sdk="Microsoft.NET.Sdk.Web">
  <PropertyGroup>
    <TargetFramework>net11.0</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>disable</ImplicitUsings>
  </PropertyGroup>
  <ItemGroup><Reference Include={includes} /></ItemGroup>
</Project>
""")
    shutil.copyfile(source / "GlobalUsings.cs", directory / "GlobalUsings.cs")
    original = (source / "Program.cs").read_text()
    registrations = original[
        original.index("builder.Services.AddDroverEngine();") : original.index(
            "builder.Services.AddHostedService<SetupCodeAnnouncer>();"
        )
    ]
    routes = original[
        original.index("app.UseSandboxNetworkGuard();") : original.index(
            "app.MapConnectorEndpoints();"
        )
    ]
    routes = routes.replace("var client = app.UseNativeClientFiles();", "")
    # Never run the reference startup, migrator, static clients or background services.
    (directory / "Program.cs").write_text(
        """var builder = WebApplication.CreateBuilder();
builder.Configuration.Sources.Clear();
builder.Logging.ClearProviders();
var policy = new DeploymentPolicySetup(builder.Configuration).Resolve();
var keyRingPath = Path.GetFullPath("keys");
var filesPath = Path.GetFullPath("files");
var connection = new Npgsql.NpgsqlConnectionStringBuilder(await Console.In.ReadLineAsync());
if (connection.Database is null || !Regex.IsMatch(connection.Database, @"^drover_py_[0-9a-f]{32}\\z"))
{
    throw new InvalidOperationException("Expected a disposable test database.");
}
connection.Options = "-c role=drover_app";
connection.MaxPoolSize = 4;
builder.Services.AddOpenApi();
builder.Services.AddDroverData(connection.ConnectionString);
"""
        + registrations
        + """
builder.Services.RemoveAll<IHostedService>();
await using var app = builder.Build();
app.Urls.Add("http://127.0.0.1:0");
"""
        + routes
        + """
app.MapConnectorEndpoints();
await app.StartAsync();
Console.WriteLine(app.Urls.Single());
await Console.In.ReadLineAsync();
await app.StopAsync();
"""
    )


@asynccontextmanager
async def reference(directory: Path, database: str) -> AsyncIterator[str]:
    dotnet = await asyncio.to_thread(
        Path(os.environ["DROVER_REFERENCE_DOTNET"]).resolve, strict=True
    )
    params = os.environ["DROVER_TEST_POSTGRES"].strip().rstrip(";")
    if (
        not re.fullmatch("drover_py_[a-f0-9]{32}", database)
        or "\n" in params
        or "\r" in params
        or "://" in params
    ):
        raise ValueError("Expected a disposable database and Npgsql test settings.")
    await asyncio.to_thread(prepare, directory)
    env = {
        "HOME": str(directory),
        "DOTNET_ROOT": str(dotnet.parent),
        "PATH": os.defpath,
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        # This isolated server harness needs no mobile workload resolution.
        "DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE": "1",
        "MSBuildEnableWorkloadResolver": "false",
    }
    build = await asyncio.create_subprocess_exec(
        str(dotnet),
        "build",
        "-c",
        "Release",
        cwd=directory,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output, _ = await asyncio.wait_for(build.communicate(), 90)
        if build.returncode:
            raise RuntimeError(output.decode(errors="replace")[-1500:])
    finally:
        if build.returncode is None:
            build.kill()
            await build.wait()
    process = await asyncio.create_subprocess_exec(
        str(dotnet),
        "bin/Release/net11.0/Reference.dll",
        cwd=directory,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    assert process.stdin and process.stdout
    try:
        process.stdin.write(f"{params};Database={database}\n".encode())
        await process.stdin.drain()
        address = (await asyncio.wait_for(process.stdout.readline(), 15)).decode().strip()
        if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", address):
            raise RuntimeError("Reference host failed to start.")
        yield address
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 6)
        except TimeoutError:
            process.kill()
            await process.wait()


def equal(left: object, right: object) -> bool:
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(equal(v, right[k]) for k, v in left.items())
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            equal(a, b) for a, b in zip(left, right, strict=True)
        )
    return type(left) is type(right) and left == right


def cookies(client: httpx.AsyncClient) -> dict[str, str]:
    return {
        "Cookie": "; ".join(f"{c.name}={c.value}" for c in client.cookies.jar),
        "X-XSRF-TOKEN": client.cookies.get("XSRF-TOKEN") or "",
    }


async def test_reference_contracts(
    database: asyncpg.Connection[asyncpg.Record],
    app_pool: DatabasePool,
) -> None:
    from tempfile import TemporaryDirectory

    password = secrets.token_urlsafe(25)
    email = uuid4().hex + "@example.test"
    owner = await Accounts(app_pool).create_first(email, "Synthetic", password)
    space = await database.fetchval("SELECT id FROM spaces")
    cid, bot = uuid4(), uuid4()
    await database.execute(
        """INSERT INTO model_connections
        (id,space_id,name,kind,auth_kind,credential_scope,default_model,status)
        VALUES($1,$2,'Test','openai','none','space','synthetic','ready')""",
        cid,
        space,
    )
    await database.execute(
        """INSERT INTO bots
        (id,space_id,name,handle,description_for_bots,instructions,model_connection_id,
         model,sandbox_policy,status,depth,created_by_user_id)
        VALUES($1,$2,'Synthetic','synthetic','','',$3,'synthetic','none','active',0,$4)""",
        bot,
        space,
        cid,
        owner.user_id,
    )
    tickets = Tickets([Fernet.generate_key()])
    app = create_app(app_pool, tickets, vault=Vault([secrets.token_bytes(32)]))
    name = await database.fetchval("SELECT current_database()")
    with TemporaryDirectory() as folder:
        async with (
            reference(Path(folder), name) as url,
            httpx.AsyncClient(base_url=url, trust_env=False, timeout=25) as dotnet,
            httpx.AsyncClient(
                base_url="https://localhost",
                transport=httpx.ASGITransport(app=app),
                headers={"Authorization": "Bearer " + tickets.issue("access", owner)},
            ) as py,
        ):
            token = await dotnet.get("/api/antiforgery")
            assert token.status_code == 204
            signed = await dotnet.post(
                "/api/sign-in", json={"email": email, "password": password}, headers=cookies(dotnet)
            )
            assert signed.status_code == 200
            dotnet.headers.update(cookies(dotnet))
            paths = [
                "/api/" + s
                for s in [
                    "account/style",
                    "status",
                    "agent-runtimes",
                    "model-provider-kinds",
                    "session",
                    "time-zones",
                ]
            ]
            paths += [
                f"/api/spaces/{space}" + s
                for s in [
                    "",
                    "/bots",
                    "/threads/",
                    "/projects/",
                    "/model-connections",
                    "/rules/",
                    "/rules/options",
                    "/schedules/",
                    "/schedules/mine",
                    "/schedules/page",
                    "/runs",
                    "/runs/waiting",
                    "/extensions",
                    "/themes",
                    "/approvals",
                    "/tool-connections",
                    "/git",
                    "/voice/options",
                    "/phone-connections/",
                    "/sandbox-secrets",
                    "/files/rules",
                    "/connectors",
                    "/secrets",
                    "/decision-model",
                ]
            ]
            paths += [
                f"/api/spaces/{space}/bots/{bot}" + s
                for s in [
                    "",
                    "/definition",
                    "/tools",
                    "/initiative",
                    "/threads",
                    "/rules",
                    "/rules/options",
                    "/schedules",
                    "/schedules/options",
                    "/memory",
                    "/plan",
                    "/look/options",
                    "/sandbox/options",
                    "/git",
                ]
            ]
            assert len(set(paths)) == 44
            failed = []
            for path in paths:
                a = await dotnet.get(path)
                b = await py.get(path)
                if a.status_code != 200 or b.status_code != 200 or not equal(a.json(), b.json()):
                    failed.append(re.sub("[a-f0-9-]{36}", "{}", path))
            if failed:
                raise AssertionError(f"Reference response mismatch on {failed}")
            # Refresh the request token after sign-in. The cookie identity is now different.
            assert (await dotnet.get("/api/antiforgery")).status_code == 204
            dotnet.headers.update(cookies(dotnet))
            await compare_writes(dotnet, py, f"/api/spaces/{space}", str(bot))
            await compare_projects(dotnet, py, f"/api/spaces/{space}/projects", str(bot))
            await compare_messages(dotnet, py, f"/api/spaces/{space}", str(bot))
            await compare_retries(database, dotnet, py, f"/api/spaces/{space}", str(bot))
            await compare_attention(database, dotnet, py, f"/api/spaces/{space}", str(bot))


def same_response(first: httpx.Response, second: httpx.Response, status: int) -> bool:
    if first.status_code != status or second.status_code != status:
        return False
    if status == 204:
        return not first.content and not second.content
    return first.headers.get("content-type", "").split(";")[0] == second.headers.get(
        "content-type", ""
    ).split(";")[0] and equal(first.json(), second.json())


async def compare_writes(
    dotnet: httpx.AsyncClient, py: httpx.AsyncClient, space: str, bot: str
) -> None:
    style = "/api/account/style"
    appearance = "/api/account/appearance"
    instructions = space + "/instructions"
    defaults = space + "/bot-defaults"
    initiative = f"{space}/bots/{bot}/initiative"
    initial = await dotnet.get(defaults)
    assert initial.status_code == 200
    values = initial.json()["defaults"]
    cases: list[tuple[str, dict[str, object], int]] = [
        (style, {"text": "  Short 🌻  "}, 204),
        (style, {"text": "🌻" * 2001}, 400),
        (style, {"text": ""}, 204),
        (
            appearance,
            {
                "themeId": "test-theme",
                "mode": "black",
                "accent": "theme",
                "liveness": "trail-ticker",
            },
            204,
        ),
        (
            appearance,
            {"themeId": "1", "mode": "light", "accent": "theme", "liveness": "trail-ticker"},
            400,
        ),
        (instructions, {"blocks": [], "defaultStyle": "Brief"}, 200),
        (defaults, {"defaults": {**values, "memoryEnabled": True}}, 200),
        (initiative + "/pause", {"paused": True, "timeZone": "UTC"}, 200),
        (initiative + "/pause", {"paused": False, "timeZone": "UTC"}, 200),
    ]
    failures = []
    for index, (path, body, status) in enumerate(cases):
        read = initiative if path.endswith("/pause") else path
        first = await dotnet.put(path, json=body)
        first_read = await dotnet.get(read)
        cross_read = await py.get(read)
        # A no-op Python handler must not inherit the reference server's successful write.
        if status < 400:
            reset: dict[str, object]
            if path == style:
                reset = {"text": "Earlier"}
            elif path == appearance:
                reset = {"themeId": "earlier", "mode": "dark", "accent": "blue", "liveness": "all"}
            elif path == instructions:
                reset = {"blocks": [], "defaultStyle": "Earlier"}
            elif path == defaults:
                reset = {"defaults": {**values, "memoryEnabled": False}}
            else:
                reset = {"paused": not body["paused"], "timeZone": "UTC"}
            assert (await dotnet.put(path, json=reset)).status_code == status
            assert not equal(first_read.json(), (await py.get(read)).json())
        second = await py.put(path, json=body)
        second_read = await py.get(read)
        final_read = await dotnet.get(read)
        if not same_response(first, second, status):
            failures.append((index, "PUT", first.status_code, second.status_code))
        for direction, response in (
            ("Python read", cross_read),
            ("Python write", second_read),
            ("reference read", final_read),
        ):
            if not same_response(first_read, response, 200):
                failures.append((index, direction, first_read.status_code, response.status_code))
    if failures:
        raise AssertionError(f"Write comparison failed on {failures}")


async def compare_projects(
    dotnet: httpx.AsyncClient, py: httpx.AsyncClient, root: str, bot: str
) -> None:
    from datetime import datetime

    for invalid in (
        {"name": " "},
        {"name": "project", "botIds": [str(uuid4())]},
        {"name": "project", "description": "🌻" * 251},
    ):
        assert same_response(
            await dotnet.post(root, json=invalid), await py.post(root, json=invalid), 400
        )

    fields = {
        "name": "  Garden  ",
        "description": "  Notes ",
        "instructions": "  Keep spaces. ",
        "botIds": [bot, bot],
    }
    records = []
    for writer, reader in ((dotnet, py), (py, dotnet)):
        created = await writer.post(root, json=fields)
        assert created.status_code == 201
        record = created.json()
        assert UUID(record["id"]).version == 7
        location = root + "/" + record["id"]
        assert created.headers["location"] == location
        assert record["createdAt"] == record["updatedAt"]
        assert datetime.fromisoformat(record["createdAt"]).utcoffset() is not None
        records.append(
            {
                key: value
                for key, value in record.items()
                if key not in {"id", "createdAt", "updatedAt"}
            }
        )
        for path in (root, location, location + "/threads"):
            assert same_response(await writer.get(path), await reader.get(path), 200), (
                path.removeprefix(root).replace(record["id"], "{project}")
            )
        await compare_thread(writer, reader, root.removesuffix("/projects"), bot, record["id"])
        edited = await reader.put(location, json={"name": " New name ", "botIds": []})
        assert edited.status_code == 200 and edited.json()["name"] == "New name"
        assert edited.json()["botIds"] is None
        assert same_response(await writer.get(location), await reader.get(location), 200)
        assert (await reader.delete(location)).status_code == 204
        assert same_response(await writer.get(root), await reader.get(root), 200)
        for method, suffix in (("GET", ""), ("GET", "/threads"), ("DELETE", ""), ("PUT", "")):
            first = await dotnet.request(
                method, location + suffix, json={} if method == "PUT" else None
            )
            second = await py.request(
                method, location + suffix, json={} if method == "PUT" else None
            )
            assert first.status_code == second.status_code == 404
            assert first.content == second.content, (method, suffix)
    assert equal(*records)


async def compare_thread(
    writer: httpx.AsyncClient, reader: httpx.AsyncClient, space: str, bot: str, project: str
) -> None:
    owner = f"{space}/bots/{bot}"
    main = await writer.put(owner + "/main-thread")
    reopened = await reader.put(owner + "/main-thread")
    assert same_response(main, reopened, 200) or same_response(
        await writer.put(owner + "/main-thread"), reopened, 200
    )
    created = await writer.post(owner + "/threads", json={"title": "A test conversation"})
    assert created.status_code == 201
    thread = space + "/threads/" + created.json()["id"]
    assert created.headers["location"] == thread
    project_threads = space + "/projects/" + project + "/threads"
    paths = [
        thread,
        thread + "/messages",
        thread + "/messages/page",
        thread + "/summary",
        thread + "/tool-events",
        owner + "/threads",
        space + "/threads",
        project_threads,
    ]
    issues = []
    for phase in ("new", "filed", "unfiled"):
        if phase != "new":
            target = project if phase == "filed" else None
            result = await reader.put(thread + "/project", json={"projectId": target})
            assert result.status_code == 200 and result.json()["projectId"] == target
            assert len((await writer.get(project_threads)).json()) == int(phase == "filed")
        for index, path in enumerate(paths):
            a, b = await writer.get(path), await reader.get(path)
            if not same_response(a, b, 200):
                issues.append((phase, index, a.status_code, b.status_code))
    if issues:
        raise AssertionError(f"Thread comparisons failed on {issues}")
    assert (await reader.put(thread + "/seen")).status_code == 204
    assert (await reader.delete(thread)).status_code == 204
    assert (await writer.get(thread)).status_code == 404


async def compare_attention(
    database: asyncpg.Connection[asyncpg.Record],
    dotnet: httpx.AsyncClient,
    py: httpx.AsyncClient,
    space: str,
    bot: str,
) -> None:
    thread = await database.fetchval("SELECT id FROM threads WHERE is_main")
    target = f"{space}/threads/{thread}"
    run = uuid4()
    await database.execute(
        """INSERT INTO runs(id,space_id,thread_id,bot_id,principal_user_id,trigger,
            root_run_id,depth,status,status_reason,tainted,attempt,last_event_seq,started_at,finished_at,error)
            SELECT $1,space_id,id,bot_id,owner_user_id,'message',$1,0,'failed','token_limit',false,1,0,
                now()-interval '2 seconds',now(),
                '{"code":"token_limit","message":"Test budget","limit":{"kind":"tokens","used":101,"cap":100}}'
            FROM threads WHERE id=$2""",
        run,
        thread,
    )
    for seen in (False, True):
        if seen:
            assert (await py.put(target + "/seen")).status_code == 204
        for path in (target, space + "/threads", space + "/bots/" + bot + "/threads"):
            a, b = await dotnet.get(path), await py.get(path)
            assert same_response(a, b, 200), ("attention", seen, path == target)
        assert (await dotnet.get(target)).json()["attention"]["failed"] is not seen
    await database.execute(
        """UPDATE runs SET status='waiting',status_reason='awaiting_approval',
        error=NULL,finished_at=NULL WHERE id=$1""",
        run,
    )
    assert same_response(await dotnet.get(target), await py.get(target), 200)
    await compare_secret_cancellation(database, dotnet, py, space, run)
    await compare_computer_decisions(database, dotnet, py, space, run)
    await compare_handback(database, dotnet, py, space, run)
    await compare_waiting(database, dotnet, py, space, run)


async def compare_handback(
    database: asyncpg.Connection[asyncpg.Record],
    dotnet: httpx.AsyncClient,
    py: httpx.AsyncClient,
    space: str,
    run: UUID,
) -> None:
    """Use paired synthetic handovers without attaching a real desktop."""
    tool = uuid4()
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           SELECT $1,space_id,'builtin','computer.handover','Screen','Synthetic','{}',
                  'screen','write','available',now(),now() FROM runs WHERE id=$2""",
        tool,
        run,
    )
    for done, note in ((False, None), (False, "  unavailable  "), (True, None)):
        calls = [uuid4(), uuid4()]
        await database.execute(
            """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,
                   tool_name,arguments,status,is_error,started_at)
               SELECT item.id,r.space_id,r.principal_user_id,r.id,r.thread_id,$2,
                   'computer.handover','{}','pending_approval',false,now()
               FROM runs r CROSS JOIN unnest($1::uuid[]) item(id) WHERE r.id=$3""",
            calls,
            tool,
            run,
        )
        await database.execute("UPDATE runs SET status_reason='awaiting_takeover' WHERE id=$1", run)
        for client, call in zip((dotnet, py), calls, strict=True):
            path = f"{space}/tool-calls/{call}"
            a, b = await dotnet.post(path + "/takeover"), await py.post(path + "/takeover")
            assert same_response(a, b, 200), ("takeover", a.status_code, b.status_code)
            body = {"done": done, "note": note}
            answer = await client.post(path + "/handback", json=body)
            current = await dotnet.get(f"{space}/runs/{run}")
            assert answer.status_code == current.status_code == 200
            actual, persisted = answer.json(), current.json()
            # The .NET tracked root predates the decision event. Return the committed
            # cursor in Python, as on send and retry, and check every other field.
            assert persisted["lastEventSeq"] == a.json()["lastEventSeq"] + 1
            assert actual["lastEventSeq"] == persisted["lastEventSeq"] - int(client is dotnet)
            actual["lastEventSeq"] = persisted["lastEventSeq"]
            assert equal(actual, persisted), differences(actual, persisted)
            a = await dotnet.post(path + "/handback", json=body)
            b = await py.post(path + "/handback", json=body)
            assert same_response(a, b, 409), ("replay", a.status_code, b.status_code)
        assert await database.fetchval(
            """SELECT a.status=b.status AND a.is_error=b.is_error
                  AND a.result IS NOT DISTINCT FROM b.result
               FROM tool_calls a,tool_calls b WHERE a.id=$1 AND b.id=$2""",
            *calls,
        ), ("persisted answer", done, note is None)


async def compare_secret_cancellation(
    database: asyncpg.Connection[asyncpg.Record],
    dotnet: httpx.AsyncClient,
    py: httpx.AsyncClient,
    space: str,
    run: UUID,
) -> None:
    tool = uuid4()
    await database.execute(
        """INSERT INTO tools(id,space_id,source_kind,name,title,description,input_schema,
           definition_hash,sensitivity,state,first_seen_at,last_seen_at)
           SELECT $1,space_id,'builtin','computer.ask_secret','Secret','Synthetic','{}',
                  'secret','write','available',now(),now() FROM runs WHERE id=$2""",
        tool,
        run,
    )
    await database.execute("UPDATE runs SET status_reason='awaiting_takeover' WHERE id=$1", run)
    calls = [uuid4(), uuid4()]
    for call in calls:
        await database.execute(
            """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,
                    tool_name,arguments,status,is_error,started_at)
               SELECT $1,space_id,principal_user_id,id,thread_id,$2,
                    'computer.ask_secret','{}','pending_approval',false,now() FROM runs WHERE id=$3""",
            call,
            tool,
            run,
        )
    for client, call, reason in zip(
        (dotnet, py), calls, ("awaiting_takeover", "awaiting_approval"), strict=True
    ):
        path = f"{space}/tool-calls/{call}/decision"
        for approved, expected in ((True, 409), (False, 200), (False, 409)):
            body = {"approved": approved, "reason": "discard"}
            if expected == 409:
                a, b = await dotnet.post(path, json=body), await py.post(path, json=body)
                assert same_response(a, b, 409), (a.status_code, b.status_code)
            else:
                answer = await client.post(path, json=body)
                assert answer.status_code == 200
                assert answer.json()["statusReason"] == reason
                current = f"{space}/runs/{run}"
                a, b = await dotnet.get(current), await py.get(current)
                assert same_response(a, b, 200), differences(a.json(), b.json())
                assert await database.fetchval(
                    """SELECT status='denied' AND NOT is_error
                       AND result='{"typed":false,"note":"The person cancelled."}'::jsonb
                       FROM tool_calls WHERE id=$1""",
                    call,
                )


def differences(left: object, right: object, path: str = "") -> list[str]:
    """Report field paths without writing message text or credentials to diagnostics."""
    if equal(left, right):
        return []
    if isinstance(left, dict) and isinstance(right, dict):
        result = []
        for key in sorted(left.keys() | right.keys()):
            field = f"{path}.{key}"
            if key not in left or key not in right:
                result.append(field)
            else:
                result.extend(differences(left[key], right[key], field))
        return result
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        return [
            item
            for i, (a, b) in enumerate(zip(left, right, strict=True))
            for item in differences(a, b, f"{path}[{i}]")
        ]
    return [path]


async def compare_messages(
    dotnet: httpx.AsyncClient, py: httpx.AsyncClient, space: str, bot: str
) -> None:
    from datetime import datetime

    mismatches = []
    traces = []
    for writer in (dotnet, py):
        created = await writer.post(f"{space}/bots/{bot}/threads", json={})
        assert created.status_code == 201
        thread = created.json()["id"]
        path = created.headers["location"]
        messages = path + "/messages"
        for invalid in ({"text": " "}, {"text": "Hello", "whenBusy": "unknown"}):
            a, b = await dotnet.post(messages, json=invalid), await py.post(messages, json=invalid)
            if not same_response(a, b, 400):
                mismatches.append(
                    ("invalid", a.status_code, b.status_code, differences(a.json(), b.json()))
                )
        run = None
        trace = []
        for body in (
            {"text": "Hello 🌻"},
            {"text": "Steer"},
            {"text": "Later", "whenBusy": "queue"},
        ):
            sent = await writer.post(messages, json=body)
            assert sent.status_code == 202
            response = sent.json()
            run = run or response["run"]["id"]
            assert sent.headers["location"] == space + "/runs/" + run
            assert response["run"]["id"] == run
            message = response["message"]
            assert UUID(message["id"]).version == 7 and message["threadId"] == thread
            assert datetime.fromisoformat(message["createdAt"]).utcoffset() is not None
            message["createdAt"] = "time"
            message["id"] = "message"
            trace.append(response)
        assert isinstance(run, str)
        traces.append(json.loads(json.dumps(trace).replace(run, "run").replace(thread, "thread")))
        for label, url in (
            ("thread", path),
            ("messages", messages),
            ("page", messages + "/page"),
            ("run", space + "/runs/" + run),
        ):
            a, b = await dotnet.get(url), await py.get(url)
            if not same_response(a, b, 200):
                mismatches.append(
                    (label, a.status_code, b.status_code, differences(a.json(), b.json()))
                )
        await compare_cancellation(dotnet, py, writer, space + "/runs/" + run)
    reference_seq = traces[0][0]["run"]["lastEventSeq"]
    python_seq = traces[1][0]["run"]["lastEventSeq"]
    assert (reference_seq, python_seq) == (0, 1)
    # The reference response still holds the pre-append cursor. Python reports the
    # committed run. Compare the reference re-read with the committed Python cursor.
    assert traces[0][1]["run"]["lastEventSeq"] == python_seq
    traces[0][0]["run"]["lastEventSeq"] = python_seq
    if not equal(*traces):
        mismatches.append(("post", 202, 202, differences(*traces)))
    if mismatches:
        raise AssertionError(f"Message response differences: {mismatches}")


async def compare_cancellation(
    dotnet: httpx.AsyncClient, py: httpx.AsyncClient, writer: httpx.AsyncClient, path: str
) -> None:
    cancelled = await writer.post(path + "/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    a, b = await dotnet.get(path), await py.get(path)
    assert same_response(a, b, 200), differences(a.json(), b.json())
    assert same_response(await dotnet.post(path + "/cancel"), await py.post(path + "/cancel"), 200)
    events = path + "/events"
    async with asyncio.timeout(15):
        for headers, expected in (
            ({}, ["run.queued", "run.cancelled"]),
            ({"Last-Event-ID": "1"}, ["run.cancelled"]),
        ):
            decoded = []
            for client in (dotnet, py):
                stream = await client.get(events + "?after=0", headers=headers)
                assert stream.status_code == 200 and stream.headers["content-type"].startswith(
                    "text/event-stream"
                )
                assert stream.headers["x-accel-buffering"] == "no"
                frames = [
                    json.loads(line[6:])
                    for line in stream.text.splitlines()
                    if line.startswith("data: ")
                ]
                assert [f["type"] for f in frames] == expected
                assert [str(f["seq"]) for f in frames] == [
                    line[4:] for line in stream.text.splitlines() if line.startswith("id: ")
                ]
                decoded.append(frames)
            assert equal(*decoded), differences(decoded[0], decoded[1])
    assert same_response(
        await dotnet.get(events + "?after=-1"), await py.get(events + "?after=-1"), 400
    )
    missing = path.rsplit("/", 1)[0] + "/00000000-0000-0000-0000-000000000000"
    assert same_response(
        await dotnet.get(missing + "/events"), await py.get(missing + "/events"), 404
    )
    for suffix in ("x", "9223372036854775808", "1&after=2", "", "١"):
        for client in (dotnet, py):
            invalid = await client.get(events + "?after=" + suffix)
            assert invalid.status_code == 400 and not invalid.content
    for client in (dotnet, py):
        resumed = await client.get(events + "?after=%2B1")
        assert resumed.status_code == 200 and resumed.text.count("data: ") == 1
        padded = await client.get(events, headers={"Last-Event-ID": "0" * 32 + "1"})
        assert padded.content == resumed.content


async def compare_retries(
    database: asyncpg.Connection[asyncpg.Record],
    dotnet: httpx.AsyncClient,
    py: httpx.AsyncClient,
    space: str,
    bot: str,
) -> None:

    created = await py.post(f"{space}/bots/{bot}/threads", json={})
    assert created.status_code == 201
    messages = created.headers["location"] + "/messages"
    sent = await py.post(messages, json={"text": "Retry after retention"})
    assert sent.status_code == 202
    original = current = sent.headers["location"]
    for writer in (dotnet, py):
        run = UUID(current.rsplit("/", 1)[1])
        await database.execute(
            "UPDATE runs SET status='failed',finished_at=now(),status_reason='token_limit' WHERE id=$1",
            run,
        )
        await database.execute("DELETE FROM run_events WHERE root_run_id=$1", run)
        retried = await writer.post(current + "/retry")
        assert retried.status_code == 202, (writer is py, retried.status_code)
        current = retried.headers["location"]
        assert current == space + "/runs/" + retried.json()["id"]
        assert UUID(retried.json()["id"]).version == 7
        first, second = await dotnet.get(current), await py.get(current)
        assert same_response(first, second, 200)
        body = retried.json()
        assert body["lastEventSeq"] == (0 if writer is dotnet else 1)
        body["lastEventSeq"] = 1
        assert equal(body, first.json()), differences(body, first.json())
    conflict = original + "/retry"
    a, b = await dotnet.post(conflict), await py.post(conflict)
    assert same_response(a, b, 409), (a.json(), b.json())
    await database.execute(
        "UPDATE threads SET origin='delegation' WHERE id=$1", UUID(created.json()["id"])
    )
    for path, payload in ((conflict, None), (messages, {"text": "Read only"})):
        first, second = await dotnet.post(path, json=payload), await py.post(path, json=payload)
        assert same_response(first, second, 409), (first.json(), second.json())


async def compare_computer_decisions(
    database: asyncpg.Connection[asyncpg.Record],
    dotnet: httpx.AsyncClient,
    py: httpx.AsyncClient,
    space: str,
    run: UUID,
) -> None:
    """Exercise both writers on isolated pairs of cards in one waiting tree."""
    device = uuid4()
    tool = await database.fetchval(
        """SELECT id FROM tools WHERE name='local.run' AND source_kind='builtin'
           AND space_id=(SELECT space_id FROM runs WHERE id=$1)""",
        run,
    )
    assert tool
    await database.execute(
        """INSERT INTO connectors(id,space_id,audience_user_id,name,platform,credential_stamp,paired_at,last_seen_at)
           SELECT $1,space_id,principal_user_id,'Desk','macos',$2,now(),now() FROM runs WHERE id=$3""",
        device,
        uuid4(),
        run,
    )
    details = [
        {"name": "computer", "text": "Desk"},
        {
            "name": "consent",
            "text": "Synthetic and the bots it hands work to want to work on Desk for this conversation. They can run programs as you, in any folder, and what they read there can steer them.",
        },
    ]
    for approved in (False, True):
        for client in (dotnet, py):
            calls = [uuid4(), uuid4()]
            await database.execute(
                """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,
                       tool_name,arguments,status,is_error,started_at)
                   SELECT id_value,r.space_id,r.principal_user_id,r.id,r.thread_id,$2,
                       'local.run','{"computer":"Desk"}','pending_approval',false,now()
                   FROM runs r CROSS JOIN unnest($1::uuid[]) id_value WHERE r.id=$3""",
                calls,
                tool,
                run,
            )
            await database.execute(
                """WITH r AS (UPDATE runs SET last_event_seq=last_event_seq+4 WHERE id=$1 RETURNING *)
                   INSERT INTO run_events(space_id,root_run_id,seq,run_id,thread_id,audience_user_id,type,data)
                   SELECT r.space_id,r.id,r.last_event_seq-4+2*(i.n-1)+step,r.id,r.thread_id,r.principal_user_id,
                     CASE step WHEN 1 THEN 'tool.requested' ELSE 'tool.approval_requested' END,
                     jsonb_build_object('toolCallId',i.id,'effect','allow','details',$3::jsonb)
                   FROM r CROSS JOIN unnest($2::uuid[]) WITH ORDINALITY AS i(id,n)
                   CROSS JOIN generate_series(1,2) step""",
                run,
                calls,
                json.dumps(details),
            )
            answer = await client.post(
                f"{space}/tool-calls/{calls[0]}/decision", json={"approved": approved}
            )
            assert answer.status_code == 200, (client is py, answer.status_code)
            assert (
                await database.fetchval(
                    "SELECT count(*) FROM tool_calls WHERE id=ANY($1::uuid[]) AND status=$2",
                    calls,
                    "approved" if approved else "denied",
                )
                == 2
            )
            assert await database.fetchval(
                "SELECT count(*) FROM connector_thread_approvals WHERE connector_id=$1 AND scope='folder'",
                device,
            ) == int(approved)
            current = f"{space}/runs/{run}"
            a, b = await dotnet.get(current), await py.get(current)
            assert same_response(a, b, 200), differences(a.json(), b.json())
            await database.execute(
                "DELETE FROM connector_thread_approvals WHERE connector_id=$1", device
            )


async def compare_waiting(
    database: asyncpg.Connection[asyncpg.Record],
    dotnet: httpx.AsyncClient,
    py: httpx.AsyncClient,
    space: str,
    run: UUID,
) -> None:
    """Read tied wait timestamps across the page boundary, including legacy null arguments."""
    await database.execute("UPDATE runs SET waiting_since=now() WHERE id=$1", run)
    message = uuid4()
    expected = "a" * 199 + "🌻"
    await database.execute(
        """INSERT INTO messages(id,space_id,audience_user_id,thread_id,position,role,author_user_id,parts)
           SELECT $1,space_id,principal_user_id,thread_id,1,'user',principal_user_id,$3::jsonb
           FROM runs WHERE id=$2""",
        message,
        run,
        json.dumps(
            [
                {"type": "text", "text": "  "},
                {"type": "text", "text": "\n " + expected + "extra\nignored"},
            ]
        ),
    )
    await database.execute("UPDATE runs SET trigger_message_id=$1 WHERE id=$2", message, run)
    identifiers = sorted(uuid4() for _ in range(31))
    await database.execute(
        """INSERT INTO tool_calls(id,space_id,audience_user_id,run_id,thread_id,tool_id,
               tool_name,arguments,status,is_error)
           SELECT item.id,r.space_id,r.principal_user_id,r.id,r.thread_id,t.id,
               t.name, CASE WHEN item.n=31 THEN 'null'::jsonb ELSE jsonb_build_object('number',item.n) END,
               'pending_approval',false
           FROM runs r CROSS JOIN unnest($2::uuid[]) WITH ORDINALITY item(id,n)
           JOIN tools t ON t.name=CASE WHEN item.n=1 THEN 'computer.ask_secret' ELSE 'local.run' END
           WHERE r.id=$1 AND t.space_id=r.space_id AND t.source_kind='builtin'""",
        run,
        identifiers,
    )
    path = space + "/runs/waiting"
    first, second = await dotnet.get(path), await py.get(path)
    assert same_response(first, second, 200), differences(first.json(), second.json())
    page = first.json()
    assert len(page["calls"]) == 30 and page["calls"][0]["kind"] == "secret"
    assert page["next"].endswith("." + identifiers[29].hex)
    for cursor in (page["next"], "0." + UUID(int=0).hex):
        first, second = (
            await dotnet.get(path, params={"after": cursor}),
            await py.get(path, params={"after": cursor}),
        )
        assert same_response(first, second, 200), differences(first.json(), second.json())
        if cursor == page["next"]:
            assert first.json()["next"] is None
            assert [entry["id"] for entry in first.json()["calls"]] == [str(identifiers[-1])]
        else:
            assert equal(first.json(), page)
    for suffix in ("?after=invalid", "?after=3155378976000000000." + identifiers[0].hex):
        assert same_response(await dotnet.get(path + suffix), await py.get(path + suffix), 400)
    for query in ("?waitingForMe=true", "?outcome=waiting&started=message"):
        path = space + "/runs" + query
        first, second = await dotnet.get(path), await py.get(path)
        assert same_response(first, second, 200), differences(first.json(), second.json())
        assert any(
            entry["id"] == str(run) and entry["waitingForCaller"] and entry["asked"] == expected
            for entry in first.json()["runs"]
        )
