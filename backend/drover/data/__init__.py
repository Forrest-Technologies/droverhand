"""PostgreSQL access with fail-closed tenant transactions."""

from drover.data.jsonb import storable
from drover.data.migrations import (
    MigrationState,
    MigrationVerdict,
    migration_readiness_problem,
    read_migration_state,
)
from drover.data.outages import causes, database_was_away, statement_was_cancelled
from drover.data.pool import DatabasePool
from drover.data.roles import (
    APPLICATION_ROLE,
    DatabaseRole,
    UnsafeDatabaseRoleError,
    inspect_database_role,
    require_safe_runtime_role,
)
from drover.data.tenancy import (
    TenantContext,
    TenantScope,
    TenantScopeError,
    TenantWork,
    tenant_scope_is_open,
)

__all__ = [
    "APPLICATION_ROLE",
    "DatabasePool",
    "DatabaseRole",
    "MigrationState",
    "MigrationVerdict",
    "TenantContext",
    "TenantScope",
    "TenantScopeError",
    "TenantWork",
    "UnsafeDatabaseRoleError",
    "causes",
    "database_was_away",
    "inspect_database_role",
    "migration_readiness_problem",
    "read_migration_state",
    "require_safe_runtime_role",
    "statement_was_cancelled",
    "storable",
    "tenant_scope_is_open",
]
