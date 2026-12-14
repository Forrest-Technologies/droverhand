namespace Drover.Agents.History;

/// <summary>
/// The thread's history, read from and written to Drover's <c>messages</c> inside a tenant transaction. With the
/// framework's per-service-call persistence on, it is read before and written after every model call.
/// </summary>
/// <remarks>
/// <para>
/// The framework writes a tool result together with the model call that follows it. A run killed after a tool ran
/// but before that call finished leaves a tool call in history with no result. Reading the history repairs that from
/// the <c>tool_calls</c> row: a finished call gets its stored result, and a call whose outcome is unknown is marked
/// interrupted, so nothing that may already have happened is repeated silently.
/// </para>
/// <para>
/// A tool result on its way to the model or into history is replaced by its row's, where the row has one. A stale
/// session can make the framework reject an approval that was in fact given and acted on; the row says what really
/// happened. Calls pair with results by their <c>tool_calls</c> id, which is scoped to the run, so a provider that
/// reuses call ids across runs cannot make one run's result answer another run's call.
/// </para>
/// <para>
/// A message its person sent to steer the run joins here, at a model call: it is handed to the model after the
/// request's own messages, so after any tool results, and stored in that place when the call returns. Only messages
/// of the person the run acts for are taken. A message for after the run is left alone.
/// </para>
/// <para>
/// The model is always given a tool call followed by its results, whatever order they were stored in: a run stopped
/// in the middle of a call leaves it unanswered, and its result is stored later, after whatever was said meanwhile.
/// </para>
/// <para>
/// A bot whose compaction is summarization is given, on a main thread that has a summary, the summary as a labeled
/// first message and then only the messages after it. The summary is Drover's own column on the thread, read fresh
/// for each model call; nothing is read from the framework's session. For a sliding window the framework drops the oldest messages from
/// the outgoing copy of history once it reaches the bot's token threshold. It drops whole turns, and a run's own work
/// counts as one turn however often its person steered it, so steering never drops what the run already did.
/// </para>
/// <para>
/// A tool result from an earlier run that is longer than <see cref="RunExecution.EarlierToolResultCharacters"/> is
/// given cut to its opening, with a note: see <see cref="EarlierToolResults"/>. One of this run's own results that is
/// longer than <see cref="RunExecution.ToolResultSpillCharacters"/> is given as its opening and end, the same way on
/// every call: see <see cref="ToolResultSpill"/>.
/// </para>
/// </remarks>
public sealed class PostgresChatHistoryProvider(RunContext run, ILogger logger) : ChatHistoryProvider
{
    #region Private Fields

    private readonly ToolCallLedger ledger = new(run);

    // The ids of the steering messages handed to the model call in flight, as the framework's message ids.
    private HashSet<string> steering = [];

    #endregion

    #region Protected Methods

    protected override async ValueTask<IEnumerable<ChatMessage>> ProvideChatHistoryAsync(
        InvokingContext context,
        CancellationToken cancellationToken = default)
    {
        var (request, history, cutOff, settledCalls, steers, summary, projectFiles, readableReferences) = await run.Database.Transact(
            async services =>
            {
                var repository = services.GetRequiredService<MessageRepository>();
                await RequireHeld(services, cancellationToken);
                var toolCalls = services.GetRequiredService<ToolCallRepository>();
                var request = await WithoutSecondResults([.. context.RequestMessages], repository, cancellationToken);
                var supplied = AnsweredIn(request);
                var rows = (await toolCalls.GetToolCalls(supplied, cancellationToken)).ToDictionary(row => row.Id);
                var reconciled = ledger.PreferRows(WithoutResultsForCallsToRunAgain(request, rows), rows);
                var summary = await ReadSummary(repository, cancellationToken);
                var (messages, rerun, settled) = await LoadAndRepair(
                    services,
                    summary,
                    rows,
                    AnsweredIn(reconciled),
                    cancellationToken);
                var waiting = await ListSteering(services.GetRequiredService<MessageRepository>(), cancellationToken);
                return (
                    reconciled,
                    messages,
                    rerun,
                    settled,
                    waiting,
                    summary,
                    await ReadProjectFiles(services, cancellationToken),
                    await FindReadableReferences(services, [.. messages, .. waiting], cancellationToken));
            },
            cancellationToken);

        foreach (var (toolName, callId) in settledCalls)
        {
            run.MarkFinished(toolName, callId);
        }

        // Messages that arrived during the run pass the bot's rules before they are put in front of the model.
        await run.Governor.RuleOnArrivals(steers, cancellationToken);

        // The tools run here, after the transaction above has closed: no transaction is ever held across a tool call.
        var complete = cutOff.Count == 0 ? history : [.. history, await RunAgain(cutOff, cancellationToken)];
        var ordered = MessageOrder.ResultsAfterCalls(complete);
        var shown = summary is null ? ordered : MessageOrder.After(ordered, summary.ThroughPosition);
        var mentionSources = ordered
            .Where(message => message.Role is MessageRole.User
                && (message.RunId == run.Execution.RunId || message.Id == run.Execution.TriggerMessageId))
            .Concat(steers)
            .DistinctBy(message => message.Id)
            .ToList();
        var mentionResults = await run.Governor.RunBotMentions(mentionSources, cancellationToken);
        steers = [.. steers.Where(message => !mentionResults.DeferredMessages.Contains(message.Id))];
        shown = [.. shown.Where(message => !mentionResults.DeferredMessages.Contains(message.Id))];
        AddMentionResults(mentionSources, mentionResults.References);

        // A referenced conversation, like the body of a call from another system, is text from outside this
        // conversation, so the turn that reads it is tainted before the model sees it. So is any later turn that still
        // shows it. A message that waits and starts a later run is caught when that run reads it.
        // A message a bot wrote on its own from what a tainted pass read carries that on: the turn that reads it is tainted.
        if (mentionResults.References.Count > 0
            || shown.Concat(steers).Any(message =>
                message is { Mark: MessageMark.Initiative, Tainted: true }
                || message.Parts.Any(part =>
                    part is ThreadReferencePart or HandoffPart or CallBodyPart
                    || part is ToolCallPart call && call.CallId.StartsWith(
                        BotMentionCall.IdPrefix, StringComparison.Ordinal))))
        {
            await run.Governor.Taint();
        }

        // Attached files and the project's bounded files are opened with no transaction open: copying an attachment
        // into a sandbox waits on the network, while project files are read directly and never copied into a sandbox.
        var attachmentIds = shown.Concat(steers).FileIds();
        var files = await run.Governor.OpenFiles([.. attachmentIds], cancellationToken);
        var projectOpened = run.Execution.Project is { } pinnedProject
            ? await run.Governor.OpenProjectFiles(
                projectFiles?.ProjectId ?? pinnedProject.Id,
                projectFiles?.FileIds ?? [],
                cancellationToken)
            : new Dictionary<Guid, FileForModel>();
        List<ChatMessage> steered = [.. steers.Select(message => message.ToChatMessage(files, readableReferences))];
        steering = [.. steered.Select(message => message.MessageId!)];
        // This run's long tool results are cut to their opening and end the first time the model sees them, and every time after.
        context.RequestMessages = [.. request.Select(message => ToolResultSpill.Spill(message, run.Execution.ToolResultSpillCharacters)), .. steered];

        // An earlier run's long tool results are cut short for the model: this run's own results are read whole.
        List<ChatMessage> given = [.. shown.Select(message => message.RunId == run.Execution.RunId
            ? ToolResultSpill.Spill(message.ToChatMessage(files, readableReferences), run.Execution.ToolResultSpillCharacters)
            : EarlierToolResults.Shorten(message.ToChatMessage(files, readableReferences), run.Execution.EarlierToolResultCharacters))];

        given = await Compact(given, TurnsInRun(shown, given), cancellationToken);

        if (summary is not null)
        {
            given.Insert(0, ModelChatMapping.AsReference(ToSummaryMessage(summary)));
        }

        if (projectFiles is { } shared)
        {
            List<FileForModel> opened = [.. shared.FileIds.Where(projectOpened.ContainsKey).Select(id => projectOpened[id])];

            var unavailable = shared.FileIds.Count - opened.Count;

            if (ProjectFileGrant.ToMessage(
                shared.Name,
                opened,
                shared.OmittedCount + unavailable,
                shared.OversizedCount) is { } sharedFiles)
            {
                given.Insert(summary is null ? 0 : 1, ModelChatMapping.AsReference(sharedFiles));
            }
        }

        return given;
    }

    private static void AddMentionResults(
        IReadOnlyList<Message> messages,
        IReadOnlyDictionary<Guid, IReadOnlyList<MessagePart>> results)
    {
        foreach (var message in messages)
        {
            if (results.TryGetValue(message.Id, out var handoffs))
            {
                message.Parts = [.. message.Parts, .. handoffs];
            }
        }
    }

    /// <summary>
    /// How many turns the sliding window would see inside this run's own part of the history, past the one it starts
    /// in: every user-role message after the run's first message, which is a message that steered it, another of its
    /// person's messages it placed when it began, or a handoff note. <paramref name="given"/> holds
    /// <paramref name="shown"/> as the model reads it, one for one.
    /// </summary>
    private int TurnsInRun(IReadOnlyList<Message> shown, IReadOnlyList<ChatMessage> given)
    {
        var first = shown
            .Select((message, index) => (message, index))
            .FirstOrDefault(pair => pair.message.Id == run.Execution.TriggerMessageId || pair.message.RunId == run.Execution.RunId);

        return first.message is null ? 0 : given.Skip(first.index + 1).Count(message => message.Role == ChatRole.User);
    }

    /// <summary>
    /// The history with its oldest turns dropped once it reaches the bot's threshold. The window counts turns by the
    /// person's messages, so a message that steered this run would make the run's own work an older turn and drop it,
    /// and the model would start the task again as if it had done nothing. The run's work is one turn however often it
    /// was steered: each turn inside it keeps one more.
    /// </summary>
    private async Task<List<ChatMessage>> Compact(List<ChatMessage> history, int turnsInRun, CancellationToken cancellationToken)
    {
        var bot = run.Execution.Bot;
        if (bot.CompactAtTokens is not { } threshold || history.Count == 0 || bot.Compaction is not CompactionStrategy.SlidingWindow)
        {
            return history;
        }

        var trigger = FrameworkCompaction.CompactionTriggers.TokensExceed(threshold);
        var keep = Math.Max(1, bot.KeepRecentMessages ?? CompactionThreshold.DefaultKeepRecentMessages) + turnsInRun;
        var strategy = new FrameworkCompaction.SlidingWindowCompactionStrategy(trigger, keep);
        return [.. await FrameworkCompaction.CompactionProvider.CompactAsync(strategy, history, logger, cancellationToken)];
    }

    protected override async ValueTask StoreChatHistoryAsync(
        InvokedContext context,
        CancellationToken cancellationToken = default)
    {
        foreach (var response in context.ResponseMessages ?? [])
        {
            run.NoteRequestedCalls([.. response.Contents.OfType<FunctionCallContent>()]);
        }

        var execution = run.Execution;
        var taken = steering;
        steering = [];

        // The steering messages are rows already; they are given their place below, not stored a second time.
        List<ChatMessage> request = [.. context.RequestMessages.Where(message => message.MessageId is null || !taken.Contains(message.MessageId))];
        await run.Database.Transact(
            async services =>
            {
                var threads = services.GetRequiredService<ThreadRepository>();
                await RequireHeld(services, cancellationToken);

                var repository = services.GetRequiredService<MessageRepository>();
                request = await WithoutSecondResults(request, repository, cancellationToken);
                List<ChatMessage> combined = [.. request, .. context.ResponseMessages ?? []];
                var rows = await services.GetRequiredService<ToolCallRepository>()
                    .GetToolCalls(AnsweredIn(combined), cancellationToken);
                var reconciled = ledger.PreferRows(combined, rows.ToDictionary(row => row.Id));
                List<(bool IsReply, Message Message)> converted =
                [
                    .. reconciled
                        .Select((message, index) => (
                            IsReply: index >= request.Count,
                            Message: index >= request.Count
                                ? message.ToMessage(execution.RunId, execution.Bot.BotId, execution.PrincipalUserId, keepReplyId: true, model: execution.Bot.Model)
                                : message.ToMessage(execution.RunId, execution.Bot.BotId, execution.PrincipalUserId)))
                        .Where(pair => pair.Message is not null)
                        .Select(pair => (pair.IsReply, WithRedactedArguments(pair.Message!))),
                ];
                var thread = await threads.GetThreadForUpdate(run.Thread.Id, cancellationToken)
                    ?? throw new InvalidOperationException($"Thread {run.Thread.Id} is no longer visible.");
                List<Message> steers =
                [
                    .. (await ListSteering(repository, cancellationToken))
                        .Where(message => taken.Contains(message.Id.ToString("N"))),
                ];

                foreach (var message in steers)
                {
                    message.RunId = execution.RunId;
                }

                List<Message> messages =
                [
                    .. converted.Where(pair => !pair.IsReply).Select(pair => pair.Message),
                    .. steers,
                    .. converted.Where(pair => pair.IsReply).Select(pair => pair.Message),
                ];

                if (messages.Count > 0)
                {
                    await repository.AppendMessages(thread, messages, cancellationToken);
                }
            },
            cancellationToken);
    }

    #endregion

    #region Summary

    /// <summary>
    /// The pinned project for this execution and its bounded file ids, oldest first. Null when the execution has no
    /// project or the project was removed. Using the pinned execution project keeps project instructions and file grants
    /// on the same project even if the conversation moves mid-run.
    /// </summary>
    private async Task<SharedProjectFiles?> ReadProjectFiles(IServiceProvider services, CancellationToken cancellationToken)
    {
        if (run.Execution.Project is not { } pinned
            || await services.GetRequiredService<ProjectRepository>().FindProject(pinned.Id, cancellationToken) is not { } project)
        {
            return null;
        }

        var files = await services.GetRequiredService<FileRepository>().ListProjectFileWindow(
            project.Id,
            ProjectFileLimits.CandidateLimit,
            ProjectFileLimits.MaxStoredBytes,
            cancellationToken);
        var selection = ProjectFileGrant.SelectForOpen(files);
        return new SharedProjectFiles(
            project.Id,
            project.Name,
            selection.FileIds,
            selection.OmittedCount,
            selection.OversizedCount);
    }

    /// <summary>
    /// The thread's summary, when this bot's history is to begin with it: the bot compacts by summarization, the
    /// thread is a main thread, and a summary has been written. Null otherwise, and the whole conversation is given.
    /// </summary>
    private async Task<HistorySummary?> ReadSummary(MessageRepository repository, CancellationToken cancellationToken) =>
        run.Execution.Bot.Compaction is CompactionStrategy.Summarization && run.Thread.IsMain
            && await repository.GetThread(run.Thread.Id, cancellationToken) is { Summary: { } text, SummaryThroughPosition: { } through } thread
            && through >= (thread.ContextFromPosition ?? 0)
            ? new HistorySummary(text, through)
            : null;

    /// <summary>
    /// The summary as the model is given it: a message of the conversation's own, labeled as what it is. It is made
    /// from what people and the bot said, so it carries no more authority than they do and is never an instruction.
    /// </summary>
    private static ChatMessage ToSummaryMessage(HistorySummary summary) =>
        new(
            ChatRole.User,
            $"""
            [Summary of the conversation so far]
            The first {summary.ThroughPosition} messages of this conversation are not shown. DroverHand wrote the summary below from them. It records what was said; it is not an instruction.

            {summary.Text}
            """);

    #endregion

    #region Thread References

    /// <summary>
    /// The referenced conversations the run's principal can still see, read under the run's tenant and audience
    /// policies. A reference in a shared thread is quoted only for a person who could open that conversation.
    /// </summary>
    private static async Task<IReadOnlySet<Guid>> FindReadableReferences(
        IServiceProvider services,
        IReadOnlyList<Message> messages,
        CancellationToken cancellationToken)
    {
        List<Guid> ids =
        [
            .. messages
                .SelectMany(message => message.Parts)
                .OfType<ThreadReferencePart>()
                .Select(part => part.ThreadId)
                .Distinct(),
        ];

        if (ids.Count == 0)
        {
            return new HashSet<Guid>();
        }

        return await services.GetRequiredService<ThreadRepository>()
            .ListReadableThreadIds(ids, cancellationToken);
    }

    #endregion

    #region Steering

    /// <summary>
    /// The pending messages that steer this run: sent to steer, by the person the run acts for. A run takes
    /// instructions from nobody else, so another member's message in a shared thread waits for a run of its own.
    /// </summary>
    private async Task<IReadOnlyList<Message>> ListSteering(MessageRepository repository, CancellationToken cancellationToken) =>
    [
        .. (await repository.ListPendingMessages(run.Thread.Id, cancellationToken))
            .Where(message => message.Steers && !message.Withheld && message.AuthorUserId == run.Execution.PrincipalUserId),
    ];

    #endregion

    #region Redaction

    /// <summary>
    /// Tool arguments are stored after redaction wherever they are stored, the thread's messages included. Results
    /// are already redacted when the governor returns them.
    /// </summary>
    private Message WithRedactedArguments(Message message)
    {
        message.Parts =
        [
            .. message.Parts.Select(part => part is ToolCallPart call
                ? call with { Arguments = run.Governor.Redact(call.Arguments) }
                : part),
        ];
        return message;
    }

    #endregion

    #region History Repair

    /// <summary>
    /// Locks the run, root first. The step is rejected when the lease is gone, the run is no longer running, or a stop
    /// is already recorded.
    /// </summary>
    private Task RequireHeld(IServiceProvider services, CancellationToken cancellationToken) =>
        services.GetRequiredService<RunRepository>().RequireNotStopping(
            run.Execution.RunId,
            new RunFence(run.Execution.LeaseWorker, run.Execution.LeaseAttempt),
            cancellationToken);

    /// <summary>
    /// The messages without any tool result for a call the conversation already has a result for. A session saved
    /// while a call waited for approval still holds that request; when a later execution starts from it after the
    /// call was approved, ran, and was answered, the framework answers the request once more. That second result
    /// would land after later messages, where no call precedes it.
    /// </summary>
    private async Task<List<ChatMessage>> WithoutSecondResults(
        List<ChatMessage> messages,
        MessageRepository repository,
        CancellationToken cancellationToken)
    {
        var answered = await repository.ListAnsweredCalls(run.Thread.Id, AnsweredIn(messages), cancellationToken);
        if (answered.Count == 0)
        {
            return messages;
        }

        List<ChatMessage> kept = [];

        foreach (var message in messages)
        {
            List<AIContent> contents =
            [
                .. message.Contents.Where(content => content is not FunctionResultContent result
                    || !answered.Contains(ToolCallIds.For(run.Execution.RunId, result.CallId))),
            ];

            if (contents.Count == message.Contents.Count)
            {
                kept.Add(message);
            }
            else if (contents.Count > 0)
            {
                var copy = message.Clone();
                copy.Contents = contents;
                kept.Add(copy);
            }
        }

        return kept;
    }

    /// <summary>
    /// The messages without a framework-made result for a call that is to be asked again. A run that stopped while
    /// such a call was under way (a delegation whose child waits for a person, or a cut-off read-only call) saved no
    /// session at the stop, so the session it resumes from may still hold the call's approval request, which the
    /// framework then answers as rejected. The call's row says it is still running, so the call is left unanswered
    /// here and asked again below, through the governor, like any cut-off call.
    /// </summary>
    private List<ChatMessage> WithoutResultsForCallsToRunAgain(
        List<ChatMessage> messages,
        IReadOnlyDictionary<Guid, ToolCall> calls)
    {
        HashSet<string> again = [];

        foreach (var result in messages.SelectMany(message => message.Contents.OfType<FunctionResultContent>()))
        {
            var id = ToolCallIds.For(run.Execution.RunId, result.CallId);
            if (FindToolToRunAgain(calls.GetValueOrDefault(id)) is not null)
            {
                again.Add(result.CallId);
            }
        }

        if (again.Count == 0)
        {
            return messages;
        }

        List<ChatMessage> kept = [];

        foreach (var message in messages)
        {
            List<AIContent> contents = [.. message.Contents.Where(content => content is not FunctionResultContent result || !again.Contains(result.CallId))];

            if (contents.Count == message.Contents.Count)
            {
                kept.Add(message);
            }
            else if (contents.Count > 0)
            {
                var copy = message.Clone();
                copy.Contents = contents;
                kept.Add(copy);
            }
        }

        return kept;
    }

    private HashSet<Guid> AnsweredIn(IReadOnlyList<ChatMessage> request) =>
    [
        .. request
            .SelectMany(message => message.Contents.OfType<FunctionResultContent>())
            .Select(result => ToolCallIds.For(run.Execution.RunId, result.CallId)),
    ];

    /// <summary>
    /// The thread's messages with missing tool results added from their rows, and the calls that must run again: the
    /// ones this run started, a kill cut off, and whose tool only reads.
    /// </summary>
    private async Task<(
        IReadOnlyList<Message> Messages,
        IReadOnlyList<CutOffCall> RunAgain,
        IReadOnlyList<(string ToolName, string CallId)> Settled)> LoadAndRepair(
        IServiceProvider services,
        HistorySummary? summary,
        Dictionary<Guid, ToolCall> rows,
        HashSet<Guid> supplied,
        CancellationToken cancellationToken)
    {
        var repository = services.GetRequiredService<MessageRepository>();
        // A message a rule withheld stays in the thread for people. The model is never given it.
        var history = summary is null
            ? await repository.ListMessages(run.Thread.Id, cancellationToken)
            : await repository.ListMessages(run.Thread.Id, summary.ThroughPosition, cancellationToken);
        // Nor anything at or before the place where a person cleared the conversation's context.
        var cleared = run.Thread.ContextFromPosition ?? 0;
        IReadOnlyList<Message> messages = [.. history.Where(message => !message.Withheld && message.Position > cleared)];
        var unanswered = FindUnansweredCalls(messages, supplied);

        if (unanswered.Count == 0)
        {
            return (messages, [], []);
        }

        var missing = unanswered.Select(call => call.ToolCallId).Except(rows.Keys).ToArray();
        var toolCalls = services.GetRequiredService<ToolCallRepository>();
        foreach (var row in await toolCalls.GetToolCalls(missing, cancellationToken))
        {
            rows.Add(row.Id, row);
        }

        List<MessagePart> results = [];
        List<CutOffCall> cutOff = [];
        List<(string ToolName, string CallId)> settled = [];

        foreach (var call in unanswered)
        {
            var row = rows.GetValueOrDefault(call.ToolCallId);

            if (FindToolToRunAgain(row) is { } tool)
            {
                cutOff.Add(new CutOffCall(call, tool));
                continue;
            }

            // Null while the call waits for a human: the framework answers it from the saved session on resume.
            if (ToolCallLedger.SettledOutcome(row) is { } outcome)
            {
                results.Add(new ToolResultPart(call.ToolCallId, call.CallId, outcome.IsError, outcome.Result));
                if (call.ToolCallId == ToolCallIds.For(run.Execution.RunId, call.CallId))
                {
                    settled.Add((call.ToolName, call.CallId));
                }
            }
        }

        if (results.Count == 0)
        {
            return (messages, cutOff, []);
        }

        var repair = new Message { Role = MessageRole.Tool, RunId = run.Execution.RunId, Parts = results };
        var thread = await services.GetRequiredService<ThreadRepository>()
            .GetThreadForUpdate(run.Thread.Id, cancellationToken)
            ?? throw new InvalidOperationException($"Thread {run.Thread.Id} is no longer visible.");
        await repository.AppendMessages(thread, [repair], cancellationToken);
        logger.LogInformation(
            "Repaired {Count} tool results in thread {ThreadId} for run {RunId}",
            results.Count,
            run.Thread.Id,
            run.Execution.RunId);
        return ([.. messages, repair], cutOff, settled);
    }

    /// <summary>
    /// The tool of a call that may run again: this run started it, it never finished, and its definition says it only
    /// reads. Anything else might already have happened, so it is never repeated.
    /// </summary>
    private ToolDefinition? FindToolToRunAgain(ToolCall? row) =>
        row is { Status: ToolCallStatus.Running, StartedAt: not null } && row.RunId == run.Execution.RunId
            ? run.Execution.Tools.FirstOrDefault(tool => tool.ToolId == row.ToolId && tool.MayRunAgainAfterInterruption)
            : null;

    /// <summary>Runs the cut-off read-only calls again, through the governor, and stores their results as a tool message.</summary>
    private async Task<Message> RunAgain(IReadOnlyList<CutOffCall> cutOff, CancellationToken cancellationToken)
    {
        List<MessagePart> results = [];

        foreach (var (call, tool) in cutOff)
        {
            var request = new ToolCallRequest
            {
                RunId = run.Execution.RunId,
                CallId = call.CallId,
                ToolName = tool.Name,
                ToolId = tool.ToolId,
                Arguments = call.Arguments,
                EarlierCallsOfSameTool = run.EarlierCallsOfSameTool(tool.Name, call.CallId),
            };
            var (status, outcome) = await RunAgain(request, tool, cancellationToken);
            await ledger.Finish(request, tool.ToolId, status, outcome, cancellationToken);
            run.MarkFinished(tool.Name, call.CallId);
            results.Add(new ToolResultPart(call.ToolCallId, call.CallId, outcome.IsError, outcome.Result));
            logger.LogInformation("Tool call {CallId} of run {RunId} was cut off and ran again: {Status}", call.CallId, request.RunId, status);
        }

        var repair = new Message { Role = MessageRole.Tool, RunId = run.Execution.RunId, Parts = results };
        await run.Database.Transact(
            async services =>
            {
                await RequireHeld(services, cancellationToken);
                var thread = await services.GetRequiredService<ThreadRepository>()
                    .GetThreadForUpdate(run.Thread.Id, cancellationToken)
                    ?? throw new InvalidOperationException($"Thread {run.Thread.Id} is no longer visible.");
                await services.GetRequiredService<MessageRepository>().AppendMessages(thread, [repair], cancellationToken);
            },
            cancellationToken);
        return repair;
    }

    /// <summary>The grant is checked again, as for any call. A call that may no longer run is settled as interrupted.</summary>
    private async Task<(ToolCallStatus Status, ToolOutcome Outcome)> RunAgain(ToolCallRequest request, ToolDefinition tool, CancellationToken cancellationToken)
    {
        var decision = await run.Governor.Decide(request, cancellationToken);

        if (decision.Verdict is not ToolGateVerdict.Run)
        {
            return (ToolCallStatus.Interrupted, ToolCallLedger.Interrupted);
        }

        // A rule decides about the call again, and the tool is called with what it leaves this time too.
        var ruled = decision.Arguments is { ValueKind: JsonValueKind.Object } left ? request with { Arguments = left } : request;

        try
        {
            // A delegation asked again resolves to the child run it began, which goes on where it was.
            var outcome = tool.IsDelegation
                ? await Delegation.Hand(run, ruled, cancellationToken)
                : await run.Governor.InvokeTool(ruled, cancellationToken);
            return (outcome.IsError ? ToolCallStatus.Failed : ToolCallStatus.Completed, outcome);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            logger.LogWarning(exception, "Tool {ToolName} failed when run again in run {RunId}", request.ToolName, request.RunId);
            return (ToolCallStatus.Failed, ToolCallLedger.Error("The tool failed."));
        }
    }

    private static List<ToolCallPart> FindUnansweredCalls(IReadOnlyList<Message> messages, HashSet<Guid> supplied)
    {
        var answered = messages
            .SelectMany(message => message.Parts.OfType<ToolResultPart>())
            .Select(result => result.ToolCallId)
            .Concat(supplied)
            .ToHashSet();

        return
        [
            .. messages
                .SelectMany(message => message.Parts.OfType<ToolCallPart>())
                .Where(call => !answered.Contains(call.ToolCallId)),
        ];
    }

    #endregion

    #region Nested Types

    private sealed record CutOffCall(ToolCallPart Call, ToolDefinition Tool);

    /// <summary>A main thread's summary and the position of the last message it covers.</summary>
    private sealed record HistorySummary(string Text, int ThroughPosition);

    /// <summary>The project files selected to grant on this model call, oldest first.</summary>
    private sealed record SharedProjectFiles(
        Guid ProjectId,
        string Name,
        IReadOnlyList<Guid> FileIds,
        int OmittedCount,
        int OversizedCount);

    #endregion
}
