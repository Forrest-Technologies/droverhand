"""Separate one-shot initialization and unprivileged API process."""

import argparse
import asyncio
import os
import sys

import asyncpg
import uvicorn

from drover.accounts.service import Accounts
from drover.app import create_app
from drover.config import Database, runtime_database, secret, ticket_keys
from drover.data import (
    DatabasePool,
    inspect_database_role,
    migration_readiness_problem,
    read_migration_state,
    require_safe_runtime_role,
)
from drover.policy import Policy
from drover.proxies import ProxySettingError, TrustedProxies
from drover.push.channel import Channel
from drover.sandboxes.host import sandbox_host
from drover.schema import MIGRATION_IDS, initialize
from drover.throttle import RateLimits
from drover.vault import Vault
from drover.worker.host import serve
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
    policy = Policy.load(os.environ)
    config = runtime_database()
    pool = await DatabasePool.open(config.dsn())
    try:
        async with pool.acquire() as connection:
            require_safe_runtime_role(await inspect_database_role(connection))
            try:
                state = await read_migration_state(connection, MIGRATION_IDS[-1])
                problem = migration_readiness_problem(state)
            except (asyncpg.PostgresError, OSError):
                problem = "The database migration state could not be checked."
            if problem:
                sys.stderr.write(problem + "\n")
                if args.worker:
                    return 1
        if args.worker:
            await serve(Runtime(pool, Vault.load(), policy))
            return 0
        accounts = Accounts(pool)
        if args.reset_password:
            if not sys.stdout.isatty():
                raise ValueError("A private operator terminal is required")
            code = await accounts.issue_reset(args.reset_password)
            if not code:
                return 1
            sys.stdout.write(f"{code}\n")
            return 0
        setup_code = None
        if await accounts.setup_open():
            setup_code = secret("DROVER_SETUP_CODE").replace("-", "").upper()
            if len(setup_code) < 12 or not setup_code.isascii() or not setup_code.isalnum():
                raise ValueError("Invalid setup code format")
        # A malformed entry stops the server here, before it listens.
        proxies = TrustedProxies.load(os.environ)
        if not proxies:
            sys.stderr.write(
                "No reverse proxy is trusted. Behind one, set Drover__Proxy__TrustedAddresses__0 "
                "to its address or network, or every person shares its address for the sign-in "
                "limit and every call to a routine shares one address limit.\n"
            )
        async with sandbox_host(pool, policy, listen=True) as provider:
            app = create_app(
                pool,
                ticket_keys(),
                vault=Vault.load(),
                policy=policy,
                setup_code=setup_code,
                sandbox_provider=provider,
                push=Channel.load(),
                proxies=proxies,
                limits=RateLimits.load(os.environ),
            )
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host=os.getenv("DROVER_BIND", "127.0.0.1"),
                    port=int(os.getenv("DROVER_PORT", "8080")),
                    # Forwarded headers are read by drover.proxies alone, from named proxies only.
                    proxy_headers=False,
                    access_log=False,
                    server_header=False,
                    limit_concurrency=256,
                    timeout_graceful_shutdown=30,
                )
            )
            await server.serve()
            return 0 if server.started else 1
    finally:
        await pool.close()


def main() -> int:
    try:
        return asyncio.run(run())
    except ProxySettingError as error:
        sys.stderr.write(f"Drover startup failed. {error}\n")
        return 1
    except (KeyError, ValueError, OSError, asyncpg.PostgresError, RuntimeError) as error:
        sys.stderr.write(
            f"Drover startup failed ({type(error).__name__}). Check configuration and database state.\n"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
