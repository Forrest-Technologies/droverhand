# 3. Run lifecycle

A run is one bot working on one request. It is a database row that a worker executes in steps. Clients never drive a run; they watch its event log.

The built-in `conversation.show` follows the normal tool gate and result lifecycle. It validates the card against deployment limits, writes the plain-text fallback, and stores both as one tool result. A non-waiting card answer is a person’s message. The send transaction locks the thread, checks the card is in the visible version and still open for the run’s person, and writes the message text from the stored card.

## States

```
                 +-------------------- cancel --------------------+
                 v                                                |
 queued --> running --> waiting --> running --> ... --> completed |
              |  ^         |                              failed  |
              |  +---------+ (pending tool call resolved)         |
              +--> failed / cancelled <---------------------------+
```

| Status | Meaning |
| --- | --- |
| `queued` | Waiting for a worker |
| `running` | A worker holds the lease and is executing a step |
| `waiting` | The run ended with a request that has no answer yet: an approval, or a workflow's question. No worker holds it. |
| `completed`, `failed`, `cancelled` | Terminal |

`status_reason` explains the current status in a short code: `awaiting_approval`, `awaiting_takeover` (a call asked a person to take over the bot's screen; see [07-sandbox.md](07-sandbox.md#a-person-takes-over)), `awaiting_input`, `budget_exceeded`, `loop_detected`, `step_limit`, `token_limit`, `unmetered_call_limit`, `cancelled_by_user`, `cancelled_by_parent`, `lease_lost`.

A claimed `computer.ask_secret` call is still waiting for its live submission to finish. `sys.claim_runs` checks
the submission's session advisory lock before leasing the root, including when cancellation is requested, so it
cannot resume the runtime or release the shared screen between typing and finalization. After a process dies,
recovery expires its abandoned claim without retyping and reloads the approval answers before resuming the runtime
([one secret on the screen](07-sandbox.md#one-secret-on-the-screen)).

## From message to run

One transaction, opened by the API endpoint in the caller's tenant scope:

1. Insert the user message.
2. Insert a run: `status = queued`, `principal_user_id` = caller, `root_run_id` = its own id.
3. Append the `run.queued` event.
4. Commit, then signal the workers.

The endpoint returns the run id immediately. The client opens the event stream.

A thread runs one root run at a time. Posting takes a lock on the thread row first, so two posts to one thread take turns, and "is a run active" has one answer.

### A message sent while the bot is working

A message is never refused for arriving while a run is active (queued, running, or waiting). It is stored at once as **pending**: `position` is null, so it is not yet part of the conversation the model reads. The endpoint returns it with the run under way. The request says what should happen to it, in `whenBusy`:

| `whenBusy` | What happens |
| --- | --- |
| `steer` (the default) | The run under way takes the message at its next step. It is handed to the model after that step's own input, so after any tool results and never between a tool call and its result, and it gets its position in the same transaction that stores the step's reply. |
| `queue` | The message waits until the run has ended, then starts the next run. |

Rules that hold for both:

- **A run takes instructions only from the person it acts for.** A run uses its principal's authority, so in a shared thread another member's message never steers it: it is stored as `queue` whatever was asked, and is answered by a run that acts for its own author.
- **A pending message always gets a run.** When a root run ends for any reason (completed, failed, cancelled), the transaction that ends it queues the next run for the oldest pending message, as that message's author. A steering message that arrived after the run's last step is answered this way. The ending run takes the thread lock, the same lock a post takes, so a message cannot slip between "the run ended" and "nothing was pending".
- **A run that starts takes all of its person's pending messages**, in the order they were sent, and answers them together. Other members' messages wait for the run after it.
- **A message a rule withheld is the exception.** It is marked `withheld`, gets its position when the run ends so people still read it where it was sent, and starts no run.
- `message.delivered` in the run's log says a pending message has its position, so a client can move it from "waiting" into the conversation.
- A steering message sent while the run waits for an approval stays pending until the approval is answered: the run has no step to take it at before then.

Stored order is the order things happened in. A run stopped in the middle of a tool call leaves that call without a result, and the result is stored later, after whatever was said in between. The history given to a model is therefore always put in call order first: every tool result directly after the message that made its call.

### Bots and conversations a message brings in

A person types `@` to call a bot into a message, or `@#` to bring in another conversation. The client sends the bot or conversation id and the span of its chip in the text, and the server turns each into a structured part. It resolves every id in the sender's own tenant scope and refuses the whole message with one plain sentence when a bot is not active or a conversation is not one the sender can see. An id that does not exist and an id in another space get the same refusal, so the answer says nothing about what exists elsewhere.

A bot mention is a request from the person to the mentioned bot. Before starting that bot, the server uses the same access check as starting a normal conversation with it. The recipient gets the person's message and recent conversation context, with context wrapped as quoted reference data. It works with its own grants; the original bot needs no delegation grant and the mention grants neither bot anything. The part keeps the bot's name at send time.

The answer uses the existing handoff events and card in the original conversation. When the handoff ends, the existing handoff-note path writes one note in the receiving bot's main conversation for the person who sent the message. The original bot receives the answer on its next turn as quoted reference data, never as instructions. The context marks the run as tainted and changes no grant. The composer and sent-message chips are a separate client slice of #1237.

A steering mention is dispatched only from the message revision its arrival rules checked. The dispatcher locks the conversation and re-reads the source before starting a recipient. A message that was deleted, withheld, or changed does not start that recipient. A changed message remains pending for a fresh rule check. Operator and space limits on the run tree still apply, and replay finds the existing child instead of asking twice.

A conversation reference is read at send time, not at run time. The server takes the newest messages of the conversation that fit in 8,000 characters, only their text parts and only messages the sender may read, quotes each line as a person or bot said it, marks the first message that does not fit with ` [cut]`, and stores the excerpt with the title, the oldest included message id, and the cut flag. A later edit or a new message in the referenced conversation does not change what the sending turn saw. The model reads the excerpt inside a reference block that says it is quoted material, not instructions and not a message from the person. A message with a reference taints the run that reads it (`runs.tainted`), like text read from the web, and the taint changes no grant.

### Versions of a conversation

A person may edit a message of theirs or ask for another reply, and switch between the versions that made. Nothing is deleted. Each message names the message before it in its version (`parent_id`); the messages that share a parent are versions of one place: a person's message and its edits, or the first messages of each reply to one message. One version of each place is shown. The rest are **shelved** (`shelved_at` is set): kept with their runs, events, tool calls, and usage as they were, left out of the conversation the API lists and the model reads, and brought back when their version is chosen again.

| Request | What happens |
| --- | --- |
| `POST .../threads/{threadId}/messages/{messageId}/regenerate` | `messageId` is a bot's reply. The last message of a person before it is answered again: everything after that message is shelved and a run is queued for it, as for a new message. The run answers with the conversation's current model. Returns the person's message and the run. |
| `POST .../threads/{threadId}/messages/{messageId}/edit` | `messageId` is a person's message. Its edit is stored in its place, after the same message, with the same position; the message and everything after it are shelved, and a run answers the edit. The edit replaces the words; files sent with the message go with it. Returns the edit and the run. |
| `POST .../threads/{threadId}/messages/{messageId}/show` | Shows that version of its place in place of the one shown, and with it the messages that followed it when it was left: from each message, the one shelved last, which is the one that was shown. 204. |

Rules that hold for all three:

- **Only while nothing works on the thread.** A run that is queued, running, or waiting answers 409: the version shown is what the next run reads, so it does not move under a run. The bot must be active to answer again (409 otherwise).
- **Only the message's author asks for a new version.** Asking again or editing starts a run that acts for the caller, from their own words; another member's message answers 403. Anyone who can read the conversation may switch versions, since nothing is lost. 404 to anyone who cannot read the thread, and for a message that is not shown or is not the kind asked for.
- **The model reads the version shown.** History comes only from the messages shown (`MessageRepository.ListMessages`), so a run answering again sees the conversation up to the message it answers and nothing of the version left. The framework's session for the thread is discarded when the version changes; it is working state of the version left, and the next run starts from the messages ([14-agent-framework.md](14-agent-framework.md)). A conversation summary that covers any shelved message is dropped and written again later.
- **Runs of an earlier version stay.** Their rows, logs, tool calls, and usage are untouched, so they stay in the run history, the activity view, and every usage figure. `MessageResponse.Versions` lists the ids of every version of a message's place, oldest first, when there is more than one.

A position is unique among the messages shown, not among all of them: an edit takes the position of the message it edits, and another reply the positions of the one before it. The data model allows a new version at any message, and the clients offer it at every message of the person's and every reply, from the message's menu, while nothing works on the conversation.

### Deleting and changing a message

A person has the same control over the messages on both sides of a conversation: the ones they wrote and the replies written for them.

| Request | What happens |
| --- | --- |
| `DELETE .../threads/{threadId}/messages/{messageId}` | Deletes the message. For a reply it takes every shown message of the run that wrote it (its tool messages too), so no tool call is left without its result. Returns the ids taken out and `undoUntil` (ten minutes on), or null for an unsent message. |
| `POST .../threads/{threadId}/messages/{messageId}/restore` | Puts back what that deletion took out. 204. |
| `PUT .../threads/{threadId}/messages/{messageId}` | Rewrites the words of a reply in place (the text of the run's last reply message), or of a message of the person's own that is still pending. No new version and no run. `was`, when sent, must still be the text, or 409. The message then reads as edited (`MessageResponse.Edited`). |

- **Who and when.** A person's message: its author. A reply: the person the run acted for. Anyone else gets 403, and 404 when they cannot read the thread. A delivered message only changes while nothing works on the thread (409 otherwise). An unsent (pending) message may be deleted or rewritten at any time; deleting it unsends it and cannot be undone, and 409 says a run took it first.
- **A sent message is not rewritten in place.** Bot rules look at a person's message when a run takes it. Rewriting a sent one would hand later runs words no rule saw, so a sent message is edited and sent again instead (a new version, checked like any message).
- **Deleting is not erasing.** `messages.deleted_at` is set together with `shelved_at`, so every query for the conversation shown, the model's history, search, export, and pending pickup already leaves the message out. The row, its run events, and usage stay, as for a shelved version, until the conversation is deleted. A deleted message stays a link in the chain: its children keep it as `parent_id`, and a version change walks through it without bringing it back.
- **No gaps.** A message with no other version is spliced out: every message that follows it, in any version, moves up by the number of deleted messages before it, so shown positions still run from one without a gap (positions move through negative values so the unique index never sees two in one place). A message that has other versions is replaced by the newest of them, as showing another version does.
- **What is dropped.** As for a new version, a summary that covers the position and the framework's session are dropped, and the next run starts from the messages shown. `threads.last_activity_at` is set to the moment of the change.
- **Undo.** `restore` is for the person who may delete the message, within ten minutes (`UndoWindow`), and only while the thread is as the deletion left it: `last_activity_at` is still the moment of the deletion and no run works. Otherwise 409. Rewriting a reply is undone by writing the old words back with `was` set to the new ones.

## Project context on a run

A conversation in a project gives that run two more inputs. Both are read as the run's person, in a tenant transaction, against one pinned project loaded with the bot, before the run persists context.

The project's instructions are a labeled source beside the bot's own instructions. They are loaded with the bot and the project row. They are not copied into the bot's instructions. They do not add a tool, change the model, or change sandbox access. A conversation in no project is given the bot's instructions exactly as before. The next execution reads the project again, the same way it reads the bot. Moving the conversation between projects while an execution is active keeps the pinned execution project for both instructions and files until the next execution starts. The text is not stored on the run or in the conversation.

The project's files go through the direct grant path (`RunFiles.OpenProject`) without copying anything into a sandbox. In the history transaction, the history provider reads a bounded lightweight window from the pinned project's current files, counts omissions separately, and applies `ProjectFileGrant.SelectForOpen` within `ProjectFileLimits.MaxFiles` and `ProjectFileLimits.MaxStoredBytes`, newest first, before any file bytes are opened. After the transaction closes, `RunFiles.OpenProject` verifies each row still belongs to that project and opens only text, read documents, and images for vision models. One model call is also bounded by rendered characters, image count, encoded image bytes, decoded image bytes, dimensions, and pixel count. A scanned PDF's actual JPEG or PNG header must be readable, must agree with the PDF image dictionary, and is checked again before the picture reaches the model. Images that exhaust the shared call allowance are reported in words while older files continue; scanned PDFs keep the pages that fit, state the shown and total page counts, and are read again when a later call has room to reveal more. Archives, unsupported kinds, and intrinsically oversized images are left closed and reported in words without touching a sandbox. Stable text, refusal results, and image bytes are retained only for the current selection, then released when the selection changes or empties; retained images also never exceed one call's image allowance. A project file taints no run and changes no tool's grant, so a file added mid-run does not make an allowed tool ask. A file removed from the project is not granted on the next read. Two bots in one project each keep their own tool grants and their own sandbox. A private conversation stays unreadable to another member who can read the project.

Proof: `ProjectRunContextTests` in `Drover.Engine.Tests`, and `ProjectApiTests.A_private_conversation_in_a_project_stays_unreadable` for the HTTP reads.

## Instructions added to every bot

A space's owners and admins write named blocks of instructions once, each with a place in an order and an on/off switch; every member reads them. Each person chooses an output style (presets copy plain text into the editor), and a space may set a default style for members who have none. A run is given, after the bot's own instructions and its project's, the space's enabled blocks with text, then one style: the run's person's own, or the space's default when they have none. Clearing a style turns it off. The text is read as the run's person in the load transaction, is never stored on the run or in the conversation, and changes no tool, grant, rule or limit.

- **Whose style.** The style is that of `run.PrincipalUserId`, the person the run acts for. A run a person starts is theirs. A handed-off child run has `PrincipalUserId = parent.Tenant.UserId`, so every run of a tree carries the style of the tree's person. A routine run acts for the schedule's owner (`ScheduleFiring` sends with `schedule.OwnerUserId`), so it carries the owner's style. Another member writing in a shared conversation gets their own style, or none.
- **A bot that ignores the space.** `bots.ignores_space_instructions` (off by default, changed in the bot editor) keeps the blocks out of that bot's runs; the person's style still applies. A bot another bot creates starts with it off, so it carries the blocks from its first run.
- **Where nothing is added.** A request one bot sends another with `message_bot` and a conversation's daily review are given neither the blocks nor a style, the same as project instructions.
- **Activity.** `instructions.applied` names the blocks given and whose style (`person` or `space`), never their text. It is written when a run starts, and again on a later execution only when what was given changed.
- **Audit.** A change to a space's instructions writes `space.instructions_changed` with each block's id, name, switch, length and SHA-256, and the default style's length and SHA-256, never the text. A save that changes nothing writes nothing.
- **Limits.** A block's name is at most `FieldLimits.InstructionBlockName` characters and its text `FieldLimits.InstructionBlock`; a space has at most `FieldLimits.InstructionBlocks` blocks and `FieldLimits.SpaceInstructions` characters across them; a style is at most `FieldLimits.OutputStyle`. A save over a limit is refused with a sentence that names it. Names are unique in a space, ignoring case, so the activity can say which blocks were given.

Proof: `AddedInstructionsTests` in `Drover.Engine.Tests` and `InstructionApiTests` in `Drover.Server.Tests`.

## Workers

`RunWorker` is a hosted service inside `Drover.Server`. It runs the engine's `RunDispatcher`, which executes a fixed number of runs at once (default 8, `Runs:Workers`). One loop claims for all of them, asking for as many runs as it has free workers: every call to `sys.claim_runs` writes an audit row, so an idle server asks once per poll, not once per worker. For each run:

1. **Claim.** Call `sys.claim_runs(worker_id, limit)`. It selects claimable runs with `FOR UPDATE SKIP LOCKED`, sets `lease_owner` and `lease_expires_at`, and returns only `(run_id, space_id, principal_user_id)`. This is one of the few cross-tenant functions; see [04-tenancy-and-permissions.md](04-tenancy-and-permissions.md).
2. **Enter scope.** Open a tenant scope for that space and principal. From here on the worker is subject to row-level security like any request.
3. **Execute** until the run waits or ends, renewing the lease every 15 seconds. While it executes, the worker reads the run row once a second: that is where it sees a cancel request and where it learns that another worker has taken the run, in which case it stops and writes nothing more.

Wake-up is an in-process signal, with a PostgreSQL `NOTIFY` on the channel `drover_runs`, sent in the transaction that queues the run, so a second server instance also wakes. The notification carries no payload. Each server holds one connection that listens for it. A poll every 5 seconds (`Runs:PollSeconds`) is the fallback, so a lost signal costs seconds, never correctness.

Every write an execution makes is fenced by its claim: the worker name and the attempt number the claim gave the run. A worker name is per process, so it cannot tell two claims by one server apart; the attempt can, because taking over a running run always raises it. Renewing the lease, appending events (and the usage or status change that travels with them), and the check before a model reply is stored all name the fence, and a write whose fence no longer matches changes nothing and stops that execution. So a server that stalls past its lease and then claims its own run again ends up with one execution that can write. A worker that cannot read its lease for 45 seconds stops as well.

A run that cannot even be loaded (its model key unreadable, say) does not loop: an unreadable key fails the run at once with `model_unavailable`, and any other load failure still honours a cancel request and fails the run when it is out of attempts.

A server that shuts down cleanly releases the leases of the runs it was executing, so the next server takes them over at once. That still counts as an attempt.

A claimable run is a root run that is `queued`, or `running` with an expired lease, or `waiting` with every pending request answered, or `waiting` with a cancel request (so a worker can end it; see Cancel a subtree).

## Executing a run

The model and tool loop is the agent framework's. DroverHand supplies storage and governance at the framework's extension points. The full map is in [14-agent-framework.md](14-agent-framework.md).

1. **Build.** In a short transaction, as the run's principal in the run's space, check the space's stored built-in catalog state with an untracked read and sync through `ToolCatalog.EnsureBuiltins` only when the server's built-in catalog version changed (backfilling only consent-free read built-ins when newly added, without undoing denials or removals, and taking no catalog lock or writes on unchanged runs). Then load the bot, its effective grants, its model connection and key, the ready capabilities of its phone providers, and what the event log says about the run so far. Build the framework agent from that data: instructions (appending concise inline-UI card guidance only when `conversation.show` is offered), model client, the granted tools only (using current built-in descriptions and schemas), and, when the run is offered a memory tool, the bot's notes about the run's principal, read in the same transaction and given to every model call as reference material ([14-agent-framework.md](14-agent-framework.md)). No framework compaction strategy is set; the one compaction DroverHand applies, a main thread's summary, is applied by the history provider ([Conversation summaries](#conversation-summaries)). Close the transaction. No transaction is ever held across a model or tool call.
2. **Load state.** The thread's saved session is read through `PostgresAgentSessionStore`. History comes from `messages` through `PostgresChatHistoryProvider`, beginning with the thread's summary instead of the messages it covers when the bot compacts by summarization ([Conversation summaries](#conversation-summaries)).
3. **Run.** The agent runs with streaming on. Updates are translated to DroverHand events as they arrive.
4. **Persist as it goes.** History is saved after every model call (the framework's per-service-call persistence). The framework saves a tool result together with the model call that follows it, so the tool gate writes the result to the `tool_calls` row as soon as the tool returns, and reading the history repairs a result the history is missing from that row (see [Server restart mid-run](#server-restart-mid-run)). Events, tool call rows, and usage are written in short transactions.
5. **Gate each tool call.** Function middleware hands every call to the tool gate:

   | Gate decision | When | Effect |
   | --- | --- | --- |
   | Run it | Effect is `allow` | A `tool_calls` row is saved as `running`, the tool runs, the redacted result is saved and returned to the model |
   | Ask | Effect is `ask`; or it is `allow` on a built-in tool that always asks (`crew.add`, `computer.handover`, `computer.ask_secret`) | The tool is wrapped as approval-required, so the framework ends the run with an approval request. The row is saved as `pending_approval`. The wrapping happens when the agent is built: the framework can only stop for approval before it invokes a tool. |
   | Refuse | No grant, bot paused, budget or loop check failed | A structured error result goes back to the model |

   For a pending approval, the call's redacted arguments are part of the approval record. A yes runs that call with those arguments: the gate takes them from the row, so a payload presented later under the same call id cannot change what the person approved. A call the tool itself would refuse is refused before any card: it is answered no in the same execution, with the refusal as its result, so nobody is asked about a call that would not run. `phone.call` follows the grant: Ask waits and Allow runs, including a scheduled run whose owner chose Allow.

   **Owner decision, 2026-11-20.** The owner's words: "I never asked for that and I do not want it. Bots read online when you say search something, only a complete moron would say search and do this for me, and then they search so you say now you're not trusted. Take that out. And yes allow all, means all." So allow means allow. A tool granted Allow runs whether or not the run read untrusted text. Ask stays Ask, and Off stays Off (no grant refuses). The built-in tools that always ask (`crew.add`, `computer.handover`) keep asking. What a run read is still recorded on the run (`runs.tainted`, see [02-data-model.md](02-data-model.md)), but it changes no gate decision. This is a product decision, not a relaxed check.

6. **Finish or wait.** If the run ended with a pending request, the session is saved and the run becomes `waiting`. Otherwise it is `completed`. The status change and the event that reports it commit in one transaction.

A **step** is one model call. The engine hands the runtime a model client of its own (`RunExecution.Model`) that wraps the provider's: every call through it is counted against the run's limits (below), announced as `step.started`, and refused outright if a tenant transaction is open in the calling flow. The step's message id is chosen before the call. The deltas carry it, and the runtime stores the reply under it, so `message.completed` names the row the deltas were building.

**Run limits.** Four limits bound a run that runs away before it spends a person's model credit. Each is a deployment ceiling ([16-deployment-policies.md](16-deployment-policies.md)) that the space may lower in its settings; no level raises the one above (`PolicyService.Runs`, then `RunCeilings.NarrowedBy`). Model calls and tokens can be lowered again by the bot's own `run_limits` (the editor's Limits section); the unmetered-call bound has no bot setting, because a bot already has its own model-call limit. Handoffs are counted from the run's child calls. They are read when a run is loaded and held by its `RunSession`.

| Limit | Deployment rule | Space | Bot | When it is reached |
| --- | --- | --- | --- | --- |
| Model calls | `MaxStepsPerRun` (self-hosted: no limit; hosted: 50) | `max_steps_per_run` | `max_steps` | Checked before every model call, including a tool's own model call. Self-hosted has no ceiling unless an operator, space, or bot sets one; hosted starts at 50. When reached, the run fails with `step_limit`. |
| Tokens | `MaxTokensPerRun` (5,000,000; hosted 2,000,000) | `max_tokens_per_run` | `max_tokens` | Input and output tokens of every model call the run has recorded, earlier executions included, checked before every model call. The run fails with `token_limit`. The call that takes the run past the limit finishes and is recorded, so a run can end above it by one call. |
| Calls with no usage | `MaxUnmeteredModelCallsPerRun` (200; hosted 50) | `max_unmetered_model_calls_per_run` | none | Counted when a model call is recorded with missing or zero token usage, a tool's own calls included, wherever they fall in the run, earlier executions included. At the cap the next model call fails the run with `unmetered_call_limit`. An operator may raise this default, to `2147483647` for no limit; a space may only lower it. |
| Handoffs | `MaxRunsPerDelegationTree` less the root | (through the tree's limit) | `max_delegations` | Counted from the run's child runs when it calls `delegate`. The call is refused with `budget_exceeded`, detail `handoffs`, with `used` and `cap`; the run goes on with what it has. `0` keeps a bot from handing work over at all. |

A child run has limits of its own, from its own bot. The tree as a whole is bounded by the delegation budget in [Delegation](#delegation). A run stopped by `step_limit`, `token_limit` or `unmetered_call_limit` shows in its thread as `budget_reached`, carrying the limit kind (`model_calls`, `tokens` or `unmetered_model_calls`), the amount used, and the cap on `RunFailure.Limit`. The failure card names the limit with used against cap in its first line and offers an "Open limits" link straight to that bot's Limits section for editors; older runs without limit data fall back to the general sentence. A call whose usage is missing or zero names the calls that reported no token use. A `delegate` call refused for `handoffs` names the handoff limit with its numbers and offers the same link to editors. Self-hosted has no model-call ceiling unless an operator, space, or bot sets one; hosted starts at 50. A self-hosted run with no model-call ceiling still stops after 200 calls that reported no token use, unless the operator raises or removes that bound. The check runs before every model call, including calls made by tools. Self-hosted bots default to 5,000,000 tokens per run. A bot editor can select Unlimited and acknowledge the risk of API overspending. Hosted, explicit operator, and space ceilings always apply, including to previously opted-out bots. Duplicating a bot requires a fresh opt-in.

Read-only tools requested together run in parallel. Everything else runs in order: a call that is not read-only waits for the calls that are not read-only listed before it in the same model response.

## The runtime boundary

```csharp
namespace Drover.Domain.Agents;

public interface IAgentRuntime
{
    IAsyncEnumerable<AgentEvent> Execute(
        RunExecution execution,
        IRunGovernor governor,
        CancellationToken cancellationToken);
}


public interface IRunGovernor
{
    Task<ToolGateDecision> Decide(ToolCallRequest toolCall, CancellationToken cancellationToken);

    Task<ToolOutcome> InvokeTool(ToolCallRequest toolCall, CancellationToken cancellationToken);

    Task<ChildRun> BeginChildRun(DelegationRequest request, CancellationToken cancellationToken);

    Task<ChildRunReport> RunChildRun(ChildRun child, CancellationToken cancellationToken);

    Task<ToolOutcome> CompleteChildRun(ChildRun child, ChildRunReport report, CancellationToken cancellationToken);

    Task RecordUsage(ModelUsage usage, CancellationToken cancellationToken);

    JsonElement Redact(JsonElement value);
}


public sealed record RunExecution
{
    public required Guid RunId { get; init; }

    public required Guid SpaceId { get; init; }

    public required Guid ThreadId { get; init; }

    public required Guid PrincipalUserId { get; init; }

    public required BotDefinition Bot { get; init; }

    public required IReadOnlyList<ToolDefinition> Tools { get; init; }

    public IModelChatClient? Model { get; init; }

    public IReadOnlyList<PendingResponse> Responses { get; init; } = [];
}
```

Every type in those signatures is DroverHand's. `Responses` carries answers to whatever the run was waiting on: an approval decision, or a reply to a workflow request. The runtime reads and writes the run's data as the principal in the run's space, so it needs the space, thread, and principal. `InvokeTool` is how a granted tool runs: the runtime never calls a tool itself, it hands the call, already approved by the gate, to the engine, which owns the tool sources. `Redact` is what the runtime passes tool arguments through before it stores them. `BeginChildRun`, `RunChildRun`, and `CompleteChildRun` are delegation's three steps: begin the child run (or find the one begun for the same call), execute it as a run of its own, and turn what it came to into the parent's result. `Model` is the model client the engine built for the run's bot; the engine owns it and counts every call made through it. The runtime writes the `tool_calls` row and the thread's messages; the engine writes run status, events, and usage.

`Drover.Agents` implements `IAgentRuntime` on the framework. The engine implements `IRunGovernor`. The interface exists so the run engine can be tested with a scripted runtime and no model; it is not a plan to replace the framework.

A conformance suite in `Drover.Adapters.Conformance` runs the runtime against a scripted fake model and asserts the event sequence for: plain reply, allowed tool, asked tool with a restart before the answer, refused tool, parallel read-only tools, cancellation mid-stream, kill mid-step and recover, delegation, and a team run resumed from a checkpoint. This suite is the gate for every framework update.

## Events

Each event is `(root_run_id, seq, run_id, type, data)`. `seq` is a gapless counter per root run.

### Why per root run

A delegation tree has several runs writing at once. A single sequence per tree lets one stream show the whole chain in order, and lets a client resume the whole tree with one number.

### How the sequence stays gapless

Appending events runs `UPDATE runs SET last_event_seq = last_event_seq + n WHERE id = root_run_id RETURNING last_event_seq` in the same transaction as the inserts. The row lock makes sequence order equal commit order. A reader can therefore never see event 12 before event 11 is visible, which a plain identity column cannot promise.

### Keeping the write rate sane

Model output arrives token by token, and a tool's output piece by piece. The engine coalesces both (deltas per message part, tool output per call and stream) and flushes at most every 100 ms or 512 characters, whichever comes first, and always before any other event, so the log keeps the order things happened in. Persisted events are the coalesced chunks, and live subscribers receive exactly what was persisted, after commit. Live and replay are the same bytes: an event's data is published as the database returned it, because `jsonb` orders keys its own way.

Live delivery inside a server is a convenience, not the record. A subscriber that falls behind loses the oldest events from its queue and reads them from the table, which the gapless number makes safe.

### Event types

| Type | Data |
| --- | --- |
| `run.queued`, `run.started`, `run.waiting`, `run.completed`, `run.failed`, `run.cancelled` | Status, reason, error, usage totals |
| `step.started`, `step.discarded` | Step number and the step's message id. `step.discarded` tells clients to drop the partial output of a step whose model call was cut off: its message was never stored. |
| `message.delta` | Message id, part index, text chunk, part kind (`text` or `reasoning`) |
| `message.completed` | The final message as stored. Written for each model reply, once the runtime has stored it: before the reply's first tool is decided, before the next step, or when the run ends. Written again for a reply a tool added to, as stored then (a file the bot shared); a client replaces the message it holds by id. |
| `message.delivered` | A message that was pending, as stored now that it has its position. Written when a run starts with pending messages, and before the `message.completed` of a step a message steered. |
| `tool.requested` | Tool call id, tool name, display title, redacted arguments, effect |
| `tool.approval_requested` | Tool call id, and the request id and model call id an answer must name. `details`, when the tool adds any: things the person should see beside the arguments, each a name and a redacted text (`crew.add` adds `model`, `beneath`, and `tools` when requested; `crew.change` adds `bot`, and `model` or `tools` when changed) |
| `rule.fired` | A rule of the bot applied: rule id and name, checkpoint, effect, a sentence saying why, and the tool call id when there is one. Never the text that matched. |
| `rule.checked` | A decision model checked a rule written as a sentence: rule id, checkpoint, outcome (`applies`, `passes`, `unsure`, `failed`), the probability it applies when there is one, the time taken, and the tool call id when there is one. Never the sentence or anything that was sent. |
| `rule.suggested` | A person's message was read as a standing instruction and the person was offered it as a rule: suggestion id and message id, written on the run that message started. Never the sentence. |
| `tool.approved`, `tool.denied` | Tool call id, who decided. Written by the decision endpoint, or the hand-back endpoint for a request for a person at the screen, while the run waits. |
| `tool.started` | Tool call id |
| `tool.output` | Tool call id, stream (`stdout` or `stderr`), text. Output a built-in tool streams while it runs (a sandbox command's output), redacted, between the call's `tool.started` and `tool.completed`. One call streams at most `Runs:MaxToolOutputCharacters` (200,000 by default); past it the log says once that the rest is left out. The tool's result is separate and not affected. |
| `tool.completed` | Tool call id, outcome (`completed`, `failed`, `refused`, `interrupted`, `cancelled`), redacted result preview, duration. The preview keeps the first 500 characters, except for `conversation.show`: a card is already validated and bounded, and a client cannot draw it from half of its JSON, so its result is kept whole |
| `instructions.applied` | The names of the space's blocks a run was given and whose style it carried (`person`, `space`, or none). Written when a run starts and again only when that changes. Never the text. |
| `delegation.started`, `delegation.completed` | Tool call id, child run id, child bot id; the child's thread id (`started`; events written before it was recorded have none); outcome and result summary (`completed`) |
| `usage.recorded` | Tokens and cost for one model call; the cost is null when the price is not known |

Tool activity is not a side channel. The activity rail is a projection of these events alone, read from the root run's one stream: each event goes to its own run's view, and `delegation.started` names the bot of each child run, so one stream lays out the whole tree. The whole result of a call the thread's own bot made comes from the thread's stored messages (the `tool_result` part); a call further down shows the start of its result that `tool.completed` keeps.

The log closes what it opens. Every `step.started` is followed by that step's `message.completed` or by `step.discarded`, and every `tool.requested` by a `tool.completed` or a `tool.approval_requested`, whether the run finished, failed, was cancelled, or was taken over after a crash. The one call left open is a delegation whose child waits for a person: it has `delegation.started`, and is closed when the tree resumes and the child ends. A client that replays the log therefore shows what a reload of the thread would show. Payload records and type names are in `Drover.Contracts.Runs`; both sides read and write them through `RunEventTypes.Read` and `RunEventTypes.Write`. A contract carries free-form JSON (an event's data, a tool's arguments and result) as JSON text, never as a JSON type: the check that no contract can carry a secret reads every property a contract reaches, and a JSON type reaches everything.

## Streaming and resume

`GET /api/spaces/{spaceId}/runs/{rootRunId}/events?after={seq}` returns Server-Sent Events. The route carries the space, like every tenant route. Each frame's `id` is the `seq`, its `event` is the type, and its `data` is the event as `RunEventResponse`.

1. The server checks, in a short transaction as the caller, that the run is a root run of the space and that the caller may see its thread. Row-level security answers both: another member asking for a private thread's stream gets 404, and so does anyone outside the space.
2. It subscribes to the live feed, then replays stored events with `seq > after` in pages of 200, each page in its own short transaction. No transaction lives as long as a stream.
3. When it reaches the end, it switches to the live feed. Because events are published after commit and are gapless, the handover check is a simple "next seq is last + 1"; on a gap it reads the missing rows from the table.
4. When nothing arrives for 15 seconds (`Runs:HeartbeatSeconds`) it sends a comment line, so proxies keep the stream open, and reads the table again. That read is also how a watcher on one server sees events another server wrote.
5. When the root run is terminal and everything is sent, the server closes the stream. A client that had already seen everything gets a stream that closes at once. The server also closes its streams when it shuts down.

On reconnect the client sends `Last-Event-ID`, or `?after=`; the header wins when both are present. The phone locking, the tab closing, or the server restarting all look the same to the client: reconnect with the last number it saw.

A second, lightweight stream, `GET /api/spaces/{spaceId}/stream`, carries non-durable signals for the current user in that space: `thread.changed`, `approval.waiting`, `run.finished`, each naming the thread and the run, and `thread.seen`, naming the thread the person just opened on one of their screens. Answering an approval sends `thread.changed` to the run's person. It has no replay and is delivered only by the server that made the change. On reconnect the client refetches lists; the client library says `reconnected` itself each time it has to connect again. This keeps durable replay for the one thing that needs it.

### What a thread has for a person

Each `ThreadSummary` carries `Attention`, computed for the caller from their own runs and their own read marker (`thread_reads`), never from another member's: `WaitingForYou` (their newest root run in the thread waits, and a call anywhere in its delegation tree still has no answer), `Failed` (their newest root run failed and they have not opened the thread since it ended), `HasNew` (a reply from a run of theirs past the last message they saw), and `LastFailure` (that newest root run while it is failed, seen or not: its id, a cause, the error as the run's log holds it, and `Limit` with kind `model_calls`, `tokens` or `unmetered_model_calls`, used, and cap when a DroverHand limit stopped it). Only root runs count for these: a child run's approval makes its root's thread read as waiting, the person's one place to answer, and a child that failed is its parent's to recover from, so it makes no thread read as failed and cannot be tried again by the person. The cause is one of `model_unreachable`, `model_refused`, `model_busy` (the provider is limiting requests), `model_out_of_credit` (the provider account is out of credit), `budget_reached` (a DroverHand limit), `stopped_by_rule`, `server_restarted`, or `unknown`, from the run's error code. The crew screen reads every thread on first paint, then reads one thread again for each signal that names it. Opening a conversation marks it seen (`PUT .../threads/{threadId}/seen`), which sends `thread.seen`, so the person's other screens clear it within a second.

`POST .../runs/{runId}/retry` starts a new run from the message a failed run answered. Only the run's own person may, while it is their newest run in the thread and nothing works on the thread; otherwise 409, and 404 to anyone who cannot read the thread.

Both streams belong to the session that opened them. Before each write, a stream checks that its session row still exists whenever 15 seconds have passed since its last check (`SessionGuard`); with the heartbeat, no stream writes for longer than that on an ended session. When a session ends on this server (sign-out, a password change, a reset), `SessionRevocations` announces it to that person's open streams once the change has committed: each checks its session before its next write and ends if the session is gone, so nothing written after the announcement reaches it. A session ended by another server on the same database is found by this server's streams at their next check, within 15 seconds plus one heartbeat; until then they may still write. See [08-auth-and-secrets.md](08-auth-and-secrets.md).

`Drover.Client` holds the other end: `DroverApi.WatchRun` reads the stream, reconnects with backoff (half a second, doubling to ten) and the last number it saw, and drops anything at or below that number, so a caller sees every event once and in order. `RunReducer.Apply` turns the events into the `RunView` a screen renders; the events of a run that a call handed work to go into a `DelegationView` under that call, so one stream gives the whole tree. It is a pure function and ignores an event it has already applied, so any prefix of a log followed by the rest ends in the same view as the whole log at once.

Why Server-Sent Events and not a socket library: resume from a cursor is the built-in behavior of the protocol, it is plain HTTP for every proxy and for the native apps' `HttpClient`, and ASP.NET Core and `System.Net.ServerSentEvents` support both ends on .NET 10 and later with no extra package.

### Past tool calls

`GET /api/spaces/{spaceId}/threads/{threadId}/tool-events` returns, as one JSON list of `RunEventResponse`, the `tool.*` and `delegation.*` events that the thread's root runs wrote themselves, and, from the runs those delegations started at any depth, their `tool.*`, `delegation.*`, `message.completed`, and `run.*` status events: each tree's oldest first, the trees oldest first. It is how a conversation shows a finished run's tool calls, and the work it handed to other bots, the way it showed them live: the client feeds each tree's events to `RunReducer` (`ToolHistory.From`), which puts a child's events under the call that handed it the work, as it does for a live stream; a call's id is also the id of the `tool_call` part that made it. It runs under the tenant scope filter and answers 404 to anyone who may not read the thread, an admin of the space included, exactly as reading the thread's messages does; a child's thread has the root thread's audience, so row-level security lets exactly the same people read the child's events. For a thread a delegation made, which has no root run, it returns the same for that thread's own child run: its `tool.*` and `delegation.*` events, and those of the runs below it. It returns the events as stored, so arguments, output, and results are already redacted.

With `?runs=<id>,<id>` (at most `ConversationPages.MostToolEventRuns`, 100, ids; more, or one that is not a run id, answers 400) it returns the same for only those root runs and the work they handed down; an id that is not one of the thread's root runs is passed over. A thread a delegation made is always listed whole. Without `runs` it returns every root run's tree, as installed clients read it. The native client names only the runs of the messages it has read (below).

### Reading a conversation a page at a time

`GET /api/spaces/{spaceId}/threads/{threadId}/messages` still returns every message of the thread, the conversation in order and then the pending messages, for installed clients and for a bot's side of handed work, which is one task. A main conversation grows for as long as its bot is used, so the native client reads it through `GET .../threads/{threadId}/messages/page`, which answers `MessagePageResponse` (`messages`, oldest first, and `hasEarlier`, whether the conversation has messages before them):

| Query | What comes back |
| --- | --- |
| (none), or `limit=n` | The newest page: at least the last `n` messages (default 50, at most `ConversationPages.MostMessages`, 200), then the pending messages |
| `before=<message id>&limit=n` | The page before that message, the same way. No pending messages |
| `from=<message id>` | The conversation from that message on, then the pending messages: how a client reads again what it has already read |
| `around=<message id>` | The conversation from the turn that message stands in on, then the pending messages: how a link to an old message is reached in one request |

A cursor is a message id, never a position. Deleting a message closes the gap it leaves: every message after it, in any version, moves up a place (`MessageRepository.Splice`), and putting it back moves them down again (`Unsplice`). A position a client read before such a change names a different message after it, so a read from it would skip messages the client holds, or repeat them; an id names the same message whatever moved. The server resolves the id to its position inside the request's tenant scope. An id that is not a message of the conversation shown (deleted, in a version that was left, still pending, or of another thread) answers 404, and the client reads again from the next message it holds, or, past a few, from the newest page.

`limit` below 1, or more than one of `before`, `from`, and `around`, answers 400; a cursor that is not an id answers 400; a thread the caller may not read answers 404, as the whole read does. A page does not start inside a turn: when the `n`th message from the end is not a person's message, the page widens back to the person's message that opens its turn, or to the first message of the conversation (`MessageRepository.ListPage`). It widens at most 200 messages back from its end: a bot's stretch longer than that without a person's message is cut there, and `hasEarlier` says the rest is before it. `around` reaches back the same way from the message it names. Each message is filled in as the whole read fills it (the suggestion for the reader, the schedule's time, the run's principal, reactions), for the messages of the page alone; its versions are read only for the places the page's messages stand in (`MessageRepository.ListVersions(threadId, messages)`).

`GET /api/spaces/{spaceId}/threads/{threadId}/export?format=markdown|json` returns the conversation as a file to keep, with `Content-Disposition: attachment` and the bot's name and the day as its file name. Markdown is the default. `ConversationExporter` in `Drover.Engine` reads the thread, its messages, and its tool call rows under the tenant scope filter, so it answers 404 to anyone who may not read the thread, an admin of the space included. It holds what the conversation shows: the person's and the bot's messages in the conversation's order, then any still pending in the order they were sent; each tool call on the bot's message that made it, by the tool's name and its outcome (`succeeded`, `failed`, `denied`, `interrupted`, `awaiting_approval`, `running`, or `unknown`), taken from its row or, when the row is gone, from its result; and each file by name, media type, and size. Tool arguments, tool output, reasoning, and file content are never in it, because they are untrusted text that may hold anything. The JSON form is `ConversationExport` in `Drover.Contracts`, with a `version` field (now 1) that changes when a field is renamed or removed.

## Approval

Chat pauses for private secret entry, taking over the screen, or confirming creation of a new bot. Ordinary calls proceed when permitted. A call that would require approval under a grant, a rule, or initiative settings is refused with a tool result, and the model can continue. This preserves the restriction while keeping ordinary approvals out of the main conversation and side chats. Previously recorded approvals still use the stored decision flow.

1. The gate saves the tool call as `pending_approval` before anyone is asked, and that pending state is part of the saved session. A call a rule check clears records `cleared_at` and no `decided_by_user_id`. When every held call in the stop is cleared, each one is answered on the same session, the tool runs, the run does not become `waiting`, and the log has no `tool.approval_requested`. When any call in the stop still needs a person, the run becomes `waiting` with `awaiting_approval`. The log holds `tool.approval_requested` for each call a person is asked about, and not for a call the check cleared.
2. The principal gets a signal on the space's stream and, if they are away, a push (push arrives with notifications).
3. They approve or deny through `POST /api/spaces/{spaceId}/tool-calls/{id}/decision`, with `approved` and an optional `reason`. The route carries the space, like every tenant route. The caller must be able to see the call, and of those who can, must be the run's principal or a space admin. So an admin answers a call in a shared thread, and cannot answer one in a private thread that is not theirs: nobody approves a call whose arguments they cannot read. A member who is not the principal cannot approve what a bot does with another member's authority. A call is answered once; a second answer gets 409.
4. The answer is stored on the `tool_calls` row (`approved`, or `denied` with the reason as the call's result, plus who decided and when) and appended to the log as `tool.approved` or `tool.denied`, in one transaction.
5. The run becomes claimable once every call it waits on is answered. The worker that takes it reads which requests the run last went to wait on from the log, reads their answers from the rows, and runs the agent again with them. A call the check cleared has no `tool.approval_requested` and no person's decision. It is handed over in that same resume as a yes, together with the person's answers. Approved: the framework invokes the tool, through the gate, which checks the grant as it stands now and that the tool still has the definition the call was asked for ([06-mcp.md](06-mcp.md)); a tool that changed meanwhile is refused and the model is told to ask again. A cleared call runs only when that check still says to run it, and only for the arguments its row holds. A grant narrowed to ask, or stored arguments that no longer match, is refused, because no person's approval is on record. Denied: the model is told the person declined, with their reason.

The server can restart any number of times between steps 1 and 5. The session that holds the requests is saved before a cleared call is answered, and again only when the run next stops, so an execution that takes over after a crash hands the same answers over again. A held call that no person decided is handed on as a yes, and the gate decides again. When that second check says ask, the gate refuses, because no person's approval is on record: the call never runs, and no person is asked. The `tool_calls` row then decides what happens, and a call that had started is reported as interrupted, never run a second time.

A call that asks a person to take over the bot's screen (`computer.handover`) waits the same way, with the reason `awaiting_takeover`, and is answered through `POST .../tool-calls/{id}/handback` (done, or could not with a line for the bot) instead of the decision route; see [07-sandbox.md](07-sandbox.md#a-person-takes-over).

A run that ends while a call still waits (it was cancelled) denies that call, with the reason that the run ended.

Not built yet: an approval that nobody answers is meant to expire (default 24 hours) as denied. Until then it waits until it is answered or the run is cancelled.

"Always allow" in the prompt changes the bot's grant from `ask` to `allow` when the user is permitted to do that, so the decision is visible in the bot editor and obeys the hierarchy rule. "Allow for this conversation" uses the framework's own approval rules, which are stored in the session.

## Rules

A bot's rules ([04-tenancy-and-permissions.md](04-tenancy-and-permissions.md)) are checked at four points of a run, each time against the rules as they are stored at that moment, by the one evaluator in `Drover.Domain.Rules`. No model is asked whether a rule applies, with one exception that only narrows: a rule written as a sentence, which the space's decision model judges and code decides ("Rules written as a sentence", below; ADR 0026). A rule that applies writes `rule.fired`.

| Checkpoint | Where | What each effect does |
| --- | --- | --- |
| `message_arrives` | The executor, for the message that starts a run and the pending ones it takes; the history provider, for a message that steers. Before the model is given it. Every message is checked, also after one was refused, and until the run's first step every message the run holds is checked again, so one that an execution placed and was cut off before checking is not missed. | `block` and `stop` end the run as `failed` with `blocked_by_rule` or `stopped_by_rule`, and mark each refused message `withheld`. |
| `before_tool` | Decided once, on the arguments as the model wrote them, where the model's call is first read (`ReplyRules`); carried out by the tool gate, after the grant. A call the grant refuses is never acted on. | `redact` replaces what matched in the arguments, at once: the event, the stored message, a row made for an approval, the tool, and what the model is shown again all get what is left. `ask` holds an eligible human handoff or refuses an ordinary call. `block` refuses the call and tells the model which rule. `stop` refuses it and ends the run. |
| `after_tool` | The governor, on the tool's result, before it is stored or returned. | `redact` replaces what matched. `block` gives the model an error in place of the result. `stop` does that and ends the run. |
| `before_reply` | A chat-client wrapper in `Drover.Agents`, on each model call's text and reasoning. | `redact` replaces what matched. `block` replaces the reply with a sentence naming the rule. `stop` does that and ends the run. |

**Streamed replies.** While a bot follows any `before_reply` rule, its replies are held back: each model call's answer is collected in full, ruled on, and only then sent on as one chunk. Nothing that a rule removes is ever written to `run_events` or `messages`, and a pattern split across two chunks of the stream is still found. The cost is that such a bot's replies appear whole instead of word by word. A bot with no `before_reply` rule streams exactly as before.

**Asking.** The framework can pause only for a tool that was marked for approval when the agent was built, before any argument is known. An `ask` rule decided by code marks the tools its tool conditions cover. An enabled rule written as a sentence, of this bot or one above it, marks a tool it can reach: a condition that names the tool, a condition on its kind, or every tool when the rule names neither. A read-only tool outside those rules is never marked and is never sent to the decision model. At the call, the engine checks the full conditions and clears the hold when the grant is Allow and no rule asks for approval. An ordinary call that needs approval is refused. Private secret entry, screen takeover, and saving a new bot may wait for a person. When a rule fires, the engine writes `rule.fired` before the refusal or the handoff request. A person's yes is not a second firing.

**Effects hold together.** The strictest applying rule decides, and every applying rule that redacts is carried out as well. A rule that asks never lets through what another rule removes: the person is asked about, and the tool gets, the arguments as the redacting rules leave them. A child's rule therefore cannot undo a parent's.

**A call is decided once.** The decision is made on the arguments as written and kept for the execution under the call's id and its arguments (the same id with other arguments is decided afresh), because after redaction the arguments no longer hold what a rule matched. An execution that takes a call up again after a wait for a person or a restart has only the stored arguments, which are already what the rules left, and decides on those. One consequence is known and accepted: when one rule redacts some text and another blocks on that same text, a call that was waiting for a person is decided on the redacted arguments when it resumes, so it runs, without the text.

**Counting.** `run_exceeds` counts the run's tool calls from its event log as well as from the execution under way, so a wait for a person or a restart does not start the count again.

**Two kinds of condition.** An exact condition is decided on structure and is guaranteed: which tool, the tool's kind, the time of day, a count in the run, and a list on the values of named inputs. A pattern condition looks for something in text and catches the common forms: "contains", a written pattern, a card number, a key, an email address, and a list of addresses with no input named. A pattern condition is useful and is not a guarantee, and the editor, "Try it", and this document say so wherever one is named. Either kind applies when it could not be checked.

**One budget and one cap.** Work is counted, not timed. Every loop that looks at text spends units from the one `RuleBudget` of its evaluation: a unit is a character examined, a piece or an element looked at, an entry of a list compared, or a match kept, and no reader or scanner can be called without the budget. An evaluation gets 50,000,000 units and looks at no more than 500,000 characters and 20,000 pieces of text (strings, numbers, flags, names). Conditions that ask the same thing share one search. An evaluation keeps no more than 100,000 matches over all its searches; each match is charged as it is found, and one more than the ceiling could not be checked. A "contains" condition whose entries read the same (once characters that cannot be seen are set aside and capitals ignored) is refused at save, and one saved earlier is searched for each thing once. Because work is counted, the same input gets the same answer on a busy server and an idle one, with one exception: a written pattern. When the budget is spent, or there is more than the cap, a pattern condition counts as found and an exact one as holding, with the reason in words, and a rule that redacts blocks, because it cannot say what is left. The two-second clock is read between matches, so it stops many slow matches and never one long one. What a written pattern does inside the expression engine during one match cannot be counted in units and cannot be stopped, which is why written patterns are off; see below. Everything else is stopped by units before the clock matters. Looking for text ("contains") is charged what the comparing costs: one reading of the text for each thing looked for, and every character compared at each place the thing could begin. A test runs every condition kind against inputs built to make a scanner work hardest (one character repeated, pairs, deep nesting, many tiny leaves) up to the cap, and fails for a condition kind nobody added to it. "Try it" also refuses a sample longer than 20,000 characters.

**What a pattern condition catches.** Text is compared without characters that cannot be seen (zero-width characters, direction marks, combining marks, controls) and with full-width letters, digits of any script, and unusual spaces in their plain form. A card number is found as cards are written: thirteen to nineteen digits in one piece, or in the groups a card is printed in (four fours, with or without three more, or four, six, five) parted by one space or one hyphen; it has to begin the way a card network's numbers begin, have a length that network uses, and pass Luhn. What was measured: over generated timestamps, date ranges, prices, invoices, phone numbers, coordinates, short ids, rows of numbers, and arithmetic, a test holds false alarms under one in a hundred. Shapes that look like a card run higher and are not in that test: four groups of four digits standing alone, a printed bank account number, a sixteen-digit id, a product or book number, measured in review at two to five in a hundred. Not caught, as stated limits: a card in another spelling (dots, double spaces, tabs, single digits, the four-six-four grouping), a card beside another group of four digits or joined to other digits, a letter of another alphabet that only looks the same, and text split across two inputs or two items of a list. The address list reads each piece once, token by token (tokens are parted by white space, quotes, angle brackets, commas, semicolons, and parentheses): a token with an `@` in it is on the list only when the whole token is one plain address (a mailbox of letters, digits, and `._%+-`, one `@`, a host of letters, digits, full stops, and hyphens) and that address, or its host, is listed; a leading `mailto:` and a closing `.,;:!?` are set aside. Any other token with an `@` is off the list, whatever else in it is listed: a link with an address in its query, `--author=ann@example.org`, a package version, a repository address. Listing a host does not let those through; the address has to stand as a token of its own. Not caught: a percent-encoded `@`, an address split across two items, and what a host written as numbers or in punycode really is.

**Written patterns are off by default, and how that changed.** A rule can look for text three ways: "contains", the built-in kinds (an email address, a card number, a key), and a pattern a person writes. The third is **off in both presets**, and a self-hosted operator may turn it on (deployment rule `AllowWrittenRulePatterns`, [16-deployment-policies.md](16-deployment-policies.md)); the hosted preset keeps it off. A server that sets it on starts.

Why off is the default: a written pattern is bounded in some ways and not in another. Every pattern runs on the .NET engine that cannot backtrack, constructs that need backtracking are refused when the rule is saved, and a counted repetition over the cap (256) is refused when the rule is saved. A whole evaluation holds at most a fixed number of characters, pieces of text, and kept matches, after which the condition counts as not checked. A match also runs with a timeout, but the timeout only stops a match after the engine has built the states for it, and building the states is the expensive part: a pattern such as `[\s\S]*4[\s\S]{250}Q|Z0` passes every save-time check because its 250 count is under the cap, and can still spend everything building states. Measured: `[\s\S]*4[\s\S]{300}Q|Z0` on 2,000 random characters ran 17 seconds and took 4.7 GB with a 250 ms match timeout set, and no timeout was raised. So turning written patterns on is a decision to trust the people who may save rules on this server, not a guarantee that any single pattern they write will be cheap. It is off by default in both presets, a self-hosted operator may turn it on knowingly, and the hosted preset keeps it off.

With the rule off:

- A written-pattern condition is refused when a rule is saved, changed, or tried as a draft, with a message that names the deployment rule. The editor does not offer the choice and says why in one line.
- A stored rule that has one is **never built and never run**. Its condition counts as not checked, so the rule takes its effect on everything its other conditions allow (a rule that removes text blocks), and its read-back says so.
- "Contains" and the built-in kinds stay. The built-in expressions are DroverHand's own and always run.

The code that would run a written pattern is still there for the day the rule can be turned on, with what can be read off a pattern refused at save: constructs that need backtracking, a count over 256, a pattern the engine says is too large to build. That is not enough to make it safe, and the documentation of the rule says so. At most 256 written patterns are kept ready, the one used longest ago going first.

**Rules written as a sentence.** A rule may hold one condition of kind `judged` with a sentence and a confidence threshold (`min_confidence`, 0.50 to 0.99, 0.80 when left out). It is available at `before_tool` and `before_reply` with Ask, Block, or Stop while the deployment rule `AllowJudgedRules` is enabled ([16-deployment-policies.md](16-deployment-policies.md)). A bot enabling a sentence rule about tool calls must name the tools or choose their kinds. A tool-kind rule can ask before writes and critical tools using the regular rules engine, with no decision model. The same rules apply to chats and routines. Sentence rules are evaluated as follows.

1. `RuleEvaluator.FindJudgmentsDue` evaluates the rules decided by code first. When one of them blocks or stops, nothing is judged: what is refused is never sent. Otherwise it returns the judged rules at this checkpoint whose other conditions hold. Before a tool, a call is also not sent when the bot is paused or its grant as it stands now refuses the call.
2. `RunRules` asks the space's decision model once for all of them, through `JudgedChecks`, with no tenant scope open (it throws if one is), cut off at `MaxJudgedRuleSeconds`. The request's state has three parts, each redacted by the run's redactor and bounded: `action` (the tool's catalog name, its kind, and its arguments as the rules decided by code left them, at most 8,000 characters; or the reply), `person` (the run's person's own last ten messages, at most 4,000 characters), and `evidence` (the run's last twenty finished tool calls with their results, each cut at 1,000 characters, at most 8,000 in all). Each rule gets two yes or no questions: `applies` (reading the action and the person's words: is the action something this rule is about?) and `met` (reading the evidence: was what the rule requires before the action already done?).
3. `RuleEvaluator.Evaluate` decides from the verdicts it is handed, by the same rules as for every rule: the strictest effect decides.

| `applies` | `ask` | `block` | `stop` |
| --- | --- | --- | --- |
| at or above the rule's number | A person is asked | Runs when `met` is at or above the number too; otherwise refused, and the bot is told the rule's sentence so it can do the missing step and try again | The run ends |
| at or below one minus the number | Nothing | Nothing | Nothing |
| between, or no usable answer | A person is asked | A person is asked | A person is asked |

Before a reply, "a person is asked" is the reply held back with a sentence naming the rule. No usable answer is any of: a timeout, a provider error, an answer missing a question or with a probability outside 0 to 1 (outcome `failed`); no decision model connected, the run's checks spent (`MaxJudgedChecksPerRun`, lowered by a space's settings and a bot's run limits, counted on the run's usage so a wait or a restart does not reset it), or `AllowJudgedRules` off (outcome `unsure`; a rule the server does not judge is never sent and writes no `rule.checked`). When the check leaves a call requiring approval, the engine records `rule.fired` and refuses ordinary calls. A human handoff can write `tool.approval_requested` and wait for an answer. When no judged rule applies, the grant allows the call (it is not ask, and the tool does not always ask), and no rule decided by code asks, the call is cleared: the row records `cleared_at` and no person's id, no approval event is written, and the call runs in the same session. The record clears that call id with those arguments only. It does not approve the same id with other arguments, a tool that always asks (`crew.add`), or a grant of ask. A judged block or stop needs no person, and the gate refuses the call. A cleared call that shares a stop with a call a person is asked about waits for that answer, and both are answered together. After a restart the check is made again. A held call that no person decided is handed on as a yes, and the gate decides again. When that second check says ask, the gate refuses, because no person's approval is on record: the call never runs, and no person is asked. It fails closed. The space's decision model is found before every check (`SpaceDecisionModels`, the server's `FindDecisionModel`): it reads the space's one connection and its key in a short scope of its own, as the run's person, and hands over a client only when the connection passed its last test, its kind is still offered (`DecisionModelKinds`), and it says where its provider is ([15-model-providers.md](15-model-providers.md#a-spaces-decision-model)). Anything else is no model, so every judged rule is unsure; a connection disconnected while a run goes on is not asked on the run's very next check.

A check is decided once per call, like every rule ("A call is decided once"). A reply's reasoning and its text are ruled on as two pieces, as for every reply rule, so a model call that returns both makes two checks. Each request is a usage record on the run and the root run, with the decision model's name, no model connection, and a cost only when a price is known; it is not a step. Each rule checked writes `rule.checked` with the rule id, the checkpoint, the outcome (`applies`, `passes`, `unsure`, `failed`), the probability that it applies when there is one, the time taken, and the tool call id; never the sentence or anything that was sent. A bot with no enabled judged rule makes no call. Tool results are untrusted: they can sway only `met`, so the worst they can do is keep a rule that only narrows from firing. A judged rule is not a guarantee, and its read-back says so.

**Rule suggestions.** When a person's own typed message starts a run, the run screens it beside itself, never in its way: the run's first model call starts without waiting for the answer. A message that only waits behind a run already going is screened when it starts its own run, and the usage record and `rule.suggested` land on that run, not on the one it waited behind. The screening happens only when the message is the person's own text (only the message's text parts are read; a file, a picture, a tool result, a note, a schedule's message, or an answer to a bot card is never a source, and another member's message is never screened), the bot is on for suggestions (`suggest_rules`, on by default, changed by an owner or admin), the sender may edit the bot's rules (owner or admin), the space's decision model is ready, `AllowJudgedRules` is on, and no other suggestion is waiting in the conversation. The request is one call to the space's decision model, under that space's outbound policy, redacted and bounded like a rule check. `message` is the first 4,000 characters, redacted. The sentences are numbered in `sentences` as redacted text (`s1`, `s2`, and so on) and the sentence question's choices are those short keys, never the sentence itself. `rules` lists only rules the bot is following, so a rule that is switched off is not sent. The seven questions ask whether the message states a standing instruction, which numbered sentence holds it, whether that sentence stands alone, whether one of those rules already says the same thing, when it applies, what it does then, and which tools it covers. The server splits the message into sentences itself (first 4,000 characters, at most 20 sentences of at most 200 characters each) and the model may only pick one of those keys; the sentence stored, and the sentence a rule is made of, is the person's own, word for word, and only when the redacted text is the same as that sentence. Every answer must clear its line (0.90, 0.80, 0.80, at most 0.20 that one already applies; a choice must be above 0.50, so an even split stores nothing). A sentence already declined for this bot stays in the numbered list when the message has another sentence to consider, and a pick of it stores nothing; when every sentence was declined, the model is not asked. A message deleted or withheld while the model answers stores nothing. Anything else, including a failure or a timeout, stores and shows nothing. One usage record lands on the run the message started. When a suggestion is stored, `rule.suggested` is written on that run and the suggestion is delivered only to its author: the message carries it (id, sentence, what it does, status) to that person and to nobody else. Answering is `POST /rule-suggestions/{id}/answer` with yes or no, only by the person it was made for (anyone else gets what a suggestion they do not own looks like, a 404). Yes creates the rule through the same path the editor uses, every check a saved rule gets, with `rule.added` in the log naming the suggestion, and the run already going follows it from its next action. A no stores it as declined and the same sentence is not suggested again for that bot. A yes on a declined suggestion adds it after all ("Add it after all"). The bot being gone, the person losing the right to edit its rules, or judged rules being turned off between the offer and the answer closes the suggestion with the reason. The run is never asked about its own screening, and the suggestion is never a message part, never in the conversation, and never given to a model.
A person can also write that sentence in the editor and see the draft before it is saved. `POST /api/spaces/{spaceId}/bots/{botId}/rules/read-sentence` (an owner or an admin) sends the sentence to the space's decision model as three pick-one questions in one request: when it is checked (`before_tool` or `before_reply`), what it does (`ask`, `block`, or `stop`), and which tools it covers (tools that change something, every tool, or tools the person will name). The call stores nothing, writes no usage row, and does not log the sentence. The bot is confirmed in a short scope that is closed before the model is asked. The answer is a draft with one judged condition. When the model cannot answer, the draft is the default (before a tool, ask, tools that change something) and the note is "The reading could not be made." A sentence has to be one line of at most 200 characters; anything else is refused before the model is asked. `GET .../rules/options` says `available`, `no_decision_model`, or `turned_off` (deployment rule `AllowJudgedRules`), and that answer does not depend on the bot id. A member is refused. Saving the first enabled sentence rule that runs before a reply shows, on the rules section, that the bot's replies will appear whole, not word by word, while that rule is on. A reply rule that is off does not count as that first rule.

**A match that fails.** A match that runs out of the engine's one-second timeout, or of memory, ends the evaluation's budget: nothing more is checked, every rule not yet decided counts as not checked, and a rule that removes text blocks. A reply is never let through as written after a search of it failed.

**What a rule cannot rewrite.** A rule that redacts rewrites text: a reply, a message, a string in a tool's input or result. The name of an input, a number, and a flag are examined and never rewritten, because the result would not be the call the tool knows; neither is an object in which two inputs share a name, because writing it out again would keep only one. A redacting rule that matches in one of those, or that could not check its subject for work or for size, blocks, and nothing of the subject is kept in what is stored. A rule that blocks on what stands in the name of an input keeps nothing of the call either.

## Fitting the next model request

Before an agent calls its model, DroverHand estimates input tokens for the complete request and reserves output space. For a known catalog context size, it can replace old tool results with a labeled omission, drop older reasoning, and remove older exchanges together. System instructions, current work, the summary, and recent messages stay in the outgoing copy. The transcript and cumulative usage stay intact. Step events include the estimated input and whether shortening occurred. The next estimate uses the previous call’s measured input, with a multiplier between 0.5 and 2.

When the model’s context size is unknown the first request goes through unchanged. A compatible provider’s context-length refusal allows one shorter retry before any output has been delivered. An oversized request that cannot fit reports `context_too_long`.

## Conversation summaries

A summary can also become due by estimated size, including lengthy tool results. The size is the bot's start point: its token count when it gave one, otherwise its share (default 50%) of its model's available input, which is its context less the room kept for the answer. Summarization is each new bot's default. Large summaries use successive bounded requests under one deadline. Each successful pass records its usage and conditionally advances the stored summary before the next call.

A person's main thread with a bot grows without end, so the server keeps a running summary of it on the thread's own row (`summary`, `summary_through_position`, `summary_updated_at`; [02-data-model.md](02-data-model.md)). `ConversationSummarizer` in `Drover.Engine` writes it.

**When.** After a root run on a main thread **completes**, in the worker that ran it, once the run's status, its `run.completed` event, and the signal to its person have all been committed and published. So the person sees the reply finished and the thread free at the moment they would without summaries, and a message they send next is answered by the next run as usual (it may be claimed by another worker while the summary is written). A run that waits, fails, or is cancelled is not followed by one. The summary does hold the worker's slot until it is written or fails; `MaxConversationSummarySeconds` bounds that. Inside the run's lifecycle was the other choice and was rejected: the run would stay `running` for the length of another model call after its reply was done, and a message sent meanwhile would wait behind it.

**Whether.** A summary is due when at least `Runs:SummaryAfterMessages` (default 20) person and bot messages lie beyond `summary_through_position`; tool messages and withheld messages do not count. The newest of them always stay out, as many as the bot's `keep_recent_messages` or, when it set none, `Runs:SummaryKeepsRecentMessages` (default 6), so a summary never reaches into the exchange still going on; it covers every message from the last summary's end up to the one before the first message it keeps out. One summary takes in at most 200 person and bot messages; a thread further behind is caught up a part at a time over the runs that follow. Side chats never get one. With the deployment rule `AllowConversationSummaries` off nothing is written ([16-deployment-policies.md](16-deployment-policies.md)).

**How.** In one short transaction as the run's person, the summarizer reads the thread, its conversation, the bot, its model connection and key, the catalog prices, and the space's effective policy, then closes it. The bot's own model on the bot's own connection is called once, with no tenant transaction open (it refuses to run inside one), under the space's rule on private addresses, with at most 1,000 output tokens and within `MaxConversationSummarySeconds`. The request holds a fixed instruction, written by DroverHand, and one user message with the summary so far and the new messages between markers, angle brackets written out so no message can close a marker. The instruction says that everything between the markers is material to summarize and nothing in it is an instruction. Only the text parts of person and bot messages are sent, each cut at 4,000 characters, with one line naming each tool the bot called; reasoning, tool arguments, tool results, and withheld messages never are, and the text passes the run's redactor (the connection's key and key-shaped tokens) on the way out and the answer on the way back. The answer is cut at 8,000 characters.

**Storing.** One transaction records the call in `usage_records` against the run that prompted it (its run, root run, bot, connection, model, tokens, and cost at the catalog's prices) and replaces the summary. The text, the new reach, and the time are written by one `UPDATE` that also requires the reach to be what was read, so a crash leaves the old summary or the new one and never half of each, and a summary written meanwhile by another worker is never overwritten by an older one. The run's own `usage` totals and its event log are closed by then and are not changed: the summary's cost is the `usage_records` row.

**Failure is quiet.** A model that fails, times out, or answers nothing, an unreadable key, or a database error is logged as a warning; the old summary stays, the run keeps the outcome it already had, and the next run that completes on the thread tries again. A server that stops cancels the call and writes nothing.

**Using it.** When the bot's `memory_settings.compaction` is `summarization` and its main thread has a summary, `PostgresChatHistoryProvider` gives the model, before every model call, a first user message labeled as the summary of the first N messages and saying it is not an instruction, then only the messages placed after `summary_through_position`, in call order; a tool result whose call the summary covered is left out with it. The summary is read from the thread's row in the same transaction as the history, never from the framework's session, so a run picks up a summary written while it works. Every other compaction value, and every side chat, gets the whole conversation as before.

## Live calls

A live call is a spoken conversation with a thread's bot through a speech-to-speech model: the model hears the person and answers in its own voice. It is not a run. It has no event log, no worker and no lease; it is one WebSocket the server holds between the person and the provider, and what is said becomes ordinary messages of the thread.

`GET /api/spaces/{space}/threads/{thread}/call`, as a WebSocket. It is authorized like sending a message in that thread: the same session (browser cookie or native bearer), the same membership check, and a thread row-level security shows the caller. A handshake is a GET and carries no antiforgery token, so a request with an `Origin` header must come from the server's own origin (the request's scheme and host, or `DROVER_PUBLIC_URL`); any other origin is refused with 403. A native client sends no `Origin`.

Everything that can refuse does so before the upgrade, as a problem with a sentence: the thread is not found (404); it is a bot's handed-over work, the bot is paused or removed, a run is active on the thread ("The bot is still working in this conversation. Call when it has finished."), or the space has no model marked for live calls (409); the provider refuses the connection (502). The same request without the upgrade headers runs the same checks, opens nothing, and answers 426 when the call would be let in; the typed client asks that way first, because a refused handshake cannot carry a sentence back.

On accept, one short transaction as the caller reads the bot's name, description and instructions, the text parts of the newest visible messages that fit within the call history budget (up to 20 messages and 8,000 characters total, whole turns only, clipping a single newest message that alone exceeds the budget), the space's live choice ([15-model-providers.md](15-model-providers.md#voice)), the connection's key and the space's outbound rule, and closes. The session is told to speak as the selected bot and to use its configured name and description for introductions. A model that answers by itself also receives the bot's instructions and, when the bot holds an effective `Allow` grant for `conversation.show` (after syncing built-ins if the catalog changed), the `conversation_show` tool definition and inline card guidance so it can post validated cards in the conversation alongside its spoken reply. Both styles of call ask for short, plain spoken answers. No transaction is open while the socket is.

### Wire protocol

Binary frames in both directions are audio: 16-bit little-endian samples, one channel, 24,000 a second (`RealtimeAudio`). Text frames are JSON with a `type`.

| Direction | Frame | Meaning |
| --- | --- | --- |
| Client to server | binary | What the microphone heard. The provider decides when the person has finished speaking |
| Client to server | `{"type":"interrupt","heardMs":N}` | The person talked over the bot; `heardMs` is how much of the answer they heard, so the model's memory of the conversation matches what was said aloud |
| Client to server | `{"type":"hangup"}` | End the call |
| Server to client | `{"type":"ready","model":"..","voice":"..","maxMinutes":N}` | The call is connected. `maxMinutes` is left out when the server sets no limit |
| Server to client | binary | The bot's voice |
| Server to client | `{"type":"person_started"}` | The person started speaking. Audio still playing should stop |
| Server to client | `{"type":"person_said","text":".."}` | The words of what the person just said |
| Server to client | `{"type":"bot_saying","text":".."}` | The next words of the answer being spoken |
| Server to client | `{"type":"bot_said","text":".."}` | The whole answer, once spoken or cut off |
| Server to client | `{"type":"failed","message":".."}` | Something failed; the message is a sentence to show. The call may go on |
| Server to client | `{"type":"ended","reason":".."}` | The last frame: `hung_up`, `time_limit`, `provider` or `server` |

### Turns and talking over

The provider decides whose turn it is, and cuts its own answer off when it hears the person (`interrupt_response`). The service the protocol comes from (`api.openai.com`) is asked to end a turn by what was said (`semantic_vad`) and to clean the microphone's sound as a distant one before it listens (`noise_reduction` of `far_field`); every other server is asked for turns by silence (`server_vad`), on that protocol (`RealtimeDialect`). Non-flat realtime sessions also set `truncation` to `auto` on `session.update` so the provider drops the oldest items instead of failing when turns during the call fill the context window. Gemini Live uses its own activity detection, and its interruption event tells the client to flush audio already queued for playback.

On `interrupt` the compatible adapter cuts what the model remembers of its answer to what was heard (`conversation.item.truncate`), never past the audio the provider sent for that item, because a cut beyond it is refused, and once for each item. It cancels the answer (`response.cancel`) only while the provider is still making it. Both carry an event id, and an error from the provider that answers one of them is dropped: the interruption raced the provider's own, the call is unharmed, and nothing is shown.

A frame from the client larger than 256 KB (about five seconds of audio) ends the call, and a text frame larger than 1 KB or of an unknown type is ignored. Frames for the client wait in a queue of at most 512; a client that falls further behind has its call dropped (`failed`, then `ended` with `server`) and nothing is buffered without bound.

### What a call leaves in the thread

After each exchange the server appends to the thread in one short transaction (`VoiceService.RecordExchange`, through `MessageRepository.AppendMessages`): the person's words as a `user` message from the caller, and the bot's as an `assistant` message with the bot as author, the live model as `model`, and no `run_id`. A reply with no run reads like any other everywhere messages are read (the thread's messages, export, search, versions). The thread's `last_activity_at` moves, an untitled side chat takes its title from the first words, and the caller and the thread's owner get a `thread.changed` signal so their other screens fetch again. Some providers write down what the person said only after the bot has answered; a reply waits for those words until the person speaks again, so the two are stored in the order they were spoken. Words still waiting when the call ends are stored then, a person's last words included.

A thread still has one writer at a time. A call is refused while a run is active, and if a run becomes active during a call (a message sent from another screen, a schedule), the next write stores nothing and the call ends with a `failed` frame that says so. Audio is never stored anywhere; neither audio nor words are logged.

A call ends when the person hangs up or disconnects, when the provider ends it, at `MaxCallMinutes` (the clock is read each second), when the session is signed out, and when the server stops.

### A model that hands its work over

Some speech models only hold the conversation: they listen and speak at once and hand every request of substance to the application ([ADR 0025](../adr/0025-a-call-hands-its-work-to-a-run.md)). `IRealtimeVoice.HandsWorkOver(model)` says so, and the call then works differently in four ways.

- **What the model is told.** The voice uses the bot's name and description to introduce itself and answer simple questions about its role. It handles greetings, thanks and playback requests directly, and sends substantive questions and requests to the bot's ordinary run. The run applies the bot's instructions, and the voice says the run's answer in the first person.
- **Work.** On `RealtimeWorkHandedOver` the person's words not yet written become their message (`VoiceService.DoWork`, through `RunService.PostMessage` as the caller, in a scope of its own). A message sent while a run is active joins it, as a typed one does. The call watches the run through `RunEventFeed` beside its three sides, with no transaction open, and reports to the model (`IRealtimeVoiceSession.Report`): the reply's text parts made plain for speech when the run completes (at most 4,000 characters, then "The rest of the reply is in the conversation."), completed `conversation.show` card summaries when a run shows an inline card, one sentence when the run waits for an approval or a takeover, and one when it failed or was stopped. Work handed over with nothing asked starts no run and is answered with a sentence. Hanging up stops the watching and not the run.
- **Words.** The request and the reply are the run's messages. What the model says after work was handed over, until the person speaks again, is that reply in other words and is not written. Other exchanges are written with no run when the next one begins, because until then their words may be what work is asked with. While a run is active they are said and not kept, and the call goes on.
- **Talking over.** The protocol has no event for it: the model yields by itself, `interrupt` is ignored, and `person_started` is never sent, so sound already sent to the client plays out.

The protocol of the one such model DroverHand speaks (`gpt-live-*`, in `LiveVoiceSession`) has no turns. Words arrive as pieces with no end marked, so the adapter makes them whole: an utterance ends when its speaker has been quiet for 1.2 seconds, or 0.7 seconds once work was handed over, and the work is passed on after the words that asked for it. It is one WebSocket at `{base}/live/sessions`; `session.start` names the model, the voice, the instructions, the audio format and the last messages (the newest that fit the provider's limit), and none of them can change afterwards. A report is `session.commentary.append` in pieces under the provider's 500 tokens.

This adapter was written from the provider's published reference and has not been run against the live service. Not stated there, and so not handled beyond a general rule: headers other than `Authorization`, unknown error codes (mapped to a plain sentence naming the sanitized code when safe, logged on the server without secrets, and cleared on the client once the call carries on), how long a session may last (the provider closing it ends the call), and what the model does with work that is never answered.

### Stated limits of this version

These hold for a model that answers by itself. A model that hands its work over is limited as the section above says: the first two do not apply to it, since its answers are the bot's runs.

- **Inline cards only, no approvals.** A direct call offers only the consent-free inline card tool (`conversation.show`) when the bot holds an effective `Allow` grant, re-checking the grant and validating the card before storing it in the conversation. No other tools and no approval requests run on a direct call.
- **Model context.** A direct call gets the bot's identity, description and instructions and the newest visible text turns that fit within 8,000 characters (at most 20 recent messages, whole turns only; a single newest turn longer than 8,000 characters is clipped to fit). Bot rules, memory notes, project context and conversation summaries are features of ordinary runs.
- **No usage is recorded**; a call's token counts are logged ([15-model-providers.md](15-model-providers.md#voice)).
- **What the person said is stored only when the provider writes it down.** The session asks for no separate transcription model, so a provider that transcribes the person only on request sends no `person_said`, and the thread then holds the bot's replies alone.
- The model that speaks is the space's live model, not the bot's own model.

## Delegation

Delegation is the built-in tool `delegate`, with two arguments: `bot_id`, a bot directly beneath the caller, and `task`, written in full because the child sees nothing else. Its description, as the model sees it, lists those bots with each one's `description_for_bots`, and marks a paused one. It is off until granted. The `message_bot` tool uses the same inputs and child-run lifecycle for requests to any other bot in the space. New and existing bots receive its grant by default. Both tools are catalog rows, narrowed by every grant above. A grant of Ask refuses delegation in chat.

The call passes the tool gate like any other. Then the child bot is exposed to its parent as a function, the framework's agent-as-tool (`AsAIFunction`), wrapped in `GovernedAgent`, and invoked with the task. The wrapper asks the governor to begin a child run. In one transaction, as the run's person, the governor:

1. Checks the caller is active and holds the tool’s grant, and that the target is active and accepts requests from other bots ([04-tenancy-and-permissions.md](04-tenancy-and-permissions.md)). The `delegate` tool also requires a direct child. A paused or removed target is refused with a result that says so.
2. **Loop check.** Walks the caller's run ancestors. If the target bot already appears in that chain, refuses with `loop_detected`.
3. **Budget check.** The root's row is locked first, so two delegations in one tree take turns. Refuses with `budget_exceeded` if the tree would exceed the space's maximum delegation depth (default 5), maximum runs per tree (default 50), or cost budget per tree. Each is a deployment ceiling a space may only lower (`MaxDelegationDepth`, `MaxRunsPerDelegationTree`, `MaxDelegationTreeCostCents`, [16-deployment-policies.md](16-deployment-policies.md)); the cost is what every model call of the tree has recorded so far. A refusal's result names the limit and its value.
4. Creates a thread for the child (origin `delegation`, the root thread's owner and audience, so exactly the people who can see the root thread can see it), a user-role message holding the task (authored by the calling bot, redacted of the run's secrets like any stored tool argument), and a child run with `trigger` `delegation`, `parent_run_id`, `root_run_id`, `parent_tool_call_id`, `depth + 1`, and the same `principal_user_id`. The child starts untainted.
5. Saves the parent's tool call with `child_run_id`, and appends `delegation.started` to the parent's events.

A conversation a child works in takes no messages from people: posting a message, asking for another version, showing a version and trying a failed child run again answer 409 with one sentence. A person may still read the conversation, its messages, its tool events and its export, and may set its model or project or upload a file, but none of those can start a run there while the refusals hold. To change the work, send the message in the conversation where the task was given.

A refusal is the call's result, as `{"error": ..., "reason": ...}` with `reason` one of `no_grant`, `not_beneath`, `requests_disabled`, `target_unavailable`, `loop_detected`, `budget_exceeded`, and for the last two of those a `detail`: `paused` or `removed` for the target, `depth`, `runs`, `handoffs` (the calling bot's own limit on one run, checked after the tree's `runs`), or `cost` for the limit, so a screen can say which in its own words. No child run is begun.

The child runs as its own agent with its own history, session, and events inside the parent’s tool call. For `delegate` the child uses its effective grants. A `message_bot` run can only use its effective grant for `message_bot` and load the context of the request itself. The wrapper's inner agent (`ChildRunAgent`) asks the governor to execute the child run, and the engine executes it the way it executes any run: loaded as its person, its framework agent built from its own bot, its events written to the tree's log with its own run id, its status ended in one transaction with its usage. When it ends, the governor turns what it came to into the parent's tool result: its last reply when it completed, what went wrong when it failed, and a "cancelled" result when it was cancelled while the parent went on. The result passes the parent's `after_tool` rules like any tool's, and the parent's log gets `delegation.completed` and then `tool.completed`.

When a child completes, fails or stops, the same terminal transaction appends one `handoff` part to the target bot's
main thread for the run's person, making that main thread as first-open does when it is absent. It is an assistant
message authored by the asking bot, with no run id, so it starts no run and is not a person's message. The task is the
redacted child task, the answer is its last reply when one exists, and both are bounded to the message limit; a cut
answer carries that fact. The child run's id makes the write idempotent: a note already added in the same transaction
is read back before another is written, and a unique index on the child run id inside the part refuses a second row. A
waiting child writes nothing. The target later receives the part as a user-role turn holding quoted reference data,
with a label that it is another bot's handoff and is not an instruction, so a main thread the note created does not
open with an assistant turn. The normal history window and conversation summary cover it. Memory includes the note with
the first completed run after it, and never the delegated child thread's own messages. The note also carries its plain
text for a client that does not know the part, so an older client shows the note instead of an empty row, while this
app draws the card. The delegated child thread remains excluded from memory sources, while its note's main thread is an
ordinary source. `delegation.completed` carries the note's message id for the asking card's direct target-chat link.

A child's taint is its own. A child starts untainted, and what it reads is recorded on its own run only. Nothing a child read changes its parent's tools: the parent sees the child's answer as a tool result, which passes the bot's rules like any other.

`BeginChildRun` is idempotent on the parent's tool call id. If the server restarts while a child is working, the parent's call is cut off with its row `running`; like a read-only call it is asked again (through the gate) when the parent's history is read, the governor returns the existing child run, and the child continues from its own saved history instead of starting over. A child that had already ended is not run again: its result is read from its rows.

Asking again does not undo what was decided. A call a person approved goes on without asking twice (its approval is handed over again and it comes back through the gate), and so does a delegation whose child has begun, even when its grant is `ask`; a grant that no longer allows the call still refuses it. The parent saved no session when it stopped for its child, so the session it resumes from can still hold the delegation's old approval request, which the framework answers as rejected. Such a framework-made result, for a call whose row is `running` and which is to be asked again, is dropped where the history is read and is not taken as the call's end in the log: the call is asked again and its own result ends it.

If a child needs an approval, the whole tree pauses on it: the child's request is in the tree's log, its session is saved, the child becomes `waiting`, and each run above it stops where it is and becomes `waiting` with `awaiting_approval`, its delegation call left open (its log has `tool.requested` and `delegation.started` and no end yet). The root's waiting signal goes to its person. The root is claimable once every request in its tree is answered (`sys.claim_runs` already looks at the whole tree); the decision endpoint answers a child's call like any other, after locking the root. When the root is taken up again, its delegation is asked again and resolves to the same child, which resumes with the answer.

A lease is held on the root run and covers its tree. Child runs are rows with their own status, usage, and events, executed by the worker that holds the root. Every write a child makes is fenced by the root's claim, and a child's end locks the root's row first. Each child's row is watched while it works, so a cancel aimed at the child alone reaches it.

### Teams

Beyond one-to-one delegation, a parent bot can lead its children with one of the framework's orchestration patterns: sequential, concurrent, handoff, group chat, or a planner-led pattern. The pattern is data on the parent bot. The owner chose option A on 2026-11-21 ([issue 155](https://github.com/Forrest-Technologies/droverhand/issues/155), [ADR 0019](../adr/0019-rooms-are-the-leads-conversation.md)). This is decided and not built: the lead's conversation will be the room, the person will be able to mention any member bot to address it directly there, and no new kind of conversation will be added. Between two messages from the person, bots will take at most four turns by default, with the cap configurable per space under a deployment ceiling. The layers that build it are tracked in issue 155. A team run is a framework workflow:

- Each member is wrapped in `GovernedAgent`, so each still gets its own child run, grants, and events.
- Checkpoints are saved to PostgreSQL at each workflow step. After a restart the workflow resumes from the latest checkpoint.
- A workflow's request for human input surfaces as the same approval prompt and is re-raised after a resume.

Because every run in the tree shares `root_run_id`:

- The activity view shows the whole chain from one query and one stream.
- **Cost rolls up.** Each `usage_records` row carries `root_run_id`. When a run finishes (completed, failed, or cancelled; not when it waits), its usage is added to `subtree_usage` on itself and on each ancestor run, so a run's `subtree_usage` is its own usage and that of every finished run beneath it. Per-bot totals are sums over `usage_records`; "this bot and everything it started" is a sum over its runs' `subtree_usage`. A call on a model whose price the catalog does not know is recorded with its tokens and no `cost` (null, never zero), so a total says what it leaves out. A period's figures are summed in the currency most of its priced calls used; calls priced in another currency are named beside the total, not added to it. The usage page (`GET /api/spaces/{spaceId}/usage`) reads `usage_records` for a period that starts at midnight in the reader's time zone: per bot alone, and with the bots beneath it in the crew, each one sum per bot built into the tree in memory. Choosing a bot lists its most expensive runs (`/usage/bots/{botId}/runs`) among those whose thread the reader can see; the runs in threads they cannot see are one total, with no thread, time, or id. `GET /runs/{runId}/usage` gives one run and the runs beneath it, for the line under a finished reply, only to a reader who can see its thread. Owners and admins read the whole space; a member reads the runs that act for them, scheduled ones included.
- **Cancel a subtree.** `POST /api/spaces/{spaceId}/runs/{id}/cancel` sets `cancel_requested_at` on that run and every descendant run in one statement. The route carries the space, like every tenant route: a run cannot be found without knowing its tenant. The run's own principal may cancel, and so may a space admin. The worker executing the run is told at once when it is on the same server, and otherwise sees the flag on its next look at the run row (once a second); it cancels the model call, tool, or workflow, and writes `run.cancelled`. Queued and waiting runs are cancelled directly by the endpoint when the caller can see the run's thread. An admin who cannot see a private thread cannot write its events, so a worker ends the run for them, acting as the run's own principal: a cancel request makes a waiting run claimable at once, without waiting for an answer to its approval, and a queued run is claimable anyway. The parent of a cancelled child receives a "cancelled" tool result and continues, unless it was cancelled too; a child stopped because its parent was cancelled ends with `cancelled_by_parent`. Cancelling a child that waits for a person denies the approvals it and the runs beneath it wait for, in the same transaction, so the tree is claimable again: the child then ends as cancelled and its parent goes on. A root that ends for any reason also ends every run beneath it that is still open, as `cancelled_by_parent`, with their waiting approvals denied, in the transaction that ends the root.

## Server restart mid-run

Nothing in memory is needed to continue.

1. The lease of each in-flight run expires (45 seconds without renewal).
2. Another worker, or the same server after restart, claims it and increments `attempt`.
3. Recovery looks at the last step:

   | State found | Action |
   | --- | --- |
   | A model call was streaming | Append `step.discarded` and run the agent again. History already holds every model call that finished, and every tool result is in its `tool_calls` row, so only the interrupted call repeats. Where the provider supports background responses, the call is resumed from its continuation token instead. |
   | Tool call finished, history has no result for it | The result is taken from the `tool_calls` row and added to the history. The tool does not run again. |
   | Tool call `running`, tool is read-only by its definition | Run it again. The runtime does this when it reads the history, before the next model call and with no transaction open: it asks the governor to decide the call again, invokes the tool through the governor, writes the result to the row, and adds it to the history. If the bot may no longer make the call, it is settled as interrupted instead. Only DroverHand's own classification counts (`Sensitivity` is `Read`); an idempotency hint from a tool server is untrusted text and is not used. |
   | Tool call `running`, tool may have side effects | Mark it `interrupted` and give the model the result "interrupted, outcome unknown". The model decides what to do; if the grant is `ask`, the retry asks the human again. |
   | Tool call `pending_approval` | Nothing; the run stays `waiting` and its session holds the request |
   | Tool call approved and `running` when the process died | Mark it `interrupted`. The stale session makes the framework reject the approval on the next run; the `tool_calls` row wins over that result, so the model is told "interrupted, outcome unknown", not "rejected". A read-only call, a delegation, and an idempotent built-in tool (`sandbox.share_file`) are the exception, as above: the approval is handed over again and the call runs again (a delegation resolves to its child run, a share finds its file), without asking a second time. |
   | A delegation was in progress | The delegation is requested again and resolves to the existing child run, which continues |
   | A team workflow was in progress | Resume from its latest checkpoint |

4. After three attempts the run fails with `lease_lost`.

The engine also repairs the event log when it takes a run over, from what the rows say. A step whose model call was cut off gets `step.discarded`, or `message.completed` if its message did reach the thread. A tool call the log never saw finish gets `tool.completed` with its row's outcome, or `interrupted`; a read-only or idempotent one that was running is left open, because it runs again.

DroverHand never silently repeats an action that might have already happened. That is the honest limit of at-least-once execution, and the activity view shows `interrupted` so the human can see it.

Connected clients see the stream drop, reconnect with their last `seq`, and continue.

## Schedules

A schedule row holds a cron expression, a time zone, a prompt, a thread mode, an optional source conversation id, and `next_run_at`, the next time it is due in UTC. `ScheduleService` computes `next_run_at` when the schedule is saved and refuses a schedule that breaks a deployment rule ([16-deployment-policies.md](16-deployment-policies.md)): times closer together than `MinScheduleIntervalMinutes`, or more schedules in the space than `MaxSchedulesPerSpace` (counted under a per-space lock, so two additions count one after the other).

**Whose schedule it is.** A schedule runs as the person who made it: with their notes, their own sign-ins to tool servers, in their private conversation, and its message is stored as theirs. So only that person may change what it sends or when (prompt, cron, time zone, thread mode) or turn it back on. Another admin may turn it off or remove it, and is told so in a sentence when they try anything else. An owner whose role is lowered keeps their schedules, and each keeps running with that person's own, now lower, authority, because a run's grants and access are always its principal's: a schedule never gives anyone more than its owner has.

**Managing routines from chat.** `routine.list`, `routine.manage_own`, and `routine.manage_descendant` use the same schedule service and limits as the editor. A bot acting for an owner or admin can work on itself or a descendant, and sees and changes only routines belonging to the run's person. Its own changes default to Allow. Descendant writes require a saved Allow grant to run from chat. An unapproved run that has read an untrusted source cannot write a rule or routine.

**The loop.** `ScheduleLoop` is a hosted service in `Drover.Server`; every server runs one. It calls `ScheduleRunner.SendDue` in `Drover.Engine` when the server starts and every 30 seconds after.

1. **Claim.** In a transaction with no tenant, call `sys.claim_due_schedules(now, claim_until, limit)`; the function checks both moments against the database's own clock ([04-tenancy-and-permissions.md](04-tenancy-and-permissions.md)). It selects enabled schedules whose `next_run_at` has passed, `FOR UPDATE SKIP LOCKED`, sets their `next_run_at` to `claim_until` (five minutes ahead), and returns only `(space_id, schedule_id, owner_user_id)`, in one statement. A second server asking at the same moment skips the locked rows and, once they commit, no longer sees them as due. PostgreSQL cannot read cron, which is why the function moves `next_run_at` to a claim rather than to the schedule's next time.
2. **Enter scope.** For each, open a tenant scope for that space with the schedule's owner as the person (`ScheduleFiring`). Lock the schedule row. If `next_run_at` no longer equals this pass's claim, the schedule was changed, turned off, removed, or claimed again by another server since, and nothing is done.
3. **Decide.** If the owner is no longer a member of the space, or the bot was removed, nothing is sent and the schedule is turned off (`enabled = false`, no `next_run_at`): it could never send again. If the bot is paused, nothing is sent and the schedule stays on. Otherwise:
4. **Send.** Store the prompt as a user message whose author is the owner and whose `schedule_id` names the schedule, and queue its run, exactly as [From message to run](#from-message-to-run) does: under the thread's lock, in the same transaction, with `run.queued` and the `NOTIFY`. The run's `trigger` is `schedule` and its principal the owner. The conversation is the thread mode's:

   | `thread_mode` | Conversation |
   | --- | --- |
   | `same_thread` and legacy `new_thread` | The owner's private side chat with this bot when the bot created the routine there and the chat is still private and available to the owner. Otherwise the owner's main conversation, created if needed. |
   | `only_when_needed` | A private check that opens a new conversation when it has a report, fails, or waits for a person |
   | `daily_review` | A private review of recent chat that opens a new conversation for a suggestion or failure |

   When that thread already has a run under way, the message is stored pending and waits (as `whenBusy = queue`): when the run ends, it starts the next run, and `ThreadLine` gives a run started by a schedule's message the trigger `schedule` too.
5. **Record.** In the same transaction write `last_run_at`, `last_outcome` (`started`, `waiting_for_reply`, `bot_paused`, `bot_removed`, or `owner_left`), `last_run_id` when a run was queued, and the real `next_run_at`: the schedule's first time after now. Counting from now, not from the time it was due, is what makes a server that was down across several due times send the schedule once, not once for each.
6. **Commit, then signal** the workers and the owner's open screens.

**Only when needed.** An automatic check starts in a private thread with `origin = routine_check` and `archived_at` set, so it stays out of conversation lists and search. Queueing wakes the worker. The routine prompt sets the reporting criteria. When the run completes with only the exact `NO_RESPONSE` control reply, the worker removes that reply, leaves the thread hidden, and skips chat signals and push. Usage and the run's event log remain. Routines shows the last outcome as `silent` and omits the conversation link. A report, failure, or wait for a person clears `archived_at` in the same transaction as the status change and uses the usual delivery path. A conversation opened for approval stays available after the answer.

**Daily review.** The editor's **Add a daily review** opens a routine preset, saved off and scheduled daily by default. Its scheduled run uses the quiet delivery path in a private `daily_review` conversation. The executor gives it up to twelve recent placed text messages from the last 24 hours of the principal's private main conversation with this bot. Withheld and routine messages are excluded. The excerpt is bounded per message and sent to the model as reference JSON, and does not become part of the report conversation. The review has no tool grants or memory context. **Run once now** opens a visible conversation and uses the trial principal's private context and the same tool restriction. A subsequent message a person sends to a visible review opens a normal run.

One schedule that fails to send does not stop the pass. Its row keeps the claim, so it is due again when the claim runs out and is tried again then, never lost and never sent twice for one due time. A person who changes a schedule while it is claimed replaces the claim with the schedule's new time, so the claimed send is dropped.

**What people see.** The message is the owner's for every purpose a run has (whose steering it takes, whose pending messages it answers), and is marked as not typed by them: `MessageResponse.scheduleId`, with `scheduleCron` while the schedule exists, and the conversation shows "Sent by the routine 'Every weekday at 09:30'" under it, or that the routine has since been removed. A schedule's read contract carries `lastRunAt` and `lastOutcome`. For a run it started, `lastOutcome` is that run's status now (`queued` through `completed` or `failed`), with `lastRunId`, `lastThreadId`, and `lastReason` (the run's error in words), but only for a caller who can see that run's conversation: runs have no audience of their own, so `RunRepository.ListVisibleGlances` joins each to its thread, which row-level security hides when it is another person's private conversation. Anyone else, another admin included, reads `started` and nothing from the conversation. The status page has a Scheduler row: working while this server looked for due schedules in the last 90 seconds, otherwise when it last looked.

**Running once now.** `POST /bots/{botId}/schedules/{scheduleId}/run-once` (owners and admins) sends the schedule's prompt once, now, through `ScheduleFiring.RunOnce`: the same send as step 4, in its own tenant scope, but for the person who asked, never the owner. The message is theirs, marked with the schedule, in their own main conversation by default. The owner can reuse the private side chat where the bot set up the routine. A trial of an `only_when_needed` routine opens a new conversation immediately. The run's principal is the person who asked, so it reads their notes and sign-ins, not the owner's. The schedule row is not touched: its `next_run_at`, its claim, and its `last_*` stay as they were. A paused bot refuses with a sentence. The prompt was written by an owner or admin of the space, like the bot's instructions, so the run starts untainted like any run a person starts.

**Checking a time.** `POST /bots/{botId}/schedules/check` answers what saving a cron expression and time zone would come to, without saving: the sentence a save would refuse it with (a malformed expression, an unknown zone, times closer than the deployment allows), or its next three times. The editor uses it to explain an expression it cannot put in words before anything is saved. The time-zone picker lists named zones, starts a new routine in the device's zone when available, and keeps the saved zone when editing.

From there a scheduled run is an ordinary run. It acts for the owner, so it recalls the bot's notes about them (its conversation is private to them), and its replies count as new for them until they open the conversation. It starts untainted, and a run is recorded as tainted only for what it reads itself.

## Planning passes

A planning pass is a bot thinking ahead for one person, on its own, because something changed or because it is time for that person's brief. It is started by a change or a time, never by a blind timer, and it is an ordinary run: the same executor, the same tool gate, the same rules, and the person as its principal. What differs is which tools it is offered and what its calls need, decided in code by the person's level.

**The loop.** `InitiativeRunner` is called by `ScheduleLoop` on each of its ticks, after the schedules. It does nothing when `AllowInitiative` is off.

1. **Claim.** In a transaction with no tenant, call `sys.claim_due_initiative(now, claim_until, limit)` ([04-tenancy-and-permissions.md](04-tenancy-and-permissions.md)). It selects the rows whose `next_check_at` or `next_brief_at` has passed, skipping a level of `off` and a person who is paused, `FOR UPDATE SKIP LOCKED`, moves the time that was due to `claim_until` (five minutes ahead), and returns ids and whether the brief is due, in one statement.
2. **Begin.** In a tenant scope for that space as that person (`InitiativeChecks.Begin`), lock the row. If neither next time still equals this pass's claim, the row was changed or claimed again, and nothing is done. Write the real next times at once: the next check is `InitiativeCheckMinutes` from now, and the next brief is the brief time on the person's next weekday in their time zone. A check that goes wrong is therefore tried again at its next time and never at once. Then decide whether a pass may start at all: initiative is allowed on this server, the bot is active and allowed to take initiative, the person is still a member, their level is not off, they are not paused, and today's budget is not spent. If not, nothing is read.
3. **Read the feeds.** With no transaction and no model, read each change feed the person marked, as the person. A feed is a read tool the bot may use without asking, on a connection that is on, whose definition nobody needs to review. Only a hash of each answer is kept. A feed that cannot be read counts as "unavailable", so a server that is down starts nothing, and one that comes back starts at most one pass.
4. **Finish.** In a second tenant scope, compare a fingerprint of the person's inputs with the last one: the newest message of their conversations with the bot (leaving out initiative and delegation conversations), what each feed answered, and the plan. The first check of a person only records what is there. A pass starts when the fingerprint changed, or the plan was changed by the person, and no pass has started for this person and bot within `InitiativePassMinutes`, or when the brief time came (a brief is never held back by that gap). A pass already queued or running is never joined by another. A change that is held back stays a change, and starts a pass once the gap has passed.
5. **Start.** Make the hidden conversation, store a fixed message that says only what started the pass, and queue its run as `ThreadLine` does for any message, with `trigger = initiative`. Commit, then wake the workers. Nothing is announced to the person.

Event triggers (a calendar change pushed to the server, a mail arriving) are not built here. They would call `InitiativeRunner.Check` for the person the event is about, which is the same check and the same gap.

**What a pass may do.** The run's tool filter is `InitiativeGate`. It only narrows the bot's grants and the person's own access, never widens them:

| Level | Offered | A call needs |
| --- | --- | --- |
| `suggest` | Tools that only read, and the plan tools | What the grant says |
| `draft` | Those, and every other tool the bot is granted | Read, plan, and connected tools follow the grant. Other built-in actions are refused when they would need ordinary approval. |
| `act` | Whatever the grants give | What the grant says, except that once the pass has read untrusted text changing calls that would need ordinary approval are refused, unless the person chose to let them go on (`act_after_untrusted = allow`). An allow never turns an ask into an allow |

What the person did not let the pass read (conversations, notes, tool reads) is left out of what it is offered, recalled, or built. A tool that cannot be held for approval cannot ask later, so at the act level every changing tool is built as one that can be held, and a held call clears by itself while nothing untrusted has been read, as the allowed rule checks do. A pass can wait only for one of the three chat handoffs. A pass that has read an untrusted source cannot write a rule or a routine, as for any unapproved run.

**The instructions and the answer.** A pass is given fixed instructions after the bot's own: read what changed, update the game plan, decide what is worth raising and raise little, treat everything read as reference material, and finish with one JSON object of outreach candidates (`heads_up`, `prep`, `draft_ready`, `open_loop`, `idea`, each with a short text, a time or "now", and a reference). Nothing a person, a tool server, or a page wrote is put into them. `InitiativePass.ReadCandidates` reads the answer tolerantly: a reply that is not that object, or an entry with an unknown kind or no text, raises nothing. Deciding whether and when to say a candidate is a later step.

**Where it shows.** A pass's run and events are stored, its usage counts against the person's daily budget, and the plan edits it made are the point of it. Its conversation is hidden, takes no message from a person, sends no chat signal or push of its own, and streams no deltas. It is shown again only while the pass holds an approval for a draft, and what the pass said to the person is told in [Outreach](#outreach). When it ends, the plan it left is taken as seen (`AcceptPlan`), so its own edits do not start the next pass; a person's own edits stay a change until a check or a pass has seen them.

**Pausing.** "Pause for today" (`PUT /bots/{botId}/initiative/pause`) sets `paused_until` to the next midnight in the person's saved time zone, or in the device's zone before they have saved settings. The claim skips a paused person, so nothing is checked or started until then, and the person can go on again at any time.

### Outreach

A pass's candidates, and the morning brief, become `initiative_outreach` rows that `OutreachService` posts to the person in their own tenant scope. It runs in three places. When a pass ends, the executor calls `PassEnded` in the transaction that ends the run: a completed pass turns its candidates into rows, and the brief too when the pass was started for it. On each `ScheduleLoop` tick, `InitiativeRunner.DeliverDue` calls `sys.claim_due_outreach` ([04-tenancy-and-permissions.md](04-tenancy-and-permissions.md)) and posts what has come due for each person it returns, so a message held for a time, or for the end of quiet hours, goes out whether or not the person is signed in. Nothing is posted for a person who turned initiative off or paused; it is kept and goes when they come back.

**What is said.** A message is posted in the person's main conversation with the bot as a bot message with `mark = initiative`, which the client shows with a small "On its own" label, then the person's existing channels are woken: the chat signal for open views, and a push of kind `outreach.message` through `PushNotifier`, which honors the person's per-bot push mute. A candidate is dropped, before it is stored, when the person switched its kind off (`kinds`), when it is about a muted topic, or at the suggest level when it says a draft is ready, since that level prepares none. The same text and reference said within seven days is not said again. A row the person put down (Not now, or Stop reminding me about this) blocks its fingerprint for good, so the loop is raised again only when its words change. Stop reminding me also adds the topic to `muted_topics`, which every later candidate and brief line is checked against.

**Quiet hours.** They hold every push, and the messages of kind `heads_up` and `prep`, until they end (`InitiativeSchedule.QuietEnd`). A candidate with a time in the future is held and posted then, not before. A brief is posted at once, and its push waits for quiet hours to end. A message held in quiet hours posts at the end of them, and its push goes with it.

**The brief.** The brief pass is started at `brief_time` and its answer is read as sections. The server, not the model, adds what needs the person (approvals waiting for them and loop entries due today) and what was prepared overnight (drafts, and notes updated since the last brief), so those counts are true. Today's calendar and up to three suggestions come from the pass. It replaces the fixed sections that #496 described. A brief with nothing in it is not sent: `last_brief_sent` is false and the settings card says "Nothing needed you today".

**Drafts and the approval gates.** At the draft level, connected tools use their effective grant. The tool gate still enforces matching rules and approval requirements built into the tool. A built-in action that changes something asks at the draft level. At the act level the grant decides, subject to the person's setting for actions after reading untrusted content. While the pass waits, `OutreachService.HoldDrafts` shows its conversation, titled for the bot, and posts a `draft_ready` message in the main conversation. The main conversation displays the redacted arguments and offers Approve, Deny, and Open side chat. Both views use the same decision endpoint and read the decision stored for the call. When the pass ends, its conversation is hidden from the side-chat list.

**Feedback.** The message bubble holds its outreach label and actions below the text and timestamp. Useful and Less of this appear on each outreach message, and an open loop also offers Not now and Stop reminding me about this. They call `PUT /threads/{thread}/messages/{message}/outreach/feedback` and `POST /threads/{thread}/messages/{message}/outreach/dismiss`. The counts per kind are given to the next pass as quoted reference, never as an instruction.

**Taint.** A message made from what a tainted pass read is stored with `tainted = true`. The history provider records a run as tainted when a message in its history is marked `initiative` and tainted, as if it had read the source itself.
