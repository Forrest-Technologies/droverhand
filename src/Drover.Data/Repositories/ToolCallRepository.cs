namespace Drover.Data.Repositories;

/// <summary>A tool call that waits for a person to approve it, as a message may describe it: its tool, never its arguments.</summary>
public sealed record WaitingCall(Guid ToolCallId, string ToolName, string? Title);


/// <summary>A call that waits for a person, and since when.</summary>
public sealed record WaitingApproval(string ToolName, string? Title, DateTimeOffset? Since);


/// <summary>Stores tool calls as rows, for the activity view, the approval inbox, and restart recovery.</summary>
public sealed class ToolCallRepository(DroverDbContext db)
{
    #region Private Fields

    /// <summary>Sorts a call that has no waiting time before every real one, and the cursor uses the same instant.</summary>
    private static readonly DateTimeOffset noWaitingTime = DateTimeOffset.MinValue;

    #endregion

    #region Public Methods

    public async Task<ToolCall?> GetToolCall(Guid id, CancellationToken cancellationToken) =>
        await db.ToolCalls.SingleOrDefaultAsync(call => call.Id == id, cancellationToken);

    /// <summary>Tracked for reconciliation of interrupted calls and framework refusals.</summary>
    public Task<List<ToolCall>> GetToolCalls(IReadOnlyCollection<Guid> ids, CancellationToken cancellationToken) =>
        ids.Count == 0
            ? Task.FromResult<List<ToolCall>>([])
            : db.ToolCalls.Where(call => ids.Contains(call.Id)).ToListAsync(cancellationToken);

    public async Task<ToolCallStatus?> FindStatus(Guid id, CancellationToken cancellationToken) =>
        await db.ToolCalls.AsNoTracking()
            .Where(call => call.Id == id)
            .Select(call => (ToolCallStatus?)call.Status)
            .SingleOrDefaultAsync(cancellationToken);

    /// <summary>The tracked row, locked until the transaction ends, so two answers to one approval take turns.</summary>
    public async Task<ToolCall?> GetToolCallForUpdate(Guid id, CancellationToken cancellationToken) =>
        (await db.ToolCalls.FromSql($"SELECT * FROM tool_calls WHERE id = {id} FOR UPDATE").ToListAsync(cancellationToken)).SingleOrDefault();

    /// <summary>Fences recovery against a live secret submission, without waiting while run rows are locked.</summary>
    public async Task<bool> TryRecoverSecret(Guid runId, CancellationToken cancellationToken) =>
        await db.Database.SqlQuery<bool>(
            $"""
            SELECT pg_try_advisory_xact_lock(
                hashtextextended({runId.ToString()}, {SecretInputLocks.SubmitLockSeed})) AS "Value"
            """)
            .SingleAsync(cancellationToken);

    /// <summary>Restart needs completion ids only. Leave arguments and results in the database.</summary>
    public Task<HashSet<Guid>> ListFinishedIds(IReadOnlyCollection<Guid> ids, CancellationToken cancellationToken) =>
        db.ToolCalls
            .Where(call => call.FinishedAt != null && ids.Contains(call.Id))
            .Select(call => call.Id)
            .ToHashSetAsync(cancellationToken);

    public async Task<IReadOnlyList<ToolCall>> ListToolCalls(
        IReadOnlyCollection<Guid> ids,
        CancellationToken cancellationToken) =>
        await db.ToolCalls.AsNoTracking().Where(call => ids.Contains(call.Id)).ToListAsync(cancellationToken);

    /// <summary>The thread's calls still waiting for a human, tracked so the caller can settle them.</summary>
    public async Task<IReadOnlyList<ToolCall>> ListPendingApprovals(Guid threadId, CancellationToken cancellationToken) =>
        await db.ToolCalls
            .Where(call => call.ThreadId == threadId && call.Status == ToolCallStatus.PendingApproval)
            .ToListAsync(cancellationToken);

    /// <summary>The calls of every run in one run tree still waiting for a human, tracked so the caller can settle them.</summary>
    public async Task<IReadOnlyList<ToolCall>> ListPendingInTree(Guid rootRunId, CancellationToken cancellationToken) =>
        await db.ToolCalls
            .Where(call => call.Status == ToolCallStatus.PendingApproval
                && db.Runs.Any(run => run.Id == call.RunId && run.RootRunId == rootRunId))
            .ToListAsync(cancellationToken);

    /// <summary>
    /// The calls of one conversation that wait for a person, each with its tool's title when it has one. Never the
    /// arguments: a title is all a message about the call may say.
    /// </summary>
    public async Task<IReadOnlyList<WaitingCall>> ListWaitingCalls(Guid threadId, CancellationToken cancellationToken) =>
        await (
            from call in db.ToolCalls.AsNoTracking()
            join tool in db.Tools.AsNoTracking() on call.ToolId equals tool.Id
            where call.ThreadId == threadId && call.Status == ToolCallStatus.PendingApproval
            orderby call.Id
            select new WaitingCall(call.Id, call.ToolName, tool.Title))
        .ToListAsync(cancellationToken);

    /// <summary>
    /// The person's calls with this bot that wait for them, in any conversation, each with its tool's title and the
    /// moment its run began to wait. Never the arguments.
    /// </summary>
    public async Task<IReadOnlyList<WaitingApproval>> ListWaitingFor(Guid botId, Guid userId, CancellationToken cancellationToken) =>
        await (
            from call in db.ToolCalls.AsNoTracking()
            join run in db.Runs.AsNoTracking() on call.RunId equals run.Id
            join tool in db.Tools.AsNoTracking() on call.ToolId equals tool.Id
            where call.Status == ToolCallStatus.PendingApproval && run.BotId == botId && run.PrincipalUserId == userId
            orderby run.WaitingSince
            select new WaitingApproval(call.ToolName, tool.Title, run.WaitingSince))
        .ToListAsync(cancellationToken);

    public async Task<IReadOnlyList<ToolCall>> ListUnfinishedHumanCalls(
        Guid threadId,
        CancellationToken cancellationToken) =>
        await db.ToolCalls
            .Where(call => call.ThreadId == threadId
                && (call.Status == ToolCallStatus.PendingApproval || call.Status == ToolCallStatus.Claimed))
            .ToListAsync(cancellationToken);

    public Task<bool> HasOtherPendingSecret(
        Guid runId,
        Guid toolCallId,
        CancellationToken cancellationToken) =>
        db.ToolCalls.AnyAsync(
            call => call.RunId == runId
                && call.Id != toolCallId
                && call.Status == ToolCallStatus.PendingApproval
                && (call.ToolName == "computer.ask_secret" || call.ToolName == "computer_ask_secret"),
            cancellationToken);

    /// <summary>The run's calls that started and have no outcome: after a restart, the ones a kill cut off.</summary>
    public async Task<IReadOnlyList<ToolCall>> ListRunningCalls(Guid runId, CancellationToken cancellationToken) =>
        await db.ToolCalls.AsNoTracking()
            .Where(call => call.RunId == runId && call.Status == ToolCallStatus.Running && call.StartedAt != null)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// The run's calls held for approval that no person decided and that have not started: those a rule check cleared,
    /// and those a restart cut off before they were checked. Their answer is handed over again, and the gate decides.
    /// </summary>
    public async Task<IReadOnlyList<ToolCall>> ListHeldWithoutAPerson(Guid runId, CancellationToken cancellationToken) =>
        await db.ToolCalls.AsNoTracking()
            .Where(call => call.RunId == runId
                && call.ApprovalRequestId != null
                && call.DecidedByUserId == null
                && call.DecidedByWindowId == null
                && call.StartedAt == null
                && (call.Status == ToolCallStatus.PendingApproval || call.Status == ToolCallStatus.Approved))
            .ToListAsync(cancellationToken);

    /// <summary>The run's latest calls that have a result, oldest first: what a rule check reads as evidence.</summary>
    public async Task<IReadOnlyList<ToolCall>> ListLatestFinishedCalls(Guid runId, int count, CancellationToken cancellationToken)
    {
        var latest = await db.ToolCalls.AsNoTracking()
            .Where(call => call.RunId == runId && call.FinishedAt != null)
            .OrderByDescending(call => call.FinishedAt)
            .Take(count)
            .ToListAsync(cancellationToken);
        latest.Reverse();
        return latest;
    }

    /// <summary>The most recent successful calls of one tool in the run, newest first.</summary>
    public async Task<IReadOnlyList<ToolCall>> ListSuccessfulCalls(
        Guid runId, string toolName, string modelName, CancellationToken cancellationToken) =>
        await db.ToolCalls.AsNoTracking()
            .Where(call => call.RunId == runId && call.Status == ToolCallStatus.Completed && !call.IsError
                && (call.ToolName == toolName || call.ToolName == modelName))
            .OrderByDescending(call => call.FinishedAt)
            .ThenByDescending(call => call.Id)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// The tools a bot called in runs that started since <paramref name="since"/>, most recently used first, at most
    /// <paramref name="take"/>. Built-in tools are among them.
    /// </summary>
    public async Task<IReadOnlyList<Guid>> ListRecentToolIds(
        Guid spaceId,
        Guid botId,
        DateTimeOffset since,
        int take,
        CancellationToken cancellationToken) =>
        await RecentToolIds(db, spaceId, botId, since, take).ToListAsync(cancellationToken);

    /// <summary>
    /// The query behind <see cref="ListRecentToolIds"/>, served by the runs index on (space, bot, started at) and the
    /// tool calls index on (space, run).
    /// </summary>
    internal static IQueryable<Guid> RecentToolIds(DroverDbContext db, Guid spaceId, Guid botId, DateTimeOffset since, int take) =>
        (
            from call in db.ToolCalls.AsNoTracking()
            join run in db.Runs.AsNoTracking() on new { call.SpaceId, call.RunId } equals new { run.SpaceId, RunId = run.Id }
            where run.SpaceId == spaceId && run.BotId == botId && run.StartedAt >= since && call.SpaceId == spaceId
            group run.StartedAt by call.ToolId into used
            orderby used.Max() descending, used.Key
            select used.Key)
        .Take(take);

    public void AddToolCall(ToolCall call) => db.ToolCalls.Add(call);

    /// <summary>Records which sandbox a call worked in. A call whose row is not there yet is left as it is.</summary>
    public async Task SetSandbox(Guid toolCallId, Guid sandboxId, CancellationToken cancellationToken)
    {
        if (await db.ToolCalls.SingleOrDefaultAsync(call => call.Id == toolCallId, cancellationToken) is { } row)
        {
            row.SandboxId = sandboxId;
        }
    }

    public async Task SetSecretWindow(
        Guid toolCallId,
        Guid sandboxId,
        string windowId,
        string windowTitle,
        string? origin,
        CancellationToken cancellationToken)
    {
        if (await db.ToolCalls.SingleOrDefaultAsync(call => call.Id == toolCallId, cancellationToken) is { } row)
        {
            row.SandboxId = sandboxId;
            row.SecretWindowId = windowId;
            row.SecretWindowTitle = windowTitle;
            row.SecretOrigin = origin;
        }
    }

    public async Task<IReadOnlyList<ExportToolCallRow>> ListExportToolCalls(
        IReadOnlyCollection<Guid> ids,
        string cardName,
        string modelCardName,
        CancellationToken cancellationToken) =>
        ids.Count == 0
            ? []
            : await db.ToolCalls.AsNoTracking()
                .Where(call => ids.Contains(call.Id))
                .Select(call => new ExportToolCallRow(
                    call.Id, call.ToolName, call.Status, call.IsError,
                    call.ToolName == cardName || call.ToolName == modelCardName ? call.Result : null))
                .ToListAsync(cancellationToken);

    /// <summary>Completed, non-error inline card results produced during <paramref name="runId"/>, oldest first.</summary>
    public async Task<IReadOnlyList<JsonElement>> ListCompletedCards(
        Guid runId,
        string cardName,
        string modelCardName,
        CancellationToken cancellationToken)
    {
        var results = await db.ToolCalls.AsNoTracking()
            .Where(call => call.RunId == runId
                && call.Status == ToolCallStatus.Completed
                && !call.IsError
                && (call.ToolName == cardName || call.ToolName == modelCardName))
            .OrderBy(call => call.FinishedAt)
            .ThenBy(call => call.Id)
            .Select(call => call.Result)
            .ToListAsync(cancellationToken);
        return [.. results.OfType<JsonElement>()];
    }

    /// <summary>
    /// One page of calls waiting for <paramref name="userId"/> to answer, oldest wait first, at most
    /// <paramref name="limit"/> of them. Pending only. The order is when the root run began to wait
    /// (<see cref="Run.WaitingSince"/>), then the call id. A call id is a hash, so it is not a time.
    /// <paramref name="after"/> is the previous page's last place. The root run must be waiting and not being
    /// cancelled, the same gate as an answer. The root's conversation is joined, so a call on a delegated child stays
    /// hidden when that conversation is private. The run's person may answer any call. A space admin may answer one
    /// they can see, except a secret, which stays with the run's person.
    /// </summary>
    public async Task<List<AnswerableCall>> ListAnswerable(
        Guid userId,
        bool isSpaceAdmin,
        IReadOnlyCollection<string> secretToolNames,
        WaitingPlace? after,
        int limit,
        CancellationToken cancellationToken)
    {
        var secrets = secretToolNames.ToArray();
        var missing = noWaitingTime;
        var found =
            from call in db.ToolCalls.AsNoTracking()
            join run in db.Runs.AsNoTracking() on call.RunId equals run.Id
            join root in db.Runs.AsNoTracking() on run.RootRunId equals root.Id
            join thread in db.Threads.AsNoTracking() on root.ThreadId equals thread.Id
            join bot in db.Bots.AsNoTracking() on run.BotId equals bot.Id
            join tool in db.Tools.AsNoTracking() on call.ToolId equals tool.Id
            where call.Status == ToolCallStatus.PendingApproval
                && root.Status == RunStatus.Waiting
                && root.CancelRequestedAt == null
                && thread.Id == root.ThreadId
                && (run.PrincipalUserId == userId || (isSpaceAdmin && !secrets.Contains(call.ToolName)))
            select new
            {
                call.Id,
                RunId = run.Id,
                RootId = root.Id,
                call.ThreadId,
                BotId = bot.Id,
                bot.Name,
                call.ToolName,
                tool.Title,
                call.Arguments,
                root.WaitingSince,
                call.StartedAt,
                At = root.WaitingSince ?? call.StartedAt ?? missing,
            };
        var filtered = after is { } place
            ? found.Where(row => row.At > place.At || (row.At == place.At && row.Id.CompareTo(place.Id) > 0))
            : found;
        var page = await filtered.OrderBy(row => row.At).ThenBy(row => row.Id).Take(limit).ToListAsync(cancellationToken);
        return [.. page.Select(row => new AnswerableCall(
            row.Id,
            row.RunId,
            row.RootId,
            row.ThreadId,
            row.BotId,
            row.Name,
            row.ToolName,
            row.Title,
            row.Arguments,
            row.WaitingSince,
            row.StartedAt,
            row.At))];
    }

    #endregion
}


/// <summary>The fields an export shows about a tool call. Only a validated card brings its result.</summary>
public sealed record ExportToolCallRow(Guid Id, string ToolName, ToolCallStatus Status, bool IsError, JsonElement? Card = null);

/// <summary>
/// A call the person may answer. <see cref="WaitingSince"/> is when its run began to wait.
/// <see cref="StartedAt"/> is when the call itself started.
/// </summary>
public sealed record AnswerableCall(
    Guid Id,
    Guid RunId,
    Guid RootRunId,
    Guid ThreadId,
    Guid BotId,
    string BotName,
    string ToolName,
    string? ToolTitle,
    JsonElement Arguments,
    DateTimeOffset? WaitingSince,
    DateTimeOffset? StartedAt,
    DateTimeOffset WaitingAt);

/// <summary>One place in the waiting list: when the run began to wait, then the call id.</summary>
public readonly record struct WaitingPlace(DateTimeOffset At, Guid Id);
