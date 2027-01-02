# Project desk: a planning system for work across projects

This is a proposal for review. It is not accepted architecture. Current behavior stays in [26. Project boards](../../architecture/26-project-boards.md), [ADR 0016](../../adr/0016-projects-group-conversations-and-share-context.md) and [ADR 0073](../../adr/0073-optional-project-boards.md) until a later change supersedes them.

The working mockup is [mockup.html](mockup.html). Sample names and counts in that file are marked as sample.

This revision incorporates three independent reviews. The decisions they forced are listed in [Review integration](#review-integration).

## Why the current system fails the job

A project in DroverHand is three things at once, and none of them is finished as a planning system.

1. **A chat folder.** [ADR 0016](../../adr/0016-projects-group-conversations-and-share-context.md) made a project a named place for shared instructions, files, knowledge and conversations. The Projects list is still a list of names. Opening a project lands on Chats. Nothing on that list says whether work is moving, blocked, or waiting on a person.
2. **An optional software board.** [ADR 0073](../../adr/0073-optional-project-boards.md) added one board per project, behind a personal preference and a per-project switch. Both `AllowProjectBoards` and `AllowGitHostEvents` start off, including on a self-hosted server. Compose also supplies `DROVER_PROJECT_BOARDS` as false. Columns are Backlog, Ready, In progress, Review and Done. Blocked is a reason on a card, not a place a person can scan. There is no view across projects.
3. **A repository event sink.** Forge adapters can suggest links and move cards. That is useful evidence. It is not a planning board, and it makes the board look like a code tracker even when the work is a client delivery, a tax pack, or a site launch.

A freelance developer, or a small crew, needs one place that answers:

- Which engagements are in flight?
- What needs me today, across all of them?
- On this engagement, what is planned, being worked, blocked, and complete?
- What did a bot do, and what still needs a person to publish or decide?
- What arrived in a chat and has not been filed, so it is not lost?

The current Projects screen cannot answer those questions without opening every project and turning on tools that start hidden.

## Jobs

| Job | Who | Success |
| --- | --- | --- |
| Morning scan | The person | Open Projects and see in-flight work, blockers, and anything waiting on them, without opening each project. |
| Find my work | The person | See open items assigned to them across projects, including Planned and Working items with no blocker. |
| Run one engagement | The person | Open a project and see planned, working, blocked and complete work, plus the chats and files that belong to it. |
| Capture | The person | Save a note from the desk or from any chat they can read, then file it onto a project so it is not lost. |
| Hand work to a bot | The person | Assign work, start a private run, and approve the exact text that becomes shared. Assignment alone never spends a budget. |
| Recover stopped work | The person | See that a bot failed, was cancelled, lost access, or returned with no publication, then inspect the private run and request another attempt. |
| Close work | The person | Complete an item with a summary. Close a project only after open work is resolved or explicitly left on the frozen board. History stays. |
| Use a repository | An admin | Attach a repository as a source of facts. A person confirms a link before a card moves. Git is evidence, not the board. |

Jobs this system does not take:

- Replacing a git host, a calendar, or mail.
- Time tracking, invoices, or a Gantt chart.
- Making private conversations visible to the space.
- Letting a model decide grants, start paid work, or publish a private reply.
- Filing a personal plan or awareness item onto a board in the first stack. Those stay private under [ADR 0068](../../adr/0068-one-lead-for-each-person.md). A later issue can add that path.
- Lead-brief lines about quiet projects, blockers, or captures. The desk has to work in daily use first.

## Shape

### One project, two layers that already exist

Keep the project as the space-owned engagement. Do not add a second tenancy boundary.

- **Work layer.** When boards are allowed, a project that has never had a board, or whose board is on, has a board. The board is the plan for that engagement.
- **Context layer.** Instructions, files, knowledge and chats stay as they are. They feed runs. They are not the plan.

A conversation still belongs to at most one project. A private conversation stays private when it joins a project.

A freelance developer who needs every client on one desk keeps one project per client in their personal space. A person who needs client separation uses one space per client. The first desk reads one space.

### When boards are not allowed

Hosted deployments keep `AllowProjectBoards` off. A space can set `allow_project_boards` to false. In those cases:

- Projects stays the current name list.
- Opening a project lands on Chats.
- Board, capture, file-work, desk counts, and board tools stay hidden.
- Board routes return 404, as they do today.
- The desk does not disclose disabled-board counts.

The new desk ships only where boards are allowed. The boards-off path is part of the first stack, not a later patch.

### An explicitly disabled board stays disabled

`board_enabled` is null when a project never had a board, false when an admin disabled one, and true when it is on. Disabling freezes history and clears repository confirmations.

Migration does not reopen a disabled board. Cards and numbers stay. Repository confirmations and merge consent stay cleared. An admin must enable the board again, with fresh automation consent. New projects, and projects that never had a board, get a board when policy allows boards.

### The desk is the Projects home, when boards are allowed

Opening Projects shows the desk for the current space.

The desk has these regions, in this order:

1. **Needs you.** Decisions this person must take. Each row names the next action.
2. **My work.** Open items assigned to this person, across projects.
3. **In flight.** Every open project as a row: name, derived status in words, working and blocked counts when they are not zero, and last shared movement. Quiet is a second fact on the row, not a separate list that hides Working projects.
4. **Closed.** Collapsed until asked. Closed projects leave the daily scan.

Project status is derived on read. It is never a free-text field that goes stale.

| Status | Rule |
| --- | --- |
| Needs you | Any Needs you row belongs to this project. |
| Blocked | Any open item is in Blocked, and nothing on the project needs this person first. |
| Working | A live run this person may see is attached, or any item is in Working. |
| No work yet | The project is open and has no work item. |
| All complete | The project is open, every item is Complete or Dropped, and at least one item exists. |
| Planned | Open items exist, all still in Planned. |
| Closed | `closed_at` is set. |

Quiet is not a status that replaces Working. If the last shared movement, or this viewer's visible chat activity, is older than `project_quiet_days`, the row also says Quiet.

Counts on a row are counts of real items. No invented totals.

### Needs you is a closed set

Needs you is per person. A shared desk may show shared card titles and assignees. It must not show another member's private chat title, capture body, publication text, or run.

| Row | Who sees it | Next action |
| --- | --- | --- |
| Unfiled capture | The person who saved it | File or discard |
| Item assigned to this person and Blocked | That person | Open the item and unblock or reassign |
| Blocked item assigned to a bot, or unassigned | The principal of the last board run, if any; otherwise owners and admins | Open the item, inspect the private run if they started it, reassign |
| `needs_review` | `review_user_id` only | Accept, request changes, or complete |
| Pending `board.report` or `board.plan` approval | The run principal | Open the private approval and accept or refuse the exact text |
| Project-chat approval | The chat owner | Open that chat |
| Unconfirmed repository link | Owners and admins | Confirm or dismiss the link |
| Stopped board run with no publication | The run principal | Open the private run and request another attempt if the item is still open |

A bot that stops leaves the item assigned to the bot. That is why Blocked bot work cannot wait for a human assignee before it appears on Needs you.

### Four columns on a project board

| Column | Meaning |
| --- | --- |
| Planned | Work that is named and not started. Unfinished prerequisites may remain only here. The server derives whether the item can start. |
| Working | Someone has started. A live bot run stays attached here. |
| Blocked | Work that cannot move. A reason is required. `resume_stage` stores Planned or Working so Unblock can return it. |
| Complete | Outcome recorded in a summary. The item does not move again. |

Dropped work leaves the board and stays in history, reachable from Show dropped work. Review is not a column. A named reviewer decides. The item stays in Working or Blocked and shows Needs review to everyone. Only the reviewer sees it on Needs you.

Ready and Backlog collapse into Planned. Meeting the last prerequisite still does not start work. The board shows unfinished prerequisites, and Start bot stays unavailable until they are Complete.

On a wide pane the four columns sit side by side. On a narrow pane a titled column selector stays, with a count on each column.

### Default project section

When boards are allowed and the board is on:

- Open on Board if the board has any item.
- Open on Chats if the board has no item and the project has chats.
- Open on Board if the project has neither.

Board, Chats, Files and Details stay named sections. An empty board says `Add work to plan this project` and does not hide New chat.

### Work items

Keep `board_cards` as the store. Change the stages and the screen language.

A work item has: number, title, body, column, optional blocked reason, optional resume column, optional assignee (one person or one bot), `needs_review`, `review_user_id`, `review_requested_at`, `review_requested_by`, completion summary, prerequisites, comments, revision.

Shared cards still never expose private thread ids, titles, transcripts or tool results. A person may publish a summary they wrote or approved.

Complete and Dropped items are read-only. A generic column change cannot leave Blocked. Unblock is the path back.

Editing a live card can revoke the bot's consent, as it does today. The sheet says that before save, and comments stay a separate action that does not revoke.

If the assignee's membership ends or the bot becomes unavailable, the item shows Assignee unavailable and appears on Needs you for owners and admins until someone reassigns it.

### Capture, so nothing is lost

A capture is a private note in the current space: a short body, optional source (`desk`, `chat`, `brief`). It belongs to the person until they file or discard it.

`work_captures` is separate from `person_plans`. A capture is a human-owned raw note. The lead does not rewrite or dismiss it during a planning pass.

Filing is publication. The person chooses an open project, edits the shared title and body, and sees that every space member will see them. Source references, private thread links, and private plan ids stay on the capture. The shared card does not carry them.

Filing writes the card and the capture's filed ids in one tenant transaction, with a request id so a retry cannot create a second card. If the project is at `MaxBoardCardsPerProject`, filing fails with a sentence and the capture stays unfiled. If no open project exists, the sheet says to create or reopen a project. A member who cannot create a project is told to ask an admin, and can still save a capture.

Capture works from a chat that has no project. Add to project is offered on any chat the person can read.

### Bots

Keep the safety model from [ADR 0074](../../adr/0074-board-run-ownership.md):

- A tool with no grant is never sent to the model.
- Assignment does not start a run.
- An explicit human start binds principal, revision and assignee.
- The run is an ordinary private project run.
- A private reply stays private until a separately authorized publication of the exact text.
- Card text and repository material stay untrusted.
- Board tools stay limited to board attempts.

Start bot is allowed on an unblocked Planned item assigned to a bot, after save, when every prerequisite is Complete, with the same consent and grant checks as today.

The work sheet, for the principal, offers Open run while a run is live, and Cancel run. Other members see Working now only as a shared fact that authorized work is underway. They do not see the private thread, the approval, or the unpublished report.

Live-run indicators and pending approvals are filtered to `principal_user_id = sys.current_user_id()`, or to a thread the viewer can read. A desk query over `runs` alone cannot establish personal access, because `runs` has space isolation and no audience policy.

### Repositories stay a source

Keep compiled forge adapters, signed deliveries, polling, confirmation before a link, and the rule that a merge finishes work only with admin opt-in.

Move repository setup to project Details. Unconfirmed links appear on Needs you for owners and admins, and on the item they may belong to.

A project without a repository is a complete project. Closing a project disables repository automation the same way disabling a board does today. Reopening requires fresh opt-in.

### Personal plans stay private

`person_plans` and `awareness_items` remain one person's private game plan. The lead gets no board or capture grant from the lead role.

## Transitions

Every writer uses this table: the API, `board.report`, dispatch, a stopped run, and repository events.

| Event | Result |
| --- | --- |
| Create item | Planned |
| Human moves Planned to Working | Allowed if prerequisites are Complete |
| Human moves Working to Planned | Allowed if no live run |
| Block | Requires a reason. Stores `resume_stage`. Moves to Blocked. Revokes a live run. |
| Unblock | Returns to `resume_stage`. Requires current revision. |
| `board.report` `block` | After approval, same as Block |
| `board.report` `review` | After approval, sets `needs_review`, `review_user_id` to the principal, leaves the column |
| Human asks for review | Sets `needs_review` and `review_user_id` to the chosen member |
| Accept review | Clears the review mark. Item stays in its column. |
| Request changes | Clears the review mark. Item stays Working or returns from Blocked only through Unblock. Optional comment. |
| Complete | Requires a summary. Clears review. Moves to Complete. |
| `board.report` `done` | After approval, same as Complete |
| Drop | Allowed if no open item still needs this item as a prerequisite. Moves to Dropped. |
| Start bot | Planned, assigned to a bot, unblocked, prerequisites Complete, saved revision. Moves to Working and queues the run. |
| Bot run stops, fails, or loses access | Moves to Blocked, `resume_stage = working`, reason names the stop. Principal sees it on Needs you. |
| Open confirmed pull request on Working | Sets `needs_review`. Does not invent a Review column. Reviewer is the member who confirmed the link. |
| Merge with admin opt-in | Allowed only if the item is Working, `needs_review` is true, the head is confirmed, and a summary is recorded. Then Complete. A general review mark is not enough unless that merge rule is on. |
| Failed check on Complete | Creates one Planned follow-up, once per failure |
| Automated pull-request review | Creates a Working item with `needs_review` for the consenting admin, and queues the private review run |
| Close project | See below |
| Prerequisite unfinished | Item stays Planned. Start is unavailable. The sheet names the open prerequisites. |

Unfinished prerequisites are allowed only on Planned. Cycles, cross-project links, and dropping a prerequisite still needed by open work stay refused.

## Close and reopen

Close is owner or admin.

Before close, the confirmation shows counts of open items, Needs you rows, and live board runs. Close refuses while a board run is live unless the person confirms cancel. The confirmation does not name another member's private run or chat.

On close:

- `closed_at` is set.
- The board becomes read-only.
- New items, capture filing onto that project, file-work, dispatch, and repository automation stop.
- Open items stay on the closed board and leave the daily desk.
- Needs you omits closed projects.
- Ordinary project chats keep working. A live chat run does not block close.

Reopen restores editing. Repository automation stays off until an admin opts in again.

Removing a project that has ever stored a card still requires `includeBoard=true`. A project that never stored a card does not.

## Data

All new tables follow the tenancy rules: space-owned or space-owned with an audience, forced row-level security, composite `space_id` keys, isolation seeders.

On `projects`:

- `closed_at timestamptz null`
- `last_moved_at timestamptz not null`, updated only by shared mutations: cards, card comments, shared files, and shared threads
- Keep `board_enabled` as the never / on / explicitly off record
- Keep `board_number`

On read, the desk computes this viewer's last movement as the later of `projects.last_moved_at` and the latest `last_activity_at` of threads in that project the viewer can see. Private chat activity never writes the shared column.

On `board_cards`:

- Stages: `planned`, `working`, `blocked`, `complete`, `dropped`
- `(stage = 'blocked') = (blocked <> '')`
- `(stage = 'blocked') = (resume_stage IS NOT NULL)`
- `resume_stage` is null or `planned` or `working`
- `(stage = 'complete') = (summary <> '')`
- Complete and Dropped cannot carry a blocked reason or a review mark
- `needs_review`, `review_user_id`, `review_requested_at`, `review_requested_by`
- New cards default to `planned`

`work_captures`:

- Space-owned with an audience, always one person
- Three policies, matching `person_plans`: `space_isolation`, restrictive `audience`, restrictive `one_person`
- Isolation seeder uses `one_person=True`
- `id`, `space_id`, `audience_user_id`, `body`, `source`, `source_ref null`, `filed_project_id null`, `filed_number null`, `discarded_at null`, `request_id`, `created_at`
- Body length limit, per-person cap
- `(space_id, filed_project_id, filed_number)` references `board_cards` with `ON DELETE SET NULL`
- Another member, including an admin, reads zero unfiled captures

Private chat-to-card provenance lives on the capture (`source = 'chat'`, `source_ref = thread id`) or on a separate one-person table. It never lives on `board_cards`.

`project_quiet_days` is a space setting from 1 to 90, default 7. It is not a deployment policy rule. A display threshold cannot harm another tenant.

`stop_board_work()` must not key off `board_enabled` once boards are the default. The fast path is: skip unless this space has a live board run.

A migration that rewrites `board_cards` must drop `FORCE ROW LEVEL SECURITY` for the rewrite and restore it before commit, because the owner runs with no space set.

## Migration of existing boards

| Old stage | New stage |
| --- | --- |
| `backlog`, `ready` | `planned` |
| `working` | `working` |
| `review` | `working`, `needs_review = true`, `review_user_id` = the last human who moved it if known, otherwise the project creator if still a member, otherwise an owner |
| `done` | `complete` |
| `dropped` | `dropped` |

A card with a non-empty `blocked` reason and an open old stage moves to `blocked`, with `resume_stage` set from the mapped stage.

Backfill `last_moved_at` from card `updated_at`, card comments, shared files, and shared project threads. Do not stamp every project with the migration time.

Keep card numbers. Drain live board runs before the stage CHECK changes, or rewrite those runs in the same maintenance step. Do not roll old and new board workers together.

The v1 card stage enum is a breaking change. Boards start off, including in Compose, so the first rollout can use a maintenance window on preview: drain board work, migrate, then serve only the new stages. Installed clients that still send `ready` fail closed with a sentence that asks them to update. Keep `showProjectBoards` and `boardEnabled` on the wire until those clients age out; the new desk ignores `showProjectBoards` as a visibility gate.

## API

All routes stay under `/api/spaces/{spaceId}` and run in a `TenantScope`. Register `GET /projects/desk` so it cannot be parsed as a project id.

| Route | Result |
| --- | --- |
| `GET /projects/desk` | Needs you, my work, in-flight rows with derived status and counts, closed count. Bounded. Personal decisions separate from shared aggregates. One grouped read for counts. |
| `GET /projects` | Keep for pickers. When boards are allowed, add `status`, `closedAt`. |
| `POST /projects/{id}/close` and `/reopen` | Owner or admin. Confirmation includes open-item and live-run counts. |
| `GET /projects/{id}/board` | Four columns, members, repository flag, dropped count. |
| Existing card routes under `/board/cards/{number}` | Same revision and request-id rules. New stages. |
| `POST /projects/{id}/board/cards/{n}/unblock` | Requires current revision. Returns the item to `resume_stage`. |
| `POST /projects/{id}/board/cards/{n}/review` | Accept or request changes. Reviewer only. |
| `GET/POST /captures`, `POST /captures/{id}/file`, `POST /captures/{id}/discard` | Private to the person. File takes request id, project, title, body. |
| `POST /threads/{id}/file-work` | Person files a capture or a Planned item from a chat they can read. 404 if they cannot read the thread. |

No tenant scope spans a model, tool, or host call.

Updating `last_moved_at` happens in the same transaction as the shared write, with one update.

## Client

Follow [DESIGN.md](../../../DESIGN.md). Dark first, light working, sentence case, one primary action, 44 px targets, no invented content.

**Projects desk**

- Primary action: Add capture. New project is secondary, and only for owners and admins.
- Needs you rows name the project, the work key, the reason, and the next action.
- Empty first run: `No project yet`. Owners and admins see New project. Members see Ask an admin to create a project. Add capture stays available.
- Loading, failed, and boards-not-allowed are separate screens.

**Project**

- Sections: Board, Chats, Files, Details.
- Add work is the primary action on Board.
- A work sheet shows project name, work key, title, body, column, assignee picker, prerequisites, comments, blocked reason when blocking, completion summary when completing, review actions for the reviewer, and Start bot when the rules allow it.
- Complete and Dropped are read-only.
- Details keeps name, instructions, knowledge, assigned bots, close project, and repository setup.
- Closed projects are read-only and offer Reopen to an owner or admin.

**Chat**

Any chat the person can read offers Capture and, when a project is known, Add to project. The person edits the shared title and body before save.

**Navigation**

Leave the wide rail and the phone More menu as they are in the first stack. Putting Projects on the rail can wait until the desk is in daily use. That avoids a DESIGN.md change in the same stack as the planning rewrite.

## Policy

On a fresh self-hosted install, turn `AllowProjectBoards` on by default, and change Compose so it does not keep forcing false. Keep `AllowGitHostEvents` off until an operator opts in. Hosted stays off.

Existing operator and space restrictions stay. A space that set `allow_project_boards` to false keeps boards off. Repository events and paid automation stay separately authorized.

The personal `showProjectBoards` preference stops hiding the board and stops gating board tools. Tool visibility follows policy and space settings. `defaultAllow` stays false. Recheck grants at call time. Changing a tool definition hash follows the existing grant review path; a hash change must not silently widen access.

Enable the new defaults only after the boards-off path, the stage migration, and every writer are in place.

## Delivery order

One issue, one branch, one pull request, stacked on `develop`. Do not migrate stages in a release that still has old writers.

1. Record the ADRs: project board as the plan when boards are allowed; desk as Projects home; four columns; private captures; close and disable rules; compatibility.
2. Compatible schema, seeders, and every server reader and writer: `boards.py`, `board_runs.py`, `worker/board_tools.py`, `git/board.py`, `git/reviews.py`, `stop_board_work()`, builtin sync, OpenAPI. Drain and rollback notes. Rehearse on populated data with disabled boards, pending approvals, live attempts, and repository bindings.
3. Human desk and four-column board together, including Needs you, review decisions, unblock, drop, history, Start bot, and recovery of a stopped run.
4. Private captures and chat publication.
5. Move repository setup to Details. Unconfirmed links on Needs you.
6. Fresh self-hosted default, Compose default, docs, client copy.
7. Later: lead brief, filing from personal plans, Projects on the wide rail, cross-space desk.

## Tests

- Isolation suite covers `work_captures` with `one_person`, including another member, an admin, and another space, on read, edit, file, and discard.
- Stage migration on a populated board, including blocked reasons, review cards, dropped cards, and a disabled board.
- Desk status: Needs you beats Blocked beats Working; Quiet does not hide Working; empty and all-complete projects have their own status.
- `last_moved_at` does not change when a private project chat moves. The owner's desk still sees that activity.
- Live-run and approval rows on the desk are invisible to another member.
- Capture filing is private until filed. The shared card has no thread id.
- File-work from a chat the caller cannot read returns 404.
- Dispatch refuses assignment-only starts, unfinished prerequisites, stale revisions, and missing grants.
- `board.report` and repository events write only the new stages.
- Close freezes writes and omits the project from Needs you.
- Contract tests for the new routes and the new stage enum.
- Client tests for desk empty, member empty, Needs you, four columns, narrow column counts, capture file and discard, closed read-only, and boards not allowed.
- `ruff`, `mypy`, `npm run check`.

## Out of scope for the first stack

- Custom columns or more than one board per project
- Cross-space desk
- Automatic bot starts
- Time tracking, estimates, invoices
- Making project membership different from space membership
- A second worker runtime
- Lead brief lines
- Filing from `person_plans` or `awareness_items`
- Moving Projects onto the wide rail

## Risks

- Turning boards into the Projects home changes a hidden feature into a daily surface. Migration must keep every existing card, including on disabled boards.
- A shared `last_moved_at` that includes private chats leaks activity. Shared writes only.
- Derived status can flicker if shared writers skip `last_moved_at`.
- A shared desk shows every member's assigned work. Private chats, captures, and unpublished reports stay private.
- Stage rename breaks v1 clients and mixed workers. Drain, then cut over.
- Fresh self-hosted default-on is a policy and Compose change. Existing opt-outs stay.

## Answers to the review questions

1. **Desk as Projects home.** Yes, when boards are allowed. When they are not, Projects stays the name list and a project opens on Chats.
2. **Four columns.** Yes. Review is a named person's decision, with Accept and Request changes.
3. **Captures.** Private, with `one_person` isolation. Filing is publication.
4. **Self-hosted default on.** Yes for a fresh install, after the boards-off path exists. Existing operator and space restrictions stay. Compose must change with the preset.
5. **Space-scoped desk.** Enough for the first stack. One project per client in a personal space gives a freelance developer one desk. Client separation uses one space per client.
6. **Lead brief.** After the desk is in daily use. When it lands, the server injects awareness lines. The lead gains no grant.
7. **What would still lose work.** The Needs you set, stopped bot runs, unconfirmed repository links, dropped history, capture from a chat with no project, and close rules above are the first-stack answers.

## Review integration

| Review finding | Decision in this revision |
| --- | --- |
| Transition rules were unnamed | One table for human moves, Start bot, reports, stopped runs, and repository events |
| Review had no owner | `review_user_id`, Accept, Request changes |
| Needs you was undefined | Closed set with owner and next action, including publications, stopped runs, and unconfirmed links |
| Boards-off path missing | Name list and Chats remain when policy or space forbids boards |
| Disabled boards | Stay disabled until an admin enables them |
| `last_moved_at` from private chats | Shared mutations only; viewer activity folded in on read |
| Live runs on `runs` | Filter to the principal or a readable thread |
| Quiet hid Working | One In flight list; Quiet is a second fact |
| Close underspecified | Read-only board, freeze automation, confirmation counts, reopen needs fresh opt-in |
| Stage migration before writers | All writers change with the schema; drain; maintenance cutover |
| Lead brief in first stack | Deferred; no new grant |
| Mockup gaps | Desk, project sections, work sheet, three flows, states, 360 px, light and dark |
| `MaxProjectQuietDays` | Dropped; bounded space setting |
| Wide rail | Deferred |
| Plan filing | Out of first stack; captures stay distinct from personal plans |

## Decisions to record

Write new ADRs in the implementing pull requests. Do not edit accepted ADRs in place.

1. **When boards are allowed, a project has a board unless an admin disabled it.** Extends 0016. Supersedes 0073.
2. **The Projects home is a desk across projects in the space.** Status is derived. Closed projects leave the daily scan.
3. **Work columns are Planned, Working, Blocked and Complete.** Blocked is a column. Review is a named decision.
4. **Captures are private until filed.** Filing creates a Planned item and is publication.
5. Keep 0074 and 0075 unless a later finding forces a change. Board work still uses ordinary runs. Forge adapters still supply repository events.
