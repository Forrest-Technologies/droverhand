# Projects hub · Round 3 devil's advocate

**Verdict: Accept with tiny polish.**

Concept 8 and the Round 3 mockup close the Round 2 holes that would have shipped a GitHub-App fantasy, a capture that jumped into Shaping, a six-project demo week, and a mockup that still treated omission as refusal. The owner's named week is now visible: DroverHand, Emmaus, MHQ, The Assistants, VaultGate, Hearthcut, and ASGE sit in one Portfolio with a live crew, three Focus commitments, leftover decisions, and honest repository states. Neon folded the last schema and lock-order hazards into the plan. The remaining items are surgical. They do not reopen the concept.

This review does not edit `plan.md`, `mockup.html`, or product code.

## What Round 3 actually fixed

Round 2 asked for three product repairs and a mockup that could survive a noisy week. Concept 8 and [the study](../mockup.html) deliver them.

The self-hosted cliff is gone from the contract. Repository identity lives on `projects`. `board_sources` stays App / managed-GitLab only. Preflight names App events, PAT sandbox git, paired-computer reads, and project files. VaultGate Overview says **Live repository events need a GitHub App**, then **Code readable via sandbox git (PAT)** and **Docs readable on Work Mac** ([events off](screens/r3/events-off-1440-light.png)). Preflight discloses full PAT scope and the local-read hold ([preflight](screens/r3/preflight-1440-dark.png)). DroverHand keeps the App path, including live pull requests and a failed timing check ([Overview](screens/r3/overview-1440-dark.png)).

The morning loop is now a loop. **Add capture** ends on **Save privately** ([capture](screens/r3/capture-360-dark.png)). Ideas offer **File as work** ([file](screens/r3/file-as-work-360-dark.png)). Portfolio offers **Add work**, including Blocked with a reason ([add work](screens/r3/add-work-360-light.png)). Shape starts only when asked.

Portfolio survives ten open projects. [Desktop](screens/r3/portfolio-1440-dark.png) opens on Crew in flight, Needs you, and three Focus cards with segmented bars. Attention, Assigned to me, and Ideas cap with **Show N more**. All projects stays a lookup index. [Phone](screens/r3/portfolio-360-dark.png) puts Needs you first, keeps crew tasks visible, and jumps to [Projects](screens/r3/projects-360-dark.png) / [Ideas](screens/r3/ideas-360-light.png). Focused rows sit in **Focused (3)**. At 3/3, pinning opens a replacement chooser that still lists an [unreachable Client work slot](screens/r3/offline-slot-360-light.png).

Packet review now matches the plan. Brief, Adoption, and Breakdown say uncheck to defer and Refuse to dismiss ([Brief](screens/r3/brief-360-light.png), [Adoption](screens/r3/adoption-1440-dark.png), [partial packet](screens/r3/partial-packet-1440-light.png)). Horizon places Private pilot as **Earlier open** and keeps VaultGate in **No milestones yet** ([Horizon](screens/r3/horizon-1440-light.png)). Restore names Finch first ([restore](screens/r3/restore-1440-dark.png)). Keep criterion confirmed defaults on for a currently confirmed page ([keep confirmed](screens/r3/keep-confirmed-360-dark.png)).

## Round 2 checklist audit

| # | Round 2 ask | Landed? | Evidence |
| --- | --- | --- | --- |
| 1 | Demote Horizon to a Stage 3 date view; place earlier-open milestones and projects with none | Yes | Plan Stage 3; Horizon screenshot; mockup `Earlier open` and `No milestones yet` |
| 2 | Demote `repo` criteria out of the Stage 1B default | Yes | Plan: Stage 1B ships `item`, `all_work`, `page`; `pr_merged` only with App events on |
| 3 | Stop reopening `page` criteria on every Book write | Yes | `keepCriteriaConfirmedIds`; default-on only when currently confirmed |
| 4 | Stop auto-starting Shape after capture | Yes | `saveIdea` stores a private capture and returns to Portfolio |
| 5 | Stop giving nine Portfolio regions equal weight | Yes | First viewport is Crew, Needs you, Focus; later regions cap |
| 6 | Write the self-hosted repository contract | Yes | Identity vs event binding; PAT and local reads; App-only live witnesses |
| 7 | Rewrite preflight to real read paths | Yes in plan; scripted in mockup | Plan names ADR 0033, `sandbox.run`, local connector gates; mockup shows VaultGate PAT + Work Mac |
| 8 | Five-second capture, file, and add work | Yes | Capture / File as work / Add work screenshots and handlers |
| 9 | Week-two Adopt continuity | Yes in plan; partial in mockup | Leftover questions and pending packets land on Needs you; the study does not freeze a next-morning Adopt state |
| 10 | Portfolio density and a 10–12 project sample | Yes | Ten open projects, 3/3 Focus, capped regions |
| 11 | Stage 1B single-space, with collisions or an explicit deferral | Yes | Plan says single-space; thin within-space collisions are in Stage 1B |
| 12 | Soften Focus gauges | Yes | Horizontal segmented bars; crew strip carries the live light |
| 13 | Unchecked = deferred, explicit Refuse = dismissed | Yes | Packet copy, counts, and `acceptPacket` mark only checked ready entries accepted |
| 14 | 3/3 replacement chooser, including unreachable slot | Yes | `focusSheet`; offline-slot screenshot; Starving Focus at 3/3 opens the same sheet |
| 15 | 360 px Projects / Ideas jump and Focused (N) | Yes | Phone header and projects screenshot |
| 16 | Preflight shows real sources, omissions, name preservation | Mostly | VaultGate reduced plan is honest; lead switch still scripts Researcher vs Scout; typed Shape name survives `grantCheck` |
| 17 | Events-off Adopt and Overview | Yes | VaultGate path; Overview invents no PRs or failed checks |
| 18 | Horizon lanes, earlier open, no-milestone footer | Yes | Horizon script rotates around `current_milestone` and tags earlier items |
| 19 | Split capture from Shape; File; Add work | Yes | Handlers and screenshots |
| 20 | Noisy week, Crew as visual center, recapture Round 3 screens | Yes | 27 screenshots under `screens/r3/` |
| 21 | `board_sources` still rejects token accounts | Yes | Re-read [`git/board.py`](../../../../backend/drover/git/board.py): bind/load still require `token_secret_id IS NULL AND NOT token_is_personal` |
| 22 | PAT `git_access` stays write-to-what-the-token-allows | Yes | [`git/service.py`](../../../../backend/drover/git/service.py) `_personal_access_problem`; plan discloses full scope |
| 23 | `sandbox.run` / local read grant and hold behavior | Yes | `local.read_file` and `local.list_files` have `holdsForAPerson: true`; plan now names availability, review, pairing, and online checks |
| 24 | `project_doc_links` without a required `board_sources` FK; `Forge.stat_paths` App-only | Yes in plan | Current [`forge.py`](../../../../backend/drover/git/forge.py) still has only `resolve`, `poll`, `verify`; Stage 2 adds `stat_paths` |
| 25 | Stage 1B `pr_merged` when events are off: no fake checks | Yes | [`self_hosted.json`](../../../../backend/drover/catalog/self_hosted.json) `AllowGitHostEvents` is `false`; VaultGate Overview stays quiet |
| 26 | Horizon can return earlier-open milestones and projects with no current milestone | Yes | Plan query sketch; mockup places both |
| 27 | No new `sys` function for identity, preflight, or portfolio | Yes | Plan keeps `/api/me` and [`SystemFunctions.manifest`](../../../../backend/drover/schema/SystemFunctions.manifest) untouched |
| 28 | Keep Books, private proposals, snapshotted revisions, restore digest, user focus, boards-off 404, tri-state boards, zero new `sys` | Yes | Present in concept 8 |

Nothing on that list slipped back to the Round 2 failure. The remaining gaps are corners, listed below.

## Where `plan.md` and `mockup.html` still diverge or cut corners

These are real. None of them is a reason to reject the concept.

1. **The mockup is the finished product. Stage 1B is one space.** The study opens on All spaces, Horizon, Restore, complexity, and DroverHand's Stage 2 App facts (`Forge.stat_paths`, named failed check). Concept 8 is honest that Stage 1B is single-space and that restore, complexity, and repo doc links wait for Stage 2. A person who treats the mockup as the Stage 1B promise will expect Emmaus beside DroverHand on day one. The plan already says otherwise. Implementation screens should follow the stage, and the owner should confirm that wait.

2. **Stage 1A still says "desk foundation" and `work_captures`.** The desk proposal still keys filed captures to `board_cards`. Concept 8's data model correctly replaces that FK with opaque filed columns. Stage 1A should name the hub capture schema so the first migration does not ship the desk FK and then rediscover Neon's `23503` / resurrection bugs.

3. **Isolation tests should prove filed captures stay filed.** The plan's delete tests mention `shaped_project_id`. After the opaque-column fix, `DELETE FROM projects` must leave `filed_at` and the opaque destination ids intact.

4. **`reopen-entries` is in the plan and missing from the study.** After an accidental Refuse, the mockup tells the person to defer or refuse the dependent change. The plan already specifies `POST /proposals/{id}/reopen-entries`. The product needs that recovery. The study can stay as-is if Stage 1B implements it.

5. **Capture from a readable chat is specified and unshown.** Plan Path B allows a five-second save from Portfolio, phone, or any readable chat. The mockup captures from Portfolio. That is a study limit, and Stage 1B still has to put the action on chat.

6. **Preflight remains a two-lead skit.** Researcher lacks `project.propose`; Scout is allowed. The VaultGate sheet now names PAT scope, local holds, and the App omission. It does not show an offline computer, a missing sandbox, or Member B being unable to see Member A's PAT. Those belong in server tests.

7. **DroverHand Overview is the App-and-Stage-2 morning.** That is correct for a bound App project after Stage 2. Stage 1B DroverHand, even with events on, can show `pr_merged` and must not invent named check failures before `check_name` exists.

8. **Packet review is still a checklist with a document's words.** Brief and Adoption read more clearly than Round 2. They still use per-section checkboxes, Edit, and Refuse. That is the review mechanism. It is acceptable if Accept stays the one primary action and counts appear only when something is deferred or conflicted, which the study now does.

9. **VaultGate's All projects row stays quiet about Adopt.** The Running project shows a queued audit. Overview still offers **Adopt with crew**. Fine for lookup; the unadopted state should remain obvious on Overview, which it is.

## The owner's bar

The owner asked for a rich, robust, bold, beautiful personal operating system where a human and a crew of bots collaborate without losing work, across DroverHand, Emmaus, MHQ, The Assistants, VaultGate, Hearthcut, and ASGE.

**Rich.** The three altitudes now do different jobs. Portfolio answers what is live, what needs a call, and what is starving. Project answers purpose, readiness, docs, and recovery. Work keeps the desk columns. Adopt brings messy existing projects in. Shape starts from a private jot. That is the hub the current name list in [`App.tsx`](../../../../client/src/App.tsx) (`Row title={p.name}`) does not provide.

**Robust.** Tenancy stays space-owned plus a user-owned focus table. Private proposals stay private. PATs stay off `board_sources`. Restore holds out a live run. Partial space failure keeps loaded work and withholds an all-clear. Week-two page edits no longer reopen a confirmed criterion unless the person asks. Those are the rules that keep work from disappearing.

**Bold and beautiful.** [DESIGN.md](../../../../DESIGN.md) spends boldness on live crew and activity. [The annotated Portfolio](screens/r3/key-1440-dark.png) does that: Scout's visor, Atlas lit, violet handoff, Finch on the replay log, spend kept honest beside unmetered Emmaus and VaultGate. Readiness stays a quiet fraction. The screen looks like DroverHand. It does not look like a second product.

**Collaborate without losing work.** Captures stay private until filed or shaped. Unchecked packet entries stay pending. Shelves and revisions keep aborted directions. Finch keeps running through restore. A leftover Adoption question can land on Needs you the next morning. Lead awareness of starving Focus projects still waits for Stage 4; until then Portfolio rows are the query engine, which is acceptable if the first viewport stays scannable.

**Can it be built cleanly inside DroverHand?** Yes, on the current server, with the Stage 0 ADRs and the staged work. I re-checked the facts that would make the plan a lie:

- `board_sources` still rejects personal tokens.
- PAT accounts still cannot be narrowed per bot.
- Local file reads still hold for a person.
- `Forge` still cannot stat paths.
- `delegation.begin()` still inserts child threads with no `project_id`; the plan's propagation is required work.
- `knowledge/pages.py` `editing()` still locks `knowledge_bases` first; the plan's `projects` then `knowledge_bases` order is required work.
- `AllowGitHostEvents` and `AllowProjectBoards` still start `false` on self-hosted.
- Usage already separates `PLAN_KINDS` from metered spend.

Neon already caught the hazards that would have failed in PostgreSQL: cross-space capture FKs, Book lock inversion, missing `ON DELETE` clauses, and Preflight privacy. Those fixes are in concept 8.

The remaining build risk is Stage 1B size. It now correctly includes the core proposal-accept engine, PAT/local Adopt, Book saves, Focus, Crew, spend, and within-space collisions. That is a large first strategic slice. It is still the right slice if Stage 1A lands the work layer first and Stage 2 keeps Forge, restore, and complexity.

Week-two clerk work is smaller than Round 2, and still present. A person still confirms pages, keeps a current milestone, and reviews packets. Adopt can seed criteria. Keep confirmed is one default-on checkbox. Capture is one save. That is a planning OS a solo developer can live in. It is not a hub that maintains itself.

## Last surgical polish

Do these in `plan.md` before Stage 0 ADR PRs. Leave `mockup.html` unless a later design pass is already open.

1. **Stage 1A capture schema.** State that Stage 1A creates `work_captures` with the hub opaque filed columns (`filed_at`, `filed_request_id`, `filed_space_id`, `filed_project_id`, `filed_number`) and no `board_cards` FK.
2. **Delete tests.** Add that `DELETE FROM projects` leaves filed capture receipts intact and does not return those captures to the private inbox.
3. **Stage 1B Overview copy.** Repeat that named `check_passing` facts wait for Stage 2 `check_name`, even on App-bound projects.
4. **Chat capture.** Keep the Path B sentence, and add it to the Stage 1B client test list beside Portfolio and phone capture.

Optional mockup polish, not a gate: show Reopen on a refused prerequisite, and caption the study as the Stage 3 end state.

## Decisions the owner should confirm

1. **Stage 1B is one space.** The mockup's All-spaces week, with Emmaus and Hearthcut beside DroverHand, ships in Stage 3. Stage 1B is the honest single-space trial, including PAT and local Adopt.
2. **Live repository events stay App / managed GitLab.** PAT and paired-computer projects get real reads, Adopt, and Book docs. They do not get live pull requests, named checks, or Stage 4 PR mirroring.
3. **Restore, complexity, and witnessed repo doc links wait for Stage 2.** Stage 1B still records snapshotted revisions. The Finch-first restore preview is the recovery UI, one stage later.
4. **The visual ADR stays narrow.** Crew in flight extends the existing activity language. Readiness uses static segmented bars with the fraction in words. Desktop All projects keeps focused rows, with no second pin control.

Hosted deployments stay boards-off until policy changes. That is already in the plan; confirm it if the hosted service is in the first audience.

## Verification and limits

**Verified**

- Read [`plan.md`](../plan.md) concept 8, [`mockup.html`](../mockup.html) source and interaction script, [`r2-grok-devils-advocate.md`](r2-grok-devils-advocate.md), [`r3-astra-design.md`](r3-astra-design.md), [`r3-neon-architecture.md`](r3-neon-architecture.md), [`DESIGN.md`](../../../../DESIGN.md), [`docs/architecture/26-project-boards.md`](../../../architecture/26-project-boards.md), and the desk [`work_captures` FK](../../project-desk/plan.md).
- Inspected all 27 Round 3 screenshots under [`reviews/screens/r3/`](screens/r3/), including the fourteen named in the brief.
- Spot-checked [`backend/drover/git/board.py`](../../../../backend/drover/git/board.py), [`git/service.py`](../../../../backend/drover/git/service.py), [`git/command.py`](../../../../backend/drover/git/command.py), [`git/forge.py`](../../../../backend/drover/git/forge.py), [`knowledge/pages.py`](../../../../backend/drover/knowledge/pages.py), [`knowledge/routes.py`](../../../../backend/drover/knowledge/routes.py), [`worker/delegation.py`](../../../../backend/drover/worker/delegation.py), [`runs/usage.py`](../../../../backend/drover/runs/usage.py), [`catalog/self_hosted.json`](../../../../backend/drover/catalog/self_hosted.json), [`catalog/tools.json`](../../../../backend/drover/catalog/tools.json), [`schema/SystemFunctions.manifest`](../../../../backend/drover/schema/SystemFunctions.manifest), and [`client/src/App.tsx`](../../../../client/src/App.tsx).

**Not verified**

- Did not open `mockup.html` in a browser or re-run Astra's Chromium pass. Interaction claims come from the script and the saved screenshots.
- Did not run backend or client tests, the isolation suite, or a live server.
- Did not execute a PAT clone, a local-connector read, a GitHub App poll, or a concurrent Book save against `accept`.
- Did not inspect a native device, screen reader, or real bot Adopt/Shape run.
- Did not time the five-second capture, file, or add-work paths with a person.
- Did not re-audit every Round 3 Neon schema claim in PostgreSQL; those were treated as inputs except where this review re-read the cited git, knowledge, delegation, grant, and policy code.
- Did not edit `plan.md`, `mockup.html`, or product code.
