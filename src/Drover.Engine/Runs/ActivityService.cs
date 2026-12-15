namespace Drover.Engine.Runs;

/// <summary>
/// The activity list: root runs the caller can see, and the calls waiting for them to answer. Reads inside the tenant
/// scope the caller opened. A run is shown only when its conversation is visible to this person, an admin included.
/// </summary>
public sealed class ActivityService(RunRepository runs, MessageRepository messages, ToolCallRepository toolCalls)
{
    #region Private Fields

    private static readonly string[] secretToolNames =
    [
        ComputerTools.AskSecretName,
        BuiltinTool.ModelName(ComputerTools.AskSecretName),
        LocalBrowser.Name,
        BuiltinTool.ModelName(LocalBrowser.Name),
        .. LocalTools.Names,
        .. LocalTools.Names.Select(BuiltinTool.ModelName),
        .. LocalScreenTools.Names,
        .. LocalScreenTools.Names.Select(BuiltinTool.ModelName),
        LocalScreenTools.PilotName,
        BuiltinTool.ModelName(LocalScreenTools.PilotName),
    ];

    #endregion

    #region Constants

    /// <summary>How many rows one page returns. The cursor is the last row's id.</summary>
    public const int PageSize = 30;

    /// <summary>The longest first line kept on a run row, cut on a character boundary.</summary>
    public const int AskedLength = 200;

    #endregion

    #region Public Methods

    /// <summary>
    /// One page of root runs, newest first. <paramref name="after"/> is the previous page's last id.
    /// <paramref name="waitingForCaller"/> keeps runs that have a call this person may answer.
    /// </summary>
    public async Task<RunPage> ListRuns(
        Guid userId,
        bool isSpaceAdmin,
        Guid? after,
        Guid? botId,
        RunStatus? outcome,
        RunTrigger? started,
        bool waitingForCaller,
        CancellationToken cancellationToken)
    {
        var filter = new RunListFilter(userId, isSpaceAdmin, secretToolNames, after, botId, outcome, started, waitingForCaller);
        var found = await runs.ListVisibleRoots(filter, PageSize + 1, cancellationToken);
        var hasMore = found.Count > PageSize;
        var page = hasMore ? found[..PageSize] : found;
        var messageIds = page.Select(row => row.Run.TriggerMessageId).OfType<Guid>().ToArray();
        var stored = await messages.ListMessagesById(messageIds, cancellationToken);
        var byMessage = stored.ToDictionary(message => message.Id);
        var waiting = (await runs.ListRootsWaitingFor(
            [.. page.Select(row => row.Run.Id)],
            userId,
            isSpaceAdmin,
            secretToolNames,
            cancellationToken)).ToHashSet();

        List<RunRow> rows = [];

        foreach (var row in page)
        {
            Message? message = null;

            if (row.Run.TriggerMessageId is { } messageId)
            {
                byMessage.TryGetValue(messageId, out message);
            }

            var run = row.Run;
            rows.Add(new RunRow(
                run.Id,
                run.ThreadId,
                run.BotId,
                row.BotName,
                run.Status.ToWireName(),
                run.StatusReason,
                run.Error is { } error ? new RunProblem(error.Code, error.Message) : null,
                run.Trigger.ToWireName(),
                message?.ScheduleId,
                FirstLine(message),
                run.StartedAt,
                run.FinishedAt,
                waiting.Contains(run.Id)));
        }

        return new RunPage(rows, hasMore ? page[^1].Run.Id : null);
    }

    /// <summary>
    /// One page of calls waiting for this person, oldest wait first. <paramref name="after"/> is the previous page's
    /// cursor, when the run began to wait and then the call id.
    /// </summary>
    public async Task<WaitingPage> ListWaiting(
        Guid userId,
        bool isSpaceAdmin,
        WaitingPlace? after,
        CancellationToken cancellationToken)
    {
        var found = await toolCalls.ListAnswerable(userId, isSpaceAdmin, secretToolNames, after, PageSize + 1, cancellationToken);
        var hasMore = found.Count > PageSize;
        var page = hasMore ? found[..PageSize] : found;
        var last = hasMore ? page[^1] : null;
        return new WaitingPage(
            [.. page.Select(call => new WaitingOnCaller(
                call.Id,
                call.RunId,
                call.RootRunId,
                call.ThreadId,
                call.BotId,
                call.BotName,
                call.ToolName,
                call.ToolTitle,
                ArgumentsOf(call.Arguments),
                KindOf(call.ToolName),
                call.WaitingSince ?? call.StartedAt))],
            last is null ? null : WaitingCursor.Write(last.WaitingAt, last.Id));
    }

    #endregion

    #region Private Methods

    private static string? FirstLine(Message? message)
    {
        var text = message?.Parts.OfType<TextPart>()
            .Select(part => part.Text)
            .FirstOrDefault(line => !string.IsNullOrWhiteSpace(line));

        if (text is null)
        {
            return null;
        }

        var line = text.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).FirstOrDefault();
        return string.IsNullOrEmpty(line) ? null : Cut(line);
    }

    /// <summary>The first <see cref="AskedLength"/> characters, never splitting one.</summary>
    private static string Cut(string line)
    {
        var kept = 0;
        var index = 0;

        foreach (var rune in line.EnumerateRunes())
        {
            if (kept == AskedLength)
            {
                return line[..index];
            }

            kept++;
            index += rune.Utf16SequenceLength;
        }

        return line;
    }

    private static string KindOf(string toolName)
    {
        if (ComputerTools.IsHandover(toolName))
        {
            return "takeover";
        }

        if (ComputerTools.IsAskSecret(toolName))
        {
            return "secret";
        }

        return "approval";
    }

    private static string ArgumentsOf(JsonElement arguments) =>
        arguments.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null ? "{}" : arguments.GetRawText();

    #endregion
}
