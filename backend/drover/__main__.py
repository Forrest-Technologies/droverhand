"""Separate one-shot initialization and unprivileged API process."""

import argparse
import asyncio
import os
import sys
from collections.abc import Callable

import asyncpg

from drover.accounts.service import Accounts
from drover.app import create_app
from drover.config import (
    Database,
    MissingSettingError,
    ReferenceSettingError,
    accept_reference_names,
    require_settings,
    ticket_keys,
)
from drover.data import (
    DatabasePool,
    inspect_database_role,
    migration_readiness_problem,
    read_migration_state,
    require_safe_runtime_role,
)
from drover.data.pool import (
    API_ACQUIRE_SECONDS,
    API_POOL_SIZE,
    pool_size,
    worker_pool_size,
)
from drover.memory.registry import service_name as memory_service_name
from drover.memory.relay import RelaySettings, serve_relay
from drover.memory.watch import watch_memory
from drover.models.embeddings import EmbeddingOptions
from drover.policy import PolicyError
from drover.proxies import ProxySettingError, TrustedProxies
from drover.push.channel import Channel
from drover.sandboxes.host import SandboxSettingError, guarded_range, sandbox_host
from drover.sandboxes.network_guard import guard_connections
from drover.schema import (
    MIGRATION_IDS,
    PYTHON_MIGRATIONS,
    StartupMigration,
    initialize,
    migrate_at_start,
    startup_migration,
)
from drover.startup import (
    ListeningServer,
    SettingError,
    SetupCode,
    connection_limit,
    load_policy,
    migration_failure,
    server_config,
    setup_addresses,
    setup_announcement,
    unused_migration_settings,
)
from drover.throttle import RateLimits
from drover.upgrade.state import UpgradeRequired
from drover.upgrade.state import problem as upgrade_problem
from drover.vault import Vault
from drover.vault_protection import KeyProtectionError
from drover.websearch.searxng import SearchSettingError
from drover.websearch.tool import configured as web_search_configured
from drover.worker.host import serve
from drover.worker.options import RunOptions
from drover.worker.runtime import Runtime


async def run() -> int:
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--initialize-database", action="store_true")
    modes.add_argument("--reset-password", metavar="EMAIL")
    modes.add_argument("--worker", action="store_true")
    args = parser.parse_args()
    if args.initialize_database:
        await initialize(Database.load("postgres"), Database.load("drover_owner"), Database.load())
        return 0
    policy, protection = load_policy(os.environ)
    if not args.reset_password:
        mode = startup_migration(
            os.environ, allowed=policy.enabled("AllowMigrationCredentialInServer")
        )
        if mode is not StartupMigration.OFF:
            try:
                await migrate_at_start(mode)
            except UpgradeRequired:
                raise
            except (asyncpg.PostgresError, OSError, ValueError, RuntimeError, KeyError) as error:
                sys.stderr.write(migration_failure(mode, error))
                return 1
            sys.stderr.write(
                "The database migrations are current: pending ones were applied before the "
                f"server started ({mode.value}).\n"
            )
        if held := unused_migration_settings(os.environ, mode):
            sys.stderr.write(
                f"This serving process was given {', '.join(held)}, which only the one-off "
                "--initialize-database run needs and which can step around row-level security. "
                "Remove them from it, and set "
                "Drover__Policy__Rules__AllowMigrationCredentialInServer to false so the server "
                "refuses to start with them.\n"
            )
    config = Database.load()
    try:
        workers = RunOptions.load(os.environ).workers
        size = pool_size(os.environ, worker_pool_size(workers) if args.worker else API_POOL_SIZE)
        EmbeddingOptions.load(os.environ)
        # An unknown memory service stops the API and the worker here.
        memory_service_name(policy)
    except ValueError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    pool = await DatabasePool.open(
        config.dsn(),
        max_size=size,
        # A worker's runs wait their turn: nobody is left holding a request open for them.
        acquire_timeout_seconds=None if args.worker else API_ACQUIRE_SECONDS,
    )
    try:
        async with pool.acquire() as connection:
            require_safe_runtime_role(await inspect_database_role(connection))
            # Never serve .NET data that is not converted: its secrets would not open.
            if refusal := await upgrade_problem(connection):
                sys.stderr.write(refusal + "\n")
                return 1
            try:
                state = await read_migration_state(
                    connection, MIGRATION_IDS[-1], python=PYTHON_MIGRATIONS
                )
                problem = migration_readiness_problem(state)
            except (asyncpg.PostgresError, OSError, TimeoutError):
                problem = "The database migration state could not be checked."
            if problem:
                sys.stderr.write(problem + "\n")
                if args.worker or args.reset_password:
                    return 1
        if args.worker:
            await serve(Runtime(pool, Vault.load(protection), policy))
            return 0
        accounts = Accounts(pool)
        if args.reset_password:
            # Stricter than the reference, which writes the code to the log: here it is shown
            # only on a terminal, so it never lands in a collected container log.
            if not sys.stdout.isatty():
                sys.stderr.write(
                    "--reset-password shows a one-time code, so it needs a terminal. Run it "
                    "with one, for example docker compose exec or docker exec -it.\n"
                )
                return 1
            code = await accounts.issue_reset(args.reset_password)
            if not code:
                sys.stderr.write("No account has that email. Nothing was changed.\n")
                return 1
            sys.stdout.write(f"{code}\n")
            sys.stderr.write(
                "That is the password reset code for that account. It works once, within 15 "
                "minutes.\n"
            )
            return 0
        setup = SetupCode.load(os.environ) if await accounts.setup_open() else None
        # A malformed entry stops the server here, before it listens.
        proxies = TrustedProxies.load(os.environ)
        web_search_configured()
        relay = RelaySettings.load(os.environ, policy)
        if not proxies:
            sys.stderr.write(
                "No reverse proxy is trusted. Behind one, set Drover__Proxy__TrustedAddresses__0 "
                "to its address or network, or every person shares its address for the sign-in "
                "limit and every call to a routine shares one address limit.\n"
            )
        async with (
            watch_memory(policy, pool) as memory,
            sandbox_host(pool, policy, listen=True) as provider,
        ):
            vault = Vault.load(protection)
            connections = connection_limit()
            app = create_app(
                pool,
                ticket_keys(protection),
                vault=vault,
                policy=policy,
                schema_ready=problem is None,
                setup_code=setup.value if setup else None,
                sandbox_provider=provider,
                push=Channel.load(vault),
                proxies=proxies,
                limits=RateLimits.load(os.environ),
                max_streams=connections // 2,
                memory_relay=relay is not None,
                memory=memory,
            )
            settings = server_config(app, os.environ, connections)
            settings.load()
            # Ahead of everything, the trusted proxies included: a connection that arrived on a
            # sandbox network address is dropped by its socket's own address, before it is read.
            sandboxes = guarded_range(os.environ, has_provider=provider is not None)
            settings.http_protocol_class = guard_connections(
                settings.http_protocol_class, sandboxes
            )

            def announce(listening: list[tuple[str, int]]) -> None:
                if setup:
                    addresses = setup_addresses(os.getenv("DROVER_PUBLIC_URL"), listening)
                    sys.stderr.write(setup_announcement(setup, addresses))

            server = ListeningServer(settings, announce, stopping=app.state.stopping)
            options = EmbeddingOptions.load(os.environ)
            async with serve_relay(relay, pool, vault, policy, options, sandboxes):
                await server.serve()
            return 0 if server.started else 1
    finally:
        await pool.close()


def _loop_factory() -> Callable[[], asyncio.AbstractEventLoop] | None:
    """uvloop where it is installed, which is everywhere but Windows, else the standard loop."""
    try:
        import uvloop
    except ImportError:
        return None
    return uvloop.new_event_loop


def main() -> int:
    try:
        # Before anything reads the environment, so a reference server's names are honored.
        accept_reference_names(os.environ)
        require_settings(os.environ)
        return asyncio.run(run(), loop_factory=_loop_factory())
    except UpgradeRequired as refused:
        sys.stderr.write(f"Drover startup failed. {refused}\n")
        return 1
    except (
        MissingSettingError,
        ReferenceSettingError,
        ProxySettingError,
        PolicyError,
        SandboxSettingError,
        SettingError,
        KeyProtectionError,
        SearchSettingError,
    ) as error:
        sys.stderr.write(f"Drover startup failed. {error}\n")
        return 1
    except (KeyError, ValueError, OSError, asyncpg.PostgresError, RuntimeError) as error:
        sys.stderr.write(
            f"Drover startup failed ({type(error).__name__}). Check configuration and database state.\n"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
