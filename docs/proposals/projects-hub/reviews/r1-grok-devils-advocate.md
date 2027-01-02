# Projects hub · Round 1 devil's advocate

**Verdict: Accept with major changes.**

Concept 2 is a careful planning system. It is not yet the personal operating system the owner asked for. Astra made the return trip and the visual hierarchy sharper. Neon made the schema, RLS, proposal privacy, and delivery split implementable. Both reviews treated the product job as "keep a well-formed plan." The owner's job is different: hold seven living bodies of work, start from messy existing repos and chats, see a crew of bots actually working, and decide what to starve. Concept 2 still asks a person to feed phases, gates, criteria, page confirmations, weekly confidence, shelves, decision pages, and per-section proposal clicks. That ritual will be abandoned. The hub will then lie.

Keep the tenancy rules, the dedicated project book, async private proposals, snapshotted revisions, and the desk work layer. Change the product: onboard existing work, connect repository evidence to readiness, show the crew, cut metadata that a solo developer will not maintain, and ship the seven-project portfolio before steward routines and visual marks.

This review does not edit `plan.md` or `mockup.html`.

## What both earlier reviews accepted too quickly

Astra kept three altitudes, six project sections, Outline plus Board, Book, History, and a third bold visual place. Neon kept private-thread-only `project.propose`, admin-only shaping and phase, lazy `product.md` / `runbook.md`, and eight stages that put all-spaces Focus and Horizon last. Those choices are internally consistent. They still leave the owner's actual week unsolved.

The current product is a name list. Opening Projects in [`client/src/App.tsx`](../../../../client/src/App.tsx) renders `Row title={p.name}`. Opening a project in [`client/src/ProjectView.tsx`](../../../../client/src/ProjectView.tsx) lands on Chats, with Board only when boards are on. That gap is real. Filling it with a second documentation system and a compliance calendar does not close it.

## 1. Bureaucracy versus a proactive crew

Count the rituals a solo developer or two-person crew must keep alive after the novelty week:

| Ritual | Who feeds it | What happens if they skip it |
| --- | --- | --- |
| Declare phase and pass a gate | Owner or admin | Portfolio grouping goes stale; Overview still offers Review phase |
| Write readiness criteria on every current milestone | Any member | Rows say No criteria yet; Focus dials go blank |
| Mark `manual` criteria | Any member | Readiness under-reports forever |
| Confirm `page` criteria at `confirmed_change_id` | Any member | Any later book edit reopens the check |
| Post an update and declare confidence | Any member | After `project_update_interval_days` the row nags "No update in N days" |
| Accept, edit, or refuse each Brief section | The shaping principal | Shared Brief stays empty; shaping gate stays open |
| Accept a breakdown milestone by milestone | The principal | Plan stays empty |
| Size every item, or leave Unknown in the attention color | Anyone creating work | Complexity panel fills with unknowns |
| Shelve with a reason, then optionally write a decision page | Any member | History cannot explain an abandoned path |
| Restore through a preview | Any member | Fine when needed; noisy if every resize is a revision |
| Reconfirm page evidence after ordinary editing | Any member | Product and runbook pages fight the criteria that point at them |
| Choose Focus (max 3) | The person | The weekly strip is empty or arbitrary |

A structural revision fires on milestone add/change/reorder/reach/shelve, item create/drop/shelve/resize/move, criteria change, and current or launch pointer change. Moving five items between milestones is five revisions. History becomes a changelog nobody reads.

Which rituals die in week two: weekly confidence, manual criteria, page reconfirmation, size labels, and per-section Brief acceptance. Phase will be set once and forgotten. Shelves and restore will be used only after a real failure, which is correct, and only if they stay optional.

Jarvis, inside DroverHand's safety model, is not "the human clicks fifteen approvals." It is:

1. Bots **read** the book, plan, bound repository facts, and chats the principal can see.
2. Bots **draft** privately. `project.propose` writing a private row with `alwaysAsks: false` is the right shape, matching `skill_proposals`.
3. The person reviews **one packet**: a Brief as a document with a section diff, or a breakdown as a plan, with Accept remaining as the default after a glance.
4. Bots **surface** the next decision on Needs you: a failed check, a reopened criterion, a starving project, a question with no owner.
5. Paid work still starts only when a person starts it. Shared text still publishes only after exact-text acceptance. Grants still come from the bot tree. Those rules stay.

Concept 2 gets the safety model right and the interaction model wrong. The mockup Brief review is four separate Accept / Edit / Refuse clusters beside a scripted interview. That is a form. A crew would interview, research, draft, and critique, then present one review.

The person's existing lead ([ADR 0068](../../../adr/0068-one-lead-for-each-person.md)) is the natural place for "what is about to be missed." Concept 2 defers lead awareness of Focus projects. Steward arrives in Stage 6, admin-only, private to the routine owner. Until then the hub is a dashboard the human must refresh by hand.

## 2. Real-world workflows that are missing or broken

### Brownfield: the seven named projects already exist

DroverHand, Emmaus, MHQ, the Assistants, VaultGate, Hearthcut, and ASGE are not blank captures. They already have chats, files, instructions, maybe a bound knowledge base, maybe a board, maybe a repository. Concept 2's happy path is Capture → Shape this idea → interview → Brief sections → breakdown. There is no **Adopt this project** path.

Today a project already stores `name`, `description`, `instructions`, `bot_ids`, and `knowledge_base_id` ([`backend/drover/projects.py`](../../../../backend/drover/projects.py)). [`ProjectKnowledge.tsx`](../../../../client/src/ProjectKnowledge.tsx) already treats that base as "the base whose pages the bots of a project see first." Neon correctly refused to reuse that pointer as the book. The plan then leaves adoption as an optional admin copy with conflict review, and never specifies the person's job: open DroverHand, ask a bot to draft the Brief from instructions, chats, files, the bound base, and `docs/`, then accept one packet.

Without that path, onboarding seven projects means typing seven Briefs and dozens of milestones. The hub will be used for the next new idea and ignored for the work that already pays.

Existing boards also have to migrate. Stage 1A inherits the desk cutover from Backlog / Ready / In progress / Review / Done ([`client/src/ProjectBoard.tsx`](../../../../client/src/ProjectBoard.tsx), [`docs/architecture/26-project-boards.md`](../../../architecture/26-project-boards.md)). Concept 2 never says how an existing Done card becomes a reached milestone, or how a project with forty cards and no Brief appears on Portfolio the morning after upgrade.

### Code and repository reality versus Readiness and the Book

The owner wants this to hold software and non-software work. Repository evidence is already a first-class board input: bindings, confirmed links, merge opt-in, failed checks that open a follow-up card ([`backend/drover/git/board.py`](../../../../backend/drover/git/board.py)). Concept 2 mentions git only as a way `all_work` can reopen, and as a repository control hidden in Details. `AllowGitHostEvents` stays false by default, including self-hosted ([`backend/drover/catalog/self_hosted.json`](../../../../backend/drover/catalog/self_hosted.json)). Readiness that waits on git will be empty on most installs, and the plan never says what a software milestone should use instead.

The Book is a dedicated `knowledge_bases` row. That is the right store. Principle 5 then claims the plan and the product are documented in one place. For DroverHand itself, the product is documented in `docs/architecture/` and `docs/adr/`. Mirroring the book into a repository is "deferred to a later stage" with no stage number. A developer who edits `docs/` in the repo and a Book in DroverHand now has two homes. Bots that read the Book will brief from the stale copy. Page criteria that pin `confirmed_change_id` will reopen whenever someone edits the Book, and will stay met while the repo moves.

Lazy `product.md` and `runbook.md` make this worse. Neon justified laziness with `MaxKnowledgePagesPerSpace` (hosted 2000; self-hosted unlimited). Empty templates in the UI still promise a Product page. The mockup fills DroverHand's Product and Runbook with finished prose and leaves other projects blank. A book that is empty until someone remembers to write it will lose to the repo.

Non-software projects (Hearthcut, a client engagement with no forge) still need the Book. Software projects need the Book to **point at** repository docs, with a criterion that can witness a path and a revision, or an explicit "this page is the source" pin. Deferring that connection leaves the trap in place.

### Attention and portfolio strategy

Focus (max 3) plus six phases plus Horizon lanes answers "what did I pin this week?" It does not answer:

- What should I say no to?
- Which of the other four projects is starving?
- Where are two focus projects waiting on the same person or the same bot?
- Where are bots spending steps and money?
- Which client date collides with a DroverHand launch?

Horizon, in the plan, surfaces only three provable conflicts: two milestones waiting on the same reviewer, a blocked milestone with a past target, a paused look-again date. Cross-project prerequisite edges are refused at write time. Seven projects that share one operator, one crew, and one calendar cannot show that collision.

The desk already had Quiet from `project_quiet_days`. Concept 2 replaces derived project status with declared phase and declared confidence. A Running project with no update in 12 days (VaultGate in the mockup) looks like a documentation failure. It may be healthy. A Building project with Scout live and a blocked question looks busy. Focus does not show cost, remaining questions, or whether the other projects moved.

All-spaces Focus is Stage 5. The owner's portfolio is the reason for the redesign. Shipping a single-space trial first is reasonable. Shipping Horizon, updates, and all-spaces after recovery, complexity, and a steward is the wrong order for this owner.

### Multi-bot collaboration

DroverHand's identity is a crew. [`DESIGN.md`](../../../../DESIGN.md) puts boldness on the bot tree and the activity timeline. A project already has `bot_ids`. Ordinary chats can delegate ([`backend/drover/worker/tools.py`](../../../../backend/drover/worker/tools.py)). Board runs currently have **no** delegation tools ([`backend/drover/board_runs.py`](../../../../backend/drover/board_runs.py)).

Concept 2's crew section is one sentence: the project's chosen bots, as today, and a project grants no tools. Shaping is "pick one bot in one private chat." Breakdown is the same bot. The mockup offers Scout or Atlas, then shows only the chosen bot. Researcher, architect, implementer, critic, and steward never appear as a working crew.

A shaping chat is an ordinary private project run, so the chosen bot could delegate if it holds those grants. The plan never says that, never shows delegated drafts in the Brief review, and never says how a critic's objection becomes a proposal entry. Until that is designed, "shape with bots" is a single interviewer with a form.

## 3. Concept bloat and architecture traps

The vocabulary a person must learn:

- 3 altitudes
- 6 project sections
- 2 Plan views
- 4 work columns
- 4 criterion kinds
- 6 phases
- Focus, Horizon, Needs you, Assigned to me, Ideas, Closed
- Brief, Product, Decisions, Runbook
- History, revisions, shelves, restore preview
- Proposals with partial accept, taint, and rebase
- Updates and confidence
- Current milestone and launch milestone
- Size, kind, prerequisites, Unplaced
- Steward

That is a product surface, not a personal OS. Several of these can stay as implementation. They should not all be destinations and rituals.

**Cuts that do not weaken recovery or tenancy**

- Horizon as a second home, until Portfolio can already show dated collisions.
- The 14-day change graphic and project marks (already Stage 4; the mockup still treats them as the design).
- Weekly confidence as a required health signal. Keep an optional update. Derive "needs attention" from blockers, open questions, failed checks, and quiet work.
- `manual` as a first-class readiness habit. Prefer item, page, and repository witnesses. Keep manual for the rare check no row can prove.
- Per-section Brief acceptance as the default. Keep per-section refuse. Default to reviewing the document.
- Steward, marks, and activity buckets from the first usable trial.
- Six visible Book tabs on day one. Brief plus Decisions is enough until Product has a source.

**Neon's compromises that still hurt the product**

1. **`project.propose` only in private threads.** The leak Neon named is real: `tool_calls` and `run_events` inherit `threads.audience_user_id` ([`backend/drover/threads/service.py`](../../../../backend/drover/threads/service.py)). New project chats are created private (`audience_user_id = owner`). Shared chats can still be moved onto a project. Hiding the tool in shared threads is a correct fail-closed rule. It is not a complete product rule. A person who asks for a breakdown in a shared project chat must be told to continue in a private chat, and the shared event stream must never carry the diff. Round 2 should specify that sentence, and should specify that a private shaping chat may still delegate.

2. **`Shape this idea` and `phase` are admin-only.** Project creation is admin-only today ([`projects.py` `require_admin`](../../../../backend/drover/projects.py)). Members already move board cards. Letting members rewrite milestones, criteria, shelves, and restore, while forbidding them to name the phase, inverts authority. In a personal space the owner is the admin, so solo use survives. In a client space a coordinator who lives in the project cannot declare Launching. Round 2 should either let members declare phase on an open project, or keep phase admin-only and stop presenting phase as the project's daily identity.

3. **Lazy Product and Runbook.** Fine as a page-budget tactic. Fatal as the documentation strategy for a software project whose real runbook is already in the repo.

4. **Eight stages before the owner's portfolio exists.** Stage 1A is the entire desk proposal, still unshipped, including a breaking card-stage cutover. Stage 1B is a single-space hub. Recovery is Stage 3. Horizon and updates are Stage 4. All-spaces Focus is Stage 5. Steward is Stage 6. The first trial cannot answer "where is my attention going across everything?"

5. **Hosted deployments keep `AllowProjectBoards` false** ([`backend/drover/catalog/hosted.json`](../../../../backend/drover/catalog/hosted.json)). The hub is a self-hosted surface until that policy changes. Say so in the plan. Do not describe Portfolio as the Projects home for every DroverHand install.

`knowledge.write` remains `defaultAllow: true` and `alwaysAsks: false` ([`backend/drover/catalog/tools.json`](../../../../backend/drover/catalog/tools.json)). Neon's direct-write block on project books is mandatory. `recall.py:LISTED` today keys the project base off `projects.knowledge_base_id`. The dedicated book must be what bots actually see, or shaping will interview against the wrong pages.

## 4. Mockup critique

[`mockup.html`](../mockup.html) is a competent review fixture. It is not a bold operating system, and after Neon it no longer matches concept 2.

**Timid and static**

- Portfolio is three gauge cards, a phase table, and two Needs you rows. The live crew, the activity timeline, and delegated work never appear. Scout is a 28 px glyph.
- Horizon is a dated card grid. The screenshot shows no conflict, no look-again date, and no paused project. The script assigns Now / Next / Later by milestone index (`Math.min(i, 2)`), and drops paused projects entirely.
- Book pages are read-only sample prose. There is no editor, no version, no "this page is behind the repo."
- Files always say no files. Chats are one sample row. The current product's actual contents are missing, so the hub looks empty of the work people already have.
- Complexity counts are not buttons. Concept 2 says every count opens the filtered items.
- The daily return path stops when the answer dialog closes. Focus does not move to the next Needs you row. The portfolio is not restored with updated counts in the same trip.

**Dishonest happy paths**

- Shape this idea never checks `project.propose` or `knowledge.read`. Concept 2 requires that check.
- Needs you labels every blocked item "Answer question", including work that is not a question (`needs()` walks `blocked(q)`).
- Current milestone is always `p.list[0]`. Launch checks use `p.list.at(-1)`. Concept 2 forbids inferring those pointers from position.
- Criteria in the mockup are item refs or a boolean manual flag. There is no `page` criterion and no confirmation step.
- Phase advance records open checks and never asks for the reason concept 2 requires.
- Restore preview omits live-run holdout, later-item keep/shelve, and soft-shelved later milestones.
- Assigned to me is absent, even though Astra restored it and concept 2 lists it.
- Marks and "Changes in 14 days" still dominate the index. Concept 2 defers both to Stage 4.
- DroverHand's Product and Runbook are pre-written. Other projects show "No entries published here yet." The study hides the empty-book problem on the flagship sample.
- Breakdown is two tidy milestones. A real DroverHand recovery plan is not two cards.
- Review-screen shortcuts jump to later states. A person walking the product controls never sees grant failure, stale proposals, boards-off spaces, or a brownfield project.

**Where the wow should be**

The memorable DroverHand screens already exist: a crew tree, and a run as lanes of bots. A personal OS for this product would open Portfolio and show which bots are working on which of the seven projects, which decision is blocking the next milestone, and which project has gone quiet. The mockup spends its boldness on gauges. Astra asked for a third bold place. Boldness spent on dials, while the crew stays invisible, raises the visual bar and leaves the product bar where it was.

Phone shaping still stacks the interview and four proposal cards in one long scroll. Astra asked for a jump to the first unreviewed change. Concept 2 adopted that. The mockup did not.

## 5. Answers to the six questions in `plan.md`

### 1. Bureaucracy versus Jarvis

The metadata that will be abandoned: weekly confidence, manual criteria, page reconfirmation, item sizes, per-section Brief clicks, and phase as a maintained field. Gates, shelves, and restore can survive if they appear only at a real decision. Jarvis inside the safety model is a crew that reads, drafts, critiques, and places one review packet and one next decision in front of the person. Concept 2 currently makes the person the clerk of every sentence.

### 2. Permission and friction traps

Yes, all three named traps break real workflows.

- Admin-only **Shape this idea** is tolerable for creating a shared project. Admin-only **phase** is not, if phase is the Portfolio's organizing fact and members already edit the plan.
- Private-thread-only **`project.propose`** is required for shared chats, because events inherit the thread audience. It becomes a trap unless the UI routes the person into a private project chat and says why. New project chats are already private, which helps, and is unspecified.
- Manual confirmation on **`page` criteria** will fight ordinary Book editing. An unrelated later edit already reopens the check. People will stop pinning pages, or stop editing the Book. Confirm on accept, and reopen only when the pinned change is no longer current **and** the criterion's witness path changed. Or pin a repository revision for software docs.

### 3. Missing strategic jobs

All four named problems are unsolved. Ranked for this owner:

1. **Onboarding existing projects and repos.** Without Adopt, the seven named projects never enter the hub.
2. **Connecting code reality to readiness and the Book.** Without a repository witness and a single documentation home, software readiness is theater.
3. **Attention overload.** Focus plus phases does not show starvation, collision, or bot spend.
4. **Cross-project dependencies.** Refusing cross-project edges is safe for the schema and silent about the real coupling: one person, one crew, shared dates.

### 4. Concept bloat

Yes, the named set is too many concepts for daily use. Keep altitudes as questions, not as extra chrome. Keep Plan as one place with Outline and Board. Keep Book as Brief plus Decisions first. Keep History as the recovery place. Merge Horizon into Portfolio until collisions need a second view. Make confidence optional. Make phase a declared label with derived evidence beside it, and stop gating the morning scan on a maintained phase. Cut marks, 14-day graphics, and steward from the first trial. Keep proposals, revisions, and shelves; hide them until a change or a failure needs them.

### 5. Mockup versus ambition

The mockup plays safe. It is a polished tracker with sample prose, scripted bot lines, and review shortcuts. It does not show adopting DroverHand, a crew shaping a Brief, repository evidence on a criterion, a starving unfocused project, a collision across Emmaus and MHQ, or a Book that knows about `docs/`. After concept 2 it is also stale: Assigned to me, explicit current and launch milestones, page confirmation, Horizon conflicts, grant checks, and the daily return path are missing or contradicted.

### 6. Hardest failure mode

**The hub becomes a second source of truth that nobody feeds.** Existing projects stay in chats, boards, and repos. The Book drifts from `docs/`. Criteria, phase, and confidence go stale. Readiness then reports a comforting fraction that does not match the work. People return to Projects as a chat folder. The redesign fails in daily use even if every RLS test is green.

A close second is delivery: Stage 1A plus 1B consume the budget, and the seven-project portfolio never ships.

## Numbered changes for Round 2

### Cut

1. **Cut Horizon as a required second home** until Portfolio can show dated collisions. Keep Now / Next / Later as a Portfolio mode if the mockup needs a place to put dates.
2. **Cut weekly confidence as a health requirement.** Keep an optional update. Drive attention from blockers, open questions, failed checks, live runs, and quiet work.
3. **Cut `manual` criteria as the default readiness style.** Keep the kind for checks no row can witness. Prefer item, page, and repository evidence.
4. **Cut per-section Brief acceptance as the default review.** Keep per-section refuse and edit. Default to one document review.
5. **Cut project marks, 14-day change graphics, and Steward from the first usable trial.** They are Stage 4–6 decoration and automation on top of an unproven return path.
6. **Cut six Book destinations from day one.** Ship Brief and Decisions. Add Product and Runbook when they have a source: a person, an accepted proposal, or a repository path.

### Radically strengthen

7. **Add Adopt this project.** From an existing project, a bot drafts a Brief and a first milestone from description, instructions, chats the principal can read, files, the bound knowledge base, existing cards, and repository docs when a binding exists. The person accepts one packet. No blank-Brief ritual.
8. **Make the Book honest for software.** A bound repository can supply Product and Runbook by path. A page criterion can witness a repo path and revision, or an explicit Book pin. Show drift when the repo moves. Give book-to-repo mirroring a stage number, or drop Principle 5's "one place" claim for software projects.
9. **Put repository facts on Overview and readiness** when a binding exists: open pull requests, failed checks, unconfirmed links. Keep the desk rule that a person confirms a link before a card moves. Keep `AllowGitHostEvents` as a separate opt-in, and say what readiness does when it is off.
10. **Show the crew.** Portfolio and Overview name the bots working now. Shaping is a private chat that may delegate to researcher, architect, and critic. The Brief review shows who drafted which section. Board runs can stay single-bot until delegation on board attempts is designed; shaping must not.
11. **Make Jarvis a packet and a next decision.** One Needs you row per proposal. Accept remaining after review. Bots propose criteria witnesses from completed items, confirmed pages, and confirmed repo facts. People still publish.
12. **Give Portfolio a strategy job.** Beside Focus, show starving projects (open work, no movement, not in Focus), collisions (same reviewer, same bot, overlapping targets), and bot spend the principal is allowed to see. Keep "never infer effort from dates." Do show facts the rows already prove.
13. **Specify shared-chat refusal.** If `project.propose` is hidden, the bot says to continue in a private project chat. Shared events never carry the diff.
14. **Revisit phase authority.** Either members may declare phase on an open project, or phase leaves the daily Portfolio identity and derived evidence leads.
15. **Soften page confirmation.** Reconfirm when the pinned page's witnessed content changed, not on every unrelated edit. Record who confirmed and when.

### Re-sequence

16. **Keep Stage 0 ADRs and Stage 1A desk cutover.** Do not mix the breaking stage enum with hub tables.
17. **Make Stage 1B a brownfield trial, not only a greenfield idea.** Adopt one existing project, draft one Brief packet, attach one milestone with witnessed criteria, answer one question, and return. Measure that path on DroverHand-shaped sample data, including existing chats and a bound repo or an explicit no-repo state.
18. **Move a single-space Portfolio with Focus, starvation, and Assigned to me ahead of complexity chrome, marks, and Steward.** The owner's week is seven projects. A thin hub that cannot scan them is the wrong first trial.
19. **Bring repository witnesses into the same stage as readiness**, or readiness will ship as manual checks and stay that way.
20. **Keep recovery before Steward.** Shelves and restore are part of the owner's ask. A weekly bot nag is not.
21. **Update the mockup to concept 3, not concept 1.** Remove deferred marks and 14-day graphics. Add Assigned to me, Adopt, a crew shaping pass, a repo-backed criterion, a starving project, a collision, empty and drifted Book states, grant failure, and the daily return path as specified. Stop using review shortcuts as the proof.

### Keep

22. Keep dedicated 1:1 project books, `current_change_id`, the direct-write block, snapshotted revisions, entry-scoped proposal revalidation, `user_project_focus` as user-owned opaque pairs, boards-off behavior, and zero new `sys` functions. Those Neon fixes stay.

## Verification and limits

**Verified**

- Read [`plan.md`](../plan.md) concept 2, [`mockup.html`](../mockup.html) source and interaction script, [`r1-astra-design.md`](r1-astra-design.md), [`r1-neon-architecture.md`](r1-neon-architecture.md), [`AGENTS.md`](../../../../AGENTS.md), [`DESIGN.md`](../../../../DESIGN.md), [`docs/architecture/26-project-boards.md`](../../../architecture/26-project-boards.md), [`docs/proposals/project-desk/plan.md`](../../project-desk/plan.md), ADR 0016, 0068, 0073, 0074.
- Inspected Round 1 screenshots under [`reviews/screens/r1/`](screens/r1/), including Portfolio at 1440 and 360, Overview, Shaping, Outline, Board, Breakdown, History, Horizon, Decision, Revision, and the work-item sheet.
- Spot-checked [`backend/drover/projects.py`](../../../../backend/drover/projects.py), [`boards.py`](../../../../backend/drover/boards.py), [`board_runs.py`](../../../../backend/drover/board_runs.py), [`git/board.py`](../../../../backend/drover/git/board.py), [`knowledge/bases.py`](../../../../backend/drover/knowledge/bases.py), [`knowledge/recall.py`](../../../../backend/drover/knowledge/recall.py), [`knowledge/tools.py`](../../../../backend/drover/knowledge/tools.py), [`worker/tools.py`](../../../../backend/drover/worker/tools.py), [`threads/service.py`](../../../../backend/drover/threads/service.py), [`catalog/tools.json`](../../../../backend/drover/catalog/tools.json), [`catalog/hosted.json`](../../../../backend/drover/catalog/hosted.json), [`catalog/self_hosted.json`](../../../../backend/drover/catalog/self_hosted.json), [`client/src/App.tsx`](../../../../client/src/App.tsx), [`ProjectView.tsx`](../../../../client/src/ProjectView.tsx), [`ProjectBoard.tsx`](../../../../client/src/ProjectBoard.tsx), [`ProjectKnowledge.tsx`](../../../../client/src/ProjectKnowledge.tsx).

**Not verified**

- Did not open `mockup.html` in a browser or re-run Astra's Chromium pass. Interaction claims come from the script and the saved screenshots.
- Did not run backend or client tests, the isolation suite, or a live server.
- Did not read every schedule, awareness, or skill-proposal module beyond the citations above.
- Did not inspect a native device, screen reader, or real bot shaping run.
- Did not edit `plan.md`, `mockup.html`, or product code.
