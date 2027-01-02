# Projects Hub design review, round 4

## Question 1 — how crew and external builders share the screen

**Keep one live strip and one decision queue.** Use the strip to find a person’s running work, the queue to decide what happens next, and the same Work Inspector from either entry. A builder gets a workbench glyph, its configured name, a kind badge and a branch. A bot keeps its visor and delegation trail. Both get the project, actual task and a direct way back into the work.

The [interactive study](../mockup.html) opens on a ten-project week. Try **Answer builder** on MHQ, then **Review & publish outcome** on Emmaus. For a fresh handoff, open **DroverHand → Overview → Test reconnect timing**.

![Annotated sample Portfolio with three crew runs, two builders and thirteen decisions](screens/r4/key-1440-dark.png)

1. **Crew.** Scout hands off to Atlas in violet. Finch opens a work item. Rue opens the active conversation.
2. **Builders.** A running workbench carries a steady live mark. Waiting turns amber and names the pause. Tap the task to [inspect activity](screens/r4/running-1440-dark.png), use Steer or Answer directly, or [preview the private destination](screens/r4/preview-360-light.png). Only the inspector exposes Interrupt.
3. **Spend.** The sample’s $7.80 covers metered runs. Subscription usage is unmetered. External builds are billed separately even when the same project appears in both lists.
4. **Needs you.** A question, an unpublished result and Scout’s proposal have different verbs. A finished session drops out of flight while its card stays Working. A [failed build](screens/r4/failed-1440-light.png) gets a single retry decision under Show more.
5. **Focus.** One line identifies live crew and counts builders. The milestone and its evidence stay visible. All three commitments fit at 1440 × 900 with this sample. More simultaneous builds will push Focus down.

On [a phone](screens/r4/portfolio-360-light.png), two decisions lead. Spend folds before names, tasks or action targets shrink. The tradeoff is vertical space. Even at normal zoom, seeing every builder and Focus takes scrolling. The [project Overview](screens/r4/overview-1440-dark.png) reuses the live rows beside readiness and shows the bound default separately. [Restore Preview](screens/r4/restore-1440-dark.png) leads with Finch, the original mapped build and a newly launched unplaced build. Shelving later work preserves all three and their placement.

## A handoff someone can read

[The inspector](screens/r4/choose-1440-light.png) offers Start bot on an eligible bot assignment and Hand off to external builder on a bound project. Human work keeps Start work. The same sheet handles a direct launch and [Scout’s private proposal](screens/r4/proposal-1440-dark.png).

![Handoff with the five review points marked](screens/r4/key-handoff-1440-dark.png)

1. **Destination.** Preselect the project binding. Show whose connection is in use and who bills it. Try Build lab for a custom mapping or Office relay for a [changed tool definition](screens/r4/pending-360-dark.png). Launch stays disabled until review or a valid target switch. Switching preserves the prompt.
2. **Branch.** Suggest a name from the card key. Keep a crew recommendation editable. A same-target branch conflict leaves the draft open.
3. **Execution settings.** One readable line discloses [worktree, model and permission mode](screens/r4/options-1440-light.png). The cloud example omits the worktree switch.
4. **What leaves.** The [phone sheet](screens/r4/handoff-360-light.png) shows the editable prompt and a reminder that manual additions leave with it. An operator should never need to guess which private conversation was included.
5. **Consent.** Only the final action starts work. The packet names Scout and the acceptance criteria. Unchecking defers. Refuse dismisses privately. If a bot has started since the proposal was drafted, the launch action disappears.

## Interaction findings

- **Answer in place.** The [waiting inspector](screens/r4/waiting-360-dark.png) puts the question and answer field together. Sending removes one decision, focuses the next decision and leaves the cloud session running. A steer leaves the decision count alone. [Interrupt](screens/r4/interrupt-360-dark.png) requires a reason and moves work to Blocked in the sample.
- **Review one copy.** Repeating the builder’s entire response above the editor pushed actions down the phone screen. [Outcome review](screens/r4/outcome-360-dark.png) labels the untrusted text, offers a PR preview and gives the original its own disclosure. A draft survives opening [follow-up](screens/r4/follow-up-360-light.png) and returning. Sending feedback resumes the same worktree. Blocking shares only a reason.
- **Show the consequence before publication.** Publishing the edited text makes the card read-only and satisfies one item criterion. [After answering and publishing](screens/r4/published-1440-dark.png), Needs you falls from 13 to 11 and Emmaus rises from 1 of 4 to 2 of 4 in Focus and Horizon. No merge, check or Book confirmation is inferred.

## Refinements for Neon’s architecture review

1. **Separate a running turn from the card reservation.** The proposed active index stops at queued, running and waiting. A completed but unpublished turn still needs exclusive control for follow-up. Define a durable pending-review disposition, preserve the shared reservation through review, and release it exactly once on publication or block. Specify how to recover an abandoned reservation after a member leaves.
2. **Bind consent to what was shown.** Direct and packet launches should validate the same card and proposal revisions, target binding, reviewed tool hashes, credential owner, branch, base, mode ceiling and final prompt. Require an explicit launch per handoff in a mixed packet. Define how a lost launch response reconciles by request ID before retry. A queued reservation must survive a crash between committing and calling the adapter.
3. **Give replies a turn and question identity.** A poll can replace a question while someone types. Reject a stale answer or interrupt, retain the draft and show the current turn. Distinguish a permission request from free text. Define how follow-up maps to a new turn on the same session and how a late prior completion is ignored.
4. **Make publication and recovery safe for two viewers.** Bind the preview to the result version, card revision and any explicitly confirmed evidence. Keep activity, links, raw failures and draft text private. Restore and Close must work from shared card facts even when another owner’s session is invisible under one-person RLS. Define a safe aggregate holdout and a stale-preview response. Clarify who can detach when an admin cannot cancel another member’s session.
5. **Specify capability loss and queue order.** Return supported controls and safe link destinations with the session. Explain what remains available after credentials expire or a mapping changes. Distinguish a confirmed stop from an unreachable builder that may still be writing. Avoid offering a duplicate launch until reconciled. Define stable decision priority and a live-strip overflow rule for a busy week. Keep at least one crew and one builder row visible when both exist.

## Verification and limits

I opened the Round 3 local file from Portfolio and inspected Finch before editing. Temporary Playwright checks exercised the revised file in headless Chromium at 1440 and 360 px, dark and light, 100% and 200% CSS zoom. The builder matrix used reduced motion throughout and alternated pointer and keyboard activation. It covered direct and proposed dispatch, changed definitions, occupied branches, bot dispatch, steering, private link previews, interrupt, retry, answer, publication, follow-up, blocking, refusal, deferral, Restore and long escaped content. Separate checks covered a custom mapping launch, a stale packet, answering from the strip and partial-space privacy.

The builder matrix recorded 216 layout checks and the adapted Round 3 regression matrix recorded 258. Neither reported document or dialog horizontal overflow, undersized sampled controls, page exceptions or HTTP requests. The regression pass included normal motion, both Focus replacement paths, captures and filing, Add work, adoption and shaping, packet dependencies, Book confirmation, Horizon and empty, loading and failure samples. Static inspection found no full-height viewport units. [Screenshots](screens/r4/) use labeled samples and some taller viewports to show whole sheets.

This is an in-memory study. Reload resets it. The sample prioritizes new blockers and builder decisions, keeps unpublished cards reserved, and returns stopped builds to Planned for an explicit retry. These choices need agreement. The teammate view is a caption. Preflight, provider activity and responses are scripted. Links preview locally. I did not exercise a real workbench, subscription, provider billing, server authorization, RLS, polling, concurrent writes, persistence, native devices, screen readers, browser toolbar zoom, timed usability sessions or product test suites.
