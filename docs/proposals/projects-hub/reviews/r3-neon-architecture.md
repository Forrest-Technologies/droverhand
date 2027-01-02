# Projects hub · Round 3 architecture review (Final)

**Verdict: Accept with minor fixes.**

Concept 7 resolves every Round 2 architectural issue cleanly: tenancy and RLS remain unbroken, zero `sys` functions are added or modified, repository identity is separated cleanly from App-only `board_sources`, live crew and 7-day principal spend are anchored on `root_run_id` with dedicated `CONCURRENTLY` indexes, `delegation.begin()` propagates `project_id`, and Stage 1B delivers an honest, single-space self-hosted core (including PAT sandbox and paired-computer Adopt paths plus thin within-space collisions).

Direct verification of all six Round 3 focus areas against the live Python server, PostgreSQL schema, `git/`, `knowledge/`, `connectors/`, `sandboxes/`, `worker/`, and `tests/isolation_catalog.py` surfaced **six surgical fixes** — two of which are real database/concurrency hazards (`work_captures` cross-space FK clash, and a `knowledge_bases` <-> `projects` lock-order inversion in `editing()` / `PUT /knowledge/{baseId}/pages/{pageId}`) — that should be folded into `plan.md` before implementation starts. No architectural redesign is needed.

This review does not edit `plan.md`, `mockup.html`, or product code.

---

## Verification of the six Round 3 items

### 1. Repository identity vs `board_sources` (Grok #21, #22, #23, #24, #25, #27)

- **`board_sources` still strictly rejects every PAT/token account (Grok #21 — Verified):**
  - `backend/drover/git/board.py:72-76` (`_load`) and `backend/drover/git/board.py:391-392` (`bind`) enforce `token_secret_id IS NULL AND NOT token_is_personal` on `git_accounts`. Managed installations (`backend/drover/schema/python/20261226160000_ManagedBoardInstallations.sql:4-6`, `git/board.py:85-97`, `git/gitlab_forge.py:83-102`) permit `account_id IS NULL` only for the operator-configured public GitLab project with `review_member IS NULL AND review_bot IS NULL`.
  - Storing optional `repo_host`, `repo_name`, `repo_default_branch` on `projects` keeps PATs off `board_sources` with zero new or modified `sys` functions (`backend/drover/schema/SystemFunctions.manifest:1-44` untouched — **Grok #27 verified**).
- **PAT `git_access` scope & Preflight privacy/host matching (Grok #22 — Verified, with 1 minor fix):**
  - `backend/drover/git/service.py:39-44, 217-220`, `backend/drover/git/command.py:268-277`, and ADRs 0032/0033 confirm that token accounts reject `access != 'write'` or non-empty `repositories` (`_personal_access_problem()`). Concept 7's Preflight copy accurately discloses full token scope without promising read-only narrowing.
  - **Fix needed in Preflight query:**
    1. `git_accounts` is `Ownership.SPACE`, while `git/command.py:49-52` and `git/service.py:263-267` enforce ADR 0033 by filtering personal tokens with `AND (NOT a.token_is_personal OR a.connected_by_user_id = $3)`. Preflight MUST apply `AND (NOT a.token_is_personal OR a.connected_by_user_id = sys.current_user_id())` so Member B is never told a bot can clone using Member A's private PAT.
    2. `git_accounts.host` stores the provider kind (`'github'`, `backend/drover/schema/history.sql:3417`), whereas `GitHubHost.git_host` (`backend/drover/git/github.py:42, 74`) and `projects.repo_host` store the hostname (`'github.com'`). Preflight matching `(repo_host, repo_name)` against `git_access`/`git_accounts` must map through `CredentialIssuer.git_host` (case-insensitively matching owner `split_part(repo_name, '/', 1)` against `a.login`, and for App accounts with non-empty `g.repositories`, matching `split_part(repo_name, '/', 2) = ANY(g.repositories)`).
- **`sandbox.run`, `local.read_file`, and `local.list_files` grant & hold behavior (Grok #23 — Verified, with 1 minor fix):**
  - **`sandbox.run`** (`backend/drover/sandboxes/tools.py:37-63, 98-109, 118-137`, `backend/drover/worker/tools.py:471-476, 564-568`, `backend/drover/sandboxes/execution.py:590-605`): `risk = "Risky"`, `sensitivity = "Write"`, `defaultAllow = false`, `alwaysAsks = false`, `holdsForAPerson = false`. Offered and authorized ONLY when a sandbox provider is active (`tools.state = 'available'`, because `ensure_sandbox_tools` marks sandbox builtins `'missing'` when `provider is None`), `bots.sandbox_policy <> 'none'`, and `effective_grants(bot_id)` has `effect IN ('ask','allow')`, current `definition_hash`, and `reviewed = true` (`reviewed_definition IS NULL`). When `effect = 'ask'`, `worker/tools.py:564-567` forces human approval (`current = 'ask'`).
  - **`local.read_file` / `local.list_files`** (`backend/drover/catalog/tools.json`, `backend/drover/worker/tools.py:518, 713, 1041-1067, 1289-1310`, `backend/drover/connectors/consent.py:16-18, 49-50, 129-167`, `backend/drover/connectors/broker.py:114-160`): `alwaysAsks: false`, `holdsForAPerson: true`, `risk: "Risky"`, `sensitivity: "Read"`, `defaultAllow: false`. Gated by `AllowLocalConnectors` (`backend/drover/catalog/self_hosted.json:149`). Because `consent.scope_of(name) == "folder"`, `worker/tools.py:713` always wraps them for human holding: the first call in a conversation requires approving the computer/folder consent card (`connector_thread_approvals`, `scope = 'folder'`), and if `grant.effect == 'ask'` (default under `AskBeforeWrites`/`AskBeforeRisky` because `risk = "Risky"`, `backend/drover/approvals.py:107-113`), every call holds; if `grant.effect == 'allow'`, subsequent calls in that conversation reuse folder consent (`worker/tools.py:1062-1063`).
  - **Fix needed in Preflight:** Specify checking `tools.state = 'available'` and `reviewed = true` for `sandbox.run` (and reporting when `effect = 'ask'`), and for local reads checking `AllowLocalConnectors`, a `connectors` row for `audience_user_id = sys.current_user_id()` with `paired_at IS NOT NULL`, `platform <> 'browser'`, non-empty `folders`, `NOT only_chosen_bots OR EXISTS (connector_bots for bot_id)`, and online status (`last_seen_at > now() - interval '60 seconds'`, reporting offline computers honestly).
- **`project_doc_links` decoupled from `board_sources` & `Forge.stat_paths` (Grok #24 — Verified, with 1 CHECK caveat):**
  - `project_doc_links` (`SPACE`, PK `(space_id, id)`, composite FKs to `projects` `ON DELETE CASCADE` and nullable `source_id` to `board_sources` `ON DELETE SET NULL (source_id)`, `UNIQUE (space_id, project_id, path)`) complies with `backend/tests/isolation_catalog.py:394-403`.
  - **CHECK caveat:** Enforce `CHECK (source_id IS NULL OR witness_kind = 'forge_stat')` (one-way implication, NOT `(source_id IS NOT NULL) = (witness_kind = 'forge_stat')`) so disconnecting a `board_sources` row (`ON DELETE SET NULL (source_id)`) never triggers a `23514` CHECK violation on existing `forge_stat` links.
  - `Forge.stat_paths` runs only for App / managed-GitLab `board_sources` inside existing `Feeds.poll()` (`git/board.py:272-302`, gated by `AllowGitHostEvents` in `Feeds.targets()` at `git/board.py:249-253`), strictly outside `TenantScope`, with zero new background loops.
- **Stage 1B `pr_merged` when `AllowGitHostEvents = false` (Grok #25 — Verified):**
  - Confirmed against `backend/drover/catalog/self_hosted.json:893`, `backend/drover/boards.py:434-438`, and `backend/drover/git/board.py:327`: `AllowGitHostEvents` defaults `false`, `repositories_allowed()` is `false`, and forge adapters are empty. Concept 7 properly excludes `repo`/`pr_merged` criteria unless `AllowGitHostEvents = true` and a `board_sources` row is bound, falling back cleanly to `item`, `all_work`, `page`, and `manual` with no fabricated checks.

---

### 2. Cross-space capture filing (`work_captures.filed_space_id` + `mark-filed`) — FK INCOMPATIBILITY FOUND

- **Verified bug:** `docs/proposals/project-desk/plan.md:329` specifies:
  `FOREIGN KEY (space_id, filed_project_id, filed_number) REFERENCES board_cards (space_id, project_id, number) ON DELETE SET NULL`.
  Concept 7 inherits "Desk fields" and adds `filed_space_id uuid null` for Stage 3 cross-space `mark-filed`. Because PostgreSQL validates a `MATCH SIMPLE` composite FK whenever all referenced columns are non-null, storing a destination Space B's `(filed_project_id, filed_number)` in a Space A `work_captures` row will **fail with `23503 foreign_key_violation`** against Space A's `board_cards`! Moreover, `backend/tests/isolation_catalog.py:394-403` (`foreign_keys_outside_the_space`) forbids any FK between space-owned tables that does not pair `space_id = space_id`.
- **Bonus bug prevented:** Keeping `ON DELETE SET NULL` to `board_cards` also means `DELETE FROM projects` would NULL `filed_project_id`/`filed_number` on previously filed captures, resurrecting old filed items back into the user's unfiled Inbox.
- **Clean schema & retry contract:**
  - Replace the `board_cards` FK on `work_captures` with `filed_at timestamptz null`, `filed_request_id uuid null`, and opaque `(filed_space_id uuid null, filed_project_id uuid null, filed_number integer null)` plus `CHECK ((filed_at IS NULL) = (filed_space_id IS NULL AND filed_project_id IS NULL AND filed_number IS NULL))`. Passes `isolation_catalog.py` with zero cross-space FKs and zero cross-space queries (matching `knowledge_pages.source_message_id`/`source_file_id` in `20261223190000_Knowledge.sql:35-36`).
  - **Idempotency verified (`backend/drover/boards.py:173-185`, `20261226120000_ProjectBoards.sql:23`):** `board_cards` already enforces `UNIQUE(space_id, project_id, creator, request_id)` and `Board.create()` returns the existing card by `(project_id, user, request_id)` *before* checking `MaxBoardCardsPerProject`. Thus Step 1 (`POST /api/spaces/{destSpaceId}/projects/{destProjectId}/board/cards`) is natively idempotent.
  - Step 2 (`POST /api/spaces/{srcSpaceId}/captures/{captureId}/mark-filed` taking `{requestId, filedSpaceId, filedProjectId, filedNumber}`) runs in `srcSpaceId` (`one_person=True` RLS), returns `200 OK` idempotently when already filed with the same `(filedSpaceId, filedProjectId, filedNumber)` or `filed_request_id = requestId`, and returns `409 Conflict` if discarded or already filed to a different target. (Client keeps the Step 1 card receipt in retry state so Step 2 can still complete if `destProjectId` closes between Step 1 and Step 2.)

---

### 3. Human Book save `keepCriteriaConfirmedIds` & `PUT /knowledge/{baseId}/pages/{path}` — ROUTE MISMATCH & LOCK-ORDER DEADLOCK FOUND

- **Route path mismatch (`backend/drover/knowledge/routes.py:153`, `knowledge/contracts.py:102-105`):**
  - Concept 7 names `PUT /knowledge/{baseId}/pages/{path}`. The actual existing route is `PUT /knowledge/{base_id:uuid}/pages/{page_id:uuid}` taking `ChangeKnowledgePage` (`path`, `title`, `text`, `expectedUpdatedAt`).
- **Lock-order inversion deadlock (`backend/drover/knowledge/pages.py:83-96`):**
  - `POST /proposals/{id}/accept` acquires **`projects FOR UPDATE` -> `knowledge_bases FOR NO KEY UPDATE`**.
  - Existing `editing()` (`knowledge/pages.py:86-91`) acquires **`knowledge_bases FOR NO KEY UPDATE` first**!
  - If `PUT /knowledge/{base_id}/pages/{page_id}` (or any project-Book writer: create, edit, approve, delete, undo, import) enters `editing()` first and *then* locks/updates `projects` (to check `closed_at`, advance `last_moved_at`, or update `milestone_criteria.confirmed_change_id` which takes `FOR KEY SHARE` through `project_milestones`/`projects`), concurrent `accept` + human Book save will **AB-BA deadlock (`40P01`)** (PostgreSQL `FOR UPDATE` conflicts with `FOR NO KEY UPDATE` and `FOR KEY SHARE`).
- **Deadlock-free fix in `editing()` (`knowledge/pages.py:83-96`):**
  1. Do an unlocked read `SELECT project_id FROM knowledge_bases WHERE space_id=$1 AND id=$2`.
  2. If `project_id IS NOT NULL`, acquire `memberships FOR SHARE` -> `projects FOR UPDATE` (matching `Board.lock`, `accept`, and `restore`), and verify `boards_allowed`, `board_enabled IS NOT FALSE`, and `closed_at IS NULL` (re-locking inside `accept` is a same-tx no-op).
  3. Acquire `knowledge_bases FOR NO KEY UPDATE` (re-checking the row still exists).
  4. Execute `Editor` writes (setting `knowledge_pages.current_change_id = change` atomically in `Editor._put`, `pages.py:303-325`; backfill existing rows from latest `knowledge_changes` on migration).
  5. While holding both locks, update `projects.last_moved_at = now()`, and if `keepCriteriaConfirmedIds` is passed on `PUT /knowledge/{base_id}/pages/{page_id}`: verify `expectedChangeId` (or `expectedUpdatedAt`), verify each criterion ID belongs to `(space_id, project_id)` with `kind = 'page' AND ref_page_id = page_id`, verify the resulting page is not tainted (`pages.py:153` clears `tainted` on human writes; handle no-op edits where `editor.change is None` via `COALESCE(editor.change, old_change_id)` only if `not old.tainted`), and update `confirmed_change_id` atomically.
- **Two adjacent Book-route guards verified in `knowledge/routes.py` and `projects.py`:**
  - `PUT /knowledge/{base_id}` (`knowledge/routes.py:93-104, 293-325`) MUST also refuse when `knowledge_bases.project_id IS NOT NULL` — otherwise `_save_base` attempts `UPDATE knowledge_bases SET name = ...` (violating `ck_knowledge_bases_owner` `num_nonnulls(bot_id, name, project_id) = 1`) and allows granting `can_write = true` in `knowledge_base_bots`.
  - `PUT /projects/{project_id}` (`projects.py:276`) MUST require `project_id IS NULL` when setting `projects.knowledge_base_id` so one project's shared reference base cannot point at another project's dedicated 1:1 Book.

---

### 4. Same-packet `C1 -> C2` rebase & `POST /proposals/{id}/reopen-entries`

- **Same-packet `C1 -> C2` rebase — overlap edge case needs explicit guard:**
  - Advancing `baseChangeId` from `C1` to `C2` on remaining `pending` entries in the same proposal is ONLY safe when Book-page entries use structured section patches (`mode: 'section_upsert' | 'full_page'`, `sectionKey`) and the deferred entry's `sectionKey` is **disjoint** from every accepted entry on that page (and the page was not deleted/renamed).
  - If two entries in the same packet touch overlapping `sectionKey`s (or either is `full_page`), blindly advancing `baseChangeId` from `C1` to `C2` would allow a later accept to silently clobber the earlier accepted edit (including human edits made at accept time). Any overlapping or `full_page` remaining entry must instead transition to `state = 'needs_review'` (`staleReason = 'overlapping_section_changed'`), requiring diff review + `acknowledgeRebased: true`.
  - Any subsequent external edit (`C2 -> C3`) outside the packet still fails `current_change_id == entry.baseChangeId` and marks remaining entries `needs_review` (`page_changed`), as intended.
- **`POST /proposals/{id}/reopen-entries` — required server invariants:**
  - Lock order: `projects FOR SHARE` -> `plan_proposals FOR UPDATE` (compatible with `accept`'s `projects FOR UPDATE` -> `plan_proposals FOR UPDATE`).
  - Enforce: (a) project is open (`closed_at IS NULL`, `boards_allowed`, `board_enabled IS NOT FALSE`); (b) proposal is still open (`status = 'open'`, never reopening a closed/fully-resolved proposal so closed packets stay immutable and cannot bypass the max-50 open cap); (c) `proposal.revision == expectedRevision` (else `409 Conflict`); (d) every requested `entryId` exists and currently has `state = 'refused'` (`409` on `accepted`/`pending`).
  - Re-evaluate each reopened entry's target version against current DB state (`knowledge_pages.current_change_id`, card revision, `projects.plan_revision`): set `state = 'pending'` if unchanged, or `state = 'needs_review'` (`staleReason = 'target_changed'`) if the target moved while refused (including via sibling accepts, since `C1 -> C2` rebase skips `refused` entries).
  - Increment `proposal.revision` and `updated_at`; do NOT advance `projects.last_moved_at` or write `plan_revisions` (private mutation).

---

### 5. Horizon query & Stage 1B thin within-space Collisions (Grok #26)

- **`GET /projects/horizon?zone=<IANA>` (Grok #26 — Verified):**
  - Cleanly implementable in 4 grouped SQL queries inside one `TenantScope` read transaction (zero N+1):
    1. Active + Paused open projects (`closed_at IS NULL AND board_enabled IS NOT FALSE`), directly producing **Revisit & Paused** (`phase = 'paused'`, ordered `paused_until ASC NULLS LAST, name ASC`) and **No milestones yet** (active projects with zero `state = 'open'` milestones).
    2. All `state = 'open'` milestones of active projects, with a `resolved_now` CTE (`DISTINCT ON (project_id) ... ORDER BY (number = current_milestone) DESC, position ASC, number ASC`) so `current_milestone IS NULL` (or a stale non-open pointer) falls back to lowest `position`, and a `remaining` CTE (`WHERE number <> now_number`) using `ROW_NUMBER() OVER (PARTITION BY project_id ORDER BY (position > now_position) DESC, position ASC, number ASC)`: `rank = 1 -> Next`, `rank > 1 -> Later`, and `earlierOpen = (position < now_position)`. Zero open milestones can be dropped. (Also add the invariant that reaching/shelving `projects.current_milestone` clears or advances the pointer.)
    3. Grouped readiness criteria for open milestones (same join pattern as Portfolio Query #2).
    4. Untruncated within-space collision query (`?zone=<IANA>`, default `UTC`).
- **Stage 1B thin within-space Collisions (Verified):**
  - Requires **zero new tables** and **zero `Forge` changes**:
    - Same-bot busy/queued across 2+ projects (`(spaceId, botId)`) rides `ix_runs_space_active_root` joined to root `threads` (forced `AUDIENCE` RLS ensures private runs of other members never leak into collision evidence — note this explicitly in `plan.md`).
    - Same-reviewer (`review_user_id = sys.current_user_id()`) benefits from one small partial index: `CREATE INDEX CONCURRENTLY ix_board_cards_space_reviewer ON board_cards (space_id, review_user_id) WHERE needs_review AND stage NOT IN ('complete', 'dropped');`.
    - Overdue blocked milestone (`target_date < local_today` + `stage = 'blocked'`) and paused revisit (`paused_until <= local_today`) are cheap single-space scans over active/paused projects.

---

### 6. End-to-end consistency check

Checked every table, FK, `ON DELETE`, RLS ownership class, policy gate, and delivery stage in `plan.md` concept 7:

- **Missing `ON DELETE` clauses that can cause `23503` on `DELETE FROM projects` / bot delete / schedule delete:**
  - `milestone_criteria(space_id, project_id, ref_card_number) -> board_cards`: add `ON DELETE SET NULL (ref_card_number)` (otherwise `DELETE FROM projects` cascading to `board_cards` and `project_milestones -> milestone_criteria` can hit `23503`).
  - `board_cards.milestone_number -> project_milestones` and `board_cards.shelf_number` / `project_milestones.shelf_number -> plan_shelves`: add `ON DELETE SET NULL (milestone_number)` / `ON DELETE SET NULL (shelf_number)`.
  - `projects.steward_schedule_id -> bot_schedules` (Stage 4): add `ON DELETE SET NULL (steward_schedule_id)` to avoid a cascade cycle with `bot_schedules.project_id ON DELETE CASCADE`.
  - `plan_revisions.author_bot_id` and `plan_proposals.author_bot_id` (and `plan_proposals.run_id`): specify `ON DELETE SET NULL (...)` (or opaque UUIDs) so removing a bot or run never blocks on historical rows.
  - Confirm `plan_proposals` FK to `threads` uses the full composite key `(space_id, thread_id, audience_user_id) REFERENCES threads (space_id, id, audience_user_id) ON DELETE SET NULL (thread_id)` (`history.sql:497`, required by `isolation_catalog.py:406-414` `foreign_keys_without_audience`).
- **Stage 1B vs Stage 2 proposal-engine mismatch:**
  - Concept 7 ships Brief and Adoption packets (`plan_proposals`) in Stage 1B, but lists `dependsOnEntryIds` + `409`, entry-scoped revalidation, and bulk taint preservation only under Stage 2 ("Breakdown proposals"). Because Stage 1B Adoption packets already create a milestone + criteria/items that depend on it, and Stage 1B Brief packets support partial accept (`C1 -> C2` rebase + `reopen-entries`), move the core proposal-accept engine into Stage 1B and leave Breakdown UI/prompts, prerequisite edges, and `project_doc_links` entry kinds in Stage 2.

---

## Final surgical fixes for `plan.md`

1. **Fix `work_captures` cross-space filing schema:** Drop the desk `board_cards` FK on `work_captures`; add `filed_at timestamptz null`, `filed_request_id uuid null`, and opaque `(filed_space_id, filed_project_id, filed_number)` with a paired-null `CHECK`, and specify `mark-filed` idempotency (`200` on same target/`requestId`, `409` on discarded or mismatched target).
2. **Fix human Book save route path, lock order, and Book guards:** Change `PUT /knowledge/{baseId}/pages/{path}` to `PUT /knowledge/{baseId}/pages/{pageId}`; specify `editing()` locking `projects FOR UPDATE` *before* `knowledge_bases FOR NO KEY UPDATE` whenever `knowledge_bases.project_id IS NOT NULL` (eliminating AB-BA deadlock with `POST /proposals/{id}/accept`), advancing `last_moved_at`, and atomically updating `milestone_criteria.confirmed_change_id` under `expectedChangeId`/`expectedUpdatedAt`; refuse `PUT /knowledge/{baseId}` on project Books; require `project_id IS NULL` on `projects.knowledge_base_id`; backfill `knowledge_pages.current_change_id` on migration.
3. **Tighten Preflight checks to match live runtime gates:** Add `AND (NOT a.token_is_personal OR a.connected_by_user_id = sys.current_user_id())` and `CredentialIssuer.git_host` normalization for `git_accounts`/`git_access`; require `tools.state = 'available'` and `reviewed = true` for `sandbox.run`; check `AllowLocalConnectors`, `paired_at IS NOT NULL`, `platform <> 'browser'`, non-empty `folders`, `only_chosen_bots`/`connector_bots`, and `last_seen_at > now() - interval '60 seconds'` for local connector reads.
4. **Harden `C1 -> C2` rebase and `reopen-entries`:** Require `sectionKey` / `mode: 'section_upsert' | 'full_page'` on Book-page proposal entries and rebase `C1 -> C2` only for disjoint `pending` sections (marking overlapping/`full_page` siblings `needs_review`); specify `reopen-entries` lock order (`projects FOR SHARE` -> `plan_proposals FOR UPDATE`), `status = 'open'` + `expectedRevision` + `'refused'`-only preconditions, and target staleness re-evaluation (`pending` vs `needs_review`).
5. **Complete `ON DELETE` clauses, `project_doc_links` CHECK, and reviewer index:** Add `ON DELETE SET NULL` on `milestone_criteria.ref_card_number`, `board_cards.milestone_number`/`shelf_number`, `project_milestones.shelf_number`, `projects.steward_schedule_id`, and `author_bot_id`/`run_id`; specify full composite `(space_id, thread_id, audience_user_id)` FK on `plan_proposals`; use one-way `CHECK (source_id IS NULL OR witness_kind = 'forge_stat')` on `project_doc_links`; add partial index `ix_board_cards_space_reviewer` and note forced `AUDIENCE` RLS privacy on within-space bot collisions.
6. **Align Stage 1B vs Stage 2 proposal engine & `current_milestone` invariant:** Place core proposal-accept mechanics (`dependsOnEntryIds` + `409`, entry-scoped revalidation, same-packet `C1 -> C2` rebase, `reopen-entries`, bulk taint preservation) in Stage 1B alongside Brief/Adoption packets (keeping Breakdown UI, prerequisite edges, and `project_doc_links` entries in Stage 2); note that reaching/shelving `projects.current_milestone` advances or clears the pointer.

---

## Verification and limits

**Verified directly in code, schema, and docs:**
- `docs/proposals/projects-hub/plan.md` (concept 7), `reviews/r2-grok-devils-advocate.md`, `reviews/r3-astra-design.md`, `reviews/r2-neon-architecture.md`, `docs/proposals/project-desk/plan.md`, `AGENTS.md`, `docs/adr/0032-git-accounts-may-use-a-personal-access-token.md`, `docs/adr/0033-a-git-token-is-private-to-its-person-on-a-shared-server.md`.
- `backend/drover/git/`: `board.py`, `command.py`, `service.py`, `forge.py`, `github.py`, `github_forge.py`, `gitlab_forge.py`.
- `backend/drover/knowledge/`: `routes.py`, `pages.py`, `contracts.py`, `bases.py`, `tools.py`, `views.py`, `recall.py`, `exchange.py`.
- `backend/drover/connectors/`: `service.py`, `consent.py`, `broker.py`, `execution.py`.
- `backend/drover/sandboxes/`: `tools.py`, `execution.py`, `holds.py`.
- `backend/drover/`: `boards.py`, `board_runs.py`, `projects.py`, `approvals.py`, `worker/tools.py`, `threads/service.py`, `catalog/tools.json`, `catalog/self_hosted.json`.
- `backend/drover/schema/`: `history.sql`, `SystemFunctions.manifest`, `python/20261223190000_Knowledge.sql`, `20261226120000_ProjectBoards.sql`, `20261226140000_BoardRepositories.sql`, `20261226160000_ManagedBoardInstallations.sql`.
- `backend/tests/isolation_catalog.py`.

**Not verified:**
- Did not run PostgreSQL, `pytest`, `ruff`, `mypy`, or client test suites (read-only architecture review; no product code, migrations, `plan.md`, or `mockup.html` were modified).
- Did not inspect `mockup.html` source or `reviews/screens/r3/` screenshots in Round 3.
- Did not run live lock contention, `DELETE FROM projects` cascades, PAT sandbox clones, or local-connector holds against a live database/runtime; integration tests for every newly verified invariant remain mandatory in Stages 1A–3.
