# 0056. The Python server writes its own SQL in the tenant scope, on the schema Drover.Data made

- Status: Proposed in its pull request
- Date: 2026-12-19
- Source: [issue 1834](https://github.com/Forrest-Technologies/droverhand/issues/1834), [HANDOFF.md](../python-backend/HANDOFF.md), [engineering.md](../python-backend/engineering.md)
- Supersedes [0011](0011-repositories-and-services.md) for the Python server, and [0002](0002-isolation-in-postgresql.md) where it says an EF Core interceptor sets the identity. Part of [0055](0055-the-server-is-written-in-python.md).

## Context

The .NET data layer is EF Core in `Drover.Data`, and its migrations made the schema. The Python server has no EF Core, and psycopg's LGPL is outside the license allowlist. Until the port is verified, both servers must be able to run on the same database, so that a rollback to .NET finds a database it accepts.

## Decision

- The server reaches PostgreSQL through asyncpg, with SQL it writes by hand and parameters it binds. There is no ORM. The one value not bound is the tenant identity a scope sets: it travels in the same message as the scope's `BEGIN`, which cannot carry parameters, so each identifier is written into the text from a `UUID` object and anything else is refused.
- Tenant data is read and written only on the connection of a `TenantScope` (`backend/drover/data/tenancy.py`). Its first statement sets `drover.space_id` and `drover.user_id` with `set_config(..., true)`. Scopes do not nest, and the work rolls back unless it commits. The application role has `NOBYPASSRLS`.
- Queries live in the package that uses them: route modules, services and worker modules (for example `models/connections.py`, `threads/service.py`, `worker/`). `runs/repository.py` is the one repository module. Nothing checks where a query sits.
- A new database gets the SQL exported from the `Drover.Data` history (`backend/drover/schema/history.sql`), applied without the CLR, then the Python server's own migrations in `backend/drover/schema/python`. Those are recorded in `sys.python_migrations` and never in `__EFMigrationsHistory`, so the .NET server still reads its history as up to date. Each is additive, and every statement can run again. Readiness checks both histories (`backend/drover/data/migrations.py`).
- The isolation suite is ported: it reads the catalog, seeds every table and checks every `sys` function, against the same `GlobalTables.manifest` and `SystemFunctions.manifest` the .NET suite reads.

## Alternatives considered

- SQLAlchemy 2 async over asyncpg. Proposed in the plan and not adopted; no reason is recorded.
- psycopg. Rejected: its LGPL conflicts with the allowlist.
- Record Python migrations in `__EFMigrationsHistory`. Rejected: the .NET server would find a migration it does not know, and its readiness check would no longer read up to date after a rollback.

## Consequences

- If a later `Drover.Data` migration makes the same objects, it needs `IF NOT EXISTS` for `ix_runs_space_id_thread_id`, `ix_messages_space_id_thread_id_created_at` and table `sandbox_pointer_holds` with its constraints, and `DROP POLICY IF EXISTS` before its `space_isolation` policy.
- With no `IsolateBySpace`, a Python migration writes the `space_isolation` policy in SQL, as `20261219140000_SandboxPointerHolds.sql` does.
- Queries are spread across the package, which is the risk 0011 named: each one is a place to get tenancy or performance wrong. Row-level security, the scope and the isolation suite still fail closed.
- What 0011 still holds: the code that handles a request or a job opens the scope and the work inside shares it; there is no generic repository and no repository mocks; tests run against real PostgreSQL.
- What 0002 still holds: personal and shared spaces, `space_id` and audiences with composite foreign keys, a role that cannot bypass row-level security, transaction-local identity, cross-space work only through the audited `sys` functions in the manifest, and a suite that fails for any table without a policy.

## Reopen when

A tenancy or performance defect comes from a query outside a repository and the isolation suite did not catch it. Or the .NET backend is retired, and Python migrations no longer need to stay additive and outside the EF history.
