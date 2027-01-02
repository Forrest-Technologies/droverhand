# 0079. External build agents run behind DroverHand's protocol, outside the bot-runtime boundary

- Status: Accepted
- Date: 2027-01-02
- Delineated from [0037](0037-external-agent-runtime-boundaries.md). Upholds [0002](0002-isolation-in-postgresql.md), [0006](0006-credentials-belong-to-users-or-spaces.md), [0040](0040-claude-plan-through-the-official-cli.md), [0056](0056-the-python-server-writes-its-own-sql-in-the-tenant-scope.md), and [0074](0074-board-run-ownership.md).
- Source: [Issue 2281](https://github.com/Forrest-Technologies/droverhand/issues/2281), part of [Issue 2278](https://github.com/Forrest-Technologies/droverhand/issues/2278), [Projects Hub proposal](../proposals/projects-hub/plan.md)

## Context

[ADR 0037](0037-external-agent-runtime-boundaries.md) governs a sandboxed bot runtime. An external builder is human-dispatched and unsandboxed. Calling it as an ordinary MCP tool would lose the session with the chat turn and leave Needs you, Restore, and credential isolation without an owner. [ADR 0040](0040-claude-plan-through-the-official-cli.md) already keeps plan sign-in out of stored model credentials.

## Decision

DroverHand owns `BuildAgentAdapter` (`probe_capabilities`, `list_attachable`, `launch`, `poll`, `send`, `cancel`). Vendor payloads stay in compiled adapters and pass `backend/tests/conformance/test_build_agents.py` using recorded fixtures under `backend/tests/fixtures/adapters/build_agents/`. No `TenantScope` spans an external call. Owners and admins configure `build_agent_targets` and the project default build binding. Any space member on an open project may launch, view, steer, cancel, and publish their own sessions. Another member, including an admin, reads zero private session rows (`one_person=True`).

Gates at preflight, launch, attach, send, cancel, and poll: `AllowProjectBoards` with `allow_project_boards`, `AllowExternalBuildAgents` with `allow_external_build_agents`, and `AllowToolConnections` for MCP targets ([16-deployment-policies.md](../architecture/16-deployment-policies.md)). Turning boards or external builds off while reservations exist stops new launches and background polling and surfaces `policy_disabled`. Owner `Mark stopped` and admin `detach-external` remain, so a card never stays permanently locked.

HTTP retries deduplicate on `UNIQUE (space_id, audience_user_id, client_request_id)` (`409` on card or spec mismatch). Only `supports_idempotent_launch = true` adapters (`t3_code_mcp` via `t3_thread_launch` with the same `clientRequestId` and approved spec) may do bounded lost-reply reconciliation before `unreachable`. Non-idempotent adapters never replay `launch`. Ordinary MCP tool calls keep [06-mcp.md](../architecture/06-mcp.md)'s non-replay rule.

Track A (`mcp_mapped`) uses authenticated HTTP-only MCP endpoints (header or OAuth; `host.docker.internal`, or a private overlay or LAN address with `AllowPrivateAddresses`, never container loopback `127.0.0.1` for remote workbenches), sharing a run-independent `resolve_endpoint()`, `Vault`, and `SecureTransport` ([06-mcp.md](../architecture/06-mcp.md)). Server-side URL validation rejects userinfo, whitespace, control characters, `javascript:`, `data:`, `file:`, and URLs over 2048 characters; `pr_url` is `https://` only, and `external_url` is `https://`, `t3-thread://v2/...`, or matching private `http://`. Preflight, list/attach, launch, send, cancel, and poll require enabled targets and connections, `tools.state = 'available'`, matching `pinned_tool_hashes`, `tools.reviewed_definition IS NULL` (`409` / `tool_review_pending` on drift), and principal-only `per_user` credential resolution with no fallback. Discovery (`_record_listing()`) preserves `reviewed_definition` evidence for tools referenced by enabled build targets even with zero bot `tool_grants`. `send` uses `steer` while running, `follow_up` (`mode: "queue"`) after completion on the same thread and worktree, `t3_pending_request` (or `t3_thread_send`) for questions, and Open external only for permission pauses. The compiled `t3_code_mcp` preset maps the adapter ops (details in [Projects Hub proposal](../proposals/projects-hub/plan.md)); `custom_mcp` waits for a second MCP workbench. A `space`-scoped target discloses shared remote-account visibility.

Track B (`subscription_cloud`) waits on a per-vendor ADR. A bot may propose `external_handoff` and never launches one; mixed proposal packets require per-handoff explicit launch confirmation. Track B needs `AllowExternalBuildAgents`, `SubscriptionSignIn = Available`, and `AllowedExternalBuildProviderKinds`, with private `Vault` `per_user` credentials only (never `space`-scoped), calling the vendor's official terms-compliant API or auth flow through `SecureTransport`. It never reuses `model_connection_credentials` (`anthropic_signin`, `openai_signin`, `copilot_signin`, `xai_signin`) or `claude_runner`. `local_acp` waits on the Python `local.agent` port.

`build_agent_targets` stores zero secrets (`ON DELETE RESTRICT` to `tool_connections`); `McpConnections.remove()` disables linked targets. `external_build_sessions` is `one_person=True` with a membership cascade, and external strings are scrubbed before parsing. Cards expose only `active_external_build_at`. Partial unique index `one_active_external_build` on `external_build_sessions` prevents competing external reservations on one card (it cannot span `runs`). Writers take `memberships FOR SHARE -> projects FOR UPDATE -> board_cards FOR UPDATE` to enforce reciprocal exclusion: launch and attach reject active bot attempts in `runs`, and every bot dispatch or retry rejects `active_external_build_at IS NOT NULL`. While reserved, `Board.edit()` refuses stage, drop, `startBot`, and assignee changes (`409`), and `git/board.py:_react()` records `board_events` without auto-transitioning card stage. The reservation holds across `unreachable` and unpublished `completed` review, and releases once on Publish/Complete, Block, confirmed `failed`/`cancelled`, owner `Mark stopped`, or detach. A late poll is discarded when `session.turn_seq != polled_turn_seq` or the session was concurrently finalized or detached; those sessions are never resurrected.

Each of the three functions is `SECURITY DEFINER`, owned by `drover_system`, pins `search_path`, holds restricted `SYSTEM_ROLE_COLUMN_PRIVILEGES` and minimal `EXECUTE` grants, writes non-private metadata (`row_count` or action metadata, never URLs, credentials, or text) to `sys.audit`, and is listed in `SystemFunctions.manifest` and `test_isolation_catalog.py`:

- `sys.external_build_sessions_due(max_rows integer)` atomically claims space-fair `FOR UPDATE SKIP LOCKED` batches (advancing `next_poll_at` by 60s active / 180s unpublished `completed`) and returns only `(space_id, session_id, audience_user_id)` IDs.
- `sys.detach_external_builds(project_id uuid, card_number integer)` verifies owner/admin authority in `sys.current_space()`, transitions matching reserved rows to `status = 'detached'` with `next_poll_at = NULL`, and returns only an integer count.
- `sys.detach_member_external_builds()` is a guarded `BEFORE DELETE ON memberships` trigger returning `trigger`. It releases `board_cards.active_external_build_at` (moving `working` cards to `blocked` with a safe shared notice) without locking `projects` or using `sys.current_user_id()`. User-defined `BEFORE DELETE` or `BEFORE UPDATE` triggers referencing `sys.current_user_id()` are prohibited on `one_person` tables.

One poller, gated on `AllowProjectBoards AND AllowExternalBuildAgents`, covers active and unpublished `completed` sessions. External strings are `tainted = true`. Completion never auto-completes a card. The principal reviews under `turn_seq` / `waiting_turn_id` / `waiting_kind` (`409` if stale), then publishes, follows up, or blocks. Confirmed `failed`/`cancelled` blocks the card (`resume_stage = 'planned'`). Uncertain non-idempotent launches and mid-build credential expiry or revocation (`credentialState = 'needs_reconnect'`, `next_poll_at = NULL`) move to `unreachable`, retaining `active_external_build_at`; reconnecting credentials sets `next_poll_at = now()` to resume polling while keeping the reservation until one of the release conditions above occurs. External billing stays separate from metered spend.

`AllowExternalBuildAgents` is self-hosted `false` (`selfHostedMayLoosen: true`) and hosted locked `false`. Ceilings: `MaxConcurrentExternalBuildsPerSpace` (`10`/`2`, lock `2178`) and `MaxExternalBuildSessionsPerProject` (`200`/`25`, lifetime `external_build_count`), with `policy.json`, presets, and a `test_policy.py` `MATRIX` row. Columns stay in the [Projects Hub proposal](../proposals/projects-hub/plan.md).

## Alternatives considered

- Call the workbench as a granted MCP tool. Lost: the session would vanish with the chat turn.
- Run the builder in the bot sandbox. Lost: it is human-dispatched and outside that governor.
- Store `active_execution_kind` on the card. Lost: bot truth already lives in `runs`.
- Reuse model sign-in or `claude_runner` for Track B. Lost: that would break [ADR 0040](0040-claude-plan-through-the-official-cli.md).
- Ship `custom_mcp` with the first preset. Lost: `AGENTS.md` §6 waits for a second workbench.

## Consequences

Sessions stay observable without vendor types on the wire or private rows in a teammate's read. Three `sys` functions and one poller claim due work and release reservations hidden by `one_person` row-level security. Track B and `local_acp` wait on their prerequisites.

## Reopen when

A second MCP workbench is named; a `subscription_cloud` vendor is ready for its own ADR; `local.agent` can host `local_acp`; or a card needs more than one concurrent reservation.
