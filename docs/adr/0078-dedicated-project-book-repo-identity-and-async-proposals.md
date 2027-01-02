# 0078. A project owns a dedicated Book, repository identity stays separate from event binding, and crew proposals stay private until accepted

- Status: Accepted
- Date: 2027-01-02
- Amends [0016](0016-projects-group-conversations-and-share-context.md) narrowly for member-editable Book pages. Extends [0074](0074-board-run-ownership.md) and [0075](0075-repository-events.md). Upholds [0032](0032-git-accounts-may-use-a-personal-access-token.md) and [0033](0033-a-git-token-is-private-to-its-person-on-a-shared-server.md).
- Source: [Issue 2281](https://github.com/Forrest-Technologies/droverhand/issues/2281), part of [Issue 2278](https://github.com/Forrest-Technologies/droverhand/issues/2278), [Projects Hub proposal](../proposals/projects-hub/plan.md)

## Context

Projects currently point at an optional shared knowledge base (`projects.knowledge_base_id`) alongside the conversations, instructions, and files of [ADR 0016](0016-projects-group-conversations-and-share-context.md). [ADR 0075](0075-repository-events.md) binds App or operator-managed public forge `board_sources` when `AllowGitHostEvents` is on. Planning truth, token or local-clone repository identity, and private crew drafts have no durable home. [ADR 0074](0074-board-run-ownership.md) already keeps live board attempts on ordinary private runs.

## Decision

Each planning project owns a 1:1 Book via `knowledge_bases.project_id` (`ck_knowledge_bases_owner`: `num_nonnulls(bot_id, name, project_id) = 1`, `name IS NULL`). `projects.knowledge_base_id` stays the optional shared reference base (`project_id IS NULL`). Direct Book `PUT`/`DELETE` is refused. A closed project is read-only. `knowledge_pages.current_change_id` updates atomically in `Editor._put` for `page` readiness witnesses. Book edits lock `memberships FOR SHARE`, then `projects FOR UPDATE`, then `knowledge_bases FOR NO KEY UPDATE`. Schema stays in the [Projects Hub proposal](../proposals/projects-hub/plan.md).

This ADR amends [ADR 0016](0016-projects-group-conversations-and-share-context.md) narrowly: any space member may edit Book pages on an open project with boards allowed. `projects.instructions`, project files, `projects.bot_ids`, and the reference knowledge base stay owner- and admin-only. Bots cannot `knowledge.write` or `knowledge.link` a project Book. A permitted bot in a project thread reads it read-only under grants. Projects still grant no tools. `delegation.begin()` copies `threads.project_id` onto a permitted child.

Repository identity (`repo_host`, `repo_name`, `repo_default_branch`) is metadata only. App or operator-managed public forge `board_sources` still require `AllowGitHostEvents = true`. Personal access tokens stay off `board_sources`. Preflight names four read paths: (1) App or operator-managed public forge `board_sources` (the only path that polls `Forge.stat_paths` automatically, requiring `AllowGitHostEvents = true`), (2) sandbox git clone (`git_access` with the [ADR 0033](0033-a-git-token-is-private-to-its-person-on-a-shared-server.md) owner filter and full personal-access-token scope disclosure), (3) paired local connector (`AllowLocalConnectors`, online `< 60s`, non-empty `folders`, bot allowlist), and (4) project files and Book (`knowledge.read`, always available).

`project_doc_links` references `board_sources` via composite `(space_id, source_id)` with `ON DELETE SET NULL (source_id)`, `CHECK (source_id IS NULL OR witness_kind = 'forge_stat')`, and a 30-path cap per project. `witness_kind` is `forge_stat`, `sandbox_read`, `local_read`, or `human_confirm`. Forge adapters add `Forge.stat_paths` (polled outside `TenantScope`, with offline `test_forge.py` fixtures) and `check_name`. Non-forge witnesses (`sandbox_read`, `local_read`, `human_confirm`) refresh on demand only.

Board attempts keep `board.report` and `board.plan`. Strategic drafts use private-thread-only `project.propose`, withheld in shared threads (`audience_user_id = sys.everyone()`) so unpublished diffs never enter shared `run_events`. `plan_proposals` is `one_person=True` owner-only RLS and mutable: entry statuses and `revision` update under `expectedRevision`. Composite foreign key: `(space_id, thread_id, audience_user_id) REFERENCES threads(space_id, id, audience_user_id) ON DELETE SET NULL (thread_id)`. The server derives `contributors jsonb` from completed runs in the `root_run_id` tree. Unchecked stays `pending`; Refuse marks `refused`. Taint is preserved on accept. Shared state changes only on human approval; admin-only entries are checked at accept. `plan_revisions` uses `GrantContract(update_columns=())` (no `UPDATE`; `DELETE` stays permitted so project deletion cascades — distinct from `append_only=True`).

`restore-preview` takes no locks and returns a `previewDigest` binding `plan_revision`, sorted active board run IDs, affected `(card_number, revision, stage, milestone_number, active_external_build_at IS NOT NULL)` tuples, and affected milestone state. `restore` locks `memberships FOR SHARE -> projects FOR UPDATE -> active board runs FOR SHARE NOWAIT -> board_cards/project_milestones`, returns `409` with a fresh preview on a stale digest or lock contention, and holds out every card with an active bot run or `active_external_build_at IS NOT NULL` untouched in its current milestone, keeping that milestone open.

## Alternatives considered

- Reuse `projects.knowledge_base_id` as the Book. Lost: reference and planning bases have different owners and deletion rules.
- Put personal access tokens on `board_sources`. Lost: that would break [ADR 0032](0032-git-accounts-may-use-a-personal-access-token.md) and [ADR 0033](0033-a-git-token-is-private-to-its-person-on-a-shared-server.md).
- Allow `project.propose` in a shared thread. Lost: unpublished diffs would enter shared `run_events`.
- Keep strategic drafts as live held tool calls. Lost: a Brief packet outlives one board attempt.

## Consequences

A bot may draft; a person decides. `plan_proposals` and `plan_revisions` need isolation seeders and forced row-level security. Only `plan_revisions` uses `GrantContract(update_columns=())`. Book-to-repository write sync waits on a write-authorized host binding and human consent.

## Reopen when

A project needs more than one Book, a second knowledge owner besides bot, name, and project, repository identity that must hold a credential, or a proposal that must publish from a shared thread.
