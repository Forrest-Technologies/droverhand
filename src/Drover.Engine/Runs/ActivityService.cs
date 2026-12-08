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
    ];

    #endregion

    #region Constants

    /// <summary>How many root runs one page returns. The cursor is the last run's id.</summary>
    public const int PageSize = 30;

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

    /// <summary>Tool calls and takeovers waiting for this person to answer, oldest first.</summary>
    public async Task<IReadOnlyList<WaitingOnCaller>> ListWaiting(
        Guid userId,
        bool isSpaceAdmin,
        CancellationToken cancellationToken)
    {
        var calls = await toolCalls.ListAnswerable(userId, isSpaceAdmin, secretToolNames, cancellationToken);
        return [.. calls.Select(call => new WaitingOnCaller(
            call.Id,
            call.RunId,
            call.RootRunId,
            call.ThreadId,
            call.BotId,
            call.BotName,
            call.ToolName,
            call.ToolTitle,
            ArgumentsOf(call.Arguments),
            ComputerTools.IsHandover(call.ToolName),
            call.WaitingSince ?? call.StartedAt))];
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
        return string.IsNullOrEmpty(line) ? null : line;
    }

    private static string ArgumentsOf(JsonElement arguments) =>
        arguments.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null ? "{}" : arguments.GetRawText();

    #endregion
}
