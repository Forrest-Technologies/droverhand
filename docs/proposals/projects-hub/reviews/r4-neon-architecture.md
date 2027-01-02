# Projects Hub · Round 4 architecture review (External Build Agents)

**Verdict: Accept with changes.**

Making External Build Agents first-class citizens behind a DroverHand-owned `BuildAgentAdapter` protocol—shipping Track A (`mcp_mapped`, T3 Code MCP preset + custom declarative mappings) in Stage 2B and deferring Track B (`subscription_cloud`) to Stage 3B—fits DroverHand's adapter, MCP, and tenancy boundaries cleanly. Astra's Round 4 refinements (reservation through unpublished completion, turn identity, two-viewer recovery, `unreachable` vs confirmed stop) moved the design into solid territory.

However, direct verification against the live Python backend, PostgreSQL schema, `mcp/`, `git/`, `boards.py`, `board_runs.py`, `claude_runner/`, `policy.py`, and `tests/test_isolation_catalog.py` uncovered **eight concrete runtime, RLS, and security defects** in `plan.md` (Round 4, rev 2) that must be fixed before Grok's Round 4 devil's-advocate pass and before implementation:

1. **RLS + partial-unique-index bricking on `detach-external` and member departure:** Admin `detach-external` and `DELETE FROM memberships` cannot update another user's `one_person` `external_build_sessions` row under `drover_app` RLS, leaving `one_active_external_build` permanently blocking the card (and leaking existence via `23505`).
2. **`tool_connections` removal never executes `DELETE FROM tool_connections`:** `McpConnections.remove()` marks `status = 'disabled'` and tools `missing`; `ON DELETE CASCADE` on `build_agent_targets.tool_connection_id` will never fire, leaving enabled zombie targets.
3. **`definition_hash` pinning silently bypassed when mapped tools have zero bot grants:** `McpConnections._record_listing()` only sets `tools.reviewed_definition` when `EXISTS(SELECT FROM grants)` (`mcp/service.py:1106-1116`), so ungranted build tools silently overwrite their hash on refresh.
4. **Duplicated bot state in `board_cards.active_execution_kind` invites drift:** `runs` is already `Ownership.SPACE` (visible to all space members). Storing `'bot'` on `board_cards` duplicates truth across 7 bot-lifecycle writers (`stop_board_work`, `board_runs.stopped`, `git/board.py:_react`, etc.). Store only `active_external_build_at timestamptz NULL` on `board_cards` and project `activeExecutionKind` in queries.
5. **Space-wide policy limits unenforceable via `external_build_sessions` under `one_person` RLS, AND `hosted: 0` crashes startup:** `Rule.parse()` in `policy.py:30-33` rejects `0` for every `Limit` rule (`1 <= limit <= UNLIMITED`), and Member B cannot count Member A's `external_build_sessions` rows.
6. **`McpConnections.resolve()` / `GovernedMcp._resolve()` seam + `SpaceOutboundHandler` naming:** Python uses `SecureTransport` (`providers/transport.py:232`), not `SpaceOutboundHandler`, and needs a shared, run-independent endpoint resolver returning `(endpoint, secrets, tokens)` inside an existing `TenantScope`.
7. **`subscription_cloud` ADR 0037/0040 & `SubscriptionSignIn` policy traps:** Must gate Track B on `SubscriptionSignIn = Available` + per-provider allowlist + per-vendor ADR, explicitly forbidding reuse of `model_connection_credentials` or `claude_runner` profiles.
8. **`custom_mcp` safety & untrusted URL schemes:** Replace JSONPath with strict dot-path selectors (matching `awareness/sources.py:_field`), validate `external_url`/`pr_url` schemes server-side (preventing `javascript:`/`file:` injection), scrub secrets before parsing, and default `supports_idempotent_launch = false`.

This review does not edit `plan.md`, `mockup.html`, or product code.

---

## Direct answers to the 4 Round 4 architecture questions

### Q1. Should async external build status tracking use `sys.external_build_sessions_due` + one bounded poller, or avoid a new `sys` function / background loop?

**Decisive answer: Use `sys.external_build_sessions_due(integer)` + one bounded periodic worker loop (`external-builds`), mirroring `sys.board_sources_due` (`git/board.py:249-302`, `worker/host.py:165-169`).**

- **Why a `sys` function cannot be avoided for off-tab polling:** `external_build_sessions` is `Ownership.AUDIENCE` (`one_person=True`) with forced RLS. The worker has no tenant context before discovering which `(space_id, audience_user_id)` has due sessions. Every cross-space worker loop in `backend/drover/worker/host.py:124-184` (`runs`, `tool-sign-in-renewal`, `model-sign-in-renewal`, `memory-forget`, `upload-cleanup`, `meaning-index`, `sandbox-cleanup`, `board-repositories`, `schedules`, `initiative`) uses an ID-only `SECURITY DEFINER` function in `sys` for this exact reason.
- **Why it must NOT piggyback on existing loops:**
  - `sys.claim_runs` (`runs`) is an agent-run execution engine with run leases, attempts, `run_events`, and cancellation semantics; shoehorning a 60-minute external polling state machine into `runs` violates ADR 0037 and §6 simplicity.
  - `Feeds` / `sys.board_sources_due` (`git/board.py:249-253`, `worker/host.py:165-169`) is gated on `AllowGitHostEvents`, which defaults `false` on self-hosted installs without a GitHub App. Primary `t3_code_mcp` users will run with `AllowGitHostEvents = false` and `AllowExternalBuildAgents = true`.
- **Required contract for `sys.external_build_sessions_due(max_rows integer)`:**
  - Atomically claim a bounded batch (`LEAST(GREATEST(max_rows, 1), 20)`) with `FOR UPDATE SKIP LOCKED` and advance `next_poll_at = now() + interval '60 seconds'` in the same statement (preventing double-polling across multiple worker instances, matching `20261226140000_BoardRepositories.sql:63-68`).
  - Prefer fair-queuing across spaces (one per space before a second from any, matching `sys.tool_sign_ins_running_out` in `schema/history.sql:1657-1685`) so one noisy space cannot starve others.
  - Select `WHERE status IN ('queued','running','waiting_input') AND next_poll_at <= now()`. (Rows in `unreachable`, `completed`, `failed`, `cancelled`, or `detached` set `next_poll_at = NULL` so they burn zero polls.)
  - Return **IDs only**: `RETURNS TABLE(space_id uuid, session_id uuid, audience_user_id uuid)` and write `row_count` to `sys.audit` when `total > 0`.
  - Minimal `drover_system` grants (added to `SYSTEM_ROLE_COLUMN_PRIVILEGES` in `backend/tests/test_isolation_catalog.py:331-415`): `SELECT(space_id, id, audience_user_id, status, next_poll_at), UPDATE(next_poll_at)` on `public.external_build_sessions`.
  - Worker loop in `worker/host.py`: gated on `runtime.policy.enabled("AllowProjectBoards") and runtime.policy.enabled("AllowExternalBuildAgents")`, running `periodic(poller.poll, 15)` (one cheap index lookup when idle, backed by `ix_external_build_sessions_due`).
  - **Two-phase poll discipline & stale-turn guard:**
    1. Call `tool_sessions().follow(pool.raw_pool)` (`mcp/source.py:98-102`) so cached MCP sessions in the worker drop immediately when `announce_change` fires `NOTIFY drover_tool_connections` (`mcp/source.py:322-325`).
    2. Short `TenantScope(space_id, audience_user_id)` #1: verify active `memberships`, space settings (`allow_project_boards`, `allow_external_build_agents`), open project (`closed_at IS NULL AND board_enabled IS NOT FALSE`), enabled target, `tool_connections.status <> 'disabled'`, pinned tool hashes, and resolve endpoint/credentials. Record `polled_turn_seq = session.turn_seq`. Close `TenantScope`.
    3. Network call outside `TenantScope`: call `adapter.poll(...)` (or `reconcile_launch` for `queued` rows with `external_session_id IS NULL` older than 45s) with a bounded timeout (15s).
    4. Short `TenantScope(space_id, audience_user_id)` #2: if the transition mutates `board_cards` (e.g. confirmed `failed`/`cancelled` releasing the reservation), lock `memberships FOR SHARE` -> `projects FOR UPDATE` -> `board_cards FOR UPDATE` -> `external_build_sessions FOR UPDATE`; otherwise lock `external_build_sessions FOR UPDATE`. **Discard the poll result if `session.turn_seq != polled_turn_seq` or `session.status` is no longer in `('queued','running','waiting_input')`** (prevents a late poll from clobbering a concurrent `send(follow_up)`, `cancel`, or `detach`).
  - On-demand `POST /external-builds/{sessionId}/refresh` shares the exact same poll function with a per-session debounce (e.g. skip remote call if `updated_at > now() - interval '3 seconds'`).

---

### Q2. How does `mcp_mapped` (`t3_code_mcp`) execute mapped MCP tool calls cleanly via `backend/drover/mcp/` without duplicating transport/auth or depending on `run_id`?

**Verified directly in `backend/drover/mcp/` (`client.py`, `source.py`, `execution.py`, `service.py`, `routes.py`) and `backend/drover/schedules/dispatch.py`:**

- **Transport & session caching are already 100% run-independent:**
  - `McpClient(endpoint).call_tool(name, arguments)` (`mcp/client.py:224-242`) and `McpToolSource` (`mcp/source.py:83-163`) take only `McpEndpoint`—zero `run_id`, `thread_id`, or `bot_id` dependency.
  - `McpLink` (`mcp/client.py:262-267`) uses **`SecureTransport`** (`backend/drover/providers/transport.py:232`)—not the legacy .NET `SpaceOutboundHandler` currently named in `plan.md`. It already enforces `AllowPrivateAddresses`, space `allow_private_addresses`, no redirects, same-origin SSE endpoints, and `MaxToolResponseBytes`.
  - `McpClient.call_tool()` runs with `may_repeat=False` (`mcp/source.py:143`): a dropped socket or `SessionGone` closes the kept link and fails rather than blindly repeating a side-effecting tool call. For read-only `poll()`, `SessionGone` should be treated as a transient error (next tick opens a fresh link).
- **Exact refactor needed (do NOT copy `schedules/dispatch.py:821-824`'s fake `McpRunContext` hack):**
  - `GovernedMcp.prepare()` (`mcp/execution.py:87-160`) is tightly coupled to `tool_calls`, `runs`, `bots`, and `effective_grants(bot_id)`.
  - `McpConnections.resolve()` (`mcp/service.py:281-334`) cannot be called directly as-is for three reasons:
    1. It opens its own `TenantScope` (which raises `TenantScopeError` if called inside an open `TenantScope`, `data/tenancy.py:86-88`).
    2. It returns only `McpEndpoint`—dropping the revealed header secret string needed for `_scrub()` (`mcp/execution.py:424-437`) and hiding `KeptToolTokens` behind `getattr(sign_in.read_tokens, "__self__", None)` (`mcp/service.py:371`).
    3. It does not validate `_valid_secret_header` or filter out `tool_connections.kind = 'openapi'`.
  - **Clean design:** Extract a small public helper in `backend/drover/mcp/service.py` (or `mcp/execution.py`):
    - `resolve_endpoint(work: TenantWork, vault: Vault, connections: McpConnections, policy: Policy, space_id: UUID, user_id: UUID, row: asyncpg.Record, *, timeout_seconds: float = 120.0) -> ResolvedMcpEndpoint` returning `(endpoint, secrets, tokens)`.
    - Reuse it in `GovernedMcp._resolve`, `InitiativeDispatcher._feeds` (`schedules/dispatch.py:837`), and `McpBuildAgentAdapter`.
    - Add a small invocation wrapper that calls `tool_sessions().follow(pool.raw_pool)`, invokes `McpClient(resolved.endpoint).call_tool(tool_name, arguments)` outside `TenantScope`, catches `McpFailure.SIGN_IN_REQUIRED` -> `await resolved.tokens.needs_reconnect()`, and scrubs `(*resolved.secrets, *(resolved.tokens.seen if resolved.tokens else ()))` from the raw MCP payload **before** extracting `external_session_id`, `latest_summary`, `waiting_prompt`, or URLs.
    - Pass tighter per-operation `timeout_seconds` (15s for `probe`/`poll`, 30s for `launch`/`send`/`cancel`) instead of `McpEndpoint`'s 120s default (`mcp/client.py:157`).
    - Enforce `tool_connections.kind = 'mcp'` on `build_agent_targets` creation and resolution (never `'openapi'`).

---

### Q3. How does `board_cards.active_execution_kind` stay 100% consistent with `board_runs` and `external_build_sessions` across concurrent launch, completion, cancel, crash, and restore?

**Decisive answer: Do NOT store `'bot'` on `board_cards`. Replace `board_cards.active_execution_kind` with `board_cards.active_external_build_at timestamptz NULL`, and compute `activeExecutionKind: 'bot' | 'external' | null` in read queries.**

- **Why storing `'bot'` on `board_cards` is fragile:**
  - `runs` is `Ownership.SPACE` (`space_isolation` RLS), so **every** member of the space (including `restore`, `close`, `Board.edit`, and `handoff`) can already read active board runs directly via `one_board_attempt` (`20261226131000_BoardRunIndexes.sql:9-10`) and lock them with `runs ... FOR SHARE NOWAIT` / `FOR UPDATE NOWAIT` (`board_runs.py:118-123`).
  - The *only* reason `board_cards` needs a shared projection is because `external_build_sessions` is `Ownership.AUDIENCE` (`one_person=True`), making Member A's session invisible to Member B and admins.
  - Putting `'bot'` on `board_cards` creates split-brain risk across seven writers that transition or stop bot runs without a single choke point: `board_runs.request_work` (`board_runs.py:92`), `board_runs.finish`/`stopped` (`board_runs.py:194-248`, which only updates cards matching `revision=$3 AND stage='working' AND blocked=''`), `board_runs.revoke` (`board_runs.py:115-142`), `stop_board_work()` triggers on 6 tables (`20261226132000_BoardWorkGuards.sql:4-55`, which set `runs.cancel_requested_at` without touching `board_cards`), `git/board.py:_react` (`git/board.py:148-156`), `git/reviews.py`, and `boards.py:configure`. Any mismatch leaves `active_execution_kind = 'bot'` stuck permanently after a run terminates.
- **How `active_external_build_at timestamptz NULL` guarantees 100% consistency:**
  - **Universal lock order** (matching `boards.py:98-112`, `board_runs.py:118-123`, `projects.py:118-128`, and Round 3 `knowledge/pages.py`):
    `memberships FOR SHARE` -> `projects FOR UPDATE` -> `board_cards FOR UPDATE` -> (`runs FOR UPDATE NOWAIT` | `external_build_sessions FOR UPDATE`).
  - **Mutual exclusion (bot vs external):**
    - `board_runs.request_work()` (`board_runs.py:92-113`) and `git/reviews.py` check `card["active_external_build_at"] IS NULL` under `projects FOR UPDATE` + `board_cards FOR UPDATE` (else `409 Conflict`).
    - External `handoff` / `accept(external_handoff)` checks `card["active_external_build_at"] IS NULL` AND `NOT EXISTS (SELECT 1 FROM runs WHERE board_project_id=$1 AND board_number=$2 AND status IN ('queued','running','waiting'))` under `projects FOR UPDATE` + `board_cards FOR UPDATE`, then atomically sets `board_cards.active_external_build_at = now()`, `stage = 'working'`, `revision = revision + 1`, and inserts `external_build_sessions(status = 'queued', card_revision = old.revision + 1)`.
  - **Closed set of clearers for `active_external_build_at`:**
    1. Owner `publish` (`complete` or `block`) — under `projects FOR UPDATE` -> `board_cards FOR UPDATE` -> `external_build_sessions FOR UPDATE`, checking `session.card_revision == card.revision` and `card.active_external_build_at IS NOT NULL`.
    2. Owner confirmed `cancel` or poller confirmed `failed`/`cancelled` — clears `active_external_build_at = NULL`, moves card to `blocked` (or `planned`—see Change #10 below), increments `revision`.
    3. Owner `mark-stopped` (from `unreachable`) — sets `status = 'cancelled'`, clears `active_external_build_at = NULL`, moves card to `blocked`.
    4. Launch failure before remote dispatch (e.g. immediate `4xx`/validation error before remote session created) — sets `status = 'failed'`, clears `active_external_build_at = NULL`. (On unknown crash/timeout of `queued` where remote may have launched, transition `queued -> unreachable` and **keep** `active_external_build_at` set until reconciled or `mark-stopped`!)
    5. Admin `detach-external`, Project `close` (with force-detach), or `PUT /board` (`board_enabled = false` with force-detach) — via `sys.detach_external_builds` under `projects FOR UPDATE` + `board_cards FOR UPDATE`.
    6. Member removal / account deletion (`DELETE FROM memberships`) — via `sys.detach_member_external_builds` trigger (see Critical Audit #1 below).
  - **Guarding other card writers while reserved:**
    - `Board.edit()` (`boards.py:194-269`): while `old["active_external_build_at"] IS NOT NULL`, refuse stage changes, `stage = 'dropped'`, `startBot = True`, and assignee changes with `409 Conflict` (`"An external build is active on this card."`).
    - `git/board.py:_react()` (`git/board.py:101-162`): if `card["active_external_build_at"] IS NOT NULL`, record the `board_events` row (so PR/check evidence still surfaces in Outcome Review!) but **do not** auto-transition `board_cards.stage` to `review`/`complete` behind the principal's back!
    - `boards.py:configure(enabled=False)` (`boards.py:322-355`): refuse disabling a board while `EXISTS (SELECT 1 FROM board_cards WHERE project_id=$1 AND active_external_build_at IS NOT NULL)` unless an admin passes `forceDetach=True` (calling `sys.detach_external_builds(project_id, NULL)`), matching Project Close.
  - **Restore (`restore-preview` & `restore`):**
    - Hold out any card where `active_external_build_at IS NOT NULL` OR an active board `runs` row exists (locked `FOR SHARE NOWAIT` in `restore`). Bind `previewDigest` to `(card_number, revision, stage, milestone_number, active_external_build_at IS NOT NULL)` + sorted active bot run IDs.

---

### Q4. Are there privacy, credential, or ADR 0037/0040 traps on `subscription_cloud` adapters or `per_user` MCP polling when OAuth expires or is revoked mid-build?

**Yes — four concrete traps verified directly in `mcp/source.py`, `worker/renewal.py`, `signins/service.py`, `claude_runner/app.py`, and ADRs 0037/0040:**

1. **Mid-build `per_user` MCP OAuth expiry / revocation (`mcp/source.py:412-490`, `worker/renewal.py:135-182`):**
   - Proactive renewal (`tool-sign-in-renewal`, `worker/renewal.py:135-182`) and on-demand renewal (`KeptToolTokens` + `_Gate.lock`, `mcp/source.py:446-490`) already prevent parallel polls from double-spending a single-use refresh token, provided `poll()` runs outside `TenantScope`.
   - **Trap:** When a user's token is revoked, expires without a refresh token (`McpFailure.UNAUTHORIZED` when `kept_tokens()` is `None`, `mcp/service.py:345-351`, `mcp/source.py:420-421`), or hits `SIGN_IN_REQUIRED` / `McpCredentialError` mid-build, the remote build is **still running**. The poller MUST NOT mark the session `failed` or release `active_external_build_at`. Instead:
     - Transition the session to `status = 'unreachable'` with `next_poll_at = NULL` (stopping futile 15-second poll loops) and return `credentialState = 'needs_reconnect'` in API views.
     - When the user reconnects (`McpConnections.store_oauth_tokens` or `replace_header`), automatically nudge `next_poll_at = now()` on that user's `unreachable` sessions for that connection (or let the user click **Refresh**) so polling resumes cleanly.
   - **Shared (`credential_scope = 'space'`) MCP target disclosure:** Even though `external_build_sessions` is `one_person=True` inside DroverHand, if an admin configures an MCP target on a `credential_scope = 'space'` connection, another space member calling the same remote workbench under the shared token can see threads on the remote server. Preflight and target creation MUST state this plainly (mirroring `06-mcp.md:107`) and recommend `per_user` for shared spaces.
2. **ADR 0040 strictly forbids reusing `model_connection_credentials` or `claude_runner` for `subscription_cloud`:**
   - `ADR 0040` (`docs/adr/0040-claude-plan-through-the-official-cli.md:7, 19`) forbids calling third-party APIs with Claude CLI sign-in tokens and restricts `claude_runner` (`backend/drover/claude_runner/app.py:169-215`) to single-turn `claude -p` with zero tools, zero workspace, and zero agent loop.
   - `subscription_cloud` adapters MUST NEVER read `model_connection_credentials` (`anthropic_signin`, `openai_signin`, `copilot_signin`, `xai_signin`) or invoke `claude_runner` profiles. Each cloud build adapter must authenticate through the vendor's official, terms-compliant API/auth flow using a dedicated `per_user` credential (`Vault` `private=True`, never `space`-scoped).
3. **`SubscriptionSignIn` policy rule bypass:**
   - `signins/service.py:121-129` and `worker/renewal.py:123` enforce `policy.values["SubscriptionSignIn"] == "Available"` for personal subscription plans.
   - `plan.md` currently gates `subscription_cloud` only on `AllowExternalBuildAgents`. Stage 3B MUST require **both** `AllowExternalBuildAgents == true` **and** `SubscriptionSignIn == "Available"`, plus an operator allowlist rule (e.g. `AllowedExternalBuildProviderKinds`, mirroring `AllowedModelProviderKinds` in `policy.json:741-754`).
4. **ADR 0037 boundary honesty & per-vendor ADR requirement:**
   - ADR 0037 governs *bot runtimes* running inside DroverHand's run loop (requiring every runtime-supplied tool to execute inside DroverHand's sandbox behind DroverHand's tool governor). An external build agent intentionally executes **outside DroverHand's sandbox** under the human's own external workbench/cloud account, gated by explicit human handoff consent and explicit human publication of tainted outputs.
   - Stage 0 ADR #3 must explicitly frame `BuildAgentAdapter` as a **distinct human-dispatched external-execution boundary** (not a loophole around ADR 0037 for bots), and require a **separate vendor-specific ADR** before shipping any concrete `subscription_cloud` adapter (documenting vendor terms compliance, official auth & revocation, `SecureTransport` egress, and external billing separation).

---

## Detailed audit of critical edge cases

### 1. The `detach-external` / membership-removal / `one_active_external_build` RLS trap

Direct trace against PostgreSQL forced RLS (`isolation_catalog.py:345-380`) and `20261226132000_BoardWorkGuards.sql`:

- **Scenario A — Admin calls `POST /projects/{id}/board/cards/{n}/detach-external` (or Force-detach on Close / board disable) for Member A's session:**
  - `external_build_sessions` has `one_person=True` RLS (`audience_user_id = sys.current_user_id()`). Admin B's transaction sees **0 rows** for Member A.
  - If `detach-external` only updates `board_cards`, Member A's `external_build_sessions` row remains `status = 'running'` (or `waiting_input` / `unreachable` / `completed AND outcome_published_at IS NULL`).
  - **Failure:** Partial unique index `one_active_external_build` enforces uniqueness **across all rows ignoring RLS**. Every future external build launch on that card by any member fails forever with **`23505 unique_violation`**, permanently bricking the card and leaking the existence of Member A's invisible session! Meanwhile, the background poller continues waking on Member A's row.
  - **Fix:**
    1. Add `'detached'` to `external_build_sessions.status` CHECK constraint (`IN ('queued','running','waiting_input','completed','failed','cancelled','unreachable','detached')`), excluded from `one_active_external_build` and with `next_poll_at = NULL`.
    2. Add a narrow `SECURITY DEFINER` function **`sys.detach_external_builds(target_project_id uuid, target_card_number integer)`** (owned by `drover_system`, pinned `search_path`, executable by `drover_app`, mirroring `sys.clear_project_threads` at `schema/history.sql:2315-2349` and `sys.forget_tool_credentials` at `schema/history.sql:1510-1547`):
       - Verifies caller is `owner` or `admin` in `public.memberships` for `sys.current_space()`.
       - Updates `public.external_build_sessions` where `space_id = sys.current_space() AND project_id = target_project_id AND (target_card_number IS NULL OR card_number = target_card_number) AND (status IN ('queued','running','waiting_input','unreachable') OR (status = 'completed' AND outcome_published_at IS NULL))` -> sets `status = 'detached', finished_at = COALESCE(finished_at, now()), next_poll_at = NULL, updated_at = now()`.
       - Logs `row_count` to `sys.audit` and returns `integer` count ONLY (zero user IDs, session IDs, URLs, or text).
       - `drover_system` column grants: `SELECT(space_id, project_id, card_number, status, outcome_published_at), UPDATE(status, finished_at, next_poll_at, updated_at)` on `external_build_sessions` (no access to `external_session_id`, `external_url`, `waiting_prompt`, `latest_summary`).
    3. Caller runs under `memberships FOR SHARE` -> `projects FOR UPDATE` -> `board_cards FOR UPDATE`, invokes `sys.detach_external_builds(project_id, card_number)`, clears `board_cards.active_external_build_at = NULL`, moves affected `working` cards to `blocked`, and increments `revision`.

- **Scenario B — Member A is removed from the space (`DELETE FROM memberships`) OR deletes their account (`DELETE FROM users`):**
  - Look at `spaces.py:34-79` (`lock_membership_change`), `schema/history.sql:75, 4810, 4835` (`connectors` FK to `memberships(space_id, user_id) ON DELETE CASCADE`), and `20261231110000_SharedSpaceOwner.sql:23-69` (`sys.preserve_shared_space_owner`).
  - Unlike `stop_board_work()` (`20261226132000_BoardWorkGuards.sql:4-36`), which is `SECURITY INVOKER` and updates space-owned `runs`, a `SECURITY INVOKER` trigger on `memberships` **cannot** see Member A's `one_person` `external_build_sessions` rows, AND during `DELETE FROM users` account deletion `sys.current_space()` is not even set!
  - **Fix:**
    1. Give `external_build_sessions` `FOREIGN KEY (space_id, audience_user_id) REFERENCES memberships(space_id, user_id) ON DELETE CASCADE` (using existing `ak_memberships_space_id_user_id` at `history.sql:4810`, matching `connectors` at `history.sql:4835`; seeder declares `key_parents=("memberships",)` matching `isolation_seeders.py:1076`). This guarantees Member A's private session data and `one_active_external_build` lock are immediately purged on departure or account deletion.
    2. Add a guarded `BEFORE DELETE ON public.memberships` `SECURITY DEFINER` trigger **`sys.detach_member_external_builds()`** (modeled directly on `sys.preserve_shared_space_owner()` in `20261231110000_SharedSpaceOwner.sql:23-56`, checking `TG_RELID = 'public.memberships'::regclass AND TG_WHEN = 'BEFORE' AND TG_OP = 'DELETE'`):
       - Finds reserved `(project_id, card_number)` rows in `public.external_build_sessions` for `(OLD.space_id, OLD.user_id)`.
       - Updates those `public.board_cards` rows in `OLD.space_id` ordered by `(project_id, number)` (**strictly without locking `projects`**, matching the lock footprint of existing `fk_board_cards_member ON DELETE SET NULL` at `20261226120000_ProjectBoards.sql:26` and avoiding any `spaces`/`memberships` <-> `projects` lock inversion with `Board.edit()` at `boards.py:217-220`!): sets `active_external_build_at = NULL`, moves `working` cards to `blocked` (`"External build owner left the space."`), and increments `revision`.
       - Then the `ON DELETE CASCADE` FK removes Member A's `external_build_sessions` rows cleanly in the same transaction.
    3. Note: `DELETE FROM projects` (`projects.py:114-147`) cascades `projects -> board_cards -> external_build_sessions` internally as table owner, so project deletion stays clean (and should require `includeBoard = True` / warn if any `active_external_build_at IS NOT NULL`).

### 2. `tool_connections` lifecycle & `definition_hash` pinning traps

Verified in `backend/drover/mcp/service.py`:

- **Bug 1 (`ON DELETE CASCADE` never fires):** `McpConnections.remove()` (`mcp/service.py:549-620`) NEVER deletes from `tool_connections` because `tools`, `tool_connection_credentials`, `oauth_flows`, and `extension_installs` all use `ON DELETE RESTRICT` (`schema/history.sql:339, 353, 376, 2193`). It sets `tool_connections.status = 'disabled'` and `tools.state = 'missing'`.
  - **Fix:** Change `build_agent_targets.tool_connection_id` FK from `ON DELETE CASCADE` to `ON DELETE RESTRICT` (composite `(space_id, tool_connection_id)`). In `McpConnections.remove()`, also execute `UPDATE build_agent_targets SET enabled = false, updated_at = now() WHERE tool_connection_id = $1`. Every read/preflight/launch/poll must treat `tool_connections.status = 'disabled'` as `credentialState = 'target_disabled'`.
- **Bug 2 (Ungranted mapped tools bypass `reviewed_definition`):** In `McpConnections._record_listing()` (`mcp/service.py:1106-1116`), `UPDATE tools SET reviewed_definition = $2::jsonb WHERE id = $1 AND EXISTS(SELECT FROM grants)` writes **nothing** when a tool has zero `tool_grants`—which is the normal, secure posture for `t3_thread_launch` / `t3_thread_send` / `t3_thread_interrupt` so bots cannot invoke them directly! `tools.definition_hash` is then overwritten silently (`mcp/service.py:1120-1130`).
  - **Fix:**
    1. Store `pinned_tool_hashes jsonb NOT NULL DEFAULT '{}'::jsonb` (`{tool_name: definition_hash}`) directly on `build_agent_targets`, captured when an admin saves or reviews the target.
    2. At preflight, launch, send, cancel, and poll: verify every mapped tool on `target.tool_connection_id` has `tools.state = 'available' AND tools.reviewed_definition IS NULL AND tools.definition_hash = target.pinned_tool_hashes->>tools.name`. Any mismatch returns `credentialState = 'tool_review_pending'` and **blocks new launches and `send`/`cancel` write calls** until an admin confirms the updated hashes via `POST /build-targets/{id}/review` (bound to expected hashes -> `409` on drift).
    3. Also update `McpConnections._record_listing()` (`mcp/service.py:1106-1116`) so `reviewed_definition` is also populated when a tool is referenced by an enabled `build_agent_targets` row, keeping Connections -> Tools review UI accurate.

### 3. Policy limits under `one_person` RLS & `policy.py` validation crash

- **Startup crash (`backend/drover/policy.py:30-33`, `backend/tests/test_policy.py:338`):** `Rule.parse()` enforces `1 <= limit <= UNLIMITED` for every `isLimit` rule. `plan.md`'s proposed `hosted: 0` for `MaxConcurrentExternalBuildsPerSpace` and `MaxExternalBuildSessionsPerProject` will fail `Policy.resolve()` and `test_policy.py`.
  - **Fix:** Set valid positive ceilings on hosted (e.g. `MaxConcurrentExternalBuildsPerSpace`: self-hosted `10`, hosted `2`; `MaxExternalBuildSessionsPerProject`: self-hosted `200`, hosted `25`), while keeping `AllowExternalBuildAgents` locked `false` on hosted (matching `AllowProjectBoards = false` + `MaxBoardCardsPerProject = 100` in `test_policy.py:33-34`).
- **RLS bypass on space-wide count checks:** Under `one_person=True` RLS, Member B querying `SELECT count(*) FROM external_build_sessions` sees only Member B's own rows, silently failing to enforce space-wide limits.
  - **Fix (zero new `sys` functions!):**
    - Enforce `MaxConcurrentExternalBuildsPerSpace` by counting `SELECT count(*) FROM board_cards WHERE active_external_build_at IS NOT NULL` (serialized under `pg_advisory_xact_lock(hashtextextended(sys.current_space()::text, 2178))`)—`board_cards` is `Ownership.SPACE`, so this counts every member's reserved external build accurately with zero privacy leak.
    - Enforce `MaxExternalBuildSessionsPerProject` via an integer counter `projects.external_build_count integer NOT NULL DEFAULT 0` incremented atomically under `projects FOR UPDATE` (`WHERE id=$1 AND external_build_count < $2`), mirroring `projects.board_number` for `MaxBoardCardsPerProject` (`boards.py:187-194`).

### 4. `queued` crash reconciliation & idempotency

- `plan.md` says retry/poller reconciles a crashed `queued` launch by `client_request_id`, "or marks `failed` after a bounded launch timeout".
- **Two fixes needed:**
  1. **Transition unresolved `queued` timeout to `unreachable`, NOT `failed`:** Marking an unconfirmed launch `failed` releases `active_external_build_at` and offers a one-click retry—risking a duplicate build if the remote workbench actually accepted `t3_thread_launch` before the crash. Transitioning `queued -> unreachable` (after e.g. 45s without `external_session_id` when read-only reconciliation finds no match) preserves the card reservation and forces the user to verify the external workbench before clicking **Mark stopped**.
  2. **Do not blindly re-invoke `launch` on `custom_mcp`:** Add `supports_idempotent_launch: bool` on `BuildAgentAdapter` (`True` for `t3_code_mcp` via `clientRequestId`, `False` by default for `custom_mcp`). Never re-call `launch` automatically in the background poller; only use read-only lookup (`reconcile_launch`) or transition to `unreachable`. On HTTP `POST /handoff` retry with the same `requestId`, return the existing session idempotently via `UNIQUE (space_id, audience_user_id, client_request_id)` (or `409` if reused on a different card/spec).

### 5. `custom_mcp` mapping safety & untrusted URL sanitization

- **Replace "JSONPath/field maps" with strict dot-path selectors:** Reuse DroverHand's existing safe `_field(value, path)` pattern (`backend/drover/awareness/sources.py:165-173`—dot-separated keys + integer list indices only, max depth 8, zero expressions/regex/eval, zero new packages per `AGENTS.md` §5/§6).
- **Schema-validated static argument templates:** Map each slot (`launch`, `poll`, `send`, `cancel`, optional `probe`/`list_projects`) to a closed allowlist of typed placeholders (`prompt`, `title`, `branch`, `base_ref`, `external_project_ref`, `external_session_id`, `cursor`, `message`, `mode`, `reason`, `client_request_id`) validated against `tools.input_schema` at target save time, using JSON-typed substitution (never string interpolation).
- **Fail-closed status enum mapping:** Any unrecognized status string returned by a `custom_mcp` server must stay `running` (never silently mapping to `completed` or `failed`) and transition to `unreachable` after repeated unparseable polls.
- **Strict server-side URL scheme validation on `external_url` and `pr_url`:**
  - Because `external_url` and `pr_url` originate from an untrusted MCP server, validate both on ingest and before API serialization:
    - `pr_url`: `https://` only, no userinfo/control chars, `<= 2048` chars.
    - `external_url`: `https://` only, OR adapter-allowlisted deep link (`t3-thread://` strictly for `t3_code_mcp`, restricted to safe path/UUID chars), OR `http://` only when the target's `tool_connections.url` is `http://` under `AllowPrivateAddresses`. Reject and drop `javascript:`, `data:`, `file:`, `vbscript:`, etc.
- **Secret scrubbing & size bounds:** Scrub connection header secrets and `KeptToolTokens.seen` from every MCP response before extracting or storing any field; strip NUL bytes; bound `external_session_id <= 256`, `cursor <= 1024`, `waiting_prompt <= 4 KB`, `latest_summary <= 16 KB`.

---

## Numbered changes to fold into `plan.md` before Grok's Round 4 pass

1. **Fix `detach-external` and member-departure RLS traps (Schema + `sys` functions):**
   - Add `'detached'` to `external_build_sessions.status` CHECK (excluded from `one_active_external_build`).
   - Add `FOREIGN KEY (space_id, audience_user_id) REFERENCES memberships(space_id, user_id) ON DELETE CASCADE` to `external_build_sessions` (matching `connectors`, seeder `key_parents=("memberships",)`).
   - Document three small, audited `sys` functions for Stage 2B (updating Principle #9, `SystemFunctions.manifest`, and `test_isolation_catalog.py`):
     - `sys.external_build_sessions_due(integer)` (atomic claim + 60s `next_poll_at` lease, IDs only, fair across spaces),
     - `sys.detach_external_builds(uuid, integer)` (admin-only in `sys.current_space()`, sets reserved sessions `'detached'`, returns count only),
     - `sys.detach_member_external_builds()` (`BEFORE DELETE ON memberships` trigger releasing `board_cards.active_external_build_at` without locking `projects`, covering both admin removal and `DELETE FROM users`).
2. **Replace `board_cards.active_execution_kind` column with `board_cards.active_external_build_at timestamptz NULL`:**
   - Keep bot-run state single-source-of-truth in space-owned `runs` (`one_board_attempt` + `FOR SHARE NOWAIT`); compute `activeExecutionKind: 'bot' | 'external' | null` in API projections.
   - Add explicit guards while `active_external_build_at IS NOT NULL`: refuse `Board.edit()` stage/drop/`startBot`/assignee changes (`409`), prevent `git/board.py:_react()` from auto-transitioning card stage (while still recording `board_events`), and require `forceDetach` on `PUT /board` (`board_enabled = false`) just like Project Close.
3. **Fix `build_agent_targets` FK, `McpConnections.remove()`, and `pinned_tool_hashes`:**
   - Change `build_agent_targets.tool_connection_id` to composite `FOREIGN KEY (space_id, tool_connection_id) REFERENCES tool_connections(space_id, id) ON DELETE RESTRICT` (and require `tool_connections.kind = 'mcp'`).
   - Specify composite FKs `(space_id, default_build_target_id)` on `projects` and `(space_id, target_id)` on `external_build_sessions` (`ON DELETE SET NULL (...)`).
   - Update `McpConnections.remove()` (`mcp/service.py:549-620`) to set `build_agent_targets.enabled = false` when disabling `tool_connections`, and treat `tool_connections.status = 'disabled'` as `target_disabled` everywhere.
   - Add `pinned_tool_hashes jsonb NOT NULL` on `build_agent_targets` + `POST /build-targets/{id}/review`, and extend `McpConnections._record_listing()` (`mcp/service.py:1106-1116`) to mark `reviewed_definition` for tools referenced by enabled `build_agent_targets` even when `tool_grants` is empty.
4. **Extract run-independent MCP endpoint resolution & fix `SpaceOutboundHandler` naming:**
   - Replace all references to `SpaceOutboundHandler` with **`SecureTransport`** (`backend/drover/providers/transport.py:232`).
   - Specify extracting a shared `resolve_endpoint(work, ...)` helper returning `(McpEndpoint, secrets, KeptToolTokens)` usable inside an existing `TenantScope` (reused by `GovernedMcp`, `InitiativeDispatcher`, and `McpBuildAgentAdapter`), with `tool_sessions().follow(pool.raw_pool)`, per-op timeouts (15s `probe`/`poll`, 30s `launch`/`send`/`cancel`), and mandatory secret scrubbing before response parsing.
5. **Fix `policy.json` hosted limits & space-wide quota enforcement under `one_person` RLS:**
   - Change hosted defaults in `plan.md` from `0` to positive integers (`MaxConcurrentExternalBuildsPerSpace`: `10` / `2`; `MaxExternalBuildSessionsPerProject`: `200` / `25`) so `Policy.resolve()` (`policy.py:30-33`) passes while `AllowExternalBuildAgents` stays locked `false` on hosted.
   - Enforce `MaxConcurrentExternalBuildsPerSpace` via `COUNT(*) FROM board_cards WHERE active_external_build_at IS NOT NULL` (under space advisory lock `2178`), and `MaxExternalBuildSessionsPerProject` via `projects.external_build_count integer NOT NULL DEFAULT 0` under `projects FOR UPDATE`.
6. **Tighten `queued` crash reconciliation & mid-build OAuth expiry handling:**
   - Transition unconfirmed `queued` launch timeouts to `unreachable` (keeping `active_external_build_at` reserved), never `failed`; never auto-re-call `launch` in the poller.
   - On mid-build `McpCredentialError` / `SIGN_IN_REQUIRED` / `UNAUTHORIZED` (when `kept_tokens` is `None`), transition to `unreachable` with `next_poll_at = NULL` and `credentialState = 'needs_reconnect'`, resuming polling when the user reconnects or refreshes. Disclose shared-account visibility on `credential_scope = 'space'` MCP targets.
7. **Harden `custom_mcp` mapping & URL sanitization:**
   - Replace "JSONPath/field maps" with strict dot-path selectors (matching `awareness/sources.py:_field`, max depth 8, zero new packages), closed typed placeholder allowlist validated against `input_schema`, fail-closed status mapping, `supports_idempotent_launch = false` default, and strict server-side URL scheme allowlisting on `external_url` and `pr_url`.
8. **Tighten Track B (`subscription_cloud`) ADR 0037/0040 & policy boundaries:**
   - Gate `subscription_cloud` on `AllowExternalBuildAgents = true` **AND** `SubscriptionSignIn = Available` + an operator provider allowlist (`AllowedExternalBuildProviderKinds`).
   - State explicitly that `subscription_cloud` is strictly `per_user` only, MUST NOT reuse `model_connection_credentials` or `claude_runner` profiles (ADR 0040), sits outside DroverHand's bot-sandbox boundary via human handoff + tainted-output publication (delineated from ADR 0037 in Stage 0 ADR #3), and requires a separate vendor-specific ADR per concrete cloud provider before implementation.
9. **Clarify space-setting toggle off & confirmed-stop target stage:**
   - Specify that turning off space `allow_external_build_agents` or `allow_project_boards` stops new launches and background polling on active sessions (surfacing `target_disabled` / `policy_disabled` so the owner can `Mark stopped` or an admin can `detach-external`).
   - Reconcile the small stage wording mismatch between `plan.md` ("confirmed `failed` or `cancelled` moves the card to `Blocked` (`resume_stage = 'working'`)") and `r4-astra-design.md` ("returns stopped builds to `Planned` for an explicit retry"): pick one explicitly (`Blocked` with `resume_stage = 'planned'` and a single **Retry handoff** action keeps failure visibility in Needs you while letting retry re-enter the `Planned` handoff path cleanly).

---

## Verification and limits

- **Verified directly by reading source files in this workspace:**
  - `docs/proposals/projects-hub/plan.md` (Round 4, rev 2), `docs/proposals/projects-hub/reviews/r4-astra-design.md`, `docs/proposals/projects-hub/reviews/r3-neon-architecture.md`
  - `docs/architecture/06-mcp.md`, `docs/adr/0037-external-agent-runtime-boundaries.md`, `docs/adr/0040-claude-plan-through-the-official-cli.md`
  - `backend/drover/mcp/client.py`, `source.py`, `execution.py`, `service.py`, `routes.py`
  - `backend/drover/git/board.py`, `backend/drover/boards.py`, `backend/drover/board_runs.py`, `backend/drover/projects.py`, `backend/drover/spaces.py`, `backend/drover/data/tenancy.py`
  - `backend/drover/worker/host.py`, `backend/drover/worker/renewal.py`, `backend/drover/awareness/sources.py`, `backend/drover/schedules/dispatch.py`
  - `backend/drover/claude_runner/app.py`, `backend/drover/signins/service.py`, `backend/drover/signins/runner.py`
  - `backend/drover/policy.py`, `backend/drover/catalog/policy.json`, `backend/tests/test_policy.py`
  - `backend/drover/schema/SystemFunctions.manifest`, `backend/drover/schema/history.sql`, `backend/drover/schema/python/20261226120000_ProjectBoards.sql`, `20261226131000_BoardRunIndexes.sql`, `20261226132000_BoardWorkGuards.sql`, `20261226140000_BoardRepositories.sql`, `20261226151000_BoardReviewGuards.sql`, `20261231110000_SharedSpaceOwner.sql`
  - `backend/tests/isolation_catalog.py`, `backend/tests/test_isolation_catalog.py`, `backend/tests/isolation_seeders.py`
- **Not run / out of scope for this review:**
  - Did not run `pytest`, `mypy`, `ruff`, `npm run check`, or live PostgreSQL migrations (proposal review only; no code or migrations were written).
  - Did not inspect a live T3 Code MCP server's wire responses beyond the tool parameter contracts referenced in `plan.md`; exact T3 Code `t3_thread_read` status/turn schema fields must be recorded into `backend/tests/fixtures/adapters/build_agents/` before Stage 2B ships.
  - Did not run `scripts/area-status.sh` (no claim is made about the completion state of any repository capability).
