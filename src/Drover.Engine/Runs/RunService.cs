namespace Drover.Engine.Runs;

public enum PostProblem
{
    None,
    NotFound,
    Invalid,
    ReadOnly,
    Closed,
    NotPrincipal,
}

/// <summary>What posting a message came to: the stored message and its run, or why nothing was stored.</summary>
public sealed record MessagePost(Message? Message, Run? Run, PostProblem Problem = PostProblem.None, string? Detail = null);

public enum MessageSteerOutcome
{
    Done,
    NotFound,
    Forbidden,
    Conflict,
}

/// <summary>What promoting a queued message to steer an active run came to.</summary>
public sealed record MessageSteer(MessageSteerOutcome Outcome, Message? Message = null, string? Detail = null);

public enum CancelOutcome
{
    Requested,
    NotFound,
    Forbidden,
}

public sealed record RunCancel(CancelOutcome Outcome, Run? Run = null);

public enum RetryOutcome
{
    Queued,
    NotFound,
    Forbidden,
    NotRetryable,
    BotUnavailable,
    ReadOnly,
}

public sealed record RunRetry(RetryOutcome Outcome, Run? Run = null);

/// <summary>
/// Starting and stopping runs. Posting a message and cancelling open their own tenant scope, because both tell the
/// workers after the commit; their endpoints sit outside the scope filter. Reading a run happens in the scope the
/// filter opened.
/// </summary>
public sealed partial class RunService(
    ThreadRepository threads,
    MessageRepository messages,
    AgentSessionRepository sessions,
    BotRepository bots,
    FileRepository files,
    FileAbilityReader abilities,
    IOptions<DeploymentPolicyOptions> deployment,
    RunRepository runs,
    RunEventRepository events,
    ToolCallRepository toolCalls,
    CardAnswers cardAnswers,
    AccountRepository accounts,
    ThreadLine queue,
    InitiativeService initiative,
    RuleSuggestions suggestions,
    TenantScope scope,
    RunSignal signal,
    RunEventHub hub,
    UserSignalHub signals,
    TenantContext tenant,
    TimeProvider time,
    ILogger<RunService> logger)
{
    #region Private Fields

    public const int MaxMessageLength = 100_000;

    private const int TitleLength = 80;

    private const string CancelledBeforeApproval = "The run was cancelled before this call was approved.";

    private const string HandoffReadOnlyStart =
        "This is a bot's work on a task another bot handed over, so it is read-only.";

    private const string HandoffReadOnlyChange =
        "To change the work, send your message in the conversation where the task was given.";

    #endregion

    #region Properties

    public static string HandoffIsReadOnly => $"{HandoffReadOnlyStart} {HandoffReadOnlyChange}";

    #endregion

    #region Public Methods

    /// <summary>
    /// A run, for someone who may know about it: a person who can see its thread, or a space admin, who sees
    /// activity and cost without being able to read a private thread. For anyone else it is not found, so a run id
    /// tells a member nothing about another member's private thread.
    /// </summary>
    public async Task<Run?> FindRun(Guid runId, bool isSpaceAdmin, CancellationToken cancellationToken)
    {
        var run = await runs.FindRun(runId, cancellationToken);
        return run is not null && (isSpaceAdmin || await threads.FindThread(run.ThreadId, cancellationToken) is not null)
            ? run
            : null;
    }

    /// <summary>
    /// Stores the message and makes sure a run answers it, in one transaction; then wakes the workers. A thread runs
    /// one root run at a time. With none active, the message joins the conversation and a run is queued for it. With
    /// one active, the message is stored as pending and is never refused: it steers that run at its next step when
    /// <paramref name="steer"/> is set and the run acts for the sender, and otherwise waits for the run to end and
    /// starts the next one. A run only ever takes instructions from the person it acts for. Files go with the message
    /// only when the sender uploaded them to this thread, has not sent them yet, and the bot can open each one.
    /// References are resolved here, in the sender's scope, and stored as parts; an unusable reference refuses the
    /// whole message before anything is stored.
    /// </summary>
    public async Task<MessagePost> PostMessage(
        Guid threadId,
        string text,
        IReadOnlyList<Guid> fileIds,
        bool steer,
        Guid userId,
        CancellationToken cancellationToken,
        CardAnswer? answer = null,
        IReadOnlyList<MessageReferenceRequest>? references = null,
        QuoteRequest? quote = null)
    {
        references ??= [];

        if (quote is not null && answer is not null)
        {
            return new MessagePost(null, null, PostProblem.Invalid, "Only answer the fields shown on this card.");
        }

        if (answer is not null && (text.Length > 0 || fileIds.Count > 0 || references.Count > 0))
        {
            return new MessagePost(null, null, PostProblem.Invalid, "Send a card answer by itself.");
        }

        if (answer is null && FindInvalidRequest(text, fileIds, references) is { } invalid)
        {
            return new MessagePost(null, null, PostProblem.Invalid, invalid);
        }

        Message message;
        Run run;
        IReadOnlyList<RunEvent> appended = [];
        var startedHere = false;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var thread = await threads.GetThreadForUpdate(threadId, cancellationToken);

            if (thread is null)
            {
                return new MessagePost(null, null, PostProblem.NotFound);
            }

            if (IsHandoff(thread))
            {
                return new MessagePost(null, null, PostProblem.ReadOnly);
            }

            if (answer is not null)
            {
                var checkedAnswer = await cardAnswers.Check(threadId, userId, answer, cancellationToken);
                if (checkedAnswer.Problem is not PostProblem.None)
                {
                    return new MessagePost(null, null, checkedAnswer.Problem, checkedAnswer.Detail);
                }

                text = checkedAnswer.Words!;
                if (FindInvalidRequest(text, [], []) is { } invalidAnswer)
                {
                    return new MessagePost(null, null, PostProblem.Invalid, invalidAnswer);
                }
            }

            var bot = await bots.FindBot(thread.BotId, cancellationToken);
            var attached = await TakeFiles(thread, bot, fileIds, userId, cancellationToken);

            if (attached.Problem is not null)
            {
                return new MessagePost(null, null, PostProblem.Invalid, attached.Problem);
            }

            var referenced = references.Count == 0
                ? new ReferencedParts(null, null)
                : await ResolveReferences(text, references, cancellationToken);

            if (referenced.Problem is { } referenceProblem)
            {
                return new MessagePost(null, null, PostProblem.Invalid, referenceProblem);
            }

            var quoted = quote is null ? null : await ReadQuote(thread, quote, cancellationToken);
            if (quote is not null && quoted is null)
            {
                return new MessagePost(null, null, PostProblem.Invalid, "This message cannot be replied to.");
            }

            message = NewUserMessage(text, attached.Files, userId, answer, referenced.Parts);
            if (quoted is not null)
            {
                message.Parts = [quoted, .. message.Parts];
            }
            thread.LastActivityAt = time.GetUtcNow();

            if (await runs.FindActiveRun(threadId, cancellationToken) is { } active)
            {
                message.Steers = steer && active.PrincipalUserId == userId && active.CancelRequestedAt is null;
                messages.AddPending(thread, message);
                run = active;
            }
            else
            {
                if (bot is not { Status: BotStatus.Active })
                {
                    return new MessagePost(null, null, PostProblem.Invalid, "This bot is paused or removed, so it cannot answer.");
                }

                await messages.AppendMessages(thread, [message], cancellationToken);
                TitleFromFirstMessage(thread, ChooseFirstTitle(text, attached.Files, referenced.Parts));
                (run, appended, _) = await queue.Queue(thread, message, userId, cancellationToken);
                startedHere = true;

                if (thread.AudienceUserId == userId)
                {
                    await initiative.Enroll(bot, userId, cancellationToken);
                }
            }

            foreach (var file in attached.Files)
            {
                file.MessageId = message.Id;
            }

            await work.Commit(cancellationToken);
        }

        hub.Publish(run.RootRunId, appended);
        signal.Wake();
        Tell(run, UserSignalKinds.ThreadChanged);

        // Screening belongs to the run this message started. A message that only waits behind another run is screened
        // when that run ends and this one is queued.
        if (startedHere)
        {
            suggestions.ScreenLater(message, run);
        }
        logger.LogInformation("Message {MessageId} stored for thread {ThreadId}; run {RunId} answers it", message.Id, threadId, run.Id);
        return new MessagePost(message, run);
    }

    /// <summary>
    /// Promotes one of the caller's queued messages to steer the named run at its next step. The thread lock keeps
    /// this transition ordered with a worker taking pending messages or ending the run. Repeating the same promotion
    /// while that run remains active is harmless.
    /// </summary>
    public async Task<MessageSteer> SteerMessage(
        Guid threadId,
        Guid messageId,
        Guid runId,
        Guid userId,
        CancellationToken cancellationToken)
    {
        Message message;
        Run run;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var active = await runs.GetRunForUpdate(runId, cancellationToken);
            var thread = await threads.GetThreadForUpdate(threadId, cancellationToken);
            var found = thread is null ? null : await messages.GetMessageForUpdate(messageId, cancellationToken);

            if (thread is null || found is null || found.ThreadId != thread.Id || found.Role is not MessageRole.User)
            {
                return new MessageSteer(MessageSteerOutcome.NotFound);
            }

            if (found.AuthorUserId != userId)
            {
                return new MessageSteer(MessageSteerOutcome.Forbidden);
            }

            if (IsHandoff(thread))
            {
                return new MessageSteer(MessageSteerOutcome.Conflict, Detail: HandoffIsReadOnly);
            }

            if (found is not
                {
                    Position: null,
                    RunId: null,
                    ScheduleId: null,
                    Mark: null,
                    Withheld: false,
                    ShelvedAt: null,
                    DeletedAt: null,
                })
            {
                return new MessageSteer(
                    MessageSteerOutcome.Conflict,
                    Detail: "This message is no longer waiting to be sent.");
            }

            if (active is null || active.ThreadId != thread.Id)
            {
                return new MessageSteer(MessageSteerOutcome.NotFound);
            }

            if (active.ParentRunId is not null
                || active.Status is not (RunStatus.Queued or RunStatus.Running or RunStatus.Waiting)
                || active.CancelRequestedAt is not null)
            {
                return new MessageSteer(
                    MessageSteerOutcome.Conflict,
                    Detail: "That run is no longer available to steer.");
            }

            if (active.PrincipalUserId != userId)
            {
                return new MessageSteer(MessageSteerOutcome.Forbidden);
            }

            found.Steers = true;
            message = found;
            run = active;
            await work.Commit(cancellationToken);
        }

        Tell(run, UserSignalKinds.ThreadChanged);
        logger.LogInformation("Message {MessageId} now steers run {RunId}", message.Id, run.Id);
        return new MessageSteer(MessageSteerOutcome.Done, message);
    }

    /// <summary>
    /// Asks a run and the runs below it to stop. The run's own person may, and so may a space admin. A run no worker
    /// holds (queued or waiting) is ended here and now when the caller can see its thread. Any other is ended by a
    /// worker acting as the run's own person: a running one within its watch interval, and one whose private thread
    /// the caller cannot see as soon as a worker claims it, which a cancel request makes possible at once.
    /// </summary>
    public async Task<RunCancel> Cancel(Guid runId, Guid userId, bool isSpaceAdmin, CancellationToken cancellationToken)
    {
        Run? run;
        IReadOnlyList<RunEvent> appended = [];
        QueuedRun? next = null;

        await using (var work = await scope.Begin(cancellationToken))
        {
            run = await runs.GetRunForUpdate(runId, cancellationToken);

            if (run is null)
            {
                return new RunCancel(CancelOutcome.NotFound);
            }

            // Run first, thread second: the order a worker takes the same two locks in when it ends a run.
            var thread = await threads.GetThreadForUpdate(run.ThreadId, cancellationToken);

            if (thread is null && !isSpaceAdmin)
            {
                return new RunCancel(CancelOutcome.NotFound);
            }

            if (run.PrincipalUserId != userId && !isSpaceAdmin)
            {
                return new RunCancel(CancelOutcome.Forbidden);
            }

            if (run.Status is RunStatus.Completed or RunStatus.Failed or RunStatus.Cancelled)
            {
                return new RunCancel(CancelOutcome.Requested, run);
            }

            await runs.RequestCancel(runId, cancellationToken);
            run.CancelRequestedAt ??= time.GetUtcNow();

            if (run.ParentRunId is not null)
            {
                await DenyWaitingApprovalsBeneath(run, cancellationToken);
            }

            if (run is { Status: RunStatus.Queued or RunStatus.Waiting, ParentRunId: null } && thread is not null)
            {
                run.Status = RunStatus.Cancelled;
                run.StatusReason = RunReasons.CancelledByUser;
                run.FinishedAt = time.GetUtcNow();
                await runs.AddToSubtreeUsage(run.Id, run.Usage, cancellationToken);
                appended = [.. await events.Append(run.RootRunId, thread, [CancelledEvent(run)], cancellationToken), .. await queue.EndOpenDescendants(run, cancellationToken)];
                next = await queue.RunEnded(run, thread, cancellationToken);
            }

            await runs.SignalWorkers(cancellationToken);
            await work.Commit(cancellationToken);
        }

        signal.RequestCancel(runId);
        signal.Wake();
        hub.Publish(run.RootRunId, appended);

        if (appended.Count > 0)
        {
            Tell(run, UserSignalKinds.RunFinished);
        }

        if (next is not null)
        {
            hub.Publish(next.Run.RootRunId, next.Events);
            Tell(next.Run, UserSignalKinds.ThreadChanged);

            if (next.Trigger is { } trigger)
            {
                suggestions.ScreenLater(trigger, next.Run);
            }
        }

        logger.LogInformation("Cancel requested for run {RunId}; status is now {Status}", runId, run.Status);
        return new RunCancel(CancelOutcome.Requested, run);
    }

    /// <summary>
    /// Starts a new run from the message a failed run answered. Only the run's own person may, only while it is the
    /// newest run of theirs in the thread, and only while nothing else works on the thread: a failure that something
    /// came after is history, not something to try again.
    /// </summary>
    public async Task<RunRetry> Retry(Guid runId, Guid userId, CancellationToken cancellationToken)
    {
        QueuedRun queued;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var failed = await runs.FindRun(runId, cancellationToken);
            var thread = failed is null ? null : await threads.GetThreadForUpdate(failed.ThreadId, cancellationToken);

            if (failed is null || thread is null)
            {
                return new RunRetry(RetryOutcome.NotFound);
            }

            if (IsHandoff(thread) || failed.ParentRunId is not null)
            {
                return new RunRetry(RetryOutcome.ReadOnly);
            }

            if (failed.PrincipalUserId != userId)
            {
                return new RunRetry(RetryOutcome.Forbidden);
            }

            var facts = (await threads.ListFacts([thread.Id], userId, cancellationToken))[thread.Id];
            var trigger = failed.TriggerMessageId is { } messageId ? await messages.FindMessage(messageId, cancellationToken) : null;

            if (failed.Status is not RunStatus.Failed || facts.NewestRun?.Id != failed.Id || trigger is null
                || await runs.FindActiveRun(thread.Id, cancellationToken) is not null)
            {
                return new RunRetry(RetryOutcome.NotRetryable);
            }

            if (await bots.FindBot(thread.BotId, cancellationToken) is not { Status: BotStatus.Active })
            {
                return new RunRetry(RetryOutcome.BotUnavailable);
            }

            thread.LastActivityAt = time.GetUtcNow();
            queued = await queue.Queue(thread, trigger, userId, cancellationToken);
            await work.Commit(cancellationToken);
        }

        hub.Publish(queued.Run.RootRunId, queued.Events);
        signal.Wake();
        Tell(queued.Run, UserSignalKinds.ThreadChanged);
        logger.LogInformation("Run {RunId} was tried again as run {RetryRunId}", runId, queued.Run.Id);
        return new RunRetry(RetryOutcome.Queued, queued.Run);
    }

    #endregion

    #region Private Methods

    /// <summary>A conversation a bot works in for another bot takes no messages from people.</summary>
    private static bool IsHandoff(ChatThread thread) => thread.Origin is ThreadOrigin.Delegation or ThreadOrigin.Initiative;

    /// <summary>
    /// A child run that waits for a person holds its whole tree. When it is cancelled, the approvals it and the runs
    /// beneath it wait for are denied, so the tree can be taken up again: the child then ends as cancelled, and the
    /// run above it gets a "cancelled" result and goes on.
    /// </summary>
    private async Task DenyWaitingApprovalsBeneath(Run child, CancellationToken cancellationToken)
    {
        foreach (var run in await runs.ListSelfAndDescendants(child.Id, cancellationToken))
        {
            if (run.Status is not RunStatus.Waiting)
            {
                continue;
            }

            foreach (var call in await toolCalls.ListPendingApprovals(run.ThreadId, cancellationToken))
            {
                ToolDecisions.Expire(call, CancelledBeforeApproval, time.GetUtcNow());
            }
        }
    }

    /// <summary>Hints to the run's own person, on any of their screens, that the thread changed.</summary>
    private void Tell(Run run, string kind)
    {
        if (tenant.SpaceId is { } spaceId)
        {
            signals.Publish(spaceId, run.PrincipalUserId, new UserSignal(kind, run.ThreadId, run.Id));
        }
    }

    private Message NewUserMessage(
        string text,
        IReadOnlyList<StoredFile> attached,
        Guid userId,
        CardAnswer? answer,
        IReadOnlyList<MessagePart>? referenced)
    {
        var words = referenced is { Count: > 0 } ? referenced : BuildTextPart(text);
        return new()
        {
            Role = MessageRole.User,
            AuthorUserId = userId,
            Parts =
            [
                .. words,
                .. attached.Select(file => file.ToPart()),
                .. answer is null
                    ? Array.Empty<MessagePart>()
                    : [new AnswerPart(answer.ToolCallId, answer.Choices, answer.Text, answer.Values, answer.OtherFields)],
            ],
            CreatedAt = time.GetUtcNow(),
        };
    }

    private static IReadOnlyList<MessagePart> BuildTextPart(string text) =>
        string.IsNullOrWhiteSpace(text) ? [] : [new TextPart(text)];

    /// <summary>
    /// Why the request cannot be a message, before anything is read: no words, files, or references, too long, too
    /// many files, or a reference whose span does not match the text.
    /// </summary>
    private string? FindInvalidRequest(
        string text,
        IReadOnlyList<Guid> fileIds,
        IReadOnlyList<MessageReferenceRequest> references)
    {
        if (text.Length > MaxMessageLength
            || (string.IsNullOrWhiteSpace(text) && fileIds.Count == 0 && references.Count == 0))
        {
            return $"Write a message of up to {MaxMessageLength} characters.";
        }

        if (FindReferenceProblem(text, references) is { } referenceProblem)
        {
            return referenceProblem;
        }

        if (fileIds.Count > deployment.Value.Rules.MaxFilesPerMessage)
        {
            return FileWords.TooMany(deployment.Value.Rules.MaxFilesPerMessage);
        }

        return fileIds.Distinct().Count() != fileIds.Count ? "The same file is attached twice." : null;
    }

    /// <summary>
    /// The files to send, tracked and in the order asked for: each one the sender's own, uploaded to this thread, not
    /// sent before, and one the bot can open now. Row-level security has already hidden any file the sender cannot see.
    /// </summary>
    private async Task<AttachedFiles> TakeFiles(
        ChatThread thread,
        Bot? bot,
        IReadOnlyList<Guid> fileIds,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (fileIds.Count == 0)
        {
            return new AttachedFiles([], null);
        }

        var found = await files.GetFilesForUpdate(fileIds, cancellationToken);
        List<StoredFile> ordered = [.. fileIds.Select(id => found.FirstOrDefault(file => file.Id == id)).OfType<StoredFile>()];

        if (ordered.Count != fileIds.Count
            || ordered.Any(file => file.ThreadId != thread.Id || file.MessageId is not null || file.CreatedByUserId != userId))
        {
            return new AttachedFiles([], "A file on this message is not one you attached in this conversation, or it was sent already. Attach it again.");
        }

        if (bot is null)
        {
            return new AttachedFiles([], "This bot is paused or removed, so it cannot answer.");
        }

        var can = await abilities.Read(bot, thread, cancellationToken);
        var refused = ordered
            .Select(file => (file.Name, Refusal: FileUses.RefusalFor(FileInspector.KindOf(file.ContentType), can)))
            .FirstOrDefault(pair => pair.Refusal is not null);

        return refused.Refusal is { } refusal
            ? new AttachedFiles([], $"{refused.Name}: {FileWords.CannotOpen(refusal, bot.Name)}")
            : new AttachedFiles(ordered, null);
    }

    /// <summary>
    /// What a new side chat may be named after: the person's words, else a file's name, else the title of the
    /// conversation they brought in. A main thread is the bot's conversation and takes no title.
    /// </summary>
    private static string? ChooseFirstTitle(
        string text,
        IReadOnlyList<StoredFile> attached,
        IReadOnlyList<MessagePart>? referenced)
    {
        if (!string.IsNullOrWhiteSpace(text))
        {
            return text;
        }

        if (attached.Count > 0)
        {
            return attached[0].Name;
        }

        return referenced?.OfType<ThreadReferencePart>().FirstOrDefault()?.Title
            ?? referenced?.OfType<BotMentionPart>().FirstOrDefault()?.BotName;
    }

    private static void TitleFromFirstMessage(ChatThread thread, string? text)
    {
        if (!thread.IsMain && !string.IsNullOrWhiteSpace(text))
        {
            var trimmed = text.Trim();
            thread.Title ??= ThreadService.Shorten(trimmed[..Math.Min(trimmed.Length, TitleLength)]);
        }
    }

    private static NewRunEvent CancelledEvent(Run run) =>
        RunEventWriter.Event(
            run.Id,
            RunEventTypes.RunCancelled,
            new RunStatusChanged(RunStatus.Cancelled.ToWireName(), run.StatusReason, null, run.Attempt, run.Usage.ToTotals()));

    #endregion

    #region Nested Types

    private sealed record AttachedFiles(IReadOnlyList<StoredFile> Files, string? Problem);

    #endregion
}


/// <summary>The short codes that explain a run's status, from docs/architecture/03-run-lifecycle.md.</summary>
public static class RunReasons
{
    #region Reasons

    public const string AwaitingApproval = "awaiting_approval";

    /// <summary>The run waits for a person to take over its bot's screen and hand it back. The screen is held till then.</summary>
    public const string AwaitingTakeover = "awaiting_takeover";

    public const string StepLimit = "step_limit";

    /// <summary>The run used as many tokens as one run may. It is checked before each model call, so the last call may take it past.</summary>
    public const string TokenLimit = "token_limit";

    /// <summary>The run made as many model calls that reported no token use as one run may.</summary>
    public const string UnmeteredCallLimit = "unmetered_call_limit";

    public const string CancelledByUser = "cancelled_by_user";

    public const string LeaseLost = "lease_lost";

    public const string CancelledByParent = "cancelled_by_parent";

    public const string LoopDetected = "loop_detected";

    public const string BudgetExceeded = "budget_exceeded";

    /// <summary>The bot's model connection is one each person signs in to, and the run's person has not. No model was called.</summary>
    public const string SignInRequired = "sign_in_required";

    /// <summary>The provider ended the run's person's sign-in. They sign in again. No model was called.</summary>
    public const string SignInEnded = "sign_in_ended";

    #endregion
}
