# Projects Hub design review, round 3

**Recommendation — advance concept 6 to architecture review.** The [interactive study](../mockup.html) supports the morning job I tested. Find a decision, see which crew and milestone depend on it, make the call and pick up the next one. The screen also lets someone save an unrelated thought without interrupting that loop.

![Annotated Portfolio with three active runs and three filled focus slots](screens/r3/key-1440-dark.png)

1. **Crew in flight** carries the strongest visual signal. Scout’s dark visor leads to Atlas’s lit one. The violet handoff opens the active chat. Finch opens the work inspector. The viewer’s seven-day metered total is $7.80 in the sample. Emmaus and VaultGate are unmetered and contribute no dollars.
2. **Needs you** gives four of nine decisions their own space beside the crew. Answering the first question [leaves eight](screens/r3/answered-1440-dark.png), moves Reliable handoffs from 3 of 5 to 4 of 5, and focuses Recovery policy. The optional [decision save can be retried](screens/r3/retry-decision-360-light.png) independently.
3. **Focus** fits three commitments across one row. One slot per planning space makes [Client work going offline](screens/r3/partial-space-360-dark.png) easy to understand. Its [slot remains replaceable](screens/r3/offline-slot-360-light.png) without exposing a cached project name. Retry restores Emmaus to the index and respects a replacement.
4. **Attention & collisions** shows three of eight signals. Two quiet projects precede the overdue import. The remaining rows identify competing projects and link to the underlying work or milestones. Pause warns about the shared change. Snooze stays private.
5. **Assigned to me** shows four of nine routine items. The [full desktop view](screens/r3/portfolio-1440-light.png) keeps ten open projects in phase order, four captures behind a three-row cap, and Archive under Boards off. Closed work is separate.

## Phone and morning actions

At [360 px](screens/r3/portfolio-360-dark.png), two decisions precede Crew. Tasks stay visible when spend is collapsed. Focus follows, then two attention rows and three assignments. The picker has direct jumps to the [project index](screens/r3/projects-360-dark.png) and [private captures](screens/r3/ideas-360-light.png). Each capped region expands independently.

[Save privately](screens/r3/capture-360-dark.png) ends capture. [File as work](screens/r3/file-as-work-360-dark.png) shares the chosen title as Planned. [Add work](screens/r3/add-work-360-light.png) also permits Blocked and requires a reason. Shape starts only on request. Hearthcut already occupies a Focus slot, so the separate shaping example is Offcut finder.

## Evidence and decisions

- [DroverHand](screens/r3/overview-1440-dark.png) has App events, distinct replay checks and path drift. [VaultGate](screens/r3/events-off-1440-light.png) has sandbox git and a paired computer. Its [preflight](screens/r3/preflight-1440-dark.png) discloses PAT scope, human approval for local reads, and the exact omissions in a reduced plan. A missing required grant disables starting. Changing leads preserves the typed Shape name.
- [Brief](screens/r3/brief-360-light.png) and [Adoption](screens/r3/adoption-1440-dark.png) use one reading surface, margin markers, inline objections and one acceptance action. Unchecking defers a change. Refuse dismisses it privately. A partial acceptance leaves one review row. [Breakdown](screens/r3/partial-packet-1440-light.png) uses the same rules and distinguishes a conflict from a deferral. A selected child cannot bypass a deferred or refused parent.
- Recovery policy starts one version behind. Confirm it through the diff or the Book packet. On the next [Edit page](screens/r3/keep-confirmed-360-dark.png), the check defaults on. Clearing it reopens only the watched criterion. [Restore](screens/r3/restore-1440-dark.png) names Finch first, separates historical evidence from live readiness, and preserves active and completed work.
- [Horizon](screens/r3/horizon-1440-light.png) places all 14 open milestones once. Reliable handoffs is Now, Public release is Next and retains Launch, and Private pilot is Earlier open in Later. ASGE has a February revisit. VaultGate remains reachable before adoption.

## Design decisions for the ADR

The study follows [Front Office](../../../../DESIGN.md) with neutral surfaces and focus rings, theme colors, sentence case, and live-only light. The crew strip reuses the existing activity language. Reduced motion retains the lit visor and named handoff. Keep the two proposed exceptions narrow.

1. Use static segmented readiness with a written fraction, suppressed at zero criteria. Allow [complexity bars](screens/r3/chain-1440-dark.png) inside named count filters in Plan.
2. Keep focused projects in the desktop lookup index without a second pin control. On phones move those rows into **Focused (3)**, with no second set of cards.

## Small clarifications for architecture

- Specify filing across spaces. The study lets the viewer explicitly share an editable title with any available open project. Define the destination write and private source acknowledgment on retry, without a cross-space tenant query.
- Define how a deferred Brief section binds to the new page version after its siblings publish. The study advances that packet’s base for its own writes and guards unrelated edits. Also specify whether a refused prerequisite requires a new proposal to recover the dependent entry.
- Default **Keep criterion confirmed** on only for a currently confirmed witness. A pending review should require an explicit check before a human save can advance it.

## Verification and limits

I opened the original study from Portfolio and exercised its inspector before editing. A temporary Playwright harness then exercised the revised local file in headless Chromium at 1440 and 360 px, dark and light, at 100% and 200% CSS zoom. The eight combinations alternated pointer and keyboard activation and normal and reduced motion. I checked region counts, both Focus replacement paths, captures and work creation, queue expansion and scroll, successor, predecessor and empty-queue focus, decision retry, both repository paths, all three packet types, Book confirmation, restore, lane coverage and date order, the phone jumps and disclosure, and long, empty, loading, failed and partial states. I also tested a null current pointer by changing the in-memory fixture.

The final run recorded 258 layout checks with no document or dialog overflow, undersized sampled targets, page exceptions or HTTP requests. At 200% on the phone the packet footer scrolls with the document so a dependency warning cannot cover the control needed to fix it. [Screenshots](screens/r3/) use labeled sample data.

This is an in-memory admin study with a fixed January 8, 2027 clock. Reload resets it. The five-second paths were checked for steps, without a timed human study. Grants, spend, run activity, provider responses, source reads and failures are scripted. I did not test server authorization, isolation, persistence, concurrent edits, live providers, a native device, a screen reader, browser toolbar zoom or product test suites. The two design exceptions still need an ADR.
