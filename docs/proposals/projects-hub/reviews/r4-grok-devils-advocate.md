# Projects Hub · Round 4 devil's advocate

**Verdict: Accept with tiny polish.**

External build agents belong in the hub. A solo developer will launch from DroverHand when the card, brief, branch, and "what leaves" are already composed, when Needs you catches a question or an unpublished result, and when Publish writes the outcome back onto the work. They will ignore DroverHand the moment a thread started in T3 Code cannot be attached, or a steer finished in T3 Code leaves DroverHand holding a stale unpublished summary. Round 4 rev 3 is close. It is still one-way.

This review does not edit `plan.md`, `mockup.html`, or product code.

## Question 3 — the Alt-Tab test

A developer launches from DroverHand for the planning OS, then opens the workbench for diffs, terminals, and approvals. That split is healthy. The proposal already gives DroverHand the jobs T3 Code does not: Portfolio across projects, Needs you, crew-drafted handoff packets, publication into the card, Restore holdouts, and teammate-safe `Working · External build active`. [The annotated Portfolio](screens/r4/key-1440-dark.png) and [the handoff sheet](screens/r4/key-handoff-1440-dark.png) show that loop. [Outcome review](screens/r4/outcome-360-dark.png) is the reason to come back.

The loop breaks in the other direction.

1. **A thread started in T3 Code cannot enter a card.** `plan.md` only launches. There is no attach/link of an existing `threadId` onto a Planned or Working item. The owner's real morning is often the reverse: the worktree already exists, then the card needs the session. Without attach, DroverHand is a launcher people skip.

2. **Steering in T3 Code is only half-observed.** While DroverHand still thinks the session is `running` or `waiting_input`, the poller can catch activity. After DroverHand marks `completed` and unpublished, `sys.external_build_sessions_due` stops (`next_poll_at = NULL`, index only `queued|running|waiting_input`). A follow-up sent inside T3 Code starts a new turn on the same thread. DroverHand still shows **Review & publish outcome** for the old summary. Publishing can complete the card while the workbench is writing again.

3. **`Open external ↗` is the honest escape hatch, and it must round-trip.** [The inspector](screens/r4/running-1440-dark.png) already offers it. Coming back has to refresh the same session, including answers and follow-ups typed in T3 Code. On-demand refresh is specified for Portfolio, Overview, and the inspector. It is not specified for a completed unpublished row the background poller has dropped.

Until attach and unpublished-session refresh exist, the daily habit is: launch in T3 Code, paste the result into the card by hand, and leave Projects as a notebook.

## Scope audit — Stage 2B / 3B

The first-class protocol is the right size: `BuildAgentAdapter`, two tables, `active_external_build_at`, three audited `sys` functions, one poller. Neon already forced those. They are the cost of tenancy, not decoration.

**`custom_mcp` is YAGNI for Stage 2B.** The owner named T3 Code as the must-have. A declarative mapping editor, placeholder allowlist, fail-closed status table, and a second conformance fixture set is a product of its own. Neon hardened it because rev 2 was unsafe. The simpler Stage 2B is the compiled `t3_code_mcp` preset only. Keep the `BuildAgentAdapter` seam so a later mapping can land without rewriting Portfolio. Ship `custom_mcp` only after one real non-T3 MCP builder is named.

Other Stage 2B / 3B sizing:

| Piece | Judgment |
| --- | --- |
| `t3_code_mcp` preset | Must-have. Under-specified against the live tool contracts (below). |
| `custom_mcp` | Defer out of Stage 2B. |
| `subscription_cloud` | Correctly Stage 3B, with per-vendor ADR and `SubscriptionSignIn`. |
| `local_acp` | Correctly optional after the Python `local.agent` port. Do not block Stage 2B on it. |
| Three `sys` functions + poller | Required for off-tab Needs you. Keep. |
| `pull_request_list` / `ci_logs` mapping | Overbuilt and likely unusable from DroverHand (below). Prefer PR fields already on `t3_thread_read` / `t3_thread_list`. |
| Attach existing thread | Underbuilt. This is the Alt-Tab repair. |
| Unreachable / mark-stopped | In the plan, missing from the mockup. |

`projects.external_build_count` is incremented and never described as decrementing. Treat it as a lifetime launch counter, and say so. Hosted `25` is then a lifetime cap, which is acceptable while `AllowExternalBuildAgents` stays locked off.

## T3 Code MCP reality check

Verified against the live T3 Code MCP schemas and read-only calls in this review session, and against DroverHand's HTTP MCP client.

### Reachability

DroverHand speaks MCP over HTTP only: Streamable HTTP or the older SSE transport ([`mcp/client.py`](../../../../backend/drover/mcp/client.py)). There is no stdio client. Stage 2B therefore requires T3 Code to expose a reachable HTTP MCP URL with header or OAuth auth.

The plan's "connect T3 Code's MCP endpoint" plus `AllowPrivateAddresses` is not enough:

- Self-host Compose puts DroverHand in a container. `localhost` is the container. [Self-hosting](../../../../docs/self-hosting.md) already tells operators to use `host.docker.internal` for local model servers. The same sentence is required for a Mac-hosted T3 Code MCP.
- A VPS DroverHand cannot reach a Mac T3 Code bound to `127.0.0.1`. Tailscale or LAN works only if the MCP server binds a reachable address and the connection carries a credential.
- A paired local connector already exists for "work on my Mac" reads. Stage 2B does not use it. That is acceptable if the HTTP endpoint is real. It is a Stage 2B gate if T3 Code's MCP is stdio-only or loopback-only.

This session proved the tools exist. It did not prove the HTTP bind address, auth style, or Docker path DroverHand would dial.

### Status mapping

Live `t3_thread_list` / `t3_thread_read` rows carry `status`, `waitingForInput`, `pendingRequestCount`, `pendingBackgroundTasks`, `settled`, `branch`, `worktreePath`, `pullRequestCount`, and a markdown `link`.

Observed statuses: `running`, `waiting`, `completed`, `idle`. Top-level finished threads in this project were `completed`. Subagent threads can be `idle`. The parent planning thread was `status: "waiting"` with `waitingForInput: false` and a pending subagent. Mapping T3 `waiting` onto DroverHand `waiting_input` would ask the person to answer a builder that is waiting on delegated work.

Use:

| T3 fact | DroverHand |
| --- | --- |
| `waitingForInput` or `pendingRequestCount > 0` | `waiting_input` (`question`) |
| permission / approval pause | `waiting_input` (`permission`) with **Open external** only |
| `running`, `preparing`, `queued`, `starting`, or `waiting` with background work and no user request | `running` |
| `completed` or finished `idle`, unpublished | `completed` |
| `interrupted` / `cancelled` | `cancelled` |
| `failed` / `rolled_back` | `failed` |

`t3_pending_request` is missing from the preset. It lists and answers user questions. It does not list approvals and cannot approve a permission request. DroverHand's MCP client also offers no elicitation ([`mcp/client.py`](../../../../backend/drover/mcp/client.py)). Permission cards stay in the workbench. The inspector should say so.

`t3_thread_read` already returns `status`. Polling can read the bound `threadId` directly. `afterPosition` is the right incremental cursor. Default read is newest-first.

### Launch, reconcile, send, cancel

- `t3_thread_launch` requires `title`. `clientRequestId` is the documented lost-reply key: reuse it. Live list rows do **not** include `clientRequestId`, so `reconcile_launch` cannot look a crashed launch up by that key. For `t3_code_mcp`, recovery is re-calling `t3_thread_launch` with the same `clientRequestId`. The plan's "never auto-re-call `launch`" is right for `custom_mcp` and wrong for T3 Code.
- `existing_worktree` requires `worktreePath`. The plan's launch mapping omits it.
- Protocol `follow_up` is not a T3 send mode. T3 modes are `auto`, `queue`, `steer`, `restart`. After `completed`, follow-up maps to `queue` (new turn on the same thread).
- `t3_thread_interrupt` with `stop: true` matches cancel. Interrupt is a no-op when the thread is already idle or completed. If the person already stopped the turn in T3 Code, DroverHand must accept the polled terminal state instead of treating interrupt as the only stop.

### Deep links and PR reads

Live links look like `t3-thread://v2/<environmentId>/<threadId>`, returned as markdown `[title](t3-thread://...)`. Thread ids include `:`, and delegated ids include `%`. The plan's "`t3-thread://` with safe path/UUID chars" would drop every real **Open external** URL. Extract the URL from `link`, then allow the `v2` path charset T3 Code actually emits.

`pull_request_list` is "PRs in this thread's repository." `ci_logs` defaults to "the branch's PR." A DroverHand MCP client is not inside a T3 thread. Those tools are the wrong PR path. `t3_thread_read` already returns `branch` and `worktreePath`; list rows return `pullRequestCount`. Use those, plus a validated `https://` PR URL when T3 Code supplies one.

On a phone browser, `t3-thread://` opens only if the T3 Code app owns that scheme. If the open fails, keep the inspector usable and show the link as copyable text. The mockup already previews locally ([preview](screens/r4/preview-360-light.png)).

## Mockup vs plan rev 3 and `AGENTS.md` §12

The study delivers the workbench feeling: one live strip, builder rows beside crew visors, billing split three ways, handoff consent, Scout's packet, answer-in-place, unpublished outcome, follow-up on the same worktree, Restore holdouts. [Phone Portfolio](screens/r4/portfolio-360-light.png) keeps Needs you first and folds spend.

Divergences that matter:

1. **Confirmed stop.** Plan rev 3: Blocked with `resume_stage = 'planned'` and **Retry handoff**. Desk rules already use `resume_stage`. The mockup shows Blocked, then **Return to Planned for retry**, which jumps the card to Planned ([failed](screens/r4/failed-1440-light.png)). Align the study with the plan, or the implementation will copy the mockup.

2. **`unreachable` is specified and unshown.** No sample for workbench timeout, unconfirmed `queued`, or `needs_reconnect`. Needs you and the inspector need that state before Stage 2B UI is copied from the study.

3. **Phone flight cap.** Plan line 62 caps the live strip at 3 rows on a phone. Plan phone ergonomics say active names stay visible. The mockup shows all 5 rows ([360 dark](screens/r4/portfolio-360-dark.png)). Pick the cap, keep the 1-crew + 1-builder floor, and let Focus scroll. Five live rows plus Focus is the crowding the brief named.

4. **`Work Mac · T3 Code`.** Plan and `DESIGN.md` already say the interface shows the operator's connection name and a kind badge (`MCP builder`). That sample is an operator-chosen name, which is allowed. Product copy must not add a comparison. Optional sample polish: `Work Mac` plus the `MCP builder` badge.

5. **Custom mapping in the Stage 3 study.** Build lab and Office relay exist so pending tool review can be shown ([pending](screens/r4/pending-360-dark.png)). If `custom_mcp` leaves Stage 2B, keep one changed-definition sample on the T3 preset instead of a second mapping product.

6. **Attach is missing from the study**, matching the plan. Add it when the plan adds it.

Interrupt already matches the plan: reason required, card to Blocked, branch kept ([interrupt](screens/r4/interrupt-360-dark.png)).

## What Round 4 already got right

Astra made reservation, turn identity, two-viewer Restore, and confirmed-stop vs unreachable concrete. Neon closed the RLS brick, disabled-connection zombies, ungranted-tool hash bypass, duplicated bot state, `hosted: 0` crash, `SecureTransport` seam, `custom_mcp` injection, and Track B credential reuse. Those fixes are in rev 3. They stay.

## Final polish for `plan.md`

Do these before Stage 0 ADR PRs.

1. **Add attach.** On an eligible card, **Link existing build** lists the caller's unbound threads/sessions on the bound target (`t3_thread_list` for the preset), stores `external_session_id` + validated `external_url`, reserves the card, and starts polling. No second launch.

2. **Keep unpublished sessions observable.** Poll or on-demand refresh `completed AND outcome_published_at IS NULL`. If T3 Code is running again, move the session back to `running`, bump `turn_seq`, and drop the stale Needs you publish row until the new turn finishes. Answers and steers typed in T3 Code must clear or update `waiting_input` on the next poll.

3. **Rewrite the `t3_code_mcp` table from the live contracts.** Map `waitingForInput` / `pendingRequestCount`, add `t3_pending_request`, map `follow_up` to `queue`, require `worktreePath` for `existing_worktree`, extract `t3-thread://v2/...` from markdown `link`, and drop the UUID-only sanitizer. Permission waits offer **Open external**, never a fake answer box.

4. **T3 reconcile reuses `clientRequestId`.** After a lost launch reply, `t3_code_mcp` re-calls `t3_thread_launch` with the same `clientRequestId`. Do not search list rows for a key they do not return. Keep never-relaunch for any later non-idempotent adapter.

5. **Write the HTTP reachability contract.** Stage 2B requires a DroverHand-reachable HTTP MCP URL, auth, `AllowPrivateAddresses` where the address is private, and the Compose `host.docker.internal` path. If that URL cannot be provided, Stage 2B does not ship.

6. **Defer `custom_mcp` out of Stage 2B.** Keep `BuildAgentAdapter` and the T3 preset. Move custom mappings to a later slice after a named second MCP builder exists.

7. **Prefer thread PR fields over `pull_request_list` / `ci_logs`.** Those tools are scoped to a T3 caller thread DroverHand does not have.

8. **Say `external_build_count` is a lifetime counter** unless a decrement rule is added.

Mockup, must-fix before anyone treats it as the Stage 2B UI: align failed retry with Blocked + `resume_stage = 'planned'`; show one `unreachable` sample; apply the phone live-strip cap.

Mockup, optional: attach flow; `Work Mac` sample name; T3-preset pending-review instead of a custom mapping target.

## Decisions the owner should confirm

1. **Stage 2B is the T3 Code preset only.** Custom MCP mappings wait.
2. **T3 Code must expose HTTP MCP that the DroverHand server can reach**, including Docker and a remote server talking to a Mac or VPS workbench.
3. **Attach existing threads is in Stage 2B**, not a later nicety. Without it the Alt-Tab test fails.
4. **Permission approvals stay in the external workbench.** DroverHand answers questions and otherwise offers **Open external**.
5. **Confirmed stops stay Blocked with `resume_stage = 'planned'`.** Retry re-enters the Planned handoff path.

## Verification and limits

**Verified**

- Read [`plan.md`](../plan.md) Round 4 rev 3, [`mockup.html`](../mockup.html) source and builder handlers, [`r4-astra-design.md`](r4-astra-design.md), [`r4-neon-architecture.md`](r4-neon-architecture.md), [`DESIGN.md`](../../../../DESIGN.md), [`AGENTS.md`](../../../../AGENTS.md) §§2, 4, 6, 12, [`06-mcp.md`](../../../../docs/architecture/06-mcp.md), [`23-local-connector.md`](../../../../docs/architecture/23-local-connector.md), [`docs/self-hosting.md`](../../../../docs/self-hosting.md), and the desk [`resume_stage`](../../project-desk/plan.md) rules.
- Inspected the Round 4 screenshots named in the brief, plus preview, interrupt, overview, choose, published, answer, and phone Portfolio.
- Read live T3 Code MCP schemas for the mapped tools plus `t3_pending_request`, `t3_thread_wait`, and `t3_environment_links`. Called read-only `t3_thread_list`, `t3_thread_read`, `t3_project_list`, `orchestrator_capabilities`, `t3_environment_links`, and `t3_pending_request`.
- Re-read [`backend/drover/mcp/client.py`](../../../../backend/drover/mcp/client.py) (HTTP-only, no elicitation) and [`awareness/sources.py`](../../../../backend/drover/awareness/sources.py) `_field`.

**Not verified**

- Did not open `mockup.html` in a browser or re-run Astra's Chromium pass.
- Did not launch, steer, interrupt, or attach a real T3 Code build from DroverHand. No DroverHand adapter exists yet.
- Did not confirm T3 Code's MCP HTTP bind address, auth style, or Docker/`host.docker.internal` path.
- Did not exercise a permission-approval pause, a phone `t3-thread://` open, or a cloud subscription builder.
- Did not run backend or client tests, the isolation suite, or `scripts/area-status.sh`.
- Did not re-audit Neon's PostgreSQL claims; those were treated as folded into rev 3 except where this review found new T3 contract gaps.
- Did not edit `plan.md`, `mockup.html`, or product code.
