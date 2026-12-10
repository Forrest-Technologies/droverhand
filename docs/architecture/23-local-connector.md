# 23. Local connector

Decision: [ADR 0039](../adr/0039-a-connector-on-a-persons-own-computer.md). Tracking: issue #661 (and sub-issues #1532 through #1541).

A person pairs their own computer with a space so bots they talk to can work in folders they offer on that machine. The connector makes outbound HTTPS requests only: the server never opens a connection to the person's computer.

## Built today (layers 1a, 1b, 1c, 1d, and 2c)

### Data and tenancy (layer 1a)

`connectors`, `connector_jobs`, and `connector_thread_approvals` are space-owned tables with a single-person audience (`IsolateBySpace(audience: true)`, `IsolateToOnePerson`, and check constraint `audience_user_id <> sys.everyone()`). A shared connector is impossible in the database. `connectors (space_id, audience_user_id)` references `memberships (space_id, user_id)` with `ON DELETE CASCADE`, and both child tables reference `connectors (space_id, id, audience_user_id)` with `ON DELETE CASCADE`, so removing a member or a connector removes its jobs and approvals in the same transaction ([02-data-model.md](02-data-model.md), [04-tenancy-and-permissions.md](04-tenancy-and-permissions.md)).

### Pairing, credential, and state routes (layer 1b)

| Route | Auth | Purpose |
| --- | --- | --- |
| `GET /api/spaces/{spaceId}/connectors` | Member (cookie or `NativeBearer`) | Lists the caller's own paired computers only. Admins and other members never see or remove them. |
| `POST /api/spaces/{spaceId}/connectors/pairing` | Member (cookie or `NativeBearer`) | Deletes the caller's own unpaired rows in that space, enforces the 10-computer cap and `AllowLocalConnectors`, and returns a one-time 12-character code (`ABCD-EFGH-JKLM`, 60 bits), valid for 10 minutes and stored only as a SHA-256 hash. No command is returned; the client builds it from its signed-in origin. |
| `DELETE /api/spaces/{spaceId}/connectors/{connectorId}` | Member (cookie or `NativeBearer`) | Removes the caller's own connector (404 for another member, admin, or space) and audits `connector.removed`. |
| `POST /api/connector/pair` | Pairing code (`SignInRateLimit`, `RequestLimits.Account`, no antiforgery) | Resolves the code hash through `sys.connector_for_pairing_code` (ids only), consumes the code atomically inside the connector's own tenant scope, disambiguates duplicate names case-insensitively (`" 2"`, `" 3"`, …), audits `connector.paired`, and returns `ConnectorBearer` tokens via `TypedResults.SignIn` together with `connectorId`, `connectorName`, `accountName`, and `spaceName`. |
| `POST /api/connector/refresh` | Refresh token (`SignInRateLimit`, `RequestLimits.Account`, no antiforgery) | Unprotects under `ConnectorBearer` only, verifies membership and `connectors.credential_stamp` in its own scope, and renews the 10-minute access token and 30-day refresh token via `TypedResults.SignIn`. |
| `PUT /api/connector/state` | `ConnectorBearer` only (no antiforgery) | Validates and stores `folders` (<= 16, name <= 64, path <= 1024, no control chars), `agents` (<= 16, name <= 64, no control chars), `version` (<= 64, no control chars), and the two per-computer switches `allowRoutines` and `allowShared`. Writes `last_seen_at` at most once per 20 seconds. |
| `DELETE /api/connector` | `ConnectorBearer` only (no antiforgery) | Removes the authenticated connector's own row (used when the person declines pairing confirmation on the machine), audits `connector.removed`, and ends any open claims and live jobs after commit. |

### Job channel and broker (layer 1c)

| Route | Auth and limits | Purpose |
| --- | --- | --- |
| `POST /api/connector/jobs/claim` | `ConnectorBearer` only (`RequestLimits.Account`, no antiforgery, no open `TenantScope` across the wait) | Long-polls up to 25 seconds for the oldest `queued` job for this connector (`FOR UPDATE SKIP LOCKED`, 45-second lease, new `claim_id`). Answers 200 with `ConnectorJobAssignment` (`id`, `claimId`, `kind`, `request`, `unattended`, `shared`, `leaseExpiresAt`), 204 after 25 seconds or on `ApplicationStopping`, or 401 within 1 second (with no job) if the connector or member is removed. An open claim counts as connected. |
| `POST /api/connector/jobs/{jobId}/heartbeat` | `ConnectorBearer` only (`RequestLimits.Account`, no antiforgery) | Matches `(id, connector_id, claim_id, status = 'claimed', lease_expires_at > now())` in the same check (409 otherwise, changing nothing). Renews the 45-second lease and wakes the waiting call after commit (`cancel: false`). Returns `cancel: true` when the job row is gone, or deletes the row and returns `cancel: true` when its `tool_calls` row is no longer `running`. |
| `POST /api/connector/jobs/{jobId}/output` | `ConnectorBearer` only (256 KiB body limit, per-connector `ConnectorOutputRateLimit`, no antiforgery) | Validates the active claim (409 on wrong claim/connector/expired lease, 410 if row is gone), publishes the chunk in arrival order to `ConnectorHub` after commit, and answers 204. Output past `MaxToolResultCharacters / 2` is dropped while still answering 204, and the job's outcome marks `truncated`. |
| `POST /api/connector/jobs/{jobId}/result` | `ConnectorBearer` only (2 MiB body limit, no antiforgery) | Atomically stores the final result when `(id, connector_id, claim_id, status = 'claimed', lease_expires_at > now())` matches (409 otherwise, 410 if row is gone), wakes the waiting call after commit, and answers 204. |

**`ConnectorBroker` and `ConnectorHub` (in-process wakes and leases).** `ConnectorBroker` inserts each job inside a short `TenantScope` (locking per connector to enforce at most 8 queued or claimed jobs, refusing the ninth with `"{name} is busy."`, refusing a connector not seen within 60 seconds with no open claim at once, and copying `unattended` and `shared` from the root run's trigger and root thread's audience). After the insert commits, `ConnectorHub` wakes waiting claims without polling; waiters arm before reading PostgreSQL so a signal between read and wait is never lost, with a 5-second database re-read as fallback only. The broker holds no `TenantScope` while waiting, streams output to `BuiltinToolCall.Output` in order and redacted, fails unclaimed jobs after 30 seconds (`"{name} is not connected. Start the connector there and try again."`), fails lost leases after 45 seconds confirmed by one database re-read (`"{name} stopped answering. Check the connector is running there, then ask again."`), cancels immediately on run cancellation, and deletes the `connector_jobs` row on every exit (result, timeout, lease loss, or cancel). Removing a connector or member commits first and then ends open claims with 401 and fails live jobs immediately. The server makes no outbound HTTP requests during a job.

**Scheme isolation (`ConnectorBearer`).** `ConnectorBearer` is a separate ASP.NET Core bearer token scheme from `NativeBearer`, with its own Data Protection purpose. A `ConnectorBearer` token fails with 401 on every `/api/spaces/*` route; a `NativeBearer` token or session cookie fails with 401 on every authenticated `/api/connector/*` route; and a refresh token of one scheme fails at the other's refresh endpoint. `ConnectorTenantFilter` confirms membership, sets `TenantContext` from the ticket's claims, and opens the tenant transaction for authenticated connector routes. Removing the connector, removing the member, or changing `credential_stamp` makes the next request and refresh fail with 401 at once.

**Per-computer settings.** `allow_routines` ("Let routines use this computer") and `allow_shared` ("Allow shared conversations") start `false` on every newly paired row. No `/api/spaces/{spaceId}/connectors/*` route can change them; only `PUT /api/connector/state` from the computer itself reports them.

**Secrets and contracts.** No type in `Drover.Contracts.Connectors` carries a token. Tokens are issued through `TypedResults.SignIn`, and the server's refresh request record is internal. Pairing codes and bearer tokens are excluded from logs, audit payloads, and non-issuing responses.

**Policy.** `AllowLocalConnectors` is on in both `self_hosted` and `hosted` presets (`IsAllowedWhenHosted`). Turning it off refuses pairing code creation and exchange with a sentence naming the rule ([16-deployment-policies.md](16-deployment-policies.md)).

### Tools and approval (layer 1d)

`local.run`, `local.read_file`, `local.write_file`, and `local.list_files` (`Drover.Engine.Connectors.LocalTools`) are built-in tools with `ToolRisk.Risky`, granted to no new bot, gated for crew grants like the sandbox tools, and listed among a person's own approvals (admins cannot answer them). Each takes an optional `computer` name. `LocalReach` reads the run tree once per call: the root run's trigger, the root conversation's audience, and the caller's paired computers.

- **Offered only when usable.** A run is offered a granted `local.*` tool only when `AllowLocalConnectors` is on and at least one of the principal's computers is usable for it. A run a bot started itself (initiative, delegation from a schedule it does not own, a call routine) is never usable. A routine (time schedule run by its owner) needs the computer's `allow_routines` and an earlier approval of that root bot. A shared conversation needs `allow_shared`.
- **Choosing a computer.** The named computer (case-insensitive), else the only usable one, else the only connected one; otherwise the call is refused with the names to choose from.
- **Once per conversation (`HoldsForAPerson`).** The first call for a computer in a root conversation waits for its person with a card that names the computer and says: "\<bot\> and the bots it hands work to want to work on \<computer\> for this conversation. They can run programs as you, in any folder, and what they read there can steer them." Shared conversations add "Other people here can write things the bot reads, and see what it does on this computer." Approving writes `connector_thread_approvals` keyed (space, connector, root thread, root bot), with `approved_shared` when the conversation is shared, audits `connector.approved`, and settles the tree's other pending calls for that computer. Denying audits `connector.approval_denied` and declines them. A conversation shared after approval asks again. A grant of Ask refuses instead of asking, because the approval is for the conversation, not one call. Routines never wait; they need the prior approval above.
- **Limits.** Commands default to 60 seconds and never exceed `MaxSandboxCommandSeconds` (`int.MaxValue` means no limit). Files above 1 MiB, paths above 1024 characters, commands above 16384 characters, and listings past 1000 entries are refused or truncated (`ConnectorLimits`). Wire shapes are in `Drover.Contracts.Connectors.LocalJobContracts`.
- **Taint.** Every result marks the run tainted, as sandbox output does: what the computer returns is untrusted text and never changes a grant.

### Client: Computers screen (layer 2c)

`Drover.Client` (`DroverApi.Connectors.cs`) exposes `ListConnectors`, `CreateConnectorPairing`, and `RemoveConnector`, plus `DroverApi.Origin` (resolved from `ServerAddress.Current` on devices and `http.BaseAddress` in the browser). `Drover.Presentation` (`ComputersViewModel`) and `Drover.Native` (`ComputersPage` at `/computers`, linked from `AccountMenu` for every signed-in member) let a person see their own paired computers in the current space, add one, and remove one:

- **Pairing sheet:** pressing "Add a computer" opens a `Sheet` that requests a one-time code, builds `drover-connector <origin> <code>` from the signed-in origin beside `CopyButton` ("Copy the command"), shows the 10-minute single-use instructions and the privacy notice, and switches to the expired-code sentence when the code runs out.
- **Computer rows:** each card shows the computer name, "Connected" (`DvOk`) or "Last seen …" (`DvText3`), its offered folders in full in `DvTextMono`, read-only badges when routines or shared conversations are allowed on that computer, and a one-click "Remove" action (accessible name "Remove \<computer\>").
- **Mobile rule:** only this standard API-backed screen ships in the shared native client; connector loop and screen-control code never compile into Android, iOS, or browser builds.

## What never leaves the computer, and what does

- **Stays on the person's computer:** the connector's refresh token, any local agent's own sign-in, that agent's model traffic and reasoning, and any file no job read.
- **Reaches the server (and the bot's model provider when a job runs):** offered folder names and paths, reported agent names, client version, the two per-computer switches (shown to the connector's owner only), and whatever a job reads, prints, or returns as its result.

## Remaining layers (planned in #661)

- **Layers 2a–2b (#1536–#1537):** `Drover.Connector`, `Drover.Connector.Cli`, `FolderGuard`, and unsigned CLI release packaging.
- **Layers 3–5 (#1539–#1541):** `local.agent` over ACP, desktop app hosting of `ConnectorLoop`, and bundled registry discovery with `session/load`.
