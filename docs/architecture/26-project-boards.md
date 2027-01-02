# 26. Project boards

This is the design for shared work in Projects. The [tracker](../capabilities.md) records delivery.
[Project ownership](../adr/0016-projects-group-conversations-and-share-context.md),
[the four-column plan](../adr/0077-project-board-is-the-four-column-plan.md) and
[personal plans](../adr/0068-one-lead-for-each-person.md) keep their audiences.

## Plan work together

When `AllowProjectBoards` and `allow_project_boards` are both on, Projects opens on the desk and a
project that has never had a board, or whose board is on, uses that board as the plan.
`showProjectBoards` stays on the wire and no longer hides the board or gates tools.
A fresh self-hosted install starts with AllowProjectBoards on. Hosted deployments keep it off.
AllowGitHostEvents starts off. Repository events require a separate opt-in with
`Drover__Policy__Rules__AllowGitHostEvents=true` (`DROVER_GIT_HOST_EVENTS=true` in Compose).
A self-hosted operator can turn boards off with `Drover__Policy__Rules__AllowProjectBoards=false`
(`DROVER_PROJECT_BOARDS=false` in Compose). Leave repository events off throughout a rolling
upgrade. With boards off, Projects stays the name list and a project opens on Chats. Desk,
captures, settings, and close routes fail closed with `404` and `boards_disabled`. Board card
routes in `boards.py` return `404` when the board is missing or disabled, and `403` when a
named reviewer or space admin must decide. With repository events off, the server does
not initialize forge adapters or schedule repository polling.
`board_enabled` stays tri-state: null when a project never had a board, false when an admin
disabled one, and true when it is on. Disabling one freezes its data and prevents reads, writes
and new attempts. Re-enabling requires fresh automation consent. Closing a project sets
`closed_at`, freezes board writes, and stops repository automation until a fresh opt-in after
reopen. Project deletion must explicitly include the board whenever `board_number` is greater
than 0. Conversations survive. Shared cards never expose private thread
or run identifiers, titles, transcripts or tool results. A person may explicitly publish a summary.

Every member can add a card, edit it, comment, assign a member or an available project bot, and
move work. A card has one assignee at most. Its key is unique inside its project and never recycled.
The shared client shows columns where they fit and a titled column selector on narrow screens.
Each move has a named keyboard action. A stale change asks the person to reload before trying again.

| State | Meaning |
| --- | --- |
| Planned | Work that is named and not started. Only here can a card have unfinished prerequisites. |
| Working | Someone has started. A live bot run stays attached here. |
| Blocked | Work that cannot move. A reason and `resume_stage` are required. |
| Complete | A summary records the outcome. Keep later failures as linked follow-ups. |

Review is a named person's decision (`needs_review` and `review_user_id`), not a column. Dropped
cards leave the active board and remain in history. Complete and dropped cards cannot be moved.
A generic column change cannot leave Blocked; Unblock returns the card to `resume_stage`.
Reject cycles, cross-project links and dropping a prerequisite still needed by open work.
Meeting the final prerequisite never starts work on its own. Serialize dependency edits and moves
within a project, check revisions under the lock and commit any summary with its move. Retry
creation with the same request id to recover the original card. Bound card counts, text and
history reads.

All board tables are space-owned with forced row-level security, composite space keys and isolation
seeders. Include project identity in references between cards. The API and tools share server-side
validation inside a tenant scope. No scope spans a model, tool or host call.

## Ask a bot to work

[Board tools](../adr/0077-project-board-is-the-four-column-plan.md) follow the existing catalog, effective grants,
call gate, approval and event stream. No automatic grants. Tools use the pinned project and respect
its bot selection. A bot may plan work for a strict descendant only within its authority. Editing
an assignment or a column alone cannot spend another person's budget. An explicit human request
to start Planned work binds the principal, card revision and assignee. Dispatch is optional.

[Dispatch](../adr/0074-board-run-ownership.md) checks active membership, project access, grants,
limits, blockers and prerequisites again before queueing. A missing grant leaves work Planned with
an explanation. Create the attempt and ordinary private project run atomically, without posting a synthetic
human message or enrolling a lead. Pin its original project and principal. Track consent separately
from the card revision so the dispatch move and progress reports preserve it. Recheck consent,
audience, pinned project and current access at claim, resume and every gated write. Revoke consent
on a change to scope, instructions, assignment or prerequisites, on disable or on loss of access.
Cancel the whole affected run tree and refuse stale writes, including after a thread move. Treat all card
text and repository material as outside input. Require the principal to approve the exact content
of each shared publication, even for an allowed tool. A bot's private
answer stays private until a separately authorized board operation publishes shared content.
A worker can report a blocker, request review or submit a summary. Reject stale attempt writes.
Waiting for approval keeps the attempt live. A lease loss is recovered by the existing run worker.
Retry a transient terminal failure at most twice and only if no side effect could have occurred.
Otherwise block for a person. Never retry a cancelled run.

## React to repository changes

An admin explicitly shares metadata from a connected repository with every member. Verify the
repository against the shared account outside the transaction and recheck the account and binding
when saving. Use shared app installations or an operator-installed public project scoped to one space. Exclude every token account. Bind by stable host, account and repository identity.
A repository can feed several projects. Resolve keys across all eligible bindings in the space. Skip ambiguous matches.
A branch, pull request title or description can mention a whole card key. A mention suggests a link. A member must confirm the link to that repository and
pull request before any automatic transition. A signed delivery alone cannot establish intent.

[Compiled forge adapters](../adr/0075-repository-events.md) normalize pushes and commits, pull
requests, reviews and checks. Bound and authenticate webhook bodies before tenant writes. Resolve
all matching binding ids through an audited system function, then recheck the exact binding and
policy under each tenant scope. Poll in bounded pages outside transactions, advancing a cursor
only with persisted results. Reconcile missed events. Discard unbound input and raw payloads.
Use delivery ids for transport replay and a unique binding, object, revision and event kind for
semantic deduplication across channels. Reject stale transitions and count events against space
limits. Never let an old event act on a replacement binding.

Record links first. An open confirmed pull request on Working sets `needs_review` for the member
who confirmed the link. A merge may finish reviewed work only with separate admin opt-in, a
confirmed current head, authenticated merge, `needs_review`, and a recorded summary. Record
failed checks on active cards and link a Planned follow-up to completed work once per failure. No event grants tools or runs a prompt directly.
Optional review of a new pull request requires a named consenting admin and eligible bot, checked
again at dispatch. Deduplicate by binding and pull request, even across updates. Treat the run
and all descendants as tainted from creation. Force approval of each write regardless of grants.
Require explicit bot read access to this repository. Exclude sandbox, credential-bearing tools,
delegation and personal context from automated review. Only supply bounded metadata from the
bound repository. Initialize a baseline at opt-in and reject events created before consent, including
redeliveries after a rebind. Disconnecting revokes consent and cancels pending automation.

## Rolling out on an existing server

The first change in the stack is a compatibility release. Build and retain it separately
before applying the rest of the stack. A server from before that release refuses newer
migration history. Do not apply the schema to a database it still serves. Start with a server
already current on the base branch. Check for unrelated pending migrations separately.
Keep the compatibility release's own Compose file and process settings with its images.

1. Verify a restorable backup and rehearse against a populated copy. Roll the compatibility
   release to all API and worker replicas with `DROVER_BOARD_UPGRADE=1` in their process
   environment. For Compose, set this in the compatibility release's `.env` and recreate
   both services. Verify the setting inside both processes. Keep the existing schema. Drain old replicas and verify readiness and chat
   traffic. The temporary setting accepts only the listed board additions and disables
   prepared statement caching across row shape changes. Check capacity with this setting.
2. Apply the full stack's migrations once using a dedicated migration owner while the
   compatibility release serves traffic. Monitor lock waits, disk space, ordinary writes
   and readiness. Stop on contention or an unexpected migration. Retry a failed concurrent
   index build before proceeding.
3. Roll out the full build without the temporary setting. Keep both board policies off
   until every compatibility process has drained. Verify readiness, existing projects,
   chat, bot runs and Git access before permitting any board use. Never mix old workers with
   active board runs. Keep the previous compatibility release available until activation.
4. If rollback is necessary before activation, restore the compatibility release with its own
   Compose file, `DROVER_BOARD_UPGRADE=1` and neither new policy variable. Its parser rejects
   unknown rule names even if set to false. Leave the additive schema in place. After activation, disable automation, drain board
   work and use a board-aware build for recovery. Never remove columns or migration records.

For an existing preview with board migrations, skip the compatibility build. It cannot protect
board history or distinguish board runs. Stop new dispatch and webhook traffic, drain all work,
and use a maintenance window to upgrade directly to a board-aware build after checking for
other pending changes. Keep both policies off while checking data and readiness. Review existing
repository bindings and prior automation consent before reactivation.

A single process restart cannot provide continuous availability. Use overlapping healthy
replicas with draining, or schedule a maintenance window for a single-instance installation.

### Four-column stage cutover

The Project Work Layer migration rewrites `backlog`, `ready`, `review` and `done` into
`planned`, `working`, `blocked`, `complete` and `dropped`. Drain board workers before that
migration: stop new dispatch, wait until no board run is `queued`, `running` or `waiting`,
then apply `20270102120000_ProjectWorkLayer` in one transaction that drops and restores
`FORCE ROW LEVEL SECURITY`. Installed clients that still send a legacy stage receive `400`
asking them to update. After the cutover, repository automation stays off on disabled or
closed projects until an admin opts in again. Previous builds reject
`20270102120000_ProjectWorkLayer` via `data/migrations.py` (`MigrationVerdict.AHEAD`) and
`schema/__init__.py`. Rollback after that migration requires restoring the rehearsed
pre-maintenance PostgreSQL backup, or deploying an explicitly compatible or forward build.
Do not mix old workers with rewritten stages.

## Delivery order

Each [tracking issue](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+label:%22area:+boards%22)
has one branch. Stack the human board on the decisions, bot work on the human board, repository
events on bot work and optional review on repository events. Exercise the same offline conformance
suite on a second host after the first passes. Merge from the base and retarget each dependent
change to develop after its prerequisite lands.

## Human board API

When boards are allowed, Projects opens on the desk: Needs you, My work, In flight, captures,
and closed projects. PUT `/api/spaces/{spaceId}/projects/board-preference` still saves the old
personal preference for compatibility. The new desk ignores it as a visibility gate.

Project summaries carry `showProjectBoards`, `boardsAllowed`, nullable `boardEnabled`,
`hasBoardHistory`, and when boards are allowed `closedAt` and derived `status`. Null
`boardEnabled` means the project never had a board and still uses one while boards are allowed.
A manager uses Details to enable or disable the board, close or reopen the project, and set up
repositories. Deleting a project whose `board_number` is greater than 0 requires
`includeBoard=true` after confirmation.

Under `/api/spaces/{spaceId}/projects/{projectId}/board`, PUT sets the switch and GET returns
the member choices, card summaries, dropped count and closed time. POST to `cards` takes a
request UUID scoped to this creator and project and creates a Planned card, or a Blocked card
when `blocked` is a non-empty reason. Read or replace a
card at `cards/{number}` with GET or PUT. A replacement requires the current revision. POST to
`cards/{number}/comments` appends a shared comment. POST to `cards/{number}/unblock` returns a
blocked card to `resume_stage`. POST to `cards/{number}/review` records Accept or Request
changes from the named reviewer. GET returns the newest 50 comments. Pass the last comment id
as `before` to read older ones.

`GET /projects/desk`, `GET/POST /captures`, capture file and discard, and
`POST /threads/{threadId}/file-work` stay private to the caller. Filing publishes a Planned card
and never copies a private thread link onto that card.

The project counter counts history too. MaxBoardCardsPerProject defaults to 500 for self-hosting
and 100 on the hosted preset, where boards are disabled. The space can lower the limit through
`max_board_cards_per_project` or deny access with `allow_project_boards` in space settings.

## Dispatch contract

A member presses Start bot on a saved Planned card. The normal card PUT accepts `startBot=true`
only when every submitted field still matches the stored revision. Queueing writes a private
thread, a run, its first event and an audit entry in the same transaction as the move. The run
carries the project, number, consent revision and retry count. A unique partial index admits
one active run per card. No message is attributed to the person. The worker supplies a reference
to the card and keeps the project, bot and space instructions.

These runs offer only granted board tools. Both `board.read` and `board.report` are required.
Optional `board.plan` proposes a new Planned card, which may name a strict descendant.
A report asks the requesting member to share a blocker, review comment or completion summary.
An accepted report consumes permission to write. The worker can finish a private reply.
Changing the assignee, instructions, hierarchy, grants or project can stop a pending run.
The queue reclaims stopped runs even when waiting for approval. It retries transient failures
only before the first tool call. No attempt grants or selects a tool for another run.

## Repository setup

The board response carries `repositoriesAllowed`. Details → Repositories shows the latest 100 facts.
An admin chooses a shared app installation in Git accounts and a repository, then decides
whether merging a confirmed head should finish a reviewed card. Disconnecting removes its
local links and activity. Disabling a board keeps the history but clears confirmations and merge
consent. Reconnect to change the merge policy. The server accepts a link only for a current open
pull request. Confirming it marks Working work as needing review. An older merge cannot supersede a newer edit.

The first adapter uses the configured GitHub app. Give it read access to metadata, contents,
pull requests and checks. For prompt delivery point the app at `POST /api/forge/github`, select
JSON, subscribe to pushes, pull requests, submitted reviews and check runs, and configure the
same webhook secret in `DROVER__GIT__GITHUB__WEBHOOKSECRET` on the server. Without a secret,
callbacks fail closed. The signed body digest identifies a delivery. Branch pushes come from
callbacks. Polling samples default branch commits and pull requests in pages of 20 every five
minutes per active binding. Every poll reads the latest page. Deeper reconciliation rotates through up to ten pages. Each cycle rotates through pairs of heads for up to 30 reviews and
30 checks each. Use callbacks for larger histories and low latency. Polling cannot recover every
intermediate state. Both paths require the same installation and repository ids.

MaxBoardRepositories and MaxBoardEvents default to 25 and 25,000 for self-hosting, 5 and
2,500 for hosted deployments. Space settings can narrow them with `max_board_repositories`
and `max_board_events`, or disable the feature with `allow_git_host_events`. At capacity a new
batch rolls back, including its cursor. Disconnect an unused repository to release its history.

## Optional review of new pull requests

When connecting a repository, leave review off or choose a project bot with Git read access.
The server also checks the bot's effective board.read and board.report grants. The binding
records the admin's membership and the bot. Only a pull request created after that binding
can start work. The first eligible open event reserves one card and a private run together.
A new head or closing the request cancels pending work and does not start a second review.
Project card limits apply. No account token or Git command is available to the run.

This is metadata triage. The bot sees the repository name, number, head and a possible card
reference. It cannot read a diff, submitted descriptions or member comments through this path.
Every proposed report needs the consenting admin's approval. The bot cannot start other work,
publish to the host or inspect personal context. Disconnect to stop future reviews. Disabling the
board, removing the admin or revoking required Git or board access withdraws the opt-in.
Reconnecting requires a fresh choice and establishes a new baseline.

## Public project installation

An operator may install one public GitLab.com project for one space. Create a project webhook
with a signing token and the endpoint `POST /api/forge/gitlab`. Enable push, merge request,
comment and pipeline events. Set these values on the server and worker, then restart both.

| Compose variable | Direct environment variable | Value |
| --- | --- | --- |
| `DROVER_GITLAB_SPACE_ID` | `DROVER__GIT__GITLAB__SPACEID` | Space UUID |
| `DROVER_GITLAB_PROJECT_ID` | `DROVER__GIT__GITLAB__PROJECTID` | Numeric project id |
| `DROVER_GITLAB_PROJECT_PATH` | `DROVER__GIT__GITLAB__PROJECTPATH` | Full namespace and project path without the domain |
| `DROVER_GITLAB_SIGNING_TOKEN` | `DROVER__GIT__GITLAB__SIGNINGTOKEN` | Webhook signing token with its whsec_ prefix |

Only admins in that space see the installation in Server repositories. They must explicitly
connect it to a board. The server verifies the public API identity and signs no Git commands.
The installation carries no account grant, so it cannot dispatch automatic bot reviews.
Stop sharing by disconnecting the repository. Changing the project path or space requires a
new binding. Stored activity remains with the space until disconnected.

The receiver authenticates the delivery id, timestamp and raw bytes together and allows five
minutes of clock skew. It checks the project id, public visibility and path. Polling covers
merge requests and default branch commits. The adapter requires the recorded merge time
before applying a merge. Pipeline results, pushes and merge request comments require signed
delivery. Unrelated comments are acknowledged without creating a board event.
