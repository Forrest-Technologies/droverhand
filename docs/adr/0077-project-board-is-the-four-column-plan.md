# 0077. The project board is the four-column plan

- Status: Accepted
- Date: 2027-01-02
- Extends [0016](0016-projects-group-conversations-and-share-context.md). Supersedes [0073](0073-optional-project-boards.md). Upholds [0010](0010-issues-are-the-source-of-truth.md).
- Source: [Issue 2281](https://github.com/Forrest-Technologies/droverhand/issues/2281), part of [Issue 2278](https://github.com/Forrest-Technologies/droverhand/issues/2278), [Projects Hub proposal](../proposals/projects-hub/plan.md)

## Context

[ADR 0016](0016-projects-group-conversations-and-share-context.md) made a project a named place for conversations, instructions, and files. [ADR 0073](0073-optional-project-boards.md) hid one optional board behind `showProjectBoards`. Projects still opens on a name list, then Chats.

## Decision

When `AllowProjectBoards` and `allow_project_boards` are both on, the board is the plan; `showProjectBoards` no longer hides it or gates tools. When either switch is off, Projects stays the name list, a project opens on Chats, tools stay hidden, and planning routes fail closed with `404`. Portfolio and Horizon return `boards_disabled`. Owner `Mark stopped` and admin `detach-external` stay available under [ADR 0079](0079-external-build-agents-protocol-and-boundaries.md) when `policy_disabled` applies. `projects.board_enabled` stays tri-state: `false` until an admin re-enables with fresh consent; `NULL` enters `shaping` without automated triggers until opt-in; `true` is `building` if open cards exist, otherwise `shaping`.

Owners and admins keep exclusive control of project management (`create`, `rename`, `delete`, `close`, `reopen`) and shared run configuration (`projects.instructions`, `projects.bot_ids`, `projects.knowledge_base_id`, project files, `project_repositories`, project data rules `require_zero_data_retention`, `allowed_model_connection_ids`, `allowed_build_target_ids`, and `external_poll_mode`, `auto_link_observers`, App `board_sources`, `build_agent_targets`, project default build binding, steward schedules, and admin-only proposal entries at accept). Any space member on an open project with boards allowed may edit planning content: open `phase`, milestones, criteria, cards, doc links, shelves, restores, updates, and project Book pages (read-only to bots). [ADR 0078](0078-dedicated-project-book-repo-identity-and-async-proposals.md) amends 0016 for those Book pages.

Columns are `planned`, `working`, `blocked`, and `complete`; `dropped` stays in history. Review is `needs_review` plus `review_user_id`. `blocked` requires a reason and `resume_stage`. Unfinished prerequisites stay on `planned`. A card may carry an optional read-only external reference (`external_ref`, at most 200 characters, and optional `https://` `external_ref_url`, at most 2048 characters) with zero bi-directional synchronization. When an external reference is set, the external tracker remains the authoritative source of record for whether the issue is open or closed (upholding [ADR 0010](0010-issues-are-the-source-of-truth.md)); the DroverHand card owns execution state, coordination, handoffs, and review inside the space. When unset on standalone space work, the card is the sole record; this does not supersede this repository's mandatory issue workflow under ADR 0010. An opt-in display preference (off by default) may show one concise Working status label from witnessed repository events (`PR open`, `Checks passed`, `Checks failed`, or `Merged`, with `Needs review` always taking precedence) as a single badge or text line without competing chips. Details stay in the [Projects Hub proposal](../proposals/projects-hub/plan.md) and the [project desk proposal](../proposals/project-desk/plan.md).

Needs you is a closed per-person queue: pending `plan_proposals` packets (crew-drafted or untrusted structured follow-up proposals from an external builder); the principal's primary external build waiting for input, finished with unpublished outcome, or `unreachable` (regardless of card stage or assignee; observer sessions do not create publish-gate rows); unanswered questions assigned to the viewer; blocked items assigned to the viewer; blocked bot-assigned or unassigned items routed to the last board run's principal when available (or the owner of a failed external build), otherwise space owners and admins; stopped bot runs with no publication for the run principal; any open item with an unavailable assignee (departed member or unavailable bot) for owners and admins until reassigned; pending `board.report` and `board.plan` approvals bound to their run principal and readable project-chat approvals for the chat owner; `needs_review` where `review_user_id` is the viewer; and unconfirmed repository links (owners and admins when App events are on). When one item qualifies under multiple reasons, the server selects the single highest-priority reason first, then assigns `(spaceId, projectId, kind, sourceId)`. The queue never leaks another member's private runs, captures, or chats.

A `work_captures` row (`one_person=True`) stays private until its owner files it or its owner — if that person is a space owner or admin — shapes it (`POST /captures/{id}/shape`). Another space admin cannot read, file, or shape someone else's capture. Filing and shaping keep `source`, `source_ref`, and `shaped_project_id` on the capture and never copy private links onto shared cards. Shaping opens a private shaping chat and publishes only explicitly approved shared content. Filed provenance is opaque `(filed_space_id, filed_project_id, filed_number)` plus `filed_request_id`, with a paired-null `CHECK` and no `board_cards` foreign key.

`phase` is `shaping`, `building`, `launching`, `running`, `paused`, or `closed`. Pausing never revokes active board runs or external builds. Close and `board_enabled = false` refuse while an active board run (board attempt) or `active_external_build_at IS NOT NULL` exists. Ordinary project chat runs do not block close and keep working on closed projects. Board runs need explicit cancellation. External builds need owner cancel or `Mark stopped`, or admin `sys.detach_external_builds`, which releases DroverHand's reservation without terminating another user's private remote session. Close sets `closed_at`, freezes the board, stops repository automation, and omits Needs you. Disabling freezes history and clears repository confirmations and consent. Reopening a closed project restores editing; repository automation stays off until an admin re-opts in with fresh consent. Deleting a project that ever stored a card requires `includeBoard=true`.

Changing `AllowProjectBoards` to on by default for fresh self-hosted installs happens only after the boards-off path, breaking stage cutover, and all writers are verified, preserving existing opt-outs (`allow_project_boards = false`, `board_enabled = false`, `AllowGitHostEvents = false`, `AllowExternalBuildAgents = false`).

## Alternatives considered

- Keep the board optional behind `showProjectBoards`. Lost: the plan stays invisible.
- Keep Review as a column. Lost: review is a named person's decision.
- Keep a `work_captures` foreign key to `board_cards`. Lost: provenance would break on cross-space filing or project deletion.
- Reopen every disabled board on upgrade. Lost: an explicit disable was intentional.
- Bi-directionally synchronize card status with an external issue tracker. Lost: split authority creates drift and violates [ADR 0010](0010-issues-are-the-source-of-truth.md).

## Consequences

The v1 stage enum is a breaking cutover: drain workers and restore `FORCE ROW LEVEL SECURITY` in the same transaction. `projects.last_moved_at` updates only on shared writes; private chat activity folds in on read only. Deployment limits `MaxMilestonesPerProject` and `MaxCriteriaPerMilestone` join space setting `project_quiet_days` (1–90, default 7). Isolation seeders cover `work_captures`. Board work still uses ordinary runs under [ADR 0074](0074-board-run-ownership.md).

## Reopen when

A project needs custom columns, a second board, membership that differs from its space, bi-directional tracker synchronization, or a Needs you row that must show another member's private run, capture, or chat.
