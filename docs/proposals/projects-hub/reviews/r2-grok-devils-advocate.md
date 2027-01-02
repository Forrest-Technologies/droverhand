# Projects hub · Round 2 devil's advocate

**Verdict: Accept with changes that must land in Round 3.**

Concept 5 is the first revision that looks like the owner's week. Brownfield **Adopt with crew**, **Live Crew & 7-day principal spend**, **Starving**, single-packet review, dedicated Books, and honest software-doc intent all belong. Neon killed real implementation lies (`project_id` on delegated threads, fake grant names, missing indexes, `/api/me` vs `sys`). Astra made the return trip and the crew strip readable.

Round 2 still leaves three holes that will ship if Round 3 only polishes copy:

1. The software-project story is written for a GitHub App with `AllowGitHostEvents` on. Most self-hosters will have a PAT, a local clone, or neither. Concept 5 notes the cliff and then keeps walking toward it.
2. After a project is adopted, daily use is still a dashboard the person refreshes. Capture is not a five-second jot. There is no fast "file this onto DroverHand." Asking the crew what is risky waits for Stage 4.
3. The mockup is a strong study of a polite six-project week. It still contradicts concept 5 on Adoption semantics, 3/3 Focus replacement, phone jump, and repository reality, and it has not been asked to survive 10–12 noisy projects.

Keep the tenancy rules, private proposals, snapshotted revisions, and zero new `sys` functions. Fix the self-hosted repository path, the morning loop, and the mockup before calling this the final proposal.

This review does not edit `plan.md`, `mockup.html`, or product code.

## What Round 2 actually fixed

Round 1's worst product failures are gone from the plan. Existing projects can be adopted. The crew is visible. Weekly confidence is optional. Marks and sparklines are gone. Phase is member-editable. Portfolio has a strategy job. Neon then made the live-crew and spend queries honest by anchoring them on `root_run_id`.

The Round 2 Portfolio screenshots show that work. [Dark desktop](screens/r2/portfolio-1440-dark.png) opens on two Focus cards, Scout handing a permissions check to Atlas, Finch verifying the replay log, and a Needs you queue with real verbs. VaultGate can sit in Running with no nag. Metered spend is separated from subscription projects. That is DroverHand, not a generic tracker.

The remaining problem is that concept 5 kept adding contract machinery to protect those wins, while the mockup and the self-hosted git path did not catch up.

## 1. Complexity creep: the week-two clerk came back as a contract clerk

Round 1 killed weekly confidence, per-section Brief acceptance as the default, marks, and sparklines. Concept 5 did not replace those with a new weekly form. It replaced them with a denser machine:

| Piece | Who feels it | What happens if it is skipped or misunderstood |
| --- | --- | --- |
| `project_snoozes` | Anyone staring at Starving | Fine if hidden until Starving exists. A third attention verb beside Focus and Pause is still a choice. |
| `previewDigest` | Anyone restoring | Invisible if the UI is honest. Required. Not a daily ritual. |
| `reconfirmCriteriaIds` | Anyone accepting a Book packet that also pins a page | The accept sheet now has a second confirmation dialect. |
| `project_doc_links` | Software projects | Necessary for honest docs. Currently keyed to `board_sources`, so PAT installs cannot create one. |
| `Forge.stat_paths` | Operators with App events | Real adapter work. Useless on the default self-hosted path. |
| `dependsOnEntryIds` | Anyone partial-accepting a packet | Invisible if the UI refuses to publish an orphan. The mockup still uses a one-off Adoption check. |
| `preflight` | Anyone adopting or shaping | Good, if it names real grants and real sources. The mockup still scripts Scout vs Researcher. |
| Horizon | Anyone with dates | A second home. Portfolio already shows collisions in the sample. |
| Six project sections | Everyone | Acceptable as places, not as six jobs that must be fed. |
| Five criterion kinds, plus three `repo` witness kinds | Anyone keeping readiness green | This is the new checklist. |

The implementation pieces (`previewDigest`, lock order, symbolic `dependsOnEntryIds`, server-derived `contributors`) should stay. They protect recovery and publication. They are not the daily product.

The daily product still asks a person to keep readiness alive:

- Pin a current milestone and write criteria, or Focus dials say **No criteria yet**.
- Confirm `page` criteria at `confirmed_change_id`. Any later Book edit reopens the check: concept 5 still says **Updated since confirmed** whenever `knowledge_pages.current_change_id <> confirmed_change_id`. Round 1 asked to reopen only when the witnessed content changed. Concept 5 did not.
- Keep `repo` criteria pointed at `board_sources` facts that most installs will not have.
- Choose Focus, and when Starving appears, choose Focus, Pause, or Snooze 7d.
- Review packets with selected / deferred / conflicted counts, dependency repair, taint, and optional criterion reconfirm.
- Optionally size work, or the complexity bar stays quiet.

A solo developer will set phase once, accept the first Adoption packet, and then live in Needs you and the crew strip. Criteria, page reconfirm, Horizon, and snooze clocks will rot. Readiness will then show a comforting fraction that nobody trusts. That is the same failure mode as Round 1, with better schema.

**What still feels heavy for a real small crew**

- Five criterion kinds on day one. Stage 1B can ship `item`, `all_work`, and `page`. Keep `manual` as a rare fallback. Keep `repo` only when a real witness path exists, and say so.
- Page reconfirm on every Book edit. Confirm on packet accept. Reopen when the pinned page's witnessed content changed, not when an unrelated heading moved.
- Horizon as a sibling of Portfolio in Stage 3, while Portfolio already carries collision rows. Horizon earns a place only if it shows dates Portfolio cannot.
- Packet accept as a protocol surface. The person should see a document and one Accept. Counts, dependencies, and taint belong in the sheet when they fire, not as vocabulary.
- Six Book destinations in the study. The mockup already has Brief / Decisions / Docs. Keep that. Do not add Product and Runbook tabs.

Jarvis, inside DroverHand's safety model, is still: the crew reads, drafts one packet, and puts the next decision on Needs you. Concept 5 is closer. It is not yet a morning tool you can ignore for a week without the hub lying.

## 2. The PAT / local-repo / no-GitHub-App cliff

Neon is right, and the code is stricter than the plan's footnote.

**What the server actually allows**

- [`docs/architecture/26-project-boards.md`](../../../architecture/26-project-boards.md) and [`git/board.py`](../../../../backend/drover/git/board.py) bind `board_sources` only to shared App installations or an operator-installed public GitLab project. Token accounts are excluded: `token_secret_id IS NULL AND NOT token_is_personal`.
- [`AllowGitHostEvents`](../../../../backend/drover/catalog/self_hosted.json) starts `false` on self-hosted, same as hosted. With it off, forge adapters are not initialized and repository polling does not run ([`git/board.py` routes](../../../../backend/drover/git/board.py), [`app.py`](../../../../backend/drover/app.py)).
- [`Forge`](../../../../backend/drover/git/forge.py) still has only `resolve`, `poll`, and `verify`. No path stats, no blob SHAs, no check names.
- PATs are a first-class sandbox path, not a board path. [`20-git-hosts.md`](../../../architecture/20-git-hosts.md) and [ADR 0032](../../../adr/0032-git-accounts-may-use-a-personal-access-token.md): a token account needs no operator App; a bot given that token gets write to everything the token allows; [`git/command.py`](../../../../backend/drover/git/command.py) injects the credential into one sandbox command. A server with no GitHub App still offers the Git screen.
- Local work already has another path the plan never names: paired computers and `local.read_file` / `local.list_files` / `local.run` ([`tools.json`](../../../../backend/drover/catalog/tools.json), [`23-local-connector.md`](../../../architecture/23-local-connector.md)). Those tools are risky, granted to no new bot, and hold for the person.

**What concept 5 then specifies**

- `repo` criteria FK to `board_sources`.
- `project_doc_links` FK to `board_sources`.
- Drift polling rides `Feeds.poll()` plus `Forge.stat_paths`.
- Stage 1B readiness includes `pr_merged`.
- Stage 4 PR mirroring is GitHub App write.
- Preflight repository access is `git_access` covering the project's **bound `board_sources`**, or bound `board_sources` metadata when `AllowGitHostEvents` is on.
- When events or reads are off, the UI says **"Diff unavailable (repository reads off)"**.

That last sentence is the cliff in one line. Event tracking and repository reads are different capabilities. A PAT user can have repository reads in the sandbox and still have no `board_sources` row. A local-clone user can have `local.read_file` and no remote at all. Concept 5 treats both as "repository reads off."

**What actually works today for a typical self-hoster**

| Job | GitHub App + events on | PAT, no App | Local clone, paired computer | No git |
| --- | --- | --- | --- | --- |
| Adopt from chats, files, cards, instructions, Book | Yes | Yes | Yes | Yes |
| Crew reads `docs/` during Adopt | If App `git_access` + sandbox | If PAT `git_access` + sandbox | If `local.read_file` and the person approves | Project files only |
| Link a canonical repo path with SHA drift | After Stage 2 Forge work | **No.** Cannot create `board_sources`, so cannot create `project_doc_links` | **No.** | Book / files |
| `pr_merged` / live PR facts on Overview | Yes, after bind + confirm | **No** | **No** | **No** |
| Named `check_passing` | After Stage 2 `check_name` | **No** | **No** | **No** |
| Stage 4 Book-to-repo PR | App write | **No** | **No** | **No** |

Adopt itself can survive. The software story after Adopt cannot. DroverHand, Emmaus, VaultGate, and a client repo on a laptop will enter the hub as chat-and-card projects. Overview repository facts, repo doc links, and `repo` readiness will be empty. The mockup hides this by giving DroverHand two open pull requests, a failed timing check, an unconfirmed PR link, and a drifted `docs/architecture/03-run-lifecycle.md` SHA. VaultGate is the only honest sample: "Event tracking is off. Read access only." Even VaultGate's Adopt sheet lists `docs/access-review.md` as a repository doc the crew can use, with no statement of how that read happens.

Preflight makes the cliff worse. If repository access means "covers bound `board_sources`," a PAT install has nothing to cover. The crew is never told it can clone. The reduced-plan path then omits the one source a software Adopt needs.

**Do not put PATs on `board_sources`.** That table is a space-shared event sink. A personal token is a vault secret, sometimes private to one person ([ADR 0033](../../../adr/0033-a-git-token-is-private-to-its-person-on-a-shared-server.md)). Shared cards and Portfolio facts must not ride a credential another member cannot use, and a token cannot be narrowed per bot. Architecture already excluded token accounts from bindings for that reason.

**Concrete fix that fits this server**

Split **repository identity** from **event binding**.

1. A project may record a readable repository identity: host + owner/name, without a `board_sources` row. That identity is not an event source.
2. Preflight asks what the lead bot can actually read, in this order, and names the omissions:
   - bound `board_sources` metadata, only when `AllowGitHostEvents` is on and the binding is an App or managed public GitLab project;
   - `git_access` + `sandbox.run` + `sandbox_policy <> 'none'`, including token accounts, for a sandbox clone;
   - `local.read_file` / `local.list_files` on a computer the principal has paired, with the hold-for-person cost stated;
   - project files already in the project.
3. Adopt uses those reads. The packet may propose Book pages or file links from what was actually read. It may not invent a confirmed SHA the server did not witness.
4. `project_doc_links` must not FK only to `board_sources`. Store path + witnessed SHA + witness kind (`forge_stat`, `sandbox_read`, `local_read`, `human_confirm`). On App sources, Stage 2 may poll `Forge.stat_paths` inside existing `Feeds.poll()`. On PAT or local sources, refresh is on-demand, outside `TenantScope`, through the same read the crew used. No new background loop.
5. Live event witnesses stay App-only: `pr_merged`, `check_passing`, unconfirmed PR links, follow-up cards, Stage 4 PR sync. The UI says **Live repository events need a GitHub App** (or the managed GitLab project). It never says repository reads are off when a sandbox or local read is available.
6. Readiness on a PAT or local project uses `item`, `all_work`, `page`, and `manual`. A person may pin a path SHA they just confirmed. The hub does not pretend a check failed if it never saw the check.
7. Local-only and no-git projects document in the Book and project files. Do not invent a local Forge.

This keeps zero new `sys` functions, zero new packages, and the existing vault / sandbox / connector boundaries. Neon must verify it in Round 3 against `git/board.py`, `git/service.py`, `git/command.py`, and the local tools. If `project_doc_links` stays FK'd to `board_sources`, the software-doc principle is App-only, and the plan must say that in the first paragraph.

## 3. Daily use after Adopt, and a 7–12 project week

**Morning triage today**

Open Projects. Scan Needs you, glance at the crew, open a decision, return. That loop is specified and, in the sample, it works: answering "Who can resume a handoff?" drops the queue from 6 to 5 and moves DroverHand from 3 of 5 to 4 of 5 ([answered Portfolio](screens/r2/answered-1440-dark.png)). That is the best interaction in the study.

What the loop does not cover:

- **Five-second capture.** Concept 5 says save a sentence privately from Portfolio, phone, or any readable chat. The mockup's **Add idea** saves, then immediately opens Shape preflight ([`mockup.html`](../mockup.html) `saveIdea` → `preflight`). A blocker noticed in a hallway becomes a shaping interview. Capture and Shape must be two actions. **Save privately** is the five-second path. **Shape this idea** is later.
- **Five-second task or blocker on an existing project.** Portfolio has no **Add work** and no **File onto a project** on the Ideas row. The sample Ideas row offers only **Shape this idea**. Desk capture already had File. The hub dropped the fast file.
- **"What is actually risky across my 7 projects today?"** Portfolio can answer this from rows: Needs you, Starving, collisions, live crew, failed checks. Asking the lead is deferred to Stage 4 awareness. Until then the person is the query engine. That is acceptable only if Portfolio stays scannable. It also means Stage 1B must not hide collisions if the owner's question is collision. See question 4.
- **After Adopt.** VaultGate's empty Brief becomes a packet, then a milestone. The plan never says the next morning: the adopted project appears in All projects with a current milestone, Needs you holds the leftover questions, and the crew strip shows any live adopt run. The mockup Adopt path is a one-shot demo, not a week-two state.

**Nine Portfolio regions**

Concept 5 lists Focus, Crew in flight, Needs you, Attention & collisions, Assigned to me, All projects, Ideas & captures, Closed, and Boards off. The sample makes that look calm because the data is polite:

- 6 open projects, 2 Focus slots filled, 3 live runs, 6 Needs you rows, 1 Starving project, 4 collision rows, 5 assignments, 1 idea.
- All projects already starts below the first desktop viewport ([Astra's own Round 2 note](r2-astra-design.md)).
- On [360 px](screens/r2/portfolio-360-dark.png), Needs you is capped at 2, Crew stays visible, and Focus barely starts. Adopt and Ideas are a long scroll away. Concept 5 asked for a jump beside the space picker. The mockup header is still space picker + **Add idea**.

A real week with 10 projects, 3 Focus cards, 8 decisions, 4 Starving rows, 6 collisions, and 12 assignments will turn Portfolio into a wall of boxes. The sample never shows that state. Astra should.

**How to keep the scan**

- First viewport: Needs you, Crew in flight, Focus. Everything else is lookup.
- Attention & collisions appears only with rows, and caps at a few lines with **Show N more**.
- Assigned to me caps the same way. Routine work must not push All projects off the map, and must not vanish.
- All projects stays a lookup index, not a second dashboard of meters and spend.
- Ideas stay one row until opened.
- Phone: jump to Projects / Ideas; collapse Focus spend; do not silently drop focused rows.

The nine names can remain as regions. They cannot remain as nine equal panels.

## 4. Mockup and visual critique

**Where it shines**

- Crew identity. Visors, `ion` live text, and the violet Scout → Atlas trail are the bold moment. [DESIGN.md](../../../../DESIGN.md) puts boldness on Crew and Activity. This strip is the right third use of that language.
- Honest spend. Metered dollars vs "Subscription (unmetered)" is a real decision, not a stat card.
- Quiet Running. VaultGate does not nag.
- Return trip. Inspector, queue shrink, readiness tick, next decision.
- Restore preview. Complete items stay, Finch stays held out, later items are named ([restore](screens/r2/restore-1440-dark.png)).
- Longest chain. First unresolved prerequisite is a question a person can act on ([chain](screens/r2/chain-1440-dark.png)).
- Partial space failure. Client work missing, Retry, counts scoped to loaded spaces ([partial](screens/r2/partial-space-360-dark.png)).
- Front Office restraint. No marks, no sparklines, no invented monograms.

**Where it lags concept 5, and where it is still timid**

1. **Unchecked = refused is still on screen.** Adoption and Brief copy say "Unchecked changes are refused" ([adoption](screens/r2/adoption-1440-dark.png), [Brief 360](screens/r2/brief-360-light.png)). Breakdown says unchecked milestones stay private. Concept 5 requires unchecked = deferred and explicit Refuse = dismissed, everywhere. The accept script still marks non-ready Brief/Adoption entries `refused`. Astra named this. It is still wrong.
2. **3/3 Focus replacement is missing.** The study starts with two Focus projects so pinning succeeds. At 3/3 the sheet says "Remove a project before adding another." Starving **Focus** at 3/3 opens that same sheet. Concept 5 requires a replacement chooser listing all three slots, including a slot from an unreachable space.
3. **Phone jump and Focused (N) are missing.** Concept 5 phone rules are not in the header or the All projects list. Focused rows still appear in the phase groups.
4. **Preflight is a skit.** Researcher lacks `project.propose`; Scout is allowed. Success copy says "Repository read and delegation to Researcher and Critic allowed" with no `git_access`, `sandbox.run`, token, App, or local-computer distinction ([missing grant](screens/r2/missing-grant-360-light.png)).
5. **Repository happy path is the App path.** DroverHand Overview shows PRs, a failed check, an unconfirmed link, and SHA drift. That is Stage 2 plus events on. The default self-hosted morning is VaultGate's quieter repository line, and even that line is unexplained.
6. **Horizon still walks list order.** The script puts `current_milestone` in Now, then assigns remaining milestones by encounter order. Concept 5 wants Next = the single next open milestone by position after Now. The sample current milestone on DroverHand is Reliable handoffs, while Private pilot sits earlier in the list and appears in Next ([Horizon](screens/r2/horizon-1440-light.png)). Concept 5 also never says where an earlier open milestone goes. VaultGate, Running with no milestone, vanishes. The **No milestones yet** footer is specified and absent.
7. **Circular gauges are the most designed objects on Portfolio.** They are still, labeled, and suppressed at zero criteria. They are also a third visual language beside Crew. Spend boldness on live bots, not on readiness rings. Segmented meters in All projects already say the fraction.
8. **Overview is a stack of cards.** Current milestone, crew, repository, decision, Book packet. Readable. Not extraordinary. The live crew on Overview is a small repeat of Portfolio.
9. **Shaping is still a form beside a chat.** One Brief, one Accept, critic line: good. The packet still looks like four mini-forms. Round 3 should make the Brief read as a document with marks in the margin.
10. **Restore is a legal list.** Correct consequences, cramped inspector, historical readiness collapsed. A restore a person can trust needs the held-out live run as the first fact, not the fifth.
11. **Sample density is a demo.** No 10-project week, no 3/3 Focus, no PAT Adopt, no capture-without-shape, no "Add work" from Portfolio.
12. **All projects is a spreadsheet.** Five columns, phase headings, meters. Fine as lookup. It should not compete with Needs you.

**How Astra pushes Round 3 from very good to unmistakable**

- Make Crew in flight the Portfolio hero: larger visors, the live task, a click into the run. Quiet everything else.
- First viewport is decisions + live crew + the three commitments. Attention, assignments, and the index follow.
- Show the ugly week: 10–12 projects, 3/3 Focus, a PAT/events-off software project, a local-docs project, a capture that stays private.
- Fix every concept 5 interaction the study still contradicts: defer vs refuse, replacement chooser, phone jump, Focused (N), real preflight omissions, Horizon lanes and the no-milestone footer.
- Let Adopt and Shape feel like a crew working, then one document. Keep critic lines. Drop form chrome.
- Do not add a new visualization. The extraordinary screen is a live crew across named projects, plus one decision that clears.

## 5. Answers to the five questions in `plan.md`

### 1. Did we kill week-two bureaucracy, or did complexity sneak back in?

The weekly form is dead. The clerk is not. Concept 5 moved the work into criteria, page reconfirm, packet protocol, snooze clocks, Horizon, and Forge witnesses. A person can ignore Horizon and snooze. They cannot ignore readiness if Focus dials and Overview are built on it, and they cannot keep `page` and `repo` criteria honest without returning to confirm.

Keep the safety machinery. Cut the daily dialect. Stage 1B readiness should be work items, all-work, and confirmed pages. Repo witnesses appear only when a real witness path exists. Page reopen follows witnessed content, not every Book write. Packet UI is one document and Accept; defer/refuse/dependency rules fire when needed.

`previewDigest`, `dependsOnEntryIds`, and `reconfirmCriteriaIds` can stay as server rules. They become a Rube Goldberg machine only if the person has to learn their names.

### 2. Where does `mockup.html` still fall short of concept 5?

The study is ahead of Round 1 and behind concept 5. The sharp misses:

- Adoption and Brief still treat omission as refusal.
- 3/3 Focus has no replacement chooser.
- 360 px has no Projects / Ideas jump and no Focused (N) group.
- Preflight does not show real optional omissions, reduced plan, or name preservation as a lived path. Switching Researcher → Scout is scripted.
- Repository UI assumes events, checks, and `stat_paths`.
- Horizon lane assignment and the no-milestone footer do not match concept 5.
- Capture immediately starts Shape.
- Focus starts at 2/3, so the hard case is untested.
- Grant names on the success path are incomplete (`knowledge.read` appears; repository access is a slogan).

Visually it is calm and on-palette. It is not yet bold. The crew strip is the only moment that could not belong to another product. Portfolio still reads as a well-set dashboard. Round 3 should make the live crew larger, the first viewport stricter, and the sample week less polite.

### 3. Does the software-project story work without a GitHub App?

No. Adopt can work from chats, files, cards, and instructions. Repo docs, SHA drift, `pr_merged`, check witnesses, Overview PR facts, and Stage 4 PR sync all sit on `board_sources` or `Forge`. Token accounts cannot bind. `AllowGitHostEvents` starts off. Preflight keys repository access to bound `board_sources`. `project_doc_links` FK to `board_sources`. The plan's fallback copy conflates events with reads.

A PAT self-hoster can still let a granted bot clone in the sandbox. A local self-hoster can still let a granted bot read an offered folder, with a person approving the hold. Concept 5 uses neither path. Until it does,  software projects on the default install are brownfield card projects with a Book, and the mockup's DroverHand Overview is a hosted-App fantasy.

The fix is in section 2: keep App-only event bindings; add a readable repository identity; preflight real read paths; witness doc links by the read that actually happened; keep live checks App-only; say so in the UI.

### 4. Does Stage 1B still deliver an all-day Portfolio?

Stage 1B after Neon is a real trial: single-space Portfolio, account Focus, Live Crew, 7-day spend, Starving, snooze, Needs you, Assigned to me, Adopt, Shape, Book, milestones, `item` / `all_work` / `page` / `pr_merged` / `manual`, questions, phase, revisions.

It is not yet "I want this open all day" for the named portfolio.

- The mockup's own sample spans Studio, Client work, and Personal. Stage 1B is single-space. The owner cannot see Emmaus and DroverHand together until Stage 3.
- Collisions moved to Stage 2. Stage 1B cannot answer "where are two projects waiting on Finch?"
- `pr_merged` is in Stage 1B and empty on default self-hosted installs.
- Repo doc links are Stage 2 and App-keyed.
- Capture/file/add-work is unspecified as a five-second loop.
- Lead awareness is Stage 4.

Stage 1B is compelling if it is honest and complete inside one space: Adopt DroverHand from existing cards and chats, see Scout live, answer one question, watch Needs you shrink, see Starving on The Assistants, and capture an idea without being forced to shape it. It is not compelling if the first screen promises repository readiness and a seven-project all-spaces command home.

Pull a thin within-space collision strip into Stage 1B if the owner's question is collision. Keep all-spaces in Stage 3, and say Stage 1B is one space. Do not put Forge expansion back into Stage 1B. Do put the PAT/sandbox/local read path into Stage 1B Adopt, because Adopt without `docs/` is a weaker brownfield story than the plan claims.

### 5. What is still missing, or still needs cutting, before Round 3?

**Cut or demote**

- Horizon as a required second home, unless Round 3 shows a date job Portfolio cannot do.
- `repo` criteria as a Stage 1B default.
- Page reopen on every Book edit.
- Capture that auto-starts Shape.
- Equal visual weight for all nine Portfolio regions.
- Circular readiness gauges as the Focus hero.

**Sharpen**

- PAT / sandbox / local read path for Adopt and doc links.
- Five-second capture, file onto a project, and add work from Portfolio.
- Portfolio density rules and a 10-project sample.
- Unchecked = deferred in the mockup and the accept script.
- Horizon earlier-open milestones and the no-milestone footer.
- Stage 1B promise: one space, honest repository states, collisions or an explicit deferral.

**Astra must upgrade `mockup.html`** as listed in section 4 and in the numbered changes below.

**Neon must verify** the repository-identity split, preflight reads, `project_doc_links` keys, and that no proposal puts a PAT on `board_sources` or a new `sys` function.

## Numbered changes for Round 3

### Cut or demote

1. **Demote Horizon** to a Stage 3 date view. Portfolio keeps collision rows. If Horizon ships, it must place earlier open milestones and projects with no milestones.
2. **Demote `repo` criteria out of the Stage 1B default.** Ship them only with a working witness path. Default readiness is `item`, `all_work`, and `page`.
3. **Stop reopening `page` criteria on every Book write.** Reconfirm on packet accept. Reopen when the witnessed content changed.
4. **Stop auto-starting Shape after capture.** Save privately first.
5. **Stop giving nine Portfolio regions equal weight.** First viewport is Needs you, Crew, Focus.

### Sharpen the product

6. **Write the self-hosted repository contract** in section 2 into `plan.md`: identity vs event binding; PAT and local reads; App-only live witnesses; honest UI copy; `project_doc_links` not FK-only to `board_sources`.
7. **Rewrite preflight repository checks** to the real read paths: App `board_sources`, `git_access` + `sandbox.run`, `local.read_file` / `local.list_files`, project files. Name omissions. Do not require a bound `board_sources` row.
8. **Add the five-second morning actions:** private capture, file a capture onto a project, add a task or blocker to a project from Portfolio.
9. **Specify week-two Adopt:** leftover questions land on Needs you; the project shows a current milestone; a deferred packet stays reachable.
10. **Add Portfolio density rules:** cap Attention, collisions, and Assigned to me; All projects stays lookup; sample a 10–12 project week.
11. **Keep Stage 1B single-space and say so.** Either pull a thin within-space collision strip into Stage 1B or stop asking Stage 1B to answer collision. Keep `user_project_focus` in Stage 1B.
12. **Soften Focus gauges.** Keep the fraction in words. Let the crew strip carry the boldness.

### Astra must upgrade `mockup.html`

13. Change Adoption and Brief copy and accept behavior to unchecked = deferred, explicit Refuse = dismissed. Show selected / deferred / conflicted counts.
14. Add the 3/3 replacement chooser, including an unreachable-space slot.
15. Add the 360 px Projects / Ideas jump and the Focused (N) group.
16. Make preflight show real sources and omissions, including an events-off / PAT / local case. Preserve the typed name when switching leads.
17. Add a DroverHand or VaultGate path with events off: Adopt still reads docs through the honest path; Overview does not invent PRs or failed checks.
18. Fix Horizon lanes, earlier open milestones, and the No milestones yet footer. Show VaultGate or an unadopted project there.
19. Split capture from Shape. Add File onto a project. Add a fast Add work action.
20. Rebuild the sample for a noisy week and make Crew in flight the visual center. Recapture the Round 3 screens after those changes.

### Neon must verify in Round 3

21. Confirm `board_sources` still rejects every token account, and that the Round 3 plan does not "fix" PATs by relaxing that bind.
22. Confirm PAT `git_access` remains write-to-what-the-token-allows, and that preflight does not promise read-only narrowing the server cannot enforce.
23. Confirm `sandbox.run`, `local.read_file`, and `local.list_files` grant and hold behavior for Adopt reads, including `holdsForAPerson` on local tools.
24. Confirm `project_doc_links` can witness a path without a `board_sources` FK, and that `Forge.stat_paths` is specified only for App / managed GitLab sources inside existing poll, outside `TenantScope`.
25. Confirm Stage 1B `pr_merged` UI when `AllowGitHostEvents` is false: no fake checks, fallback to item/page/manual.
26. Confirm Horizon queries can return earlier open milestones and projects with no `current_milestone`.
27. Confirm no new `sys` function is required for repository identity, preflight, or portfolio.

### Keep

28. Keep dedicated 1:1 Books, direct-write block, `delegation.begin()` `project_id` propagation, private-thread `project.propose`, server-derived `contributors`, snapshotted revisions, restore `previewDigest`, `user_project_focus` as user-owned pairs, typed `404 (boards_disabled)`, tri-state `board_enabled`, and zero new `sys` functions.

## Verification and limits

**Verified**

- Read [`plan.md`](../plan.md) concept 5, [`mockup.html`](../mockup.html) source and interaction script, [`r2-astra-design.md`](r2-astra-design.md), [`r2-neon-architecture.md`](r2-neon-architecture.md), [`r1-grok-devils-advocate.md`](r1-grok-devils-advocate.md), [`AGENTS.md`](../../../../AGENTS.md), [`DESIGN.md`](../../../../DESIGN.md), [`docs/architecture/20-git-hosts.md`](../../../architecture/20-git-hosts.md), [`docs/architecture/26-project-boards.md`](../../../architecture/26-project-boards.md), [`docs/architecture/23-local-connector.md`](../../../architecture/23-local-connector.md), [`docs/proposals/project-desk/plan.md`](../../project-desk/plan.md), ADR 0032, ADR 0068.
- Inspected all 19 Round 2 screenshots under [`reviews/screens/r2/`](screens/r2/), including the eight named in the brief: Portfolio 1440 and 360 dark, Overview, Adoption, Shaping, chain, restore, Horizon light. Also inspected light Portfolio, 360 light Portfolio, existing VaultGate, missing grant, docs, inspector, partial packet, answered queue, partial space, Brief 360, and phase bypass.
- Spot-checked [`backend/drover/git/forge.py`](../../../../backend/drover/git/forge.py), [`git/board.py`](../../../../backend/drover/git/board.py), [`git/service.py`](../../../../backend/drover/git/service.py), [`git/command.py`](../../../../backend/drover/git/command.py), [`git/github_forge.py`](../../../../backend/drover/git/github_forge.py), [`git/gitlab_forge.py`](../../../../backend/drover/git/gitlab_forge.py), [`worker/delegation.py`](../../../../backend/drover/worker/delegation.py), [`catalog/self_hosted.json`](../../../../backend/drover/catalog/self_hosted.json), [`catalog/policy.json`](../../../../backend/drover/catalog/policy.json), [`catalog/tools.json`](../../../../backend/drover/catalog/tools.json), [`sandboxes/tools.py`](../../../../backend/drover/sandboxes/tools.py), [`client/src/App.tsx`](../../../../client/src/App.tsx).

**Not verified**

- Did not open `mockup.html` in a browser or re-run Astra's Chromium pass. Interaction claims come from the script and the saved screenshots.
- Did not run backend or client tests, the isolation suite, or a live server.
- Did not execute a PAT clone, a local-connector read, or a GitHub App poll.
- Did not inspect a native device, screen reader, or real bot Adopt/Shape run.
- Did not re-audit every Round 2 Neon schema claim; those were treated as inputs except where this review re-read the cited git and grant code.
- Did not edit `plan.md`, `mockup.html`, or product code.
