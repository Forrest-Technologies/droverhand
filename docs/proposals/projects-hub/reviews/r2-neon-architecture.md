# Projects hub · Round 2 architecture review

**Verdict: Accept with changes.**

Concept 4 properly absorbed Round 1's structural fixes (`user_project_focus` as `Ownership.USER`, dedicated 1:1 `knowledge_bases.project_id`, `current_change_id`, snapshotted `plan_revisions`, `audience_user_id` on `plan_proposals`, boards-off gating) and Astra/Grok's product sharpenings (brownfield Adopt with crew, single-packet review, Live Crew + 7-day principal spend, private snoozes, structured collisions, concurrency-safe restore preview, member-editable open-project `phase`).

Direct verification against the current Python server, PostgreSQL schema, `git/`, `runs/`, `worker/`, `accounts/`, and isolation catalog surfaced **eight concrete mismatches** introduced in concept 4 that will fail at implementation or silently drop data unless fixed before Grok's Round 2 devil's-advocate pass:

1. **`Forge` and `board_events` cannot back named `check_passing`, `path_updated`, or `project_doc_links` as written** (check names are not stored, file paths/SHAs are never read, and `board_sources` rejects PATs).
2. **Delegated child runs have `threads.project_id = NULL`**, which silently breaks BOTH Portfolio Live Crew / 7-day spend aggregation AND child-bot access to project instructions and the dedicated Book during Adopt/Shape.
3. **Adding `boardsAllowed` to `/api/me` violates "zero new/changed `sys` functions"** because `/api/me` reads spaces exclusively through `sys.memberships_for_user()`.
4. **Missing indexes on `usage_records` and `runs`** turn Portfolio's 7-day spend and Live Crew queries into cross-history / cross-space scans.
5. **Preflight names nonexistent tool grants (`git.read`, `web.search`)**, and **`contributors jsonb` must be server-derived** from the `runs` tree rather than trusting model output.
6. **Three missing `ON DELETE` clauses** (`milestone_criteria.ref_page_id`, `plan_shelves.decision_page_id`, `projects.current_milestone`/`launch_milestone`, and `plan_proposals.thread_id`) will trigger `23503` FK errors on `DELETE FROM projects` or `delete_side_chat`.
7. **No user `time_zone` column exists** in `users`/`user_profiles`/`user_appearance`, and **`Board.lock()` rejects `board_enabled IS NULL`** (breaking morning-after access for legacy chat-only projects unless tri-state handling is explicit).
8. **Stage 1B is overloaded** with new `Forge` protocol work (`stat_paths`, `project_doc_links`, `path_updated`) while needlessly deferring `user_project_focus` to Stage 3 (creating throwaway per-space focus code).

This review does not edit `plan.md`, `mockup.html`, or product code.

---

## Direct answers to the six Round 2 questions

### 1. `project_doc_links` and `repo` criteria vs real `backend/drover/git/`

**Only `pr_merged` can ride on existing `board_events` / `Forge` today. Named `check_passing`, `path_updated`, and `project_doc_links` (`last_seen_sha`, drift) all require explicit `Forge` adapter, schema, and conformance additions.**

Verified directly in code:

- **Check names are NOT stored (`backend/drover/git/forge.py:13-22`, `github_forge.py:157-169,204-220`, `gitlab_forge.py:139-157,194-205`, `backend/drover/schema/python/20261226140000_BoardRepositories.sql:22-37`):**
  - `Change` carries only `(kind, key, head, at, card, opened)`.
  - `GitHubForge` sets `object_key = _id(check["id"])` (the numeric GitHub `check_run.id`, which changes on every run), **never** `check["name"]` (e.g., `replay-suite`).
  - `GitHubForge.poll()` (`github_forge.py:124-169`) only polls `commits/{sha}/check-runs` for **at most 2 PRs per poll pass** and never polls default-branch commits.
  - `GitLabForge.poll()` (`gitlab_forge.py:139-157`) does not poll pipelines or jobs at all; `verify()` (`gitlab_forge.py:194-205`) only handles `object_kind == "pipeline"` with numeric `_id(pipeline["id"])` and no job names.
  - `board_events.confirmed` (`git/board.py:527-534`) is only settable on `kind = 'open'` PRs linked to a card; check rows stay `confirmed = false`.
- **File paths and blob/commit SHAs are never read (`forge.py:42-48`):**
  - `Forge` has only three methods: `resolve`, `poll`, `verify`. Neither `GitHubForge` nor `GitLabForge` inspects commit file lists, reads blob SHAs, or opens PRs.
  - `GitLabForge` (`gitlab_forge.py:73-136`) is hardcoded to one unauthenticated *public* project (`visibility == "public"`).
- **Self-hosted binding limit (`git/board.py:72,391`, `backend/drover/catalog/self_hosted.json:893`):**
  - `AllowGitHostEvents` defaults to `false` even on self-hosted.
  - `board_sources` explicitly rejects personal access tokens (`a.token_secret_id IS NULL AND NOT a.token_is_personal`), requiring a GitHub App installation (or env-configured public GitLab project). Self-hosted operators using a PAT can grant bots sandbox git access (`git/command.py`), not `board_sources`.

**Decisive fix:**
1. **For named `check_passing`:** Add nullable `check_name text` (max 200 chars) to `Change` (`forge.py`) and `board_events`, populated from `check["name"]` in `GitHubForge.poll`/`verify` (and pipeline ref/name in `GitLabForge`, documenting that GitLab witnesses whole-pipeline status unless job polling is added), indexed on `(space_id, source_id, check_name, happened DESC) WHERE check_name IS NOT NULL`. Add recorded fixtures to `backend/tests/conformance/test_forge.py`.
2. **For `project_doc_links` (`last_seen_sha`) and `path_updated`:** Add one bounded read method to `Forge`:
   `stat_paths(installation, name, repository, paths: Sequence[str], ref: str | None) -> Mapping[str, PathHead]`
   (capped at 30 paths = `MaxDocLinksPerProject`), invoked inside the existing `Feeds.poll()` loop (`git/board.py:272`, zero new background loops) and on-demand when a link is added or refreshed (outside `TenantScope` per `AGENTS.md` §2), with offline conformance tests in `test_forge.py`.
3. **Move `Forge.stat_paths`, `project_doc_links` automated drift polling, and `path_updated` (plus `check_passing`) into Stage 2** so Stage 1B ships `pr_merged` on existing `board_events` without blocking on forge protocol expansion (see Question 6).
4. **Stage 4 Book-to-repo PR mirroring:** Do not overload read-only `Forge` (`GitLabForge` has no auth token). Scope Stage 4 PR creation explicitly to write-authorized `GitHost` / GitHub App installations (`contents: write`, `pull_requests: write`) with explicit human consent, or keep it GitHub-App-only initially.

---

### 2. Portfolio 7-day principal spend & live crew query

**Yes, it can be one cheap grouped query — *only* if you join through `root_run_id` and add two missing indexes. Naive joins on `runs.thread_id` will silently miss every delegated child run.**

Verified directly in code and schema:

- **Critical bug — delegated child runs have `threads.project_id = NULL` (`backend/drover/worker/delegation.py:163-173`):**
  - `delegation.begin()` inserts a fresh `threads` row with `origin = 'delegation'` and **no `project_id`** (`NULL`).
  - The child `runs` row carries `root_run_id = root`, `parent_run_id = parent.run`, and `principal_user_id = parent.user` (`delegation.py:174-189`).
  - `usage_records` (`backend/drover/worker/execute.py:746-760`, `history.sql:521-536`) stores BOTH `run_id` and `root_run_id` (plus `principal_user_id`, added nullable in `history.sql:3848`).
  - Board runs (`board_runs.py:55-68`) also set `threads.project_id = project` on their root thread.
  - Therefore, joining `u.run_id -> runs.thread_id -> threads.project_id` drops every delegated child run's spend and live status!
  - **Fix:** Anchor BOTH Live Crew and 7-day spend to the **root run's thread**:
    - **7-day principal spend:** `usage_records u JOIN runs root ON root.space_id = u.space_id AND root.id = u.root_run_id JOIN threads rt ON rt.space_id = root.space_id AND rt.id = root.thread_id LEFT JOIN model_connections c ON c.space_id = u.space_id AND c.id = u.model_connection_id WHERE u.created_at >= $since AND root.principal_user_id = sys.current_user_id() AND rt.project_id IS NOT NULL`.
    - Using `root.principal_user_id = sys.current_user_id()` covers legacy `usage_records` rows where `u.principal_user_id` may be `NULL`, matches `delegation.py:181` (every child inherits root's principal), and guarantees strict principal isolation.
    - Reuse `by_model` / `PLAN_KINDS` / `openai_key` and `Total` semantics from `backend/drover/runs/usage.py:42-122` so subscription plans (`PLAN_KINDS`) stay out of metered dollar totals and unpriced/multi-currency calls are flagged honestly.
    - **Live Crew:** `runs r JOIN runs root ON root.space_id = r.space_id AND root.id = r.root_run_id JOIN threads rt ON rt.space_id = root.space_id AND rt.id = root.thread_id WHERE r.status IN ('queued','running','waiting') AND rt.project_id IS NOT NULL`. Because `threads` has forced `AUDIENCE` RLS (`audience_user_id IN (sys.everyone(), sys.current_user_id())`), the `JOIN threads rt` automatically restricts visibility to shared project threads and the caller's own private threads (including `Scout -> Atlas` child delegations via `r.parent_run_id` / `r.bot_id`), without exposing another member's private runs.
- **Missing indexes (`backend/drover/schema/history.sql:774-782,820-826,3850`):**
  - `usage_records` has `ix_usage_records_principal_user_id (principal_user_id)` with **no `space_id` or `created_at`**, and no `(space_id, created_at)` index. Every Portfolio load across N spaces would scan the user's entire historical ledger.
  - `runs` has `ix_runs_status_lease_expires_at (status, lease_expires_at) WHERE status IN ('queued','running','waiting')` with **no leading `space_id`**, forcing cross-space scans on hosted/multi-space servers before RLS filtering.
  - **Fix:** Add two `CONCURRENTLY` indexes:
    1. `CREATE INDEX CONCURRENTLY ix_usage_records_space_created_root ON usage_records (space_id, created_at DESC, root_run_id) WHERE root_run_id IS NOT NULL;`
    2. `CREATE INDEX CONCURRENTLY ix_runs_space_active_root ON runs (space_id, root_run_id, id) WHERE status IN ('queued', 'running', 'waiting');`

---

### 3. `project_snoozes` (`AUDIENCE`, `one_person=True`) and `DELETE FROM projects` under forced RLS

**Yes — `project_snoozes` passes `isolation_catalog.py`, and PostgreSQL `ON DELETE CASCADE` / `ON DELETE SET NULL` over another user's `one_person` rows IS safe under `FORCE ROW LEVEL SECURITY` — provided three missing `ON DELETE` clauses elsewhere in the proposal are fixed.**

Verified directly in code and PostgreSQL rules:

- **Catalog compliance (`backend/tests/isolation_catalog.py:259-380,424`, `backend/drover/schema/python/20261231100000_BotPins.sql`):**
  - `project_snoozes` (`space_id NOT NULL`, `project_id NOT NULL`, `audience_user_id NOT NULL CHECK (audience_user_id <> sys.everyone())`, `PK (space_id, project_id, audience_user_id)`, composite FK `(space_id, project_id) REFERENCES projects(space_id, id) ON DELETE CASCADE`, forced RLS + `space_isolation`, restrictive `audience`, restrictive `one_person`) matches `bot_pins` (`20261231100000_BotPins.sql:1-27`) and passes every check in `test_isolation_catalog.py` once registered in `isolation_seeders.py` with `one_person=True`.
- **Why `ON DELETE CASCADE` / `ON DELETE SET NULL` works under `FORCE ROW LEVEL SECURITY`:**
  - PostgreSQL executes internal referential integrity triggers (`RI_FKey_cascade_del`, `RI_FKey_setnull_del`) as the **referencing table's owner** (`drover_owner`, never `drover_app` — enforced by `isolation_catalog.py:424` and `roles.sql:10-11`) with `SECURITY_LOCAL_USERID_CHANGE | SECURITY_NOFORCE_RLS`. PostgreSQL intentionally skips `FORCE ROW LEVEL SECURITY` for the table owner inside FK actions so RLS can never break referential integrity.
  - DroverHand already uses this exact pattern on `bot_pins` (`20261231100000_BotPins.sql:7`) and `memory_vectors` (`AUDIENCE`) -> `knowledge_pages` (`SPACE`) `ON DELETE CASCADE` (`20261223190000_Knowledge.sql:128`).
  - By contrast, `threads` needed `sys.clear_project_threads` (`history.sql:2270,2315`) ONLY because `threads.project_id` has **`ON DELETE RESTRICT`** plus a user-defined trigger (`trg_threads_project_owner`) checking `sys.current_user_id()`, so `projects.py:remove_project` had to `UPDATE threads SET project_id = NULL` before `DELETE FROM projects`.
- **Guardrails & three real FK bugs caught in concept 4:**
  1. Never attach a user-defined `BEFORE DELETE`/`BEFORE UPDATE` trigger referencing `sys.current_user_id()` to `project_snoozes`, `plan_proposals`, or `work_captures`.
  2. **Fix `DELETE FROM projects` cascade cycle/order hazards:**
     - `milestone_criteria(space_id, ref_page_id) -> knowledge_pages(space_id, id)` MUST use `ON DELETE SET NULL (ref_page_id, confirmed_change_id)` (not `RESTRICT`), and `plan_shelves(space_id, decision_page_id) -> knowledge_pages(space_id, id)` MUST use `ON DELETE SET NULL (decision_page_id)`. Otherwise, deleting a project (which cascades to BOTH `knowledge_bases -> knowledge_pages` and `project_milestones -> milestone_criteria` / `plan_shelves`) or deleting a Book page in an open project hits a `23503` FK violation.
     - `projects(space_id, id, current_milestone)` and `projects(space_id, id, launch_milestone)` -> `project_milestones(space_id, project_id, number)` MUST use `ON DELETE SET NULL (current_milestone)` / `ON DELETE SET NULL (launch_milestone)` so deleting a project does not collide with `project_milestones`'s `ON DELETE CASCADE`.
  3. **Fix `delete_side_chat` hazard (`backend/drover/threads/deletion.py:114`):**
     - `plan_proposals(space_id, thread_id, audience_user_id) -> threads(space_id, id, audience_user_id)` MUST use `ON DELETE SET NULL (thread_id)` so deleting a private shaping/adoption side chat (`DELETE FROM threads`) is never blocked by a `23503` FK error.
  4. **Make `projects.last_moved_at NOT NULL DEFAULT now()`** (backfilled from `COALESCE(updated_at, created_at)`) so `project_snoozes.snoozed_at_last_moved_at` is never compared against `NULL`, and specify that only *shared* mutations advance `last_moved_at` (never personal snoozes, focus, captures, or private proposals).

---

### 4. Restore `previewDigest` and live-run lock ordering

**Yes — `memberships FOR SHARE` -> `projects FOR UPDATE` -> `runs ... FOR SHARE NOWAIT` -> `board_cards` is deadlock-free with `boards.py`, `board_runs.py`, `worker/board_tools.py`, `worker/execute.py`, and `stop_board_work()`, with three concrete implementation rules.**

Verified lock-order matrix across all concurrent writers:

| Path | Lock acquisition order | Interaction with `restore` |
| --- | --- | --- |
| `restore` | `memberships FOR SHARE` -> `projects FOR UPDATE` -> `runs ... FOR SHARE NOWAIT` -> `board_cards` / `project_milestones` | Uses `NOWAIT` on `runs`; never blocks on any worker holding `runs FOR UPDATE`. |
| `boards.py:edit` / `create` (`boards.py:109-114,216,284`) | `memberships FOR SHARE` -> `projects FOR UPDATE` -> `board_cards FOR UPDATE` -> `board_runs.revoke` (`runs FOR UPDATE NOWAIT`) | Serializes cleanly behind `projects FOR UPDATE`. |
| `git/board.py:_load` (`git/board.py:81`) | `FOR UPDATE OF p, b` -> `board_cards FOR UPDATE` -> `board_runs.revoke` | Serializes cleanly behind `projects FOR UPDATE`. |
| `worker/board_tools.py:call_board` (`board_tools.py:39-51`) | `claim.lock` (`runs FOR UPDATE`) -> `memberships FOR SHARE NOWAIT` -> `projects FOR UPDATE NOWAIT` | Uses `NOWAIT` on `projects`; fails fast if `restore` holds `projects FOR UPDATE`. |
| `worker/execute.py` finish + `board_runs.finish` (`execute.py:1112`, `board_runs.py:210-247`) | `claim.lock` (`runs FOR UPDATE`) -> `projects FOR KEY SHARE SKIP LOCKED` -> `board_runs.stopped` (`UPDATE board_cards`) | If worker holds `runs FOR UPDATE`, `restore`'s `runs FOR SHARE NOWAIT` fails immediately before touching `board_cards`. If `restore` locks `projects` + `runs FOR SHARE` first, worker waits on `runs FOR UPDATE` in `claim.lock` until `restore` commits. Zero cycle. |
| `stop_board_work()` (`20261226132000_BoardWorkGuards.sql:25-33`) | `pg_advisory_xact_lock(..., 2176)` -> `UPDATE runs` | Waits on `runs FOR SHARE` until `restore` commits (`restore` does not take advisory lock `2176`). Zero cycle. |

**Three rules to add to `plan.md`:**
1. **Handle `asyncpg.LockNotAvailableError` explicitly:** Just like `board_runs.revoke` (`board_runs.py:134-135`), catch `LockNotAvailableError` on `runs ... FOR SHARE NOWAIT` and return `409 Conflict` with a fresh preview (or retry prompt) — never a `500`.
2. **Match `one_board_attempt`'s partial index predicate (`20261226131000_BoardRunIndexes.sql:10`):** Include `AND board_number IS NOT NULL` in `restore`'s `runs` query so PostgreSQL uses the partial unique index `one_board_attempt(space_id, board_project_id, board_number) WHERE board_number IS NOT NULL AND status IN ('queued','running','waiting')`.
3. **Bind `previewDigest` to affected card revisions, not just `plan_revision`:** Because column moves and card completions do NOT increment `projects.plan_revision` in concept 4, a card completed between `restore-preview` and `restore` would otherwise pass a `plan_revision`-only digest! Compute `previewDigest` over `(plan_revision, sorted active (run_id, board_number), sorted (card_number, revision, stage, milestone_number) for affected cards, sorted (milestone_number, state) for affected milestones)`. Also state explicitly that `restore-preview` takes no locks (`SELECT` only).

---

### 5. Preflight endpoints, `contributors jsonb`, `dependsOnEntryIds`, and `reconfirmCriteriaIds`

**The endpoints and partial-accept mechanics are cleanly implementable in one read/write transaction each (no extra round trips), *after* fixing four concrete errors in concept 4:**

1. **Preflight references nonexistent tools (`backend/drover/catalog/tools.json`, `backend/drover/git/command.py:38-55`):**
   - `git.read` and `web.search` **do not exist** in `tools.json`.
   - Real checks to run in one `TenantScope` read transaction (2–3 queries, zero network/model calls):
     - **Required:** `effective_grants(bot_id)` has `effect IN ('ask','allow')` and current `definition_hash` for `project.propose` and `knowledge.read` (matching `board_runs.py:31-39`), plus `bots.status = 'active' AND NOT is_chat_host`.
     - **Optional:**
       - `knowledge.search`, `conversation.read` / `conversation.search`, `web.fetch` (via `effective_grants(bot_id)`).
       - **Repository access:** `git_access` row with `access IN ('read','write')` covering the project's bound `board_sources` (plus `sandbox.run` grant and `sandbox_policy <> 'none'` if inspecting repo files in sandbox), OR bound `board_sources` event metadata when `AllowGitHostEvents` is enabled.
       - **Crew delegation:** `delegate` / `message_bot` / `ask_bot_to_look_up` grants via `effective_grants(bot_id)` + `AllowBotMessaging` policy (for `message_bot`/`ask_bot_to_look_up`) + active crew bots in `projects.bot_ids` with `accepts_bot_requests = true` (`delegation.py:88-92`).
2. **`contributors jsonb` MUST be derived by the server from the `runs` tree, NEVER trusted from model arguments (`AGENTS.md` §3):**
   - Letting the model pass arbitrary `contributors` text allows a prompt-injected or hallucinating bot to claim `"Risk check by Atlas"` when Atlas never ran.
   - Inside `project.propose`, the server queries `SELECT DISTINCT r.bot_id, b.name FROM runs r JOIN bots b ON b.id = r.bot_id WHERE r.space_id = $1 AND r.root_run_id = $2 AND r.id <> $3 AND r.status = 'completed'` and stores verified `[{"botId": ..., "botName": ...}]`. Optional model-supplied critic notes/attribution may only cite a `botId` actually present in that verified set (otherwise attributed to `author_bot_id`).
3. **Clarify `reconfirmCriteriaIds` vs `expectedChangeIds` in `POST /proposals/{id}/accept`:**
   - When a packet edits `brief.md` (currently `C1`) AND the user checks **"Confirm criterion"** on a `page` criterion pointing to `brief.md`, the new change ID (`C2`) does not exist before commit.
   - Rule: for a `reconfirmCriteriaId` targeting a page **modified by the accepted entries**, validate `knowledge_pages.current_change_id = entry.baseChangeId` (`409` on mismatch), write the page creating `C2`, and atomically set `confirmed_change_id = C2`. Require `expectedChangeId` only for `reconfirmCriteriaIds` targeting pages *not* modified by the accepted entries.
   - Also note that intra-packet `dependsOnEntryIds` (e.g., a proposed criterion or card referencing a proposed milestone or card in the same packet) must be resolved symbolically inside the accept transaction to the newly assigned milestone/card numbers and page IDs.
4. **Reuse existing `thread_reference` message parts for "Continue privately to propose" (`backend/drover/threads/parts.py:209-231`):**
   - DroverHand already supports `Reference(kind="conversation", id=sharedThreadId)` producing a `{"type": "thread_reference", ...}` message part with a server-extracted excerpt. Use this existing mechanism on the first message of the new private chat — zero new columns on `threads`.

---

### 6. Is Stage 1B too big?

**Yes — Stage 1B currently bundles three unrelated risk surfaces (strategic core, `Forge` adapter expansion, and multi-entity collision/spend analytics), while deferring `user_project_focus` to Stage 3 forces throwaway per-space focus code.**

Two targeted moves make the staging clean and eliminate throwaway work:

1. **Pull `user_project_focus` (`GET/PUT /api/account/project-focus`) INTO Stage 1B:** It is a tiny single-table `Ownership.USER` endpoint (~80 lines) that works identically for 1 space in Stage 1B and N spaces in Stage 3. Deferring it to Stage 3 forces Stage 1B to build and then delete a temporary space-scoped focus store.
2. **Move `Forge` extensions (`check_name` on `board_events`, `Forge.stat_paths`, `project_doc_links` automated SHA drift, `path_updated`) and within-space `Collisions` INTO Stage 2:**
   - Stage 1B then ships a complete, high-value brownfield + greenfield strategic core on Day 1 without blocking on GitHub/GitLab adapter extensions or conformance suites: single-space Portfolio (`user_project_focus`, Live Crew + 7-day principal spend, deduplicated Needs you + daily return contract, Starving + `project_snoozes`, Assigned to me, All projects, Ideas), Preflight + Adopt with crew + Shape this idea + `plan_proposals`/`project.propose` + crew delegation visibility, dedicated 1:1 Book (`brief.md`, `decisions/`), Milestones + witnessed readiness (`item`, `all_work`, `page`, `pr_merged`, `manual` fallback), question items, member-editable `phase`, and snapshotted `plan_revisions`.
   - Stage 2 adds `Forge` extensions + `project_doc_links` (`expectedSha` confirm) + named `check_passing` & `path_updated`, Breakdown partial-accept (`dependsOnEntryIds` `409`, entry-scoped revalidation, taint preservation), Complexity shape + Python DAG longest chain + spike, within-space Collisions, and Recovery (`plan_shelves`, revision viewer, concurrency-safe `restore-preview`/`restore`, unified History).

---

## Additional findings introduced in concept 4

### Finding 1 (Critical): `/api/me` `boardsAllowed` contradicts "zero new/changed `sys` functions"
- **Where:** `plan.md` ("Policy gate and compatibility", "Across spaces", "Principles" #8); `backend/drover/accounts/service.py:412-422`; `backend/drover/schema/history.sql:1216-1237`.
- **Issue:** `Accounts.session()` runs in `TenantContext(user_id=user)` with no `space_id` and fetches spaces exclusively via `sys.memberships_for_user()`, which returns only `(space_id, kind, name, slug, role)` — not `spaces.settings`. Adding `boardsAllowed` to `/api/me` requires changing `sys.memberships_for_user()` (a `SECURITY DEFINER` function in `SystemFunctions.manifest`, triggering `AGENTS.md` §2 manifest/catalog review), contradicting *"zero new `sys` functions"*.
- **Fix (Recommended — zero `sys` changes):** Keep `/api/me` and `sys.memberships_for_user()` untouched. Expose global `AllowProjectBoards` in server capabilities (so hosted clients never fan out), and have `GET /api/spaces/{spaceId}/projects/portfolio` (and `/horizon`) return a distinct typed `404` problem code (`boards_disabled`) when `allow_project_boards = false` — matching `GET /api/spaces/{spaceId}/projects`, which already returns `boardsAllowed` inside a space `TenantScope` (`projects.py:51`). All-spaces routes `404 (boards_disabled)` to the `Boards off` disclosure and `5xx`/network errors to per-space `Retry`. *(Alternatively, if `/api/me` must carry `boardsAllowed`, explicitly document changing `sys.memberships_for_user()` in `plan.md`, `SystemFunctions.manifest`, and `test_isolation_catalog.py`.)*

### Finding 2 (High): Delegated crew bots in Shaping/Adoption cannot see project instructions or the dedicated Book
- **Where:** `plan.md` ("Path A: Adopt", "Path B: Shape", "The Book"); `backend/drover/worker/delegation.py:163-173`; `backend/drover/worker/runtime.py:365,375`; `backend/drover/knowledge/recall.py:19-30`; `backend/drover/knowledge/bases.py:21-33`; `backend/drover/knowledge/tools.py:70-76`.
- **Issue:** Because `delegation.begin()` inserts child threads with `project_id = NULL`, and both `runtime.py:365` (`projects.instructions`), `recall.py:LISTED`, and `bases.of_bot` key off `threads.project_id` / `knowledge_base_bots`, delegated Researcher/Architect/Critic runs during Adopt or Shape will not receive project instructions or read-only access to the project's dedicated Book.
- **Fix:** In `delegation.begin()`, copy the parent thread's `project_id` onto the delegation thread when the target bot is permitted in that project (`cardinality(p.bot_ids) = 0 OR target_bot = ANY(p.bot_ids)`), and pass `thread.project_id` into `bases.of_bot` / `knowledge/tools.py` so project bots with `knowledge.read`/`knowledge.search` can read the dedicated project Book (`writable = False`) across the whole crew delegation tree. (`sys.clear_project_threads` already clears `threads.project_id` across all audiences on project deletion, `history.sql:2335`.)

### Finding 3 (High): No user `time_zone` column exists in DroverHand
- **Where:** `plan.md` ("Portfolio -> Collisions": *"using user's configured time zone, fallback UTC"*); `backend/drover/schema/history.sql:41-66`; `backend/drover/accounts/preferences.py:16-35`; `backend/drover/runs/usage.py:124-137`.
- **Issue:** `users`, `user_profiles`, and `user_appearance` do not store a time zone.
- **Fix:** Follow `backend/drover/runs/usage.py:124-137`: accept an optional `?zone=<IANA>` query parameter on `GET /projects/portfolio` and `GET /projects/horizon` (validated with `ZoneInfo`, defaulting to `UTC` if omitted), and use the same `zone` for overdue `target_date`, Monday–Sunday ISO week collisions, and the 7-day principal spend window (`since("7d", zone, now)`).

### Finding 4 (Medium): `Board.lock()` blocks legacy chat-only projects (`board_enabled IS NULL`)
- **Where:** `plan.md` ("Policy gate and compatibility": morning-after upgrade); `backend/drover/boards.py:118,358-378`.
- **Issue:** Existing `Board.lock()` (`boards.py:118`) checks `if not row["board_enabled"]: raise Problem(404)`, treating `NULL` (never enabled) identically to `false` (explicitly disabled by an admin). That would return `404` for every legacy chat-only project on morning-after upgrade.
- **Fix:** Explicitly specify tri-state `board_enabled` semantics when `AllowProjectBoards` and `allow_project_boards` are on:
  - `board_enabled = false`: explicitly disabled — planning routes return `404`, project stays Chats-only until an admin re-enables with fresh consent.
  - `board_enabled IS NULL`: legacy chat-only project — enters Portfolio as `phase = 'shaping'`, supports **Adopt with crew**, Book, milestones, and card creation without enabling automated git/board triggers until opted in.
  - `board_enabled = true`: active board — defaults to `phase = 'building'` if open cards exist, else `shaping`.

### Finding 5 (Medium): Member-editable `phase` needs History storage and pause-vs-live-run semantics
- **Where:** `plan.md` ("The project lifecycle", "Recovery", "Authorization").
- **Issue:** `plan.md` states phase changes appear in History with author, bypassed checks, and reason, but does not list phase changes in `plan_revisions` triggers (and `audit_log` is not a History read table) and does not say whether moving to `paused` cancels running board attempts.
- **Fix:** Include `POST /projects/{id}/phase` transitions in `plan_revisions` (recording `{fromPhase, toPhase, bypassedChecks, pausedUntil}` in `changes` and the reason in `plan_revisions.reason` — phase changes are infrequent, keeping History to one clean timeline without querying `audit_log`). State explicitly that moving to `paused` does NOT revoke already-running board attempts (consistent with Restore's "never kill a live bot" rule); it only pauses starvation flags and Stage 4 Steward fires.

### Finding 6 (Low): Collisions must never be derived from a truncated `Needs you` query
- **Where:** `plan.md` ("Portfolio -> Collisions", "Data model and performance" query #4).
- **Issue:** Query #4 combines *"bounded deduplicated `Needs you` union + structured within-space collision evidence."* Computing collisions after bounding `Needs you` can drop real contenders and falsely suppress collisions.
- **Fix:** Compute structured within-space collisions in SQL directly over open milestones/active runs/open review cards for open projects in the space (unbounded by `Needs you`'s display limit), independent of `Needs you` truncation.

---

## Numbered changes to `plan.md` before Grok's Round 2 pass

1. **Fix `/api/me` vs `sys.memberships_for_user()`:** Remove `boardsAllowed` from `/api/me` (keep zero `sys` function changes) and specify a typed `404` (`boards_disabled`) on `/projects/portfolio` and `/projects/horizon` + global `AllowProjectBoards` capability flag — OR explicitly add modifying `sys.memberships_for_user()` to the schema/manifest section and `AGENTS.md` §2 justification.
2. **Fix `Forge` / `board_events` realities for `repo` criteria and `project_doc_links`:** Add `check_name` to `Change` and `board_events` (with index `(space_id, source_id, check_name, happened DESC)`), add `Forge.stat_paths` (capped at 30 paths, polled inside `Feeds.poll()` and on-demand outside `TenantScope`, with `test_forge.py` conformance fixtures), note that `board_sources` requires GitHub App / managed GitLab (not PATs) and GitLab checks are pipeline-level, and scope Stage 4 PR mirroring to write-authorized `GitHost`/GitHub App installations rather than read-only `Forge`.
3. **Fix Portfolio Live Crew & 7-day principal spend joins and indexes:** Anchor both queries through `root_run_id -> root thread.project_id` (capturing delegated child runs whose own `threads.project_id` is `NULL`), filter spend by `root.principal_user_id = sys.current_user_id()` reusing `drover.runs.usage`'s `PLAN_KINDS`/`openai_key`/`Total` logic, filter Live Crew via forced RLS `JOIN threads rt`, and add `ix_usage_records_space_created_root` and `ix_runs_space_active_root` (`CONCURRENTLY`).
4. **Propagate `project_id` / Book read-only access to delegated crew runs:** Update `delegation.begin()` to copy `project_id` onto delegation threads when the child bot is permitted on the project, and wire `thread.project_id` into `bases.of_bot` / `knowledge/tools.py` so delegated Researcher/Architect/Critic bots actually see project instructions and the dedicated Book.
5. **Fix Preflight grant names and server-derived `contributors`:** Replace nonexistent `git.read`/`web.search` with real `effective_grants(bot_id)` (`project.propose`, `knowledge.read`, `knowledge.search`, `conversation.read`/`search`, `web.fetch`, `delegate`/`message_bot`/`ask_bot_to_look_up`) + `git_access` + `sandbox_policy` + `bots.accepts_bot_requests`. Specify that `contributors jsonb` is derived server-side from completed runs in the same `root_run_id` tree, never trusted from model arguments.
6. **Clarify `reconfirmCriteriaIds`, intra-packet `dependsOnEntryIds`, and `thread_reference`:** Distinguish criteria on pages edited by the same packet (bind to `entry.baseChangeId`, assign new `C2` atomically) from unchanged pages (bind `expectedChangeId`); note symbolic resolution of intra-packet `dependsOnEntryIds`; state that "Continue privately to propose" uses existing `Reference(kind="conversation")` -> `thread_reference` message parts (zero `threads` schema changes).
7. **Fix missing `ON DELETE` clauses and `last_moved_at` nullability:** Add `ON DELETE SET NULL (ref_page_id, confirmed_change_id)` on `milestone_criteria`, `ON DELETE SET NULL (decision_page_id)` on `plan_shelves`, `ON DELETE SET NULL (current_milestone)` / `(launch_milestone)` on `projects`, and `ON DELETE SET NULL (thread_id)` on `plan_proposals`. Make `projects.last_moved_at NOT NULL DEFAULT now()` and specify shared-only advancement.
8. **Harden `restore` lock & digest rules:** Require `AND board_number IS NOT NULL` on `runs ... FOR SHARE NOWAIT` (to hit `one_board_attempt`), catch `asyncpg.LockNotAvailableError` -> `409 Conflict`, bind `previewDigest` to affected card/milestone revisions as well as `plan_revision` and active runs, and specify `restore-preview` takes no locks.
9. **Fix time zone parameter, tri-state `board_enabled`, `phase` History/pause rules, and unbounded collisions:** Accept `?zone=<IANA>` (default `UTC`, validated via `ZoneInfo`) on `/portfolio` and `/horizon`; specify tri-state `board_enabled` (`NULL` = eligible legacy project, `false` = explicitly disabled, `true` = active board); record `phase` transitions in `plan_revisions` and keep live runs intact on `paused`; compute within-space collisions over the untruncated open-project set.
10. **Rebalance Stage 1B vs Stage 2:** Move `user_project_focus` into Stage 1B (avoiding throwaway per-space focus code), and move `Forge` extensions (`check_name`, `Forge.stat_paths`, `project_doc_links` drift, named `check_passing`/`path_updated`) and within-space `Collisions` into Stage 2.

---

## Verification and limits

**Verified directly in code, schema, and tests:**
- `docs/proposals/projects-hub/plan.md` (concept 4), `reviews/r1-neon-architecture.md`, `reviews/r1-grok-devils-advocate.md`, `reviews/r2-astra-design.md`, `AGENTS.md`.
- `backend/drover/git/`: `forge.py`, `board.py`, `reviews.py`, `github_forge.py`, `gitlab_forge.py`, `service.py`, `command.py`; `backend/tests/conformance/test_forge.py`.
- `backend/drover/runs/`: `usage.py`, `repository.py`; `backend/drover/board_runs.py`, `boards.py`, `projects.py`.
- `backend/drover/worker/`: `board_tools.py`, `delegation.py`, `execute.py`, `ledger.py`, `runtime.py`, `tools.py`.
- `backend/drover/threads/`: `handoff.py`, `parts.py`, `deletion.py`; `backend/drover/knowledge/`: `recall.py`, `bases.py`, `tools.py`.
- `backend/drover/accounts/`: `service.py`, `preferences.py`; `backend/drover/catalog/`: `tools.json`, `self_hosted.json`.
- `backend/drover/schema/`: `history.sql`, `roles.sql`, `python/20261223190000_Knowledge.sql`, `20261226131000_BoardRunIndexes.sql`, `20261226132000_BoardWorkGuards.sql`, `20261226140000_BoardRepositories.sql`, `20261231100000_BotPins.sql`.
- `backend/tests/`: `isolation_catalog.py`, `test_isolation_catalog.py`, `isolation_harness.py`, `test_bots_postgres.py`.

**Not verified:**
- Did not run PostgreSQL, `pytest`, `ruff`, `mypy`, or client test suites (read-only architecture review; no product code or migrations were changed).
- Did not inspect `docs/proposals/projects-hub/mockup.html` or `client/src/` components.
- Did not empirically execute `DELETE FROM projects` against a live PostgreSQL instance for `project_snoozes`/`plan_proposals` (relied on PostgreSQL's `RI_FKey_cascade_del` / `SECURITY_NOFORCE_RLS` specification and existing `bot_pins` / `memory_vectors` cascade patterns; integration test remains mandatory in Stage 1B).
