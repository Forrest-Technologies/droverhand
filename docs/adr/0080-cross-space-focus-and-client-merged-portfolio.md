# 0080. Cross-space focus is user-owned, and All-spaces Portfolio is merged in the client

- Status: Accepted
- Date: 2027-01-02
- Upholds [0002](0002-isolation-in-postgresql.md), [0003](0003-one-data-path-for-all-clients.md), and [0056](0056-the-python-server-writes-its-own-sql-in-the-tenant-scope.md).
- Source: [Issue 2281](https://github.com/Forrest-Technologies/droverhand/issues/2281), part of [Issue 2278](https://github.com/Forrest-Technologies/droverhand/issues/2278), [Projects Hub proposal](../proposals/projects-hub/plan.md)

## Context

A person often keeps several spaces: one personal space, or one space per client. Portfolio, Horizon, Focus, and capture filing need a view across those spaces. [ADR 0002](0002-isolation-in-postgresql.md) and [ADR 0056](0056-the-python-server-writes-its-own-sql-in-the-tenant-scope.md) keep every tenant read inside one space's `TenantScope`. A server query that named another space would be a tenancy bug even if application code meant well. [ADR 0003](0003-one-data-path-for-all-clients.md) already requires every screen to use the same JSON API.

## Decision

PostgreSQL row-level security stays strict. The server runs zero cross-space queries for Portfolio. `/api/me` and `sys.memberships_for_user()` stay unchanged. Portfolio aggregation adds zero `sys` functions.

`user_project_focus` is `Ownership.USER`, with forced `user_isolation` row-level security on `user_id = sys.current_user_id()`. `GET` and `PUT /api/account/project-focus` store at most three opaque `{spaceId, projectId}` pairs plus `revision`. A write sends `expectedRevision`; a mismatch returns `409`. The table holds no cross-space foreign keys. When all three slots are full, replacing a slot lists all three existing slots, including any slot whose space is temporarily unreachable.

All-spaces Portfolio and Horizon are merged in the client. The client checks global `AllowProjectBoards`, reads `/api/account/project-focus` once, and fans out bounded parallel per-space `GET /api/spaces/{spaceId}/projects/portfolio?zone=<IANA>` (and `/horizon`) requests. Each request runs inside one `TenantScope`. A space with boards disabled returns `404` with typed problem code `boards_disabled` and lands in the collapsed Boards off group. A `5xx` or network failure keeps already loaded spaces visible, offers per-space Retry, and withholds any All clear or No collisions claim while any space is unreachable.

Each space computes collisions in SQL over its untruncated open-project set, never from a truncated Needs you list, and emits structured evidence (`kind`, `matchKey`, `period`, linkable `sources`). Reviewer collisions match strictly on `review_user_id = sys.current_user_id()`. External build contention covers the caller's own active target and project-branch builds. Space-scoped bot contention stays keyed by `(spaceId, botId)` under forced `AUDIENCE` row-level security. Three or more contenders for one collision key group deterministically into one row with linkable `sources`. The client merges cross-space collisions (reviewer load, Monday–Sunday ISO target weeks) deterministically.

Cross-space capture filing is an idempotent two-step client flow that shares one `requestId`. The client creates the card in the destination space, then calls `POST /api/spaces/{srcSpaceId}/captures/{captureId}/mark-filed` in the source space. The mark returns `200` when the target and `requestId` match, and `409` when the capture was discarded or the target mismatches. The flow uses zero cross-space foreign keys and zero cross-space server transactions.

## Alternatives considered

- A server endpoint that reads every membership's projects in one query. Lost: that would name other spaces outside a `TenantScope` and would need new `sys` functions.
- Store Focus as space-owned rows. Lost: Focus is one person's global three-slot commitment across spaces, and independent space-owned tables cannot enforce a single cross-space limit of three without cross-space queries.
- File a capture across spaces in one server transaction. Lost: one transaction cannot hold two spaces under row-level security.
- Derive collisions from the truncated Needs you list. Lost: a capped queue would hide a real collision.

## Consequences

All-spaces reads cost one request per space and stay inside the existing tenancy boundary. A partial outage is visible and retryable, and the client never claims a quiet week while a space is missing. Focus slots can point at a space the person later leaves; the opaque pair stays until the person replaces it. Capture filing can leave a destination card without a source mark if the second step fails; a retry with the same `requestId` recovers without a second card.

## Reopen when

A compliance or product need requires the server to assemble Portfolio across spaces, Focus must enforce that a pair still names a live project, or capture filing must be atomic across two spaces.
