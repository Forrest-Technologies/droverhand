"""What the tenancy rules need to know about the database, read from pg_catalog.

The two manifests are read where the .NET suite keeps them, so both stacks enforce one list:
src/Drover.Data/GlobalTables.manifest and tests/Drover.Data.Tests/SystemFunctions.manifest.
"""

from __future__ import annotations

import enum
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import asyncpg

REPOSITORY = Path(__file__).resolve().parents[2]
GLOBAL_TABLES_MANIFEST = REPOSITORY / "backend" / "drover" / "schema" / "GlobalTables.manifest"
SYSTEM_FUNCTIONS_MANIFEST = (
    REPOSITORY / "backend" / "drover" / "schema" / "SystemFunctions.manifest"
)

APP_ROLE = "drover_app"
SYSTEM_ROLE = "drover_system"
SPACE_ID = "space_id"
AUDIENCE_USER_ID = "audience_user_id"
USER_ID = "user_id"
EVERYONE = "00000000-0000-0000-0000-000000000000"
PINNED_SEARCH_PATH = "search_path=pg_catalog, public, pg_temp"

Connection = asyncpg.Connection | asyncpg.pool.PoolConnectionProxy


class Ownership(enum.Enum):
    """The class a table belongs to, which decides the policy it needs (docs/architecture/02)."""

    UNCLASSIFIED = "unclassified"
    SPACE = "space"
    AUDIENCE = "space with audience"
    USER = "user"
    GLOBAL = "global"

    @property
    def is_space_owned(self) -> bool:
        return self in (Ownership.SPACE, Ownership.AUDIENCE)

    @property
    def is_tenant_owned(self) -> bool:
        return self in (Ownership.SPACE, Ownership.AUDIENCE, Ownership.USER)


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    type: str
    not_null: bool


@dataclass(frozen=True, slots=True)
class ForeignKey:
    name: str
    table: str
    columns: tuple[str, ...]
    parent: str
    parent_columns: tuple[str, ...]

    def includes(self, column: str) -> bool:
        """True when the key pairs ``column`` of the child with the same column of the parent."""
        return any(
            child == column and parent == column
            for child, parent in zip(self.columns, self.parent_columns, strict=True)
        )


@dataclass(frozen=True, slots=True)
class Shape:
    """One ordinary table in public: its columns, primary key and foreign keys."""

    name: str
    columns: Mapping[str, Column]
    primary_key: tuple[str, ...]
    foreign_keys: tuple[ForeignKey, ...]

    @property
    def quoted(self) -> str:
        return quote(self.name)

    def column(self, name: str) -> Column | None:
        return self.columns.get(name)


@dataclass(frozen=True, slots=True)
class Catalog:
    """The tables in public, the global tables of the manifest, and the class each other table is
    declared to have (by its seeder, as the .NET suite reads it from the entity's interface)."""

    shapes: Mapping[str, Shape]
    globals: Mapping[str, str | None] = field(default_factory=dict)
    declared: Mapping[str, Ownership] = field(default_factory=dict)
    audience_pinned_to_everyone: frozenset[str] = frozenset()

    def ownership(self, table: str) -> Ownership:
        if table in self.globals:
            return Ownership.GLOBAL
        return self.declared.get(table, Ownership.UNCLASSIFIED)

    def in_class(self, *classes: Ownership) -> list[str]:
        return sorted(name for name in self.shapes if self.ownership(name) in classes)

    def tenant_parents(self, table: str, *classes: Ownership) -> list[str]:
        """Parent tables of ``table`` in ``classes``, in foreign key order, each once."""
        seen: list[str] = []
        for key in self.shapes[table].foreign_keys:
            if (
                key.parent != table
                and key.parent not in seen
                and self.ownership(key.parent) in classes
            ):
                seen.append(key.parent)
        return seen

    def with_parent_in(self, table_class: Ownership, *parent_classes: Ownership) -> list[str]:
        return [
            name
            for name in self.in_class(table_class)
            if self.tenant_parents(name, *parent_classes)
        ]


def quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _manifest_words(path: Path) -> Iterator[list[str]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        content = line.split("#", 1)[0]
        if content.strip():
            yield content.split()


def read_global_tables(path: Path = GLOBAL_TABLES_MANIFEST) -> dict[str, str | None]:
    """Table name to entity class name (or None) for every line of GlobalTables.manifest."""
    return {words[0]: words[1] if len(words) > 1 else None for words in _manifest_words(path)}


def normalize_signature(signature: str) -> str:
    return signature.replace(" ", "")


def read_system_functions(path: Path = SYSTEM_FUNCTIONS_MANIFEST) -> list[str]:
    """Signatures as ``sys.name(argument types)`` with the spaces taken out."""
    return [normalize_signature("".join(words)) for words in _manifest_words(path)]


_TABLES = """
SELECT c.relname
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
"""

_COLUMNS = """
SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod) AS type, a.attnotnull
  FROM pg_attribute a
  JOIN pg_class c ON c.oid = a.attrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
   AND a.attnum > 0 AND NOT a.attisdropped
 ORDER BY c.relname, a.attnum
"""

_PRIMARY_KEYS = """
SELECT c.relname,
       ARRAY(SELECT a.attname::text FROM unnest(con.conkey) WITH ORDINALITY k(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
             ORDER BY k.ord) AS columns
  FROM pg_constraint con
  JOIN pg_class c ON c.oid = con.conrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE con.contype = 'p' AND n.nspname = 'public'
"""

_FOREIGN_KEYS = """
SELECT con.conname, child.relname AS child, parent.relname AS parent,
       ARRAY(SELECT a.attname::text FROM unnest(con.conkey) WITH ORDINALITY k(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
             ORDER BY k.ord) AS columns,
       ARRAY(SELECT a.attname::text FROM unnest(con.confkey) WITH ORDINALITY k(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.attnum
             ORDER BY k.ord) AS parent_columns
  FROM pg_constraint con
  JOIN pg_class child ON child.oid = con.conrelid
  JOIN pg_class parent ON parent.oid = con.confrelid
  JOIN pg_namespace n ON n.oid = child.relnamespace
 WHERE con.contype = 'f' AND n.nspname = 'public' AND NOT child.relispartition
 ORDER BY child.relname, con.conname
"""


async def read_catalog(
    connection: Connection,
    globals_: Mapping[str, str | None],
    declared: Mapping[str, Ownership],
) -> Catalog:
    names = [row["relname"] for row in await connection.fetch(_TABLES)]
    columns: dict[str, dict[str, Column]] = {name: {} for name in names}
    for row in await connection.fetch(_COLUMNS):
        columns[row["relname"]][row["attname"]] = Column(
            row["attname"], row["type"], row["attnotnull"]
        )
    keys = {row["relname"]: tuple(row["columns"]) for row in await connection.fetch(_PRIMARY_KEYS)}
    foreign: dict[str, list[ForeignKey]] = {name: [] for name in names}
    for row in await connection.fetch(_FOREIGN_KEYS):
        foreign[row["child"]].append(
            ForeignKey(
                row["conname"],
                row["child"],
                tuple(row["columns"]),
                row["parent"],
                tuple(row["parent_columns"]),
            )
        )
    shapes = {
        name: Shape(name, columns[name], keys.get(name, ()), tuple(foreign[name])) for name in names
    }
    pinned = frozenset(
        row["relname"]
        for row in await connection.fetch(
            """
            SELECT c.relname
              FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid
             WHERE c.relnamespace = 'public'::regnamespace AND con.contype = 'c'
               AND pg_get_constraintdef(con.oid) =
                   $1
            """,
            "CHECK ((audience_user_id = '00000000-0000-0000-0000-000000000000'::uuid))",
        )
    )
    return Catalog(shapes, dict(globals_), dict(declared), pinned)


# --- Audits: each returns one message per problem, so an empty list means the rule holds. ---


def tables_without_class(catalog: Catalog) -> list[str]:
    """Every table in public is global (listed in the manifest) or has exactly one seeder, which
    declares its class; every manifest line and every seeder names a table that exists."""
    problems = [
        f"Table '{name}' has no ownership class. Add a seeder for it to SEEDERS in "
        "tests/isolation_seeders.py, or list it in GlobalTables.manifest."
        for name in sorted(catalog.shapes)
        if catalog.ownership(name) is Ownership.UNCLASSIFIED
    ]
    problems += [
        f"Table '{name}' is in GlobalTables.manifest and also has a seeder; it needs one class."
        for name in sorted(catalog.globals)
        if name in catalog.declared
    ]
    problems += [
        f"Table '{name}' is in GlobalTables.manifest but not in the database."
        for name in sorted(catalog.globals)
        if name not in catalog.shapes
    ]
    problems += [
        f"Table '{name}' has a seeder but is not in the database."
        for name in sorted(catalog.declared)
        if name not in catalog.shapes
    ]
    return problems


def declared_class_mismatches(catalog: Catalog) -> list[str]:
    """The declared class agrees with the discriminator columns the table carries.

    A table with space_id belongs to a space; one with user_id and no space_id to a user. A table
    declared to belong to a space but carrying audience_user_id must pin that column to everyone
    (bot_schedules does, for its composite key to secrets): otherwise it is an audience table that
    would be left out of the audience checks.
    """
    problems = []
    for name in sorted(catalog.shapes):
        declared = catalog.ownership(name)
        shape = catalog.shapes[name]
        has_space = shape.column(SPACE_ID) is not None
        has_user = shape.column(USER_ID) is not None
        if declared is Ownership.UNCLASSIFIED:
            continue
        if declared is Ownership.GLOBAL:
            if has_space:
                problems.append(f"Global table '{name}' carries {SPACE_ID}.")
            continue
        if has_space and not declared.is_space_owned:
            problems.append(f"Table '{name}' carries {SPACE_ID} but is declared {declared.value}.")
        if not has_space and has_user and declared is not Ownership.USER:
            problems.append(
                f"Table '{name}' carries only {USER_ID} but is declared {declared.value}."
            )
        if not has_space and not has_user:
            problems.append(
                f"Table '{name}' carries no discriminator but is declared {declared.value}."
            )
        if (
            declared is Ownership.SPACE
            and shape.column(AUDIENCE_USER_ID) is not None
            and name not in catalog.audience_pinned_to_everyone
        ):
            problems.append(
                f"Table '{name}' carries {AUDIENCE_USER_ID} but is declared space-only and does "
                "not pin it to everyone. Declare it an audience table."
            )
    return problems


async def global_tables_without_entity_the_app_can_reach(
    connection: Connection, catalog: Catalog
) -> list[str]:
    problems = []
    for name, entity in sorted(catalog.globals.items()):
        if entity is not None:
            continue
        reachable = await connection.fetchval(
            "SELECT coalesce(has_table_privilege($1, to_regclass(quote_ident('public') || '.' "
            "|| quote_ident($2)), 'SELECT, INSERT, UPDATE, DELETE'), false)",
            APP_ROLE,
            name,
        )
        if reachable:
            problems.append(
                f"Global table '{name}' has no entity, so the app role must have no privilege on it."
            )
    return problems


async def row_security_not_forced(connection: Connection, catalog: Catalog) -> list[str]:
    rows = await connection.fetch(
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
        "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')"
    )
    state = {row["relname"]: (row["relrowsecurity"], row["relforcerowsecurity"]) for row in rows}
    problems = []
    for name in catalog.in_class(Ownership.SPACE, Ownership.AUDIENCE, Ownership.USER):
        enabled, forced = state.get(name, (False, False))
        if not enabled or not forced:
            problems.append(
                f"Table '{name}' must have row-level security enabled and forced "
                f"(enabled: {enabled}, forced: {forced})."
            )
    return problems


@dataclass(frozen=True, slots=True)
class _Requirement:
    description: str
    permissive: bool
    column: str
    functions: tuple[str, ...]

    def met_by(self, command: str, permissive: bool, using: str | None, check: str | None) -> bool:
        return (
            command == "*"
            and permissive == self.permissive
            and self._mentions(using)
            and self._mentions(check)
        )

    def _mentions(self, expression: str | None) -> bool:
        return (
            expression is not None
            and self.column in expression
            and all(function in expression for function in self.functions)
        )


def _requirements(table_class: Ownership) -> list[_Requirement]:
    found = []
    if table_class.is_space_owned:
        found.append(
            _Requirement(
                "a permissive policy for all commands matching space_id to the current space",
                True,
                SPACE_ID,
                ("current_space()",),
            )
        )
    if table_class is Ownership.AUDIENCE:
        found.append(
            _Requirement(
                "a restrictive policy for all commands limiting audience_user_id to everyone "
                "or the current user",
                False,
                AUDIENCE_USER_ID,
                ("everyone()", "current_user_id()"),
            )
        )
    if table_class is Ownership.USER:
        found.append(
            _Requirement(
                "a permissive policy for all commands matching user_id to the current user",
                True,
                USER_ID,
                ("current_user_id()",),
            )
        )
    return found


async def incomplete_policies(connection: Connection, catalog: Catalog) -> list[str]:
    rows = await connection.fetch(
        """
        SELECT c.relname, p.polcmd::text AS command, p.polpermissive,
               pg_get_expr(p.polqual, p.polrelid) AS using,
               pg_get_expr(p.polwithcheck, p.polrelid) AS check
          FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid
         WHERE c.relnamespace = 'public'::regnamespace
        """
    )
    problems = []
    for name in catalog.in_class(Ownership.SPACE, Ownership.AUDIENCE, Ownership.USER):
        own = [row for row in rows if row["relname"] == name]
        for requirement in _requirements(catalog.ownership(name)):
            if not any(
                requirement.met_by(row["command"], row["polpermissive"], row["using"], row["check"])
                for row in own
            ):
                problems.append(f"Table '{name}' lacks {requirement.description}.")
    return problems


def nullable_discriminators(catalog: Catalog) -> list[str]:
    needed = {
        Ownership.SPACE: (SPACE_ID,),
        Ownership.AUDIENCE: (SPACE_ID, AUDIENCE_USER_ID),
        Ownership.USER: (USER_ID,),
    }
    problems = []
    for name in sorted(catalog.shapes):
        shape = catalog.shapes[name]
        for column_name in needed.get(catalog.ownership(name), ()):
            column = shape.column(column_name)
            if column is None:
                problems.append(f"Table '{name}' has no column {column_name}.")
            elif column.type != "uuid":
                problems.append(f"Column {name}.{column_name} must be uuid, not {column.type}.")
            elif not column.not_null:
                problems.append(f"Column {name}.{column_name} must be NOT NULL.")
    return problems


def foreign_keys_outside_the_space(catalog: Catalog) -> list[str]:
    return [
        f"Foreign key '{key.name}' from '{key.table}' to '{key.parent}' does not include "
        f"{SPACE_ID}."
        for shape in catalog.shapes.values()
        for key in shape.foreign_keys
        if catalog.ownership(key.table).is_space_owned
        and catalog.ownership(key.parent).is_space_owned
        and not key.includes(SPACE_ID)
    ]


def foreign_keys_without_audience(catalog: Catalog) -> list[str]:
    return [
        f"Foreign key '{key.name}' from '{key.table}' to '{key.parent}' does not include "
        f"{AUDIENCE_USER_ID}."
        for shape in catalog.shapes.values()
        for key in shape.foreign_keys
        if catalog.ownership(key.parent) is Ownership.AUDIENCE
        and not key.includes(AUDIENCE_USER_ID)
    ]


async def app_role_weaknesses(connection: Connection) -> list[str]:
    problems = []
    row = await connection.fetchrow(
        "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolreplication "
        "FROM pg_roles WHERE rolname = $1",
        APP_ROLE,
    )
    if row is None:
        return [f"Role {APP_ROLE} does not exist."]
    for attribute, column in (
        ("SUPERUSER", "rolsuper"),
        ("BYPASSRLS", "rolbypassrls"),
        ("CREATEDB", "rolcreatedb"),
        ("CREATEROLE", "rolcreaterole"),
        ("REPLICATION", "rolreplication"),
    ):
        if row[column]:
            problems.append(f"Role {APP_ROLE} has {attribute}.")
    for catalog_name, column in (
        ("pg_class", "relowner"),
        ("pg_proc", "proowner"),
        ("pg_namespace", "nspowner"),
        ("pg_type", "typowner"),
        ("pg_database", "datdba"),
    ):
        owned = await connection.fetchval(
            f"SELECT count(*) FROM pg_catalog.{catalog_name} "  # noqa: S608 - fixed identifiers
            f"WHERE {column} = (SELECT oid FROM pg_roles WHERE rolname = $1)",
            APP_ROLE,
        )
        if owned:
            problems.append(
                f"Role {APP_ROLE} owns {owned} row(s) of {catalog_name}; it must own nothing."
            )
    for row in await connection.fetch(
        """
        SELECT 'schema ' || nspname AS what FROM pg_namespace
         WHERE nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema'
           AND has_schema_privilege($1, oid, 'CREATE')
        UNION ALL
        SELECT 'database ' || current_database() || ' (create)'
         WHERE has_database_privilege($1, current_database(), 'CREATE')
        UNION ALL
        SELECT 'database ' || current_database() || ' (temporary tables)'
         WHERE has_database_privilege($1, current_database(), 'TEMPORARY')
        """,
        APP_ROLE,
    ):
        problems.append(f"Role {APP_ROLE} can create in {row['what']}.")
    for row in await connection.fetch(
        """
        SELECT granted.rolname FROM pg_auth_members m
          JOIN pg_roles member ON member.oid = m.member
          JOIN pg_roles granted ON granted.oid = m.roleid
         WHERE member.rolname = $1
        """,
        APP_ROLE,
    ):
        problems.append(f"Role {APP_ROLE} is a member of {row['rolname']}.")
    return problems


async def read_sys_signatures(connection: Connection) -> list[str]:
    rows = await connection.fetch(
        """
        SELECT 'sys.' || p.proname || '(' || array_to_string(p.proargtypes::regtype[], ',') || ')'
               AS signature
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'sys'
         ORDER BY 1
        """
    )
    return [normalize_signature(row["signature"]) for row in rows]


def system_function_drift(actual: Sequence[str], manifest: Sequence[str]) -> list[str]:
    problems = [
        f"Function {signature} is in schema sys but not in SystemFunctions.manifest."
        for signature in actual
        if signature not in manifest
    ]
    problems += [
        f"Function {signature} is in SystemFunctions.manifest but not in schema sys."
        for signature in manifest
        if signature not in actual
    ]
    problems += [
        f"Function {signature} is listed more than once in SystemFunctions.manifest."
        for signature in sorted(set(manifest))
        if manifest.count(signature) > 1
    ]
    return problems


# Helpers that read the transaction's own settings. They run as the caller, so they bypass nothing.
INVOKER_HELPERS = frozenset({"current_space", "current_user_id", "everyone"})


async def system_function_rule_breaks(connection: Connection) -> list[str]:
    """Every sys function that bypasses row-level security is owned by the system role, runs as
    its owner with a pinned search_path, and is executable by the app role but not by PUBLIC.
    The only other sys functions are the invoker helpers that read the transaction's settings."""
    rows = await connection.fetch(
        """
        SELECT p.proname, pg_get_userbyid(p.proowner) AS owner, p.prosecdef,
               coalesce(p.proconfig, ARRAY[]::text[]) AS config,
               EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
                        WHERE a.grantee = 0) AS public_execute,
               has_function_privilege($1, p.oid, 'EXECUTE') AS app_execute
          FROM pg_proc p
         WHERE p.pronamespace = 'sys'::regnamespace
         ORDER BY p.proname
        """,
        APP_ROLE,
    )
    problems = []
    for row in rows:
        name = row["proname"]
        if row["public_execute"]:
            problems.append(f"sys.{name} is executable by PUBLIC.")
        if not row["app_execute"]:
            problems.append(f"sys.{name} is not executable by {APP_ROLE}.")
        if row["owner"] == APP_ROLE:
            problems.append(f"sys.{name} is owned by {APP_ROLE}.")
        if name in INVOKER_HELPERS:
            if row["prosecdef"]:
                problems.append(
                    f"sys.{name} is a settings helper and must not be SECURITY DEFINER."
                )
            continue
        if not row["prosecdef"]:
            problems.append(f"sys.{name} is not SECURITY DEFINER.")
        if row["owner"] != SYSTEM_ROLE:
            problems.append(f"sys.{name} is owned by {row['owner']}, not {SYSTEM_ROLE}.")
        if PINNED_SEARCH_PATH not in row["config"]:
            problems.append(f"sys.{name} does not pin '{PINNED_SEARCH_PATH}'.")
    return problems


@dataclass(frozen=True, slots=True)
class GrantContract:
    """Privileges the app role is expected to hold, declared apart from the installed grants.

    Ported from AppGrantContract.cs. ``update_columns`` None means a table-wide UPDATE.
    """

    append_only: bool = False
    update_columns: tuple[str, ...] | None = None
    allow_delete: bool = True
    allow_insert: bool = True

    def allows_table_privilege(self, privilege: str) -> bool:
        return {
            "SELECT": True,
            "INSERT": self.allow_insert,
            "UPDATE": not self.append_only and self.update_columns is None,
            "DELETE": not self.append_only and self.allow_delete,
        }.get(privilege, False)

    def allows_column_update(self, column: str) -> bool:
        return not self.append_only and (
            self.update_columns is None or column in self.update_columns
        )

    @property
    def cannot_update(self) -> bool:
        return not self.append_only and self.update_columns == ()


_THREAD_UPDATE_COLUMNS = (
    "id", "space_id", "audience_user_id", "bot_id", "project_id", "title", "origin",
    "last_activity_at", "archived_at", "is_main", "summary", "summary_through_position",
    "summary_updated_at", "model", "model_connection_id", "reasoning_effort", "web_search",
    "context_from_position", "summary_wanted_at", "starts_from_summary", "title_attempted",
)  # fmt: skip

GRANT_CONTRACTS: Mapping[str, GrantContract] = {
    "audit_log": GrantContract(append_only=True),
    "user_profiles": GrantContract(allow_delete=False),
    "message_reactions": GrantContract(update_columns=()),
    "pending_file_deletions": GrantContract(update_columns=("id", "cleanup_claim_until")),
    "pending_upload_deletions": GrantContract(
        update_columns=("id", "cleanup_claim_until"), allow_insert=False
    ),
    "threads": GrantContract(update_columns=_THREAD_UPDATE_COLUMNS),
}


def grant_contract(table: str) -> GrantContract:
    return GRANT_CONTRACTS.get(table, GrantContract())


_TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")


async def app_grant_drift(connection: Connection, catalog: Catalog) -> list[str]:
    tables = [
        name
        for name in sorted(catalog.shapes)
        if catalog.ownership(name).is_tenant_owned or name == "user_profiles"
    ]
    granted = {
        (row["relname"], row["privilege"])
        for row in await connection.fetch(
            """
            SELECT c.relname, p.privilege
              FROM pg_class c
             CROSS JOIN unnest($2::text[]) p(privilege)
             WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY($3::text[])
               AND has_table_privilege($1, c.oid, p.privilege)
            """,
            APP_ROLE,
            list(_TABLE_PRIVILEGES),
            tables,
        )
    }
    columns = {
        (row["relname"], row["attname"], row["privilege"])
        for row in await connection.fetch(
            """
            SELECT c.relname, a.attname, p.privilege
              FROM pg_attribute a
              JOIN pg_class c ON c.oid = a.attrelid
             CROSS JOIN (VALUES ('UPDATE'), ('REFERENCES')) p(privilege)
             WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY($2::text[])
               AND a.attnum > 0 AND NOT a.attisdropped
               AND has_column_privilege($1, c.oid, a.attnum, p.privilege)
            """,
            APP_ROLE,
            tables,
        )
    }
    problems = []
    for name in tables:
        expected = grant_contract(name)
        for privilege in _TABLE_PRIVILEGES:
            actual = (name, privilege) in granted
            if actual != expected.allows_table_privilege(privilege):
                problems.append(f"Table '{name}' has unexpected {privilege} privilege: {actual}.")
        shape = catalog.shapes[name]
        for column in shape.columns:
            for privilege in ("UPDATE", "REFERENCES"):
                actual = (name, column, privilege) in columns
                allowed = privilege == "UPDATE" and expected.allows_column_update(column)
                if actual != allowed:
                    problems.append(
                        f"Column '{name}.{column}' has unexpected {privilege} privilege: {actual}."
                    )
        problems += [
            f"Table '{name}' is missing expected UPDATE column '{column}'."
            for column in expected.update_columns or ()
            if shape.column(column) is None
        ]
    return problems
