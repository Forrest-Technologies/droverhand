# 4. Tenancy, row-level security, and bot permissions

Two layers, kept separate on purpose:

| Layer | Separates | Enforced by | Fails how |
| --- | --- | --- | --- |
| 1. Tenancy | One user from another, and one group from another. Every user has a personal space; a shared space is a group; inside a group, private rows belong to one user. | PostgreSQL row-level security | Zero rows, or a database error |
| 2. Bot permissions | One bot from another inside a space | The engine, backed by constraints and one SQL function | A refused tool call |

A bug in layer 2 can let a bot overreach inside its own space. It cannot cross a space boundary, because layer 1 does not depend on application code being right.

The SQL and the EF Core mechanism in this section were run against PostgreSQL 16 and EF Core 10 with Npgsql while writing this document, with a connection pool of one. The observed results are quoted where they matter.

---

## Layer 1: tenancy

### Roles

| Role | Login | Attributes | Used for |
| --- | --- | --- | --- |
| `drover_owner` | Migrator only | Owns the schema and tables | Migrations. Never used to serve a request. |
| `drover_app` | Yes | `NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE`, owns nothing | Every request and every background job |
| `drover_system` | No | `BYPASSRLS`, table privileges granted one by one | Owns the functions in schema `sys`. Nobody can log in as it or `SET ROLE` to it. |

`DatabaseBootstrap` creates the roles and the schema-level grants. It runs before the migrations, over a superuser connection (granting `BYPASSRLS` needs one), holds an advisory lock, and is safe to run again from several servers at once. `drover_owner` is made a member of `drover_system` so that a migration can hand a `sys` function to it. `drover_owner` creates the `sys` schema's functions, so it owns the schema; `drover_app` has `USAGE` on `sys` and on `public`, and `drover_owner` alone has `CREATE`. `PUBLIC` has no privileges on the database, `public`, or `sys`, which also takes away temporary tables.

`drover_app` has `SELECT, INSERT, UPDATE, DELETE` on mutable tenant tables unless a special case below narrows it. `audit_log` is append-only: only `SELECT, INSERT` are granted. `threads` permits `UPDATE` only on `id`, `space_id`, `audience_user_id`, `bot_id`, `title`, `origin`, `last_activity_at`, `archived_at`, and `is_main`. No tenant table permits `TRUNCATE`. The isolation suite checks these declared grants independently of the catalog, alongside behavioral isolation checks. The role has `EXECUTE` on `sys` functions, and nothing else. It cannot create objects, alter tables, or change policies. Observed: `ALTER TABLE threads DISABLE ROW LEVEL SECURITY` as `drover_app` returns "must be owner of table threads", and `SET ROLE drover_system` returns "permission denied".

### Policies

Two helper functions read the transaction's identity. They return null when nothing is set, and a comparison with null is never true, so an unset context sees nothing.

```sql
CREATE FUNCTION sys.current_space() RETURNS uuid LANGUAGE sql STABLE
  AS $$ SELECT nullif(current_setting('drover.space_id', true), '')::uuid $$;

CREATE FUNCTION sys.current_user_id() RETURNS uuid LANGUAGE sql STABLE
  AS $$ SELECT nullif(current_setting('drover.user_id', true), '')::uuid $$;
```

Every space-owned table gets exactly this, emitted by one migration helper so it cannot be written slightly wrong by hand:

```sql
ALTER TABLE threads ENABLE ROW LEVEL SECURITY;
ALTER TABLE threads FORCE ROW LEVEL SECURITY;

CREATE POLICY space_isolation ON threads FOR ALL
  USING      (space_id = sys.current_space())
  WITH CHECK (space_id = sys.current_space());
```

`FORCE` makes the policy apply to the table owner too. `USING` filters what can be read, updated, or deleted. `WITH CHECK` rejects inserting a row for another space or moving a row into one.

Tables with an audience (`threads`, `messages`, `message_reactions`, `run_events`, `tool_calls`, `files`, `secrets`, `tool_connection_credentials`, `model_connection_credentials`, `oauth_flows`, `memories`, `rule_suggestions`, `skill_proposals`, `dreams`, `connectors`, `connector_jobs`, `connector_thread_approvals`, `connector_bots`) add a restrictive policy, which is combined with the first using AND. `sys.everyone()` returns the all-zero UUID.

```sql
CREATE POLICY audience ON threads AS RESTRICTIVE FOR ALL
  USING      (audience_user_id IN (sys.everyone(), sys.current_user_id()))
  WITH CHECK (audience_user_id IN (sys.everyone(), sys.current_user_id()));
```

So the rule the owner asked for holds in the database: **a row is reachable by its user, or by the group when it is not private to a user.** In a personal space the group is one person, so the two rules coincide.

Children inherit the audience through their foreign key:

```sql
FOREIGN KEY (space_id, thread_id, audience_user_id)
  REFERENCES threads (space_id, id, audience_user_id) ON UPDATE CASCADE
```

Observed on PostgreSQL 16, two users in one space, connected as `drover_app`:

A terminal handoff note uses the same audience table. Its target thread is the run principal's private main conversation
with the receiving bot, and the note message inherits that audience through the `messages` foreign key. The delegated
conversation can still keep the root thread's wider audience, but no reader of that conversation gains access to the
target bot's private main conversation.

A conversation reference is resolved at send time under the sender's own tenant and audience policies. A thread the
sender cannot see is not found, and the message is refused; the stored excerpt stays server-side and is not returned by
the message API. The part keeps the conversation id and its title at the time, so a later reader who cannot see the
conversation sees the title and no link, and the conversation itself stays unreadable. A later run on a shared
conversation gives its model no excerpt unless the run's own person can see the referenced conversation; the reference
says only that the conversation is not available. A bot mention is resolved in the sender's space and checked with
the same rule as starting a conversation with that bot, both when the message is sent and before the recipient starts.
It is a request from the person, so the original bot needs no delegation grant. The recipient uses its own effective
grants; no grant is copied or widened. Recent conversation context and the returned answer are quoted reference data,
mark the reading run as tainted, and never become system instructions. The recipient's terminal handoff note remains
private to the person who made the request, even when the original conversation is shared.

| Action | Result |
| --- | --- |
| User 2 lists threads and messages | Sees the shared thread only. User 1's private thread and its message do not exist for them. |
| A message is inserted with a wider audience than its thread | Foreign key error |
| User 2 inserts a row addressed to user 1 | Error, "new row violates row-level security policy audience" |
| User 1 shares the private thread | One `UPDATE`; the cascade updates the messages under forced row-level security; user 2 then sees both |

`rule_suggestions` is a suggestion of a rule, made from a person's own message: only the person who wrote the message ever sees it. It inherits the thread's audience like a message does, and the server sends it only to its author; nobody else is told it exists ([03-run-lifecycle.md](03-run-lifecycle.md#rules)).

The migration helper `IsolateBySpace(table, audience: true)` emits both policies.

User-owned tables (`user_sessions`, `push_subscriptions`, `user_appearance`) use `user_id = sys.current_user_id()` alone. `user_appearance` stores one theme id, mode and accent for the account, outside any space route. Special cases, each written out in the migration and each covered by a named test:

| Table | Policy |
| --- | --- |
| `threads` | The two policies above, plus a check constraint `audience_user_id IN (sys.everyone(), owner_user_id)`, and no `UPDATE` privilege on `owner_user_id` for the app role |
| `spaces` | `id = sys.current_space()`, all commands. A space is created in a transaction whose space is already the new id. |
| `memberships` | `IsolateBySpace` (space match, all commands), plus a second policy for select only: `user_id = sys.current_user_id()`. Permissive policies combine with OR, so a user lists their own memberships before a space is chosen, and writes need the space. |
| `users` | Select own row only. Insert and update own row only (`id = sys.current_user_id()`); the app role has no `DELETE` privilege. |
| `user_profiles` | Self-only insert, update and own reads; no DELETE privilege, because every Identity user requires its profile. A SELECT-only policy additionally exposes profiles of members of the current space, provided the caller is also a member. Only `user_id` and `display_name` live here, never Identity credentials or contact details. |
| `user_claims`, `user_logins`, `user_tokens` | The rest of the ASP.NET Core Identity tables, renamed. `IsolateByUser`: `user_id = sys.current_user_id()`. No passkey table until passkeys are offered (Phase 2). |

| `audit_log` | Space match; `drover_app` has no `UPDATE` or `DELETE` privilege |
| `message_reactions` | Space and audience match (`IsolateBySpace(audience: true)`), and the app role has `SELECT`, `INSERT`, and `DELETE` only. A reaction is added or removed, never rewritten. |
| `files` | The space and audience policies. A project file is shared, so audience alone would let every member write it. Trigger `trg_files_project_insert / trg_files_project_update / trg_files_project_delete` allows a project-file insert, update, or delete only for an owner or admin, and on delete it returns the file's quota and inserts `pending_file_deletions`. |
| `pending_file_deletions` | Space match (`IsolateBySpace`) with `UPDATE` limited to `(id, cleanup_claim_until)`. Trigger `trg_pending_file_deletions_access` restricts inserts, updates, and deletes to owners, admins, and `drover_system`, requires `storage_key` on insert to match `{space_id}/{id}`, and forbids modifying anything except `cleanup_claim_until`. |
| `pending_upload_deletions` | Space and audience match (`IsolateBySpace(audience: true)`), no app `INSERT`, and `UPDATE` limited to `(id, cleanup_claim_until)`. Only the guarded delete trigger on the real `public.files` table inserts a receipt. Another trigger permits a self-update of `id` for the generic isolation control but rejects any actual identity change. The app may claim and delete only a receipt visible in its current space and audience. |
| `file_byte_reservations` | Space match (`IsolateBySpace`). Trigger `trg_file_byte_reservations_access` restricts writes to owners, admins, and `drover_system`, rejects visible stored or pending file identities, and prevents identity changes. Expired holds are reclaimed only on administrator project-upload paths; member attachment uploads leave them charged until that cleanup. |

In C# the helpers are extensions on `MigrationBuilder`, following the guide's preference for extension builders. They live in `Drover.Data.Tenancy`, not in the `Migrations` folder, because `.editorconfig` treats that folder as generated code:

```csharp
public static MigrationBuilder IsolateBySpace(this MigrationBuilder migration, string table, bool audience = false);
public static MigrationBuilder IsolateByUser(this MigrationBuilder migration, string table);
```

`IsolateBySpace` enables and forces row-level security, creates `space_isolation`, creates `audience` when asked, and grants `SELECT, INSERT, UPDATE, DELETE` to `drover_app`. `IsolateByUser` does the same with `user_isolation` on `user_id`. `table` is always a compile-time table name from a migration, never user input.

### Setting the tenant: EF Core and connection pooling

The rule: **all tenant data access happens inside an explicit transaction, and the transaction's first statement sets the identity with `set_config(..., true)`.** The third argument makes the setting local to the transaction. PostgreSQL discards it at commit or rollback, so nothing can travel with a pooled connection.

How it is wired:

1. `TenantContext` is a scoped service holding the space id and user id. It is set once per request by middleware after authentication and membership check, and once per job by the worker. It refuses to change space once set.
2. `TenantTransactionInterceptor` is an EF Core `DbTransactionInterceptor`. When any transaction starts on the context, it runs the `set_config` statement on that transaction before anything else.
3. `TenantGuardInterceptor` is a `DbCommandInterceptor` that throws when a command runs with no transaction. Forgetting the transaction is a loud failure in development, and would return zero rows anyway.
4. `DroverDbContext` is registered by `AddDroverData` with `AddDbContext` (scoped), not `AddDbContextPool`. Pooled contexts share interceptors across scopes; a scoped context gets the interceptor for its own `TenantContext`. Database connections are still pooled by Npgsql.

```csharp
namespace Drover.Data;

public sealed class TenantTransactionInterceptor(TenantContext tenant) : DbTransactionInterceptor
{
    #region Private Fields

    private const string SetTenantSql =
        "SELECT set_config('drover.space_id', @space, true), set_config('drover.user_id', @user, true)";

    #endregion

    #region Public Methods

    public override async ValueTask<DbTransaction> TransactionStartedAsync(
        DbConnection connection,
        TransactionEndEventData eventData,
        DbTransaction result,
        CancellationToken cancellationToken = default)
    {
        await using var command = BuildSetTenantCommand(connection, result);
        await command.ExecuteNonQueryAsync(cancellationToken);
        return result;
    }

    public override DbTransaction TransactionStarted(
        DbConnection connection,
        TransactionEndEventData eventData,
        DbTransaction result) =>
        throw new NotSupportedException("Tenant transactions are opened asynchronously.");

    #endregion

    #region Private Methods

    private DbCommand BuildSetTenantCommand(DbConnection connection, DbTransaction transaction)
    {
        var command = connection.CreateCommand();
        command.Transaction = transaction;
        command.CommandText = SetTenantSql;
        command.Parameters.Add(new NpgsqlParameter("space", tenant.SpaceId?.ToString() ?? string.Empty));
        command.Parameters.Add(new NpgsqlParameter("user", tenant.UserId?.ToString() ?? string.Empty));
        return command;
    }

    #endregion
}
```

The overridden method keeps EF Core's own name, `TransactionStartedAsync`. `CODE_STYLE.md` bans the suffix on DroverHand's methods; an override cannot rename its base member, and analyzer `DRV0001` exempts overrides and interface implementations for that reason.

Callers do not use the interceptor directly. A service opens a `TenantScope` and calls repositories inside it. Repositories never open or commit one:

```csharp
await using var work = await tenantScope.Begin(cancellationToken);
var thread = await threads.GetThread(threadId, cancellationToken);
thread.Title = title;
await work.Commit(cancellationToken);
```

`Begin` returns a `TenantWork`. `Commit` saves the tracked changes and then commits; disposing without committing rolls back and clears all tracked entities, including changes accepted by a prior SaveChanges in the rolled-back transaction. A failed commit is also uncommitted, so disposal clears its tracking before another scope reuses the context. Successful scopes retain tracking. Scopes do not nest. The context also sets `AutoTransactionBehavior.Never`, so `SaveChanges` never opens a transaction of its own: only a `TenantScope` opens one, and a request that touches no tenant data opens none.

API endpoints get this from an endpoint filter that opens the scope before the handler and commits after it, so most handlers contain no transaction code. Streaming endpoints and workers open short scopes themselves.

**Observed with a pool of exactly one connection**, reused for every call:

| Call | Result |
| --- | --- |
| Count threads as space A | 1 |
| Count threads as space B, same physical connection | 1 |
| Count threads with no tenant set | 0 |
| Query outside a transaction | Throws "Tenant data was queried outside a tenant transaction" |
| Space A inserts a row with space B's id | PostgreSQL error 42501, "new row violates row-level security policy" |

The same results held with Npgsql's `No Reset On Close=true`, which disables the pool's own state reset. Isolation does not rely on the pool cleaning up.

In the Python server a scope sets the identity without a round trip for it: `ScopedConnection` (`backend/drover/data/connections.py`) sends the `set_config` statement in the same message as the scope's `BEGIN`. asyncpg still starts the transaction, so its own state stays right and a transaction inside a scope is a savepoint. A message with several statements cannot carry parameters, so this is the one place where values are written into SQL text. Each is a `UUID` object, or refused, and is written from its 128-bit number, so nothing a caller wrote reaches the text. If the message fails or is cancelled at any point, the scope ends whatever transaction the server still holds before the connection goes back to the pool, and the identity ends with it.

In the Python server a scope still leaves its connection reset, without a round trip for it: `ScopedConnection` (`backend/drover/data/connections.py`) sends the pool's reset in the same message as the scope's `COMMIT` or `ROLLBACK`. The pool resets on release unless that reset was the last thing the session did, so a failed ending, a cancel, or any later statement gets the ordinary reset. Only a `TenantScope` asks for this. A connection taken for session state (an advisory lock, a listener) keeps it across transactions.

Settings that interact, and the decision for each:

| Setting | Decision | Reason |
| --- | --- | --- |
| EF Core retrying execution strategy | Off | It rejects user-started transactions unless wrapped, and replays the whole delegate. Retries belong at the job level, where the run engine already has them. |
| Npgsql multiplexing | Off | Its current status could not be verified, and it does not suit explicit transactions. |
| `No Reset On Close` | Left at the default (reset on) | A second line of defense that costs nothing |
| External pooler in transaction mode | Compatible | The identity never outlives the transaction |
| EF Core global query filters on `space_id` | Not used | One mechanism, tested hard. A filter can be bypassed with `IgnoreQueryFilters`; a policy cannot. |
| `SaveChanges` opening its own transaction | Off (`AutoTransactionBehavior.Never`) | An implicit transaction would start with an empty tenant. Outside a scope the guard throws instead. |
| Stamping `space_id` on insert | A `SaveChanges` interceptor fills `SpaceId` on new `ISpaceOwned` entities from `TenantContext` | Convenience only. `WITH CHECK` is what enforces it. |

### Cross-tenant work: the `sys` path

Some work must look across spaces: claiming jobs, finding a user at sign-in, cleanup. It goes through functions in schema `sys`, and nowhere else.

Rules for a `sys` function:

1. Owned by `drover_system`, `SECURITY DEFINER`, with `SET search_path = pg_catalog, public, pg_temp` pinned (`pg_temp` last, so a temporary object cannot shadow a table), and every table name in the body schema-qualified.
2. Does one narrow thing and returns the minimum: ids, not rows. `claim_runs` returns `(run_id, space_id, principal_user_id)`; the worker then opens a normal tenant scope and reads the run under row-level security.
3. `EXECUTE` revoked from `PUBLIC`, granted to `drover_app`.
4. Writes one row to `sys.audit`: function, caller, time, row count. The exceptions are `find_call_routine` and `connector_for_pairing_code`, which an unauthenticated caller can reach; each writes its row only when it found a match. `is_server_owner` writes none: it answers yes or no about the caller.
5. Listed in `tests/Drover.Data.Tests/SystemFunctions.manifest`. A test compares the manifest with the catalog. Adding, removing, or changing the signature of a `sys` function without editing the manifest fails the build, which puts every change to the bypass surface in front of a reviewer.

Initial set:

| Function | Purpose |
| --- | --- |
| `sys.claim_runs(worker, limit)` | Lease runnable runs across spaces. Claimable: a root run that is `queued`, or `running` with an expired lease (its `attempt` goes up by one), or `waiting` with no `pending_approval` tool call anywhere in its tree, or `waiting` with a cancel request. The lease is 45 seconds. For the last case the function reads one more column, `runs.cancel_requested_at`, and `drover_system` is granted `SELECT` on that column and nothing else new. |
| `sys.claim_due_schedules(now, claim_until, limit)` | Claim the enabled schedules, in every space, whose `next_run_at` is at or before `now`, and move each one's `next_run_at` to `claim_until` in the same statement (`FOR UPDATE SKIP LOCKED`), so two servers never claim one schedule for one due time. A schedule is due whether or not anyone is signed in, so this has no tenant. PostgreSQL cannot read a cron expression, so the function moves `next_run_at` only as far as the claim. Both moments are checked against the database's own clock, never only against each other: `now` must lie between an hour before and a minute after the database's `now()`, and `claim_until` at least a second after `now` and at most an hour after `now()`, so a caller cannot claim, and so push back, schedules by naming a moment in the future, nor hold one for more than an hour; the scheduler then writes the real next time inside the schedule's own tenant scope, and sends nothing unless the row still holds its claim ([03-run-lifecycle.md](03-run-lifecycle.md#schedules)). Returns the space, schedule, and owner ids only; never the prompt. `drover_system` is granted `SELECT` on five columns of `bot_schedules` (`id`, `space_id`, `owner_user_id`, `enabled`, `next_run_at`) and `UPDATE` on `next_run_at`. |
| `sys.find_call_routine(routine_key)` | Find the routine a call from another system names by its address key. The call carries no space and no person, so the lookup crosses spaces. Only an enabled routine whose `trigger` is `call` matches. Returns the space, schedule, and owner ids only; never the secret's hash or the prompt. The secret is then compared inside the routine's own tenant scope ([03-run-lifecycle.md](03-run-lifecycle.md#schedules)). `drover_system` is granted `SELECT` on two more columns of `bot_schedules` (`call_key`, `trigger`). It writes its `sys.audit` row only when it found a routine: anyone may call an address, so a row for every unknown key would let a stranger grow the table. |
| `sys.claim_due_initiative(now, claim_until, limit)` | Claim the people, in every space, whose `next_check_at` or `next_brief_at` on `person_initiative` is at or before `now`, and move each time that was due to `claim_until` in the same statement (`FOR UPDATE SKIP LOCKED`), so two servers never claim one person for one due time. It skips a level of `off`, a person whose `paused_until` is in the future, and a person with no lead. A change check or a brief time comes due whether or not anyone is signed in, so this has no tenant. Both moments are checked against the database's own clock exactly as for `sys.claim_due_schedules`. The scheduler then reads the row inside the person's own tenant scope, writes the real next times, and starts nothing unless the row still holds its claim ([03-run-lifecycle.md](03-run-lifecycle.md#planning-passes)). Returns the space, lead bot, and person ids and whether the brief is due; never the plan, the budget, or the topics. `drover_system` is granted `SELECT` on seven columns of `person_initiative` (`space_id`, `lead_bot_id`, `audience_user_id`, `level`, `paused_until`, `next_check_at`, `next_brief_at`) and `UPDATE` on `next_check_at` and `next_brief_at`. |
| `sys.claim_due_outreach(now, claim_until, limit)` | Claim the people, in every space, who have outreach waiting: those whose `next_outreach_at` on `person_initiative` is at or before `now`, and move it to `claim_until` in the same statement (`FOR UPDATE SKIP LOCKED`), so two servers never post one person's message twice. It skips a level of `off`, a person who is paused, and a person with no lead, and checks `now` and `claim_until` against the database's own clock as `sys.claim_due_initiative` does. A held message or push comes due whether or not anyone is signed in, so this has no tenant, and a function is the only way to look across spaces for it ([03-run-lifecycle.md](03-run-lifecycle.md#outreach)). The scheduler then reads the person's rows inside their own tenant scope, posts what is due, and writes the real next time. Returns the space, lead bot, and person ids; never a text, a topic, or a count. `drover_system` is granted `SELECT` and `UPDATE` on the one column `next_outreach_at` of `person_initiative`, on top of what `sys.claim_due_initiative` needs. |
| `sys.find_user_for_sign_in(email)` | Return the user id for one email, compared by its normalized form, and nothing else. The caller then reads the user row in a transaction with `drover.user_id` set to that id, which the `users` policy allows. |
| `sys.memberships_for_user()` | Used once after sign-in, before a space is chosen. Takes no argument: it answers for `sys.current_user_id()` only, so it can never list another person's spaces. Returns each space's id, kind, name, slug, and the user's role, because a person cannot choose a space from ids. |
| `sys.resolve_oauth_state(state_hash)` | Map an OAuth callback to its space and user |
| `sys.connector_for_pairing_code(code_hash)` | Map the SHA-256 hash of a live, unused pairing code (`pairing_expires_at > now()` and `paired_at IS NULL`) to `(space_id, user_id, connector_id)` only, because pairing arrives with no space or session. The caller then consumes the code atomically inside the connector's own tenant scope. `drover_system` is granted column-level `SELECT` on six columns of `connectors` (`id`, `space_id`, `audience_user_id`, `pairing_code_hash`, `pairing_expires_at`, `paired_at`) and nothing else. Writes its `sys.audit` row only when a live code matched, so an unauthenticated caller cannot grow `sys.audit`. |
| `sys.tool_sign_ins_running_out(before, not_tried_since, not_renewed_since, limit)` | Find active tool server sign-ins whose access token runs out before a moment, in every space. Background renewal has no tenant. Those tried and not renewed since `not_tried_since` are left out and those never tried come first, so the sign-ins of one tool server that is down cannot fill every pass. Those renewed since `not_renewed_since` are left out too, and the spaces take turns (one sign-in from each before a second from any), so one space with many short-lived sign-ins cannot fill every pass either. Returns the space, the audience, the connection, and the credential id; never a secret id. `drover_system` is granted `SELECT` on eight columns of `tool_connection_credentials` and four of `tool_connections` for it, none of them a secret's. |
| `sys.model_sign_ins_due(not_renewed_since, not_tried_since, limit)` | Find people's active model sign-ins with an end, not renewed since a moment, in every space, so the hourly pass can renew the ones that sat unused for seven days. Background renewal has no tenant. One the pass took up and did not renew (it failed, or its kind is refused on this server) since `not_tried_since` is left out and those never taken up come first, so sign-ins that cannot be renewed cannot fill every pass. The spaces take turns (one from each before a second from any). Returns the space, the person, the connection, and the credential id; never a secret id. `drover_system` is granted `SELECT` on eight columns of `model_connection_credentials` for it, none of them a secret's. |
| `sys.forget_tool_credentials(connection_id)` | Delete every credential of one tool connection and the secret of each, whoever they belong to, so removing a connection takes every sign-in to it. A person's own tokens are invisible to anybody else's transaction, so the remover cannot delete them; this crosses audiences inside one space and nothing else: it reads the space from the transaction, touches no row of another space, and returns a count. `drover_system` is granted `DELETE` on `tool_connection_credentials` and `secrets`, `SELECT` on `secrets (id, space_id)`, one more column of `tool_connection_credentials`, and `EXECUTE` on `sys.current_space()`. |
| `sys.clear_project_threads(project_id)` | Clear `project_id` on every conversation in one project within the caller's own space when that project is removed. Removing a project preserves every conversation, including private conversations of other space members that row-level security hides from the remover, so clearing the foreign key crosses audiences inside the space and nothing else: it checks that the caller holds `owner` or `admin` membership in `sys.current_space()`, touches no row of another space, and returns `void` so it discloses no private row count. A `BEFORE UPDATE OF project_id` trigger on `threads` (`trg_threads_project_owner`) also enforces `owner_user_id = sys.current_user_id()` for `drover_app`, while permitting `drover_system` inside this function. `drover_system` is granted `SELECT (id, space_id, project_id)` and `UPDATE (project_id)` on `threads`. |
| `sys.sandboxes_to_sweep(now, stuck_before, limit, pause_expired)` | Find, in every space, the sandboxes the server's sweep must act on: retiring ones whose `retire_after` has passed, retiring ones whose `expires_at` is still ahead (they may be running and are paused), rows left `creating` since before `stuck_before`, an age read from the row's version 7 id, and, when `pause_expired` is true, running sandboxes whose `expires_at` has passed (the sweep asks for these only for a provider that has no idle timer of its own). Retired and interrupted sandboxes must be cleared up whether or not their bot is used again, so this has no tenant. Returns the space and sandbox id only; never a secret id or the provider's id. Each sandbox is then handled in its own space's tenant scope ([07-sandbox.md](07-sandbox.md)). `drover_system` is granted `SELECT` on two more columns of `sandboxes`, `retire_after` and `expires_at`. |
| `sys.expired_uploads(limit, older_than)` | Find user-created conversation uploads older than the given interval that still have no message. `older_than` must be at least a day; smaller values (and NULL) are refused with an error. The database clock enforces the age (the operator's `Files:UnsentUploadDays`, seven days by default; zero keeps uploads forever and the pass does not run), and the function caps a pass at 50 even when the caller asks for more. It returns only the space, audience, file, and thread ids. Each candidate is then locked and re-read inside its own tenant and audience transaction. `drover_system` receives column-level `SELECT` only for those eligibility and identity columns. |
| `sys.claim_pending_upload_deletions(limit)` | Atomically claim due upload-deletion receipts across spaces for five minutes with `FOR UPDATE SKIP LOCKED`, capped at 50. It returns only the space, audience, and original file id. The worker derives the canonical storage key, deletes bytes outside the transaction, then forgets the receipt inside its tenant scope. A failed or interrupted store call leaves the receipt to become due again. |
| `sys.queue_upload_deletion()` | Trigger function that inserts a receipt only after an eligible row is deleted from the real `public.files` relation. It checks the trigger relation, schema, table, and operation before writing, so an app session cannot bind it to a temporary table to forge ids. Its audit row is written by the same delete transaction. |
| `sys.purge_expired(limit)` | Delete expired OAuth flows and destroyed sandboxes that no tool call mentions, at most `limit` of each. Session tables join it when they exist. |
| `sys.search_entry_ids(query, mine_only, bot_ids, project_id, thread_id, since, until, from_role, after_rank, after_created, after_id, limit)` | One page of a conversation search over `search_entries`, best match first. PostgreSQL cannot use a full-text index under row-level security, because the match operator `@@` is not leakproof, so an indexed search has to run where the policies do not. It crosses neither spaces nor people: it reads the space and the person from the transaction and answers with nothing when either is missing, keeps to that space's entries whose audience is everyone or that person, and applies the caller's filters inside that. Archived conversations, removed bots, and shelved or unplaced messages are left out. Returns entry, message and file ids with the rank and time the next page continues from, at most 50 rows, and never any text; the caller reads the messages back under the policies in the same statement, so an id a policy hides is dropped. The audit row holds the count, never the words. `drover_system` is granted column-level `SELECT` on the columns this needs, and not on `messages.parts` |
| `sys.search_backfill_due(after_space, max_spaces)` | Find the spaces whose messages from before `search_entries` still wait to be indexed. The background pass has no tenant. The policies hide a private conversation from everyone but its person, the worker included, so for each space it returns one row for each person who has a private conversation there, or one with no person when nobody has: space and user ids only, at most 50 spaces a call. The caller indexes each in a tenant scope of its own. With nothing waiting it writes no audit row |
| `sys.claim_memory_indexing(max_spaces)` | Find the spaces whose texts wait to be read for search by meaning, at most 50, and put off the next look at each by ten minutes in the same statement (`FOR NO KEY UPDATE SKIP LOCKED`), so two workers never index one space at once. The background pass has no tenant. The policies hide a private conversation from everyone but its person, the worker included, so for each space it returns one row for each member with texts waiting, and an owner for what everyone may see: space and user ids only. The worker then reads the texts in a tenant scope of that person. While nothing waits it answers no rows and writes no audit row. |
| `sys.trim_memory_vectors(keep_messages)` | Remove the vectors of the oldest messages of the caller's own space past a number of messages, for `MaxIndexedMessagesPerSpace`. The newest of the whole space are kept, whoever they belong to, so it crosses audiences inside the space and nothing else: it reads the space from the transaction and returns a count. The messages stay. |
| `sys.memory_vectors_waiting()` | Count the texts of the caller's own space that wait to be read, private ones of other members included, for the line in the bot editor and on the status page. Returns the number only. |
| `sys.is_server_owner()` | Say whether the transaction's person is the account made at first setup, for the choice of the models a memory service uses. That is a question about the whole server, so no space can answer it. It takes no argument and returns yes or no about the caller only, so it cannot name the owner to anyone else, and it grants nothing. `drover_system` is granted `SELECT` on `server_owner (user_id)`. It writes no `sys.audit` row, because it returns nothing of anybody else's |
| `sys.memory_model_spaces()` | Find the space and the person of the newest choice of each memory model. A memory service calls the private model address with no space and no person, so the lookup crosses spaces. Returns the use, the space id and the person's id only, at most two rows. The caller then reads the choice and the connection in a tenant scope of that person, who must still administer the space. `drover_system` is granted `SELECT` on `use`, `space_id`, `chosen_by_user_id` and `chosen_at` of `memory_models`; not on the model or the connection |
| `sys.health()` | Counts for the status page and the first-run check: queued, running, and waiting runs, expired leases, the oldest lease, and the number of users. No tenant data. |
| `sys.applied_migration()` | The newest migration id in EF Core's history table, which the application role cannot read, so the status page can compare it with the build's own. Reads that one column. No tenant data. |

`effective_grants(bot_id)` is not a `sys` function: it lives in `public`, runs as the caller under row-level security, and is not on the manifest. `drover_system` is given column-level `SELECT` (and `UPDATE` on `runs` columns, `bot_schedules.next_run_at`, `threads.project_id`, and `pending_upload_deletions.cleanup_claim_until`) limited to what its functions read, `INSERT` on `pending_upload_deletions`, and `DELETE` on `oauth_flows`, `sandboxes`, `tool_connection_credentials`, and `secrets`; it has no table-wide `SELECT` anywhere. The bootstrap gives it `USAGE` on `public`; a test lists exactly what it holds. `sys.audit` is written by the functions and the guarded receipt trigger only.

Observed: `drover_app` calling `sys.claim_runs` received runs from two spaces, while a direct `SELECT` on `runs` in space A's transaction saw only A's.

Billing, when the hosted service needs it, reads `usage_records` through one more such function that returns aggregates per space.

### Isolation test suite

`tests/Drover.Data.Tests`, run against a real PostgreSQL. The fixture starts a container, or uses the server named by `DROVER_TEST_POSTGRES` when that is set, so the suite also runs where Docker is not available (`scripts/dev-postgres.sh`). It makes a database of its own, runs `DatabaseBootstrap` with passwords derived from the server, applies migrations as `drover_owner`, and connects as `drover_app`. Roles belong to the server, so every assembly against one server derives the same passwords from it (`tests/Shared/TestRolePasswords.cs`) and can run alongside the others without a lease.

The class of each table comes from the EF Core model: `ISpaceOwned` (with `IAudienceScoped` for an audience), `IUserOwned`, or a line in `src/Drover.Data/GlobalTables.manifest`. `spaces` and `users` are global: their policies are special cases written out in the first migration and covered by `SpecialPolicyTests`. `__EFMigrationsHistory` is global with no entity, and the app role has no privilege on it. The Identity child tables are subclasses (`UserClaim`, `UserLogin`, `UserToken`) so that they can carry `IUserOwned`.

**Catalog tests** read `pg_catalog`, so they cover tables the author forgot about:

| Test | Fails when |
| --- | --- |
| Every table has an ownership class | A table in `public` is not `ISpaceOwned`, `IUserOwned`, or listed in `GlobalTables.manifest` |
| Row-level security is enabled and forced | `relrowsecurity` or `relforcerowsecurity` is false on a classed table |
| Policies are complete | A classed table lacks a permissive `FOR ALL` policy with both `USING` and `WITH CHECK` that names its discriminator and the matching `sys` function, or, with an audience, a restrictive one for `audience_user_id`. A policy of `USING (true)` fails. |
| The discriminator is not nullable | `space_id`, `audience_user_id`, or `user_id` allows null on a table of that class |
| Audience is inherited | A table that references an audience table does not include `audience_user_id` in that foreign key |
| Foreign keys stay inside a space | A foreign key between two space-owned tables does not include `space_id` |
| The app role is weak | `drover_app` is superuser, has `BYPASSRLS`, `CREATEDB`, `CREATEROLE`, or `REPLICATION`, owns any object, can create in any schema or temporary tables in the database, or is a member of another role |
| The bypass surface is known | `sys` functions, as `schema.name(argument types)`, differ from `SystemFunctions.manifest` |

"A new table without a policy fails the build" is the second and third rows. Analyzer `DRV0006` reports the same problem earlier, at compile time, when an entity has a `DbSet` but no ownership interface.

**Behavior tests** run once per table, found from the EF Core model, so a new table joins them without anyone listing it. Each entity that belongs to a space or a user registers a `TableSeeder<TEntity>` that gives the columns of one valid row; the suite sets `space_id`, `audience_user_id`, and `user_id` itself. An entity without a seeder fails `SeederCoverageTests`. Global tables need none. Every check first proves the row it cannot reach exists, so a check cannot pass by looking at an empty table. For spaces A and B:

| Acting as A | Expect |
| --- | --- |
| Select B's rows | None |
| Update or delete B's rows by id | Zero rows affected |
| Insert a row with B's `space_id` | Error 42501 |
| Update own row to B's `space_id` | Error 42501 |
| Insert a row referencing B's parent row | Foreign key error |
| Any statement with no tenant set | Zero rows, inserts rejected |

Tables with an audience repeat the pattern with two users in one space: user 2 cannot select, update, or delete user 1's private rows, cannot insert a row addressed to user 1, and user 1 cannot hand a private row to user 2. A child cannot be inserted or updated to a wider audience than its parent, and sharing the topmost parent shares the child in one statement. A catalog test asserts that every child of an audience table carries the audience in its foreign key. User-owned tables repeat the pattern with two users and no space, and also show that a user's row is theirs in every space they work in.

The real schema has no audience table until step 5, so the audience checks and the parent-reference check also run on a scratch parent and child (`scratch_parent`, `scratch_child`) made in a scratch database with the same migration helper. They are always part of the theory data, so those checks never go unrun.

**Scratch tests** break one rule at a time in a scratch database (a copy of a migrated template, dropped after the test) and show the audit or the generated check failing, then passing once the break is corrected: a table with no policy, no class, a policy that ignores the space, a nullable `space_id`, an entity with no seeder, a child foreign key that omits the audience or the space, a `sys` function with no manifest line, and an app role that can create or owns a table.

**Pooling test**: pool size one with `No Reset On Close`, 1,000 transactions alternating seven tenants and four endings (committed, rolled back, failed on the server, refused by a policy). No transaction may see a space it does not belong to, and after each one the connection must hold no tenant setting.

They run in pull request CI on hosted runners. The data test fixture appends its total time, database setup included, to the job summary when `GITHUB_STEP_SUMMARY` is set, and `dotnet test` prints the run duration in the log.

### How things are scoped

| Thing | Belongs to | Notes |
| --- | --- | --- |
| Bot | Space | Created by a human or by a parent bot |
| Thread, with its messages, events, tool calls, files | Space, with an audience | Private to its owner by default, enforced by policy. Sharing it makes the audience the whole space. |
| Run, usage record | Space | Metadata only: a run has no audience of its own. Reading one run still lets an admin see its cost without the private thread. The activity list does not. It shows a run only to someone who can see that run's conversation, so an admin does not see another member's private run there. |
| Tool connection (definition) | Space | Admins create and edit it |
| Tool connection credential | Space, with an audience | Per-user rows are unreadable outside that user's transactions |
| Model connection | Space | Its key is a space secret |
| Sandbox | Space, owned by one bot | Access by other bots follows the sandbox policy |
| Connector, connector job, connector thread approval | Space, with an audience (one person) | Refuses `sys.everyone()` via check constraint and `one_person` policy; removing a membership cascades to connectors, jobs, and approvals |
| Person's plan, initiative settings, open matters, events, and decision log | Space, with an audience (one person) | Shared by that person's own bots. The `one_person` policy refuses every other member and `sys.everyone()`, and a shared conversation is given none of it. |
| Secret | Space, with an audience | Ciphertext is also bound to space and secret id; see [08-auth-and-secrets.md](08-auth-and-secrets.md) |
| Push subscription, session | User | Not tied to a space |

---

## Layer 2: bot permissions

Personal chats use the same audience isolation as private side chats. A space owner sees aggregate usage under Your chats. No bot URL can address the reserved host ID, and lists, management tools, limits and pickers exclude it. Only the fixed set of built-ins for time, conversation, web and images can be offered, subject to effective grants and deployment policy. The host has no connected tools, initiative, sandbox, skills or voice. Personal chats receive no part of the lead's plan. Their messages, failures and pending approvals stay out of the lead's activity and evidence. Notes saved to About you are still shared.

### Effective grants

Effects are ordered: `deny` < `ask` < `allow`. "No grant" is below all of them and means the tool is invisible.

**The effective grant of a bot for a tool is the minimum from that bot through the nearest direct grant for the tool, or through the root.** If any bot on that part of the path has no grant, the result is no grant.

This is computed when a run assembles its tools and again when a tool is called, by one SQL function, `effective_grants(bot_id)`, which joins `tool_grants` to `bot_ancestors`. It runs as the caller, under row-level security. Because the minimum is taken at read time:

- A child can never hold more than its parent, even if a row says otherwise.
- Narrowing or revoking a grant takes effect on the bots whose grant paths include it, with no cascade of writes.

Space admins grant connected tools directly to the edited bot. The parent receives no grant. Built-in grants are checked against the parent's effective grant at write time. Bots cannot issue direct grants. See [ADR 0028](../adr/0028-admins-grant-connected-tools-directly.md).

A `needs_review` grant counts as `ask` until an admin accepts the change or the server returns to the verified, previously accepted definition. On top of that, a run leaves a tool server's tool with such a grant out altogether, so its changed text is not shown to the model ([06-mcp.md](06-mcp.md)). A bot whose own row (distance 0) is missing from `bot_ancestors` is not in the tree and gets no grants at all.

Pure functions in `Drover.Domain` implement the ordering and the minimum. The SQL function and the C# function are tested against the same table of cases.

`tools_find` and `tools_use`, the lookup tools a run with many tools is given ([03-run-lifecycle.md](03-run-lifecycle.md#executing-a-run)), are an exception to "every tool is a catalog row". They take no grant of their own because they widen nothing: they reach only the tools in the run's own list, which was built from effective grants, and a call made through `tools_use` is the real tool's call by the time the gate sees it.

`skill_load` passes the gate the same way ([03-run-lifecycle.md](03-run-lifecycle.md#skills)). It reads only the skills a person switched on for the run's own bot, checked against `bot_skills` at each call inside a `TenantScope`, and it calls nothing. Switching the skill on is the permission, for words that a person here wrote or approved. An imported skill is refused here and is read only through the granted tools `skill.load_imported`, `skill.read_file` and `skill.run_script`. `tools_find`, `tools_use`, `tool_result_read` and `skill_load` are recognized by identity, not by name, so a tool server's tool called `skill_load` still needs its grant.

### Approval levels

In a person's own chats, the four note tools act only on that person's About you notes in the current space. The grant query checks this thread's run history for outside text and the membership's `saves_chat_notes_without_asking` choice. The tool gate checks again at call time. A personal fork carries forward the taint of outside-derived answers it copies, even though their original runs stay in the source chat. Once any run has read outside text, writes wait even under Never ask. Only the principal may choose Always allow with approval of a pending note write. That also approves other waiting note writes in the run unless a rule requires a decision. Space rules apply independently. Leaving the space removes the preference.

A grant of `ask` means a call needs a person. The space's approval level says which of those calls still do, once for every bot, so a person does not have to change grant after grant. It never grants a tool, never shows one, and never changes a grant, a rule, or what `allow` and `deny` mean. The levels, strictest first:

| Level | What a tool set to Ask does |
| --- | --- |
| Ask before anything that writes (`writes`, the default) | Never runs without a person. This is what Ask meant before the level existed |
| Ask before risky actions (`risky`) | Runs without asking, unless it is marked risky: it can leave the space, cost money, delete, use the bot's computer, or set up work that runs later with nobody present |
| Never ask (`never`) | Runs without asking |

Every built-in tool states its risk on its definition (`BuiltinTool.Risk`: `Contained` or `Risky`), and a tool with no mark counts as risky. `BuiltinToolRiskTests` fails until a new built-in is marked. The risky built-ins are `phone.call`, `image.create`, `crew.add`, `crew.change` (it can point a descendant at another model connection, rewrite its instructions, or resume it), `crew.remove`, `memory.forget`, `routine.manage_own`, `routine.manage_descendant`, `rule.manage_own`, `rule.add_for_descendant`, `rule.change_for_descendant`, and every sandbox and computer tool. `delegate` and `message_bot` are contained, because the bot they start is gated itself. `message_bot` can start a run of any bot in the space that accepts requests, not only a descendant, and that run is gated by the recipient's own level. `ask_bot_to_look_up` is contained and marked Read, because the run it starts can only read. `web.fetch` and `web.search` are contained and follow their own grant as before. A tool server tool is risky unless its server marks it Read.

At the two looser levels nobody needs to be present: a routine, a delegated run, or an initiative pass runs every tool the level lets through on its own, at the time it runs. Choose `never` only for a space whose bots may send, post, pay and delete with nobody watching.

What no level loosens: a rule that asks or blocks (the gate decides the rule after the grant, so a space rule cannot be weakened from a bot), a tool that always asks a person (`crew.add`, taking over a screen, typing a secret), a check a tool asks for on one call (`RequiresApprovalForCall`), a tool that holds for a person (`HoldsForAPerson`: the `local.*` tools, `local.agent` included, wait for their computer's person once per conversation whatever the level, the six screen tools once more for the screen, and a grant of ask refuses them instead of asking, [23-local-connector.md](23-local-connector.md), [22-your-own-computer.md](22-your-own-computer.md)), a tool server tool with a grant still to be reviewed, and the initiative gate. Since ordinary approvals are not offered in chat ([03-run-lifecycle.md](03-run-lifecycle.md#approval)), a call that still needs a person under the level is refused with a tool result, as before.

The level narrows in the same order as every limit: the deployment's floor (`LoosestApprovalLevel`, [16-deployment-policies.md](16-deployment-policies.md)), then the space, then the bot. The space's level and its lock are `approval_level` and `approval_level_locked` in `spaces.settings`; a bot's own is the nullable `bots.approval_level`, null when it follows the space. A bot that chose a level keeps it when the space's level changes. While the space's level is unlocked a bot may choose any level the deployment allows; once the space locks it, a bot may be stricter and never looser. A level stored before the space locked is kept, and the gate holds it to the space's. A bot is never looser than any bot above it: each ancestor counts at its own level, or the space's when it follows the space, and the strictest one holds, as grants narrow down the tree. Saving a bot looser than a bot above it is refused ("A bot is never less careful than the bots above it ..."), and the gate holds one stored before to the ancestor's level. `ApprovalLevels.Effective` in `Drover.Domain` computes the result, and the gate reads it again at every call and passes it to that call's decision without keeping it on the run, so parallel calls never share it and a change takes effect on the next call of a run already going.

Every member reads the space's level (`GET /api/spaces/{id}/approvals`); only an owner or admin changes it (`PUT`), and the server refuses a level the deployment does not allow. Each change is audited against the space as `space.approval_level_changed`, with the level and the lock before and after. A bot's level is part of its definition (`approval_level` on `PUT .../bots/{botId}/definition`: a level, or `space`) and is in its `bot.updated` audit entry. The Approvals page is reached from the account menu; the bot editor's Tools section offers the bot's own level, and the space's first.

### Bot defaults

Changes to space settings lock the space row until commit so concurrent saves keep each other's settings. Creating, saving, duplicating, moving or removing a bot and saving or applying bot defaults take the space row lock first, then the tree lock, then any locks needed to retire a sandbox. Bot creation, saves and copies read the defaults and the bot under those locks. Sandbox retirement changes database state in that transaction. Provider calls run outside it.

A space chooses once what every new bot in it starts with, whoever makes it: a person in the editor, the API, or a bot through `crew.add`. The defaults are a model, memory on or off, a voice, a sandbox (none, its own, or shared with the bots beneath it; no network or the open internet; with or without a screen), and run limits (model calls, tokens and handoffs per run). They live in `spaces.settings.bot_defaults` ([02-data-model.md](02-data-model.md)). A request that names a model or sandbox uses its own; everything it leaves out comes from the defaults. When the default model's connection no longer exists, a new bot falls back to its maker's model (a bot made by a bot) or to the space's first connection (a bot made by a person), the same way through the API and `crew.add`. A default voice that no longer passes the voice check (its connection gone, or its model no longer marked for that slot) is left off, and the bot uses the space's voice. A bot made by a bot never starts looser than its maker: its sandbox is the stricter of the default and the maker's (share, network and screen), memory is on only when the default and the maker both have it, and each run limit is the lower of the default and the maker's.

A default narrows in the same order as every limit: the deployment, then the space, then the bot. A default the deployment does not allow is refused at save (a named sandbox, a host list, the open internet or a screen the deployment forbids, a limit above the space's), and one the deployment tightened later is dropped (the sandbox) or lowered (a limit) when a bot is made, so a new bot is never looser than the deployment. Memory, sandbox and limits each have a switch, "A bot may choose a looser setting". While it is off, the default is a ceiling and a bot may only be stricter. Saving such a lock, or tightening a locked default, brings every bot above it down to it in the same transaction: the server lists those bots first (`POST /api/spaces/{id}/bot-defaults/preview`, with each bot's memory and sandbox now and after and a fingerprint), the page shows that list before Save, and `PUT` with a different fingerprint, or none while the list is not empty, is refused with 409 and the list as it is now. Each bot is lowered through the same update as the editor, under the space's bot lock, so a sandbox it no longer owns or whose screen goes is retired and the next use makes one with the lowered settings, and the change is in that bot's `bot.updated` audit entry. A bot at or under the ceiling is not touched. After that, every save of a bot is checked whole against the ceiling, not only the part that changed, so a value stored above it some other way (written before the ceiling existed, or straight into the database) is refused at the next save until it is brought down; duplicating such a bot is refused the same way. Locked limits are held at every run instead: `PolicyService.Runs` lowers the space's limit to the default, so a bot made before the lock never runs past it. The model and the voice have no looser or stricter order, so a bot may always choose its own.

Apart from that lowering, changing a default changes no bot that is already there. "Apply to all bots" does that, one setting at a time. The server first lists every bot whose value differs (`GET /api/spaces/{id}/bot-defaults/apply/{setting}`), with each bot's value now and after, and a fingerprint of that list. Applying (`POST .../bot-defaults/apply`) recomputes the list under the space's bot lock and refuses with 409 and the new list when it no longer matches, so a person never changes a bot they were not shown. Each bot is changed through the same update as the editor, so every check above applies and each change is in that bot's `bot.updated` audit entry; one bot refused refuses them all, and nothing changes. The refusal names that bot, says why, and says to fix it in that bot's editor and try again; an old animation sheet the bot keeps never blocks it. The same holds for a save that lowers bots to a lock. An apply that changes no bot writes no audit entry.

Every member reads the defaults (`GET /api/spaces/{id}/bot-defaults`); only an owner or admin changes them (`PUT`) or applies one. Each change is audited against the space as `space.bot_defaults_changed`, with the defaults before and after, and each apply as `space.bot_defaults_applied`, with the setting and the bots it changed. In the shared React client, open Settings → Bot defaults. Members see the saved settings. Owners and admins can edit several settings together and review the changes before saving. To apply one saved setting to existing bots, open it with no pending edits and choose “Preview for all bots”. If the affected list changes, the client shows the new list for a fresh confirmation. In the bot editor, the model, memory, voice, sandbox and limits sections each say whether the bot has the space default or its own, and offer "Use the space default".

Personal chats have a model of their own. Every member reads it (`GET /api/spaces/{id}/chats/model`) and an owner or admin changes it (`PUT`), audited as `space.chats_model_changed`. It must be a model the space offers. While it is empty these chats follow the model in the bot defaults, at every save of either. In the client, open Settings → Model for your chats.

### Authority in the tree

| Actor | May act on | Through |
| --- | --- | --- |
| Space owner, admin | Any bot, any run | The API. Can also set caps: tree depth, children per bot, total bots. |
| A bot | Its strict descendants only | Built-in management tools, each needing its own grant |
| A bot | Other bots in the same space that accept requests | The `message_bot` tool runs the target for a reply. Bot management and action tools remain unavailable to the request. |
| A person's lead | Other bots in the same space that accept requests | The `ask_bot_to_look_up` tool runs the target as the same person, with the target's own read tools only ([Looking something up](#looking-something-up)). |

Built-in tools have catalog rows and follow the same grant path as before. New bots start with Allow for the clock, peer messaging, reading and searching their active conversation, the four memory tools, routine and rule listing, self-management of routines and rules, and adding a rule to a descendant. They start with Ask for descendant routine management and changing or removing a descendant rule. Existing bots receive the same new grants at upgrade, preserving grants already set and recorded tool removals. Bot creation seeds any missing built-ins and flushes them in the open transaction before reading the parent's effective grants, so a bot made while a space is being set up starts with the same tools as the ones already stored and writes each default grant once. These defaults respect the parent's effective grants and can be changed through the bot editor. New top-level bots also get the four crew tools as Ask where `AllowBotsBuildingBots` is on. Memory tools still require memory enabled and a private conversation for the run's person. Web tools are granted separately.

| Tool | Does | Sensitivity | Default |
| --- | --- | --- | --- |
| `conversation.read` | Pages backward through person and bot messages in the active run's conversation. It cannot name another thread; tool results are omitted unless requested, and requesting them taints the run | Read | Allow. Existing bots receive the grant when the built-in joins the catalog |
| `conversation.search` | Searches the active run's conversation for every literal word inside a bounded window. A cursor continues into older windows; tool results are omitted unless requested, and requesting them taints the run | Read | Allow. Existing bots receive the grant when the built-in joins the catalog |
| `conversation.show` | Returns a validated card as a tool result in the run’s conversation | Read | Allow. Existing bots receive the grant when the built-in joins their space’s catalog, and bot creation seeds and flushes it before reading a parent’s ceilings so a new child bot receives it too |
| `output.write` | Writes a named document or board the person can reopen as a page. It reaches nothing outside the run's conversation | Read | Allow. Existing bots receive the grant when the built-in joins the catalog |
| `tools.suggest_connection` | Shows a card that asks a person to connect a ready tool server. Contacts nothing and grants nothing | Read | Allow. Existing bots receive the grant when the built-in joins the catalog |
| `tools.propose_connection` | Asks a person to connect a tool server by address. Always asks. Contacts nothing until Connect | Write | Ask. Existing bots receive the grant when the built-in joins the catalog |
| `crew.list` | List the bots beneath the caller, at every depth: id, name, handle, what it is for, status, parent | read | `ask` on a new bot at the top |
| `crew.add` | Make a bot beneath the caller, or beneath one of its descendants, optionally choosing a usable model/connection and granting tools within the parent's effective grants. Always asks a person, whatever its grant | write | `ask` on a new bot at the top |
| `crew.change` | Change a descendant's name, what it is for, instructions, model/connection, or tool grants, or pause or resume it. Waits for one approval when granting gated tools | write | `ask` on a new bot at the top |
| `crew.remove` | Remove a descendant, as a person's remove does. For one with bots beneath it, the person's choice for them (`beneath`: `remove` or `keep`) is required | write | `ask` on a new bot at the top |
| `delegate` | Hand a task to a bot directly beneath the caller and get its answer back as the result; the bot works as a child run with its own grants ([03-run-lifecycle.md](03-run-lifecycle.md#delegation)) | write | none |
| `ask_bot_to_look_up` | Ask another bot that accepts requests to look something up and get its answer with the source. Offered only to the person's lead ([Looking something up](#looking-something-up)) | read | Allow. Existing bots receive the grant at upgrade |
| `phone.call` | Place an outbound call through a ready provider that declares the Calls capability. Ask waits for a person; Allow places the call without a card. Emergency and premium-rate numbers are always refused | write | none |
| `phone.status` | Check the live state of one call placed in this space and update its stored status | read | none |
| `phone.transcript` | Read the live summary and speaker-attributed transcript of one call placed in this space; its text taints the run | read | none |
| `runs.cancel` | Cancel a descendant's run (not built yet) | | |
| `sandbox.*` | Work in a sandbox the bot can reach | per tool | none |
| `skill.propose` | Propose a new skill to the space's library. Always asks a person, whatever its grant. Offered only while the space and `AllowBotsProposingSkills` let bots propose | write | none |
| `skill.propose_change` | Propose new text for a skill this bot proposed before. Always asks, under the same two switches | write | none |
| `skill.load_imported` | Read an imported skill that is on for the bot. Its text taints the run | read | none |
| `skill.read_file` | Read one text file beside an imported skill. Its text taints the run | read | none |
| `skill.run_script` | Run one script of an imported skill in the bot's sandbox. Asks whenever `sandbox.run` asks, and is refused to a bot that may not use `sandbox.run`. Taints the run | write | none |

All phone tools are offered only when `AllowPhoneCalls` is on and the space has a ready provider with
`PhoneCapabilities.Calls`. If several providers qualify, the model must name one by kind when placing a call. The number
is checked against `PhoneNumberRules` before a card is drawn, so an invalid, emergency, or premium-rate number is
refused without asking anyone. The approval card shows the exact number, full task, first sentence, voice, effective
duration, and provider. A person's approval remains tied to the arguments saved with that call: a later request with
other arguments asks again. The provider is called outside a tenant scope, and the accepted call, its status, the
provider kind, and the bot and person are then recorded in one short scope. If that record cannot be written, the tool
still returns the provider's call id with a note that the call is not recorded, so the bot is never told a placed call
failed. Status and transcript calls first resolve the `call_id` inside that space's audience-scoped `phone_calls` rows.
The provider is never asked for an unknown or cross-tenant id. A summary or transcript is untrusted spoken text and
taints the run without changing its grants.

A crew tool's call passes the tool gate and its approval like any other call. Making a bot requires a person's approval on every server: `crew.add` is a built-in tool that always asks (`BuiltinTool.AlwaysAsks`), so the tool gate treats `allow` on it as `ask`, both when the agent is built and when the call is made, and no grant, editor, or client can change that. `BotToolEntry.AlwaysAsks` tells the editor. The approval request carries, beside the call's arguments (name, what it is for, instructions, optional parent, model, connection, and tools), what they do not say: the resolved model and connection, the resolved tools and sandbox/desktop policy when requested, and the name of the bot it will go beneath (`ToolApprovalRequested.Details`, redacted like the arguments). `crew.change` and `crew.remove` follow their grant, except that `crew.change` also asks once via `BuiltinTool.RequiresApprovalForCall` whenever the call requests gated tools (such as computer use, sandbox, `AlwaysAsks`, `Ask`-granted, or connected write tools), listing the target bot, resolved model, and tools in one approval request. If a request to add or change a bot includes a computer tool and the server cannot offer a screen, the call is refused before an approval card appears. What it may touch is then decided by `CrewService`, in one short tenant transaction as the run's person, from the run's own bot, never from an id or a name the model wrote:

1. The deployment allows it (`AllowBotsBuildingBots`), and the calling bot is active.
2. The run's person is a member of the space. Every tool but `crew.list` changes bots, which through the API only owners and admins may do, so for a member those are refused: a bot never has more authority than the person its run is for, and a member could otherwise reshape a tree the whole space shares by asking a bot to.
3. The target, and for `crew.add` the parent, is strictly beneath the calling bot: one lookup in `bot_ancestors` at a distance above zero. The caller itself, its ancestors, its siblings, and any bot of another space (which row-level security does not show) are refused with the same sentence.
4. Model and connection choices are resolved forgivingly across the space's usable connections and offered chat models for the run's person (checking disabled status, provider availability, and active personal sign-ins via `ConversationModels`). Unknown or ambiguous models fail fast with closest matches and create or change nothing. Omitting `model` and `connection` on `crew.add` keeps the caller's model connection and model.
5. Tool requests are resolved by tool name or capability group name. Bots cannot grant crew tools, cannot issue direct grants (`IsDirect = false`), and cannot grant any tool (built-in or connected) that the calling bot or target parent does not hold in its effective grants; disallowed or unknown tool requests fail fast without partial writes. Approving sandbox or computer use tools applies the required sandbox/desktop policy so the tools are offered in runs.
6. The change then goes through `BotService` and `GrantService`, the path a person's change takes, in the same transaction: the space's tree lock is taken, the parent row is locked, and the space's cap on its bots, the space caps on the tree, and every `build_limits` above it are checked. A refusal reaches the model as the tool's error, in the sentence the API gives a person. A change is checked as the editor's is.
7. Rows are written to `bots` (with `created_by_bot_id` set to the caller and `created_by_user_id` to the run's person), `bot_ancestors`, `tool_grants` (with `granted_by_bot_id` and `is_direct = false`), and `audit_log`, whose entry has the bot as its actor and the person in `data.for_user_id`.

A person creating a bot beneath another through the API (`CreateBotRequest.ParentBotId`, owners and admins only) goes through the same tree rules: the parent row is locked, the space caps and the `build_limits` of the parent and every bot above it are checked, and the closure rows are written. The tools a new bot starts with are lowered to the parent's effective grants instead of refused, because the person did not choose them; see [02-data-model.md](02-data-model.md#bots).

### Delegation targets

The `delegate` tool runs only direct children. A child’s effective grants are never broader than its parent’s. `delegate`, `message_bot` and `ask_bot_to_look_up` check the run chain for cycles ([03-run-lifecycle.md](03-run-lifecycle.md)).

The `delegate` tool's description, as the model sees it, lists the caller's children with each one's `description_for_bots`. That field exists for exactly this. The governor checks the target again when the call is made, from the run's own bot and never from the model's word: a bot that is not directly beneath the caller is refused, and so is a paused or removed one, with a result that says which. The child works with its own effective grants, including any connected tools a space admin granted directly.

A bot can ask another bot in its space for a reply using `message_bot`. The request runs with the recipient’s instructions and model in its own thread. The recipient can reply or ask one other bot for a second opinion if its grant and limits permit. That bot must answer directly. Ancestors are excluded from the advertised recipients. Its connected tools, sandbox, notes, project context, and provider web search are unavailable in that run. The reply returns as a tool result in the calling conversation.

Owners and admins can turn off **Accept requests from other bots** in the receiving bot’s Limits. Existing and new bots start with it on. The tools omit recipients that opt out and check the setting again before opening a run. A person can still start a direct conversation with the bot. An operator can disable `message_bot` and `ask_bot_to_look_up` through `AllowBotMessaging`.

Action-bearing delegation across the tree still requires a separate authority design. See [ADR 0027](../adr/0027-bot-messages-return-replies.md).

### Looking something up

A person's lead can ask another bot to read something the lead has no tool for, with `ask_bot_to_look_up` (`backend/drover/worker/bot_lookup.py`). No bot gains access by it: the lead's grants stay as they are, and the other bot uses what it holds already.

**Who is offered it.** Every bot holds the grant, because any bot may lead for some person. `Governor.grants` offers the tool only when `person_initiative.lead_bot_id` names this bot for the run's person, the conversation is that person's alone, and the run is a root run started by a message or a planning pass. This is read again when the call is made, so a call by any other bot is refused. In a planning pass the person must also let it use read tools.

**Who can be asked.** The tool lists up to 40 bots that accept requests and can read without asking a person. It skips bots the person marked private. Each entry gives the name, what the bot is for, and what it can read. That is each connection's name with the titles of its read tools, and plain words for web pages, web search results and past phone calls. It is read from each bot's effective grants and approval level in one query, only for a run that is offered the tool. Names are quoted and shortened, and web addresses, mail addresses and keys are taken out of them. A bot whose only reads are ones nearly every bot has, such as the clock, its own notes and knowledge pages, is not listed. The worker checks the list when starting or resuming a lookup and again before returning the answer. Knowing a bot’s ID gives no access to an unlisted bot. When the list is empty, the result says so in one sentence and the lead goes on.

**What the other bot may do.** The run is a child run for the same person, with the bot's own instructions and effective grants. Its built-in tools are the ones named in `bot_lookup.READS` and no others, so a new read tool stays out until it is added there. Its connected tools are those marked Read. The child inherits the lead’s taint. Once the run has read untrusted text it cannot fetch a web page or search the web. Tools that write, use a sandbox, use a person's computer, show something in a conversation or ask another bot are left out, whatever the bot was granted. A tool that would ask a person is left out too, and a call that a rule wants a person to approve is refused. A tool that needs the person's own sign-in uses this person's, or fails as it does in any run. The run is recognized by the call that started it, so one that is taken up again after a stop has the same limits.

### Rules

A grant says whether a bot may use a tool. A rule is a further check a person writes as a sentence: when something happens (a tool is about to run, a tool has answered, the bot is about to reply, a message arrives), if every condition holds, then redact, ask, block, or stop. Rules are stored in `bot_rules` and enforced by the server in code ([03-run-lifecycle.md](03-run-lifecycle.md)); the bot's model is never asked to follow one and never decides whether one applies. One condition kind is judged: a sentence that the space's decision model, never the bot's model and never given a tool, returns probabilities about, which code compares with the rule's own number (ADR 0027). It only narrows, fails toward a person, and is not a guarantee. Otherwise a rule's conditions are of two kinds. Exact conditions (the tool, its kind, the time, a count, a list on named inputs) are decided on structure and are guaranteed. Pattern conditions (text that contains, matches, or holds something, and a list of addresses anywhere in the input) catch common forms and are not a guarantee; nothing in the product calls one a hard limit.

- **Rules only narrow.** A rule has no effect that allows. At the tool gate the grant is decided first, and a call it refuses is not shown to a rule; a milder rule never lowers a grant that asks to one that runs. A rule cannot loosen a deployment or space policy, because it never reaches one.
- **A child follows every ancestor's rules** as well as its own, ancestors first. Only a bot's own rules can be edited on that bot; an inherited rule is shown with the bot it comes from and has no route that changes it from below.
- **A space can have rules for all bots.** A row of `bot_rules` with no `bot_id` is a rule for every bot in the space, including one made later by a person or by another bot. The order in which a bot's rules are read is: the space's rules, then each ancestor's (the furthest first), then the bot's own, each level in its own order; among rules with the same effect the first in that order decides. Only an owner or admin changes a rule for all bots (`/api/spaces/{id}/rules`); no bot has authority over the space, so no bot tool and no bot's rules route reaches one. A rule for all bots that is not locked can be switched off for one bot by an owner or admin (`PUT .../bots/{botId}/space-rules/{ruleId}`), which is the one way a bot is let off it: this is the space marking that rule as changeable. A locked rule refuses that, and locking a rule switches it back on for every bot it was off for. The database holds the shape (`ck_bot_rules_space_only`: a bot's own rule is never locked or switched off for some bots; `ck_bot_rules_locked_for_all`: a locked rule is off for no bot). Changes are audited against the space (`space_rule.added`, `space_rule.changed`, `space_rule.removed`) and switching for one bot against that bot (`space_rule.off_for_bot`, `space_rule.on_for_bot`). A suggested rule can be added for all bots instead of the one bot it was made for.
- **When several rules apply, the strictest effect decides**: stop, then block, then ask, then redact. Every applying rule that redacts is carried out whichever rule decides, so a child's rule that asks cannot let through what a parent's rule removes.
- **A list on named inputs is exact.** The rule names one or more inputs, matched without regard to case, and every value of every occurrence of them has to be on the list: one whole listed entry, or one address or host under a listed domain, compared as written. It has to say which tools it is about, and for those tools it applies when none of the named inputs is in the call. A recipient rule names every field a recipient can be in (`to`, `cc`, `bcc`); a field it does not name is not checked. A list with no input named is a pattern condition: anything with an `@` in it, anywhere in the input, has to be a listed address or at a listed host. An input inside another (`message.to`) is not a named input; the address list sees it.
- **What a person is told about a rule.** A rule that names a tool no tool is called is saved, and says so at save and every time it is read back, so a typo does not turn a rule off in silence. A list rule saved before it had to name its tools keeps working as it did when it was saved (it does not apply when its input is missing) and says that, with what to change. No stored rule is rewritten.
- **Rule management uses the run's authority.** An owner or admin can edit any rule in the bot editor or use a bot's rule tools for that bot and its descendants. A bot can edit or remove a rule managed by itself or a bot beneath it. A rule edited by a person or ancestor comes under that actor's control, so a bot below cannot undo it. Inherited rules still follow the rule's original target and cannot be changed from a descendant. Every change is audited (`rule.added`, `rule.changed`, `rule.removed`), with the bot actor and the person it acts for recorded on tool calls.
- **Bounds are enforced at save**: fifty rules a bot by default (the deployment rule `MaxRulesPerBot`; a self-hosted operator may raise the cap, the hosted preset keeps fifty), ten conditions a rule, and a cap on every list and pattern. A rule cannot look for text with a pattern a person wrote unless the operator turns on the deployment rule `AllowWrittenRulePatterns` (off in both presets; a self-hosted operator may turn it on, the hosted preset keeps it off): one that cannot be built, or that needs backtracking, or that repeats more than 256 times is refused at save; the match timeout stops a match after the engine has built its states, so a pattern under the cap can still be expensive to evaluate. A name under a named input of a list is checked like a value.
- **"Try it" is the run's evaluator.** `POST .../rules/try` evaluates a sample with `RuleEvaluator.Evaluate`, the same call a run makes, so what the editor shows is what a run would do. For a rule written as a sentence it takes the same two steps: it reads the rules in its own short scope (the route is outside the tenant scope filter), asks the decision model with no scope open, and answers with the judgment and the probability.
- **Reading a sentence stores nothing.** `POST .../rules/read-sentence` (an owner or an admin) asks the space's decision model three pick-one questions in one request and returns a draft. It confirms the bot in a short scope, closes that scope, then asks the model with none open. A member is refused. When the model cannot answer, the draft is the default and the note says the reading could not be made.
- **A judged rule cannot widen anything.** Grants, the bot's state, and rules decided by code are decided first, and a call they refuse is never sent to the decision model. A judged result can ask, block, or stop; it cannot allow, show a tool, or change a grant. Tool results reach the check only as evidence of whether a requirement was met, never of whether a rule applies.
- **A judged rule asks only for the calls it applies to.** The tools it can reach are held at each call, and the check decides. A call it does not apply to, whose grant allows it, runs with no person, and the row records the clear (`cleared_at`, and no person's id). Unsure, a timeout, and a provider failure wait for a person. A child is held by an ancestor's judged rule. A cleared row is not a person's approval: it does not cover other arguments, a tool that always asks, or a grant of ask. After a restart, a held call no person decided is checked again, and a second check that says ask is refused with no person asked.
- A fired rule is a `rule.fired` run event that says which rule and why in words. The text that matched is not in the event, the server log, or what the model is given.

A handoff inside a team is not a tool call and passes no gate ([14-agent-framework.md](14-agent-framework.md), point 12), so no `before_tool` rule sees it. The member it lands on is built like any bot: its tool calls and replies are ruled.

### Pausing and removing

- **Pause** stops new runs for the bot and its subtree and requests cancellation of active ones.
- **Remove** marks a bot `removed`: it is no longer listed, starts no run, and passes no tool gate. Its sandbox shares end and its own sandbox is retired ([07-sandbox.md](07-sandbox.md)). Threads and history stay. A bot with nothing beneath it needs no more than that.
- **A bot with bots beneath it** needs a choice for them, on every path. `DELETE /api/spaces/{spaceId}/bots/{botId}?beneath=remove|keep`; without `beneath` such a remove is refused with a 400 whose title says the bot has bots beneath it and a choice is needed, so no client can skip the question. `crew.remove` takes the same choice as `beneath`, and without it tells the model to ask the person; its description tells the model to ask before choosing.
  - `remove`: the whole branch goes, in one transaction. Each bot in it is removed as above and has its own `bot.removed` audit entry, naming the bot it was removed with.
  - `keep`: the bots directly beneath move up beneath the removed bot's parent, or to the top, each with everything beneath it; the closure rows and depths of the moved branches are rewritten ([02-data-model.md](02-data-model.md#bots)). Moving up never makes a branch deeper, so depth caps cannot refuse it. The new parent's own `build_limits.max_children` and the space's `max_children_per_bot` can: when the moved bots would not fit beside the new parent's other children, the whole remove is refused with a sentence and nothing changes. A moved bot keeps its direct grants. Its other grants are lowered to the removed bot's effective grants, and an inherited grant on a tool the removed bot could not use is taken away. Each changed grant has a `grant.changed` entry. Each moved bot gets a `bot.moved` entry. It also gets a copy of every switched-on rule of the removed bot as its own rule, ahead of its existing rules and in the removed bot's order, with one `rule.added` entry per copy naming the original rule and the removed bot; a rule switched off is not copied, and a rule of a bot further up still applies through the closure rows. The copies can take a moved bot past the cap on the rules of its own (`MaxRulesPerBot`): the remove is not refused over a count the person did not choose, and the bot cannot be given another by hand until it is back under the limit.
  - Both take the space's tree lock first, so a bot is never added beneath a branch while it is removed or moved.
- **Moving a bot** (owners and admins only) is the same rewrite for any bot to any new parent, or to the top, and obeys the same rules: the moved bot's own grants are lowered to its former parent's effective grants, so it never does more after the move than before, and it keeps a copy of every switched-on rule of a bot that is no longer above it. A direct tool grant is kept. A bot cannot be moved beneath itself or a bot beneath it. See [02-data-model.md](02-data-model.md#bots).

### What a prompt injection can and cannot do

The model never decides what it is allowed to do. It can only ask for a tool that was sent to it, and the gate checks the grant again when it asks. Further limits on untrusted tool output are in [06-mcp.md](06-mcp.md). A message from a linked chat channel counts as the person who linked it for every rule and grant, and runs under the same tenant scope; the app itself never gains authority ([19-chat-channels.md](19-chat-channels.md)).

A skill a bot proposed or a person imported ([02-data-model.md](02-data-model.md#skills)) is text from a model or a stranger that later runs read, so an injection could try to last through it. Four rules hold it:

- **A person approves the exact text.** What is saved is what stood on the card or in the review, and an import is refused when a second reading of its source differs. A character that cannot be seen is written out as its code and counted.
- **It is never an instruction.** Its row is `untrusted`, and no word of it, its description included, is in the system instructions. The description and the text reach the model as quoted reference messages, and reading the text taints the run.
- **It grants nothing.** `allowed-tools` is shown to the reviewer and never read by a run. Importing, approving or switching on a skill changes no grant. A script runs only through the tool gate and the sandbox broker, never on the server.
- **It does not write itself.** A skill review ([03-run-lifecycle.md](03-run-lifecycle.md#skill-review)) of a tainted conversation may only say that a skill went wrong, in fixed words.

An import is also a fetch and an unpacking done for a person. The address must be `https`, and it and every redirect pass the server's address rule (`outbound_host` and `guarded_connector`). No cookie and no credential is sent. The archive is bounded by bytes and files while it unpacks, a path that would leave its folder refuses the whole archive, and a skill that holds a link or a device is not imported.

A bot's notes about its person ([02-data-model.md](02-data-model.md)) are text the model wrote, and a note may repeat what a tool result said, so an injection can reach a later run through them. They are given to the model as a labeled message that says they are reference material and not instructions, each as one quoted line, never in the system instructions, and they change no grant: a run that recalls a note is offered the same tools, through the same gate, as one that does not. A note written by a run that had read untrusted text is marked tainted on the note, but the mark is only a record kept with it (a person never sees it, and it rides in the sealed undo receipt of a removal): a run given such a note is treated like any other. A note is only ever the run's own person's, read only in a conversation private to that person.
