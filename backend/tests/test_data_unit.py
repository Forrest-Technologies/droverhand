from uuid import UUID, uuid4

import pytest

from drover.data import (
    APPLICATION_ROLE,
    DatabaseRole,
    MigrationState,
    MigrationVerdict,
    TenantContext,
    UnsafeDatabaseRoleError,
    migration_readiness_problem,
    require_safe_runtime_role,
)


def test_tenant_context_accepts_space_user_user_only_and_setup() -> None:
    space_id = uuid4()
    user_id = uuid4()

    assert TenantContext(space_id, user_id) == TenantContext(space_id, user_id)
    assert TenantContext(user_id=user_id).space_id is None
    assert TenantContext() == TenantContext(space_id=None, user_id=None)


@pytest.mark.parametrize("field", ["space_id", "user_id"])
def test_tenant_context_rejects_empty_identifiers(field: str) -> None:
    values: dict[str, UUID] = {field: UUID(int=0)}
    with pytest.raises(ValueError, match="must not be empty"):
        TenantContext(**values)


@pytest.mark.parametrize(
    ("state", "verdict", "has_problem"),
    [
        (MigrationState(None, "002"), MigrationVerdict.NONE_APPLIED, True),
        (MigrationState("001", "002"), MigrationVerdict.BEHIND, True),
        (MigrationState("002", "002"), MigrationVerdict.UP_TO_DATE, False),
        (MigrationState("003", "002"), MigrationVerdict.AHEAD, True),
        (MigrationState("003", None), MigrationVerdict.AHEAD, True),
    ],
)
def test_migration_readiness_matches_the_dotnet_verdicts(
    state: MigrationState,
    verdict: MigrationVerdict,
    has_problem: bool,
) -> None:
    assert state.verdict is verdict
    assert (migration_readiness_problem(state) is not None) is has_problem


def test_runtime_role_requires_exact_unprivileged_application_role() -> None:
    require_safe_runtime_role(DatabaseRole(APPLICATION_ROLE, False, False))

    unsafe = (
        DatabaseRole("postgres", True, True),
        DatabaseRole(APPLICATION_ROLE, True, False),
        DatabaseRole(APPLICATION_ROLE, False, True),
        DatabaseRole("another_app", False, False),
    )
    for role in unsafe:
        with pytest.raises(UnsafeDatabaseRoleError, match="drover_app"):
            require_safe_runtime_role(role)
