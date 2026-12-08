# 23. Local connector

Decision: [ADR 0039](../adr/0039-a-connector-on-a-persons-own-computer.md). Tracking: issue #661 (and sub-issues #1532 through #1541).

A person pairs their own computer with a space so bots they talk to can work in folders they offer on that machine. The connector makes outbound HTTPS requests only: the server never opens a connection to the person's computer.

## Built today (layers 1a and 1b)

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
| `DELETE /api/connector` | `ConnectorBearer` only (no antiforgery) | Removes the authenticated connector's own row (used when the person declines pairing confirmation on the machine) and audits `connector.removed`. |

**Scheme isolation (`ConnectorBearer`).** `ConnectorBearer` is a separate ASP.NET Core bearer token scheme from `NativeBearer`, with its own Data Protection purpose. A `ConnectorBearer` token fails with 401 on every `/api/spaces/*` route; a `NativeBearer` token or session cookie fails with 401 on every authenticated `/api/connector/*` route; and a refresh token of one scheme fails at the other's refresh endpoint. `ConnectorTenantFilter` confirms membership, sets `TenantContext` from the ticket's claims, and opens the tenant transaction for authenticated connector routes. Removing the connector, removing the member, or changing `credential_stamp` makes the next request and refresh fail with 401 at once.

**Per-computer settings.** `allow_routines` ("Let routines use this computer") and `allow_shared` ("Allow shared conversations") start `false` on every newly paired row. No `/api/spaces/{spaceId}/connectors/*` route can change them; only `PUT /api/connector/state` from the computer itself reports them.

**Secrets and contracts.** No type in `Drover.Contracts.Connectors` carries a token. Tokens are issued through `TypedResults.SignIn`, and the server's refresh request record is internal. Pairing codes and bearer tokens are excluded from logs, audit payloads, and non-issuing responses.

**Policy.** `AllowLocalConnectors` is on in both `self_hosted` and `hosted` presets (`IsAllowedWhenHosted`). Turning it off refuses pairing code creation and exchange with a sentence naming the rule ([16-deployment-policies.md](16-deployment-policies.md)).

## What never leaves the computer, and what does

- **Stays on the person's computer:** the connector's refresh token, any local agent's own sign-in, that agent's model traffic and reasoning, and any file no job read.
- **Reaches the server (and the bot's model provider when a job runs):** offered folder names and paths, reported agent names, client version, the two per-computer switches (shown to the connector's owner only), and whatever a job reads, prints, or returns as its result.

## Remaining layers (planned in #661)

- **Layer 1c (#1534):** job channel (`claim`, `heartbeat`, `output`, `result`), `ConnectorBroker`, in-process wakes, leases, and per-connector output rate limiting.
- **Layer 1d (#1535):** `local.run`, `local.read_file`, `local.write_file`, `local.list_files`, `HoldsForAPerson` once-per-conversation approval, taint recording, and D1/D2 gating.
- **Layers 2a–2c (#1536–#1538):** `Drover.Connector`, `Drover.Connector.Cli`, `FolderGuard`, unsigned CLI release packaging notes, and the Computers screen in the client.
- **Layers 3–5 (#1539–#1541):** `local.agent` over ACP, desktop app hosting of `ConnectorLoop`, and bundled registry discovery with `session/load`.
