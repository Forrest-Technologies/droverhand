namespace Drover.Data.Repositories;

/// <summary>A run a worker leased through <c>sys.claim_runs</c>: ids only. The worker reads the row in the run's own tenant scope.</summary>
public sealed record ClaimedRun(Guid RunId, Guid SpaceId, Guid PrincipalUserId);

/// <summary>
/// One claim of one run: the worker that made it and the attempt number the claim gave the run. A worker name is
/// per process, so it cannot tell two claims by the same server apart; the attempt can, because taking over a
/// running run always raises it. Every write an execution makes names its fence, and a write whose fence no longer
/// matches the row changes nothing.
/// </summary>
public sealed record RunFence(string Worker, int Attempt);

/// <summary>The run is held by another claim now. The execution that learns this stops and writes nothing more.</summary>
public sealed class LeaseLostException(Guid runId) : Exception($"The lease on run {runId} belongs to another claim now.");

/// <summary>
/// What the activity list asks for. The caller is <see cref="UserId"/>. <see cref="IsSpaceAdmin"/> is an owner or
/// admin. <see cref="SecretToolNames"/> are the calls an admin may not answer for someone else. <see cref="After"/>
/// is the previous page's last run id.
/// </summary>
public sealed record RunListFilter(
    Guid UserId,
    bool IsSpaceAdmin,
    IReadOnlyCollection<string> SecretToolNames,
    Guid? After,
    Guid? BotId,
    RunStatus? Outcome,
    RunTrigger? Started,
    bool WaitingForCaller);

/// <summary>A root run the caller can see, with its bot's name. The thread id is the conversation the join kept.</summary>
public sealed record ListedRun(Run Run, string BotName, Guid ThreadId);

/// <summary>A stop was already recorded when this step tried to read or write the conversation.</summary>
public sealed class RunStopRequestedException(Guid runId) : Exception($"A stop was requested for run {runId}.");

/// <summary>How a run stands, for a person who can see its conversation: its status, the conversation, and why it failed.</summary>
public sealed record RunGlance(RunStatus Status, Guid? ThreadId, string? Reason, bool Silent);

/// <summary>What a worker learns when it looks at its lease: whether it still holds it, and whether someone asked to stop.</summary>
public sealed record LeaseState(bool Held, bool CancelRequested);

/// <summary>
/// Runs as rows: queueing, leasing, cancelling, and usage. Every method runs inside a tenant scope the caller opened.
/// <see cref="Claim"/> is the one that crosses spaces; it goes through <c>sys.claim_runs</c> and returns ids only.
/// </summary>
public sealed class RunRepository(DroverDbContext db)
{
    #region Private Fields

    /// <summary>The channel a queued run is announced on. The payload is empty: a notification never carries tenant data.</summary>
    public const string WakeChannel = "drover_runs";

    #endregion

    #region Reads

    public Task<Run?> FindRun(Guid id, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking().SingleOrDefaultAsync(run => run.Id == id, cancellationToken);

    /// <summary>The tracked row, locked until the transaction ends, so a status change cannot race a claim or a cancel.</summary>
    public async Task<Run?> GetRunForUpdate(Guid id, CancellationToken cancellationToken) =>
        (await db.Runs.FromSql($"SELECT * FROM runs WHERE id = {id} FOR UPDATE").ToListAsync(cancellationToken)).SingleOrDefault();

    /// <summary>
    /// Locks the run until the caller's transaction ends. A root must still be running under <paramref name="fence"/>.
    /// A child has no lease of its own, so its root is locked first and held to the same rule, and the child must still
    /// be running. A stop already recorded on the locked row rejects the step.
    /// </summary>
    public async Task RequireNotStopping(Guid id, RunFence fence, CancellationToken cancellationToken)
    {
        var rootId = await db.Runs.AsNoTracking()
            .Where(run => run.Id == id)
            .Select(run => (Guid?)run.RootRunId)
            .SingleOrDefaultAsync(cancellationToken);
        if (rootId is not { } root)
        {
            throw new LeaseLostException(id);
        }

        if (root != id)
        {
            await RequireRunning(root, fence, checkLease: true, cancellationToken);
        }

        await RequireRunning(id, fence, checkLease: root == id, cancellationToken);
    }

    private async Task RequireRunning(Guid id, RunFence fence, bool checkLease, CancellationToken cancellationToken)
    {
        var run = await GetRunForUpdate(id, cancellationToken);
        if (run is not { Status: RunStatus.Running } held)
        {
            throw new LeaseLostException(id);
        }

        if (checkLease && (held.LeaseOwner != fence.Worker || held.Attempt != fence.Attempt))
        {
            throw new LeaseLostException(id);
        }

        if (held.CancelRequestedAt is not null)
        {
            throw new RunStopRequestedException(id);
        }
    }

    /// <summary>The root run still working on a thread, if any. A thread runs one root run at a time.</summary>
    public Task<Run?> FindActiveRun(Guid threadId, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .Where(run => run.ThreadId == threadId && run.ParentRunId == null
                && (run.Status == RunStatus.Queued || run.Status == RunStatus.Running || run.Status == RunStatus.Waiting))
            .OrderBy(run => run.Id)
            .FirstOrDefaultAsync(cancellationToken);

    public Task<Run?> FindLastFinishedRun(Guid threadId, Guid botId, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .Where(run => run.BotId == botId && run.ThreadId == threadId
                && run.ParentRunId == null && run.FinishedAt != null)
            .OrderByDescending(run => run.FinishedAt)
            .ThenByDescending(run => run.Id)
            .FirstOrDefaultAsync(cancellationToken);

    /// <summary>Whether a run of the bot is working right now: running, not queued and not waiting on a person.</summary>
    public Task<bool> IsBotWorking(Guid botId, CancellationToken cancellationToken) =>
        db.Runs.AnyAsync(run => run.BotId == botId && run.Status == RunStatus.Running, cancellationToken);

    /// <summary>The bots with a run working right now, each once.</summary>
    public Task<List<Guid>> ListWorkingBots(CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .Where(run => run.Status == RunStatus.Running)
            .Select(run => run.BotId)
            .Distinct()
            .ToListAsync(cancellationToken);

    /// <summary>
    /// Whether the bot has a run queued, running, or waiting for one person. An until-done window stays open while
    /// any of them exists; a run waiting on something the window cannot answer still counts.
    /// </summary>
    public Task<bool> AnyRunWorkingFor(Guid botId, Guid principalUserId, CancellationToken cancellationToken) =>
        db.Runs.AnyAsync(
            run => run.BotId == botId && run.PrincipalUserId == principalUserId
                && (run.Status == RunStatus.Queued || run.Status == RunStatus.Running || run.Status == RunStatus.Waiting),
            cancellationToken);

    /// <summary>The bots with a run that waits for this reason, each once.</summary>
    public Task<List<Guid>> ListBotsWaitingFor(string reason, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .Where(run => run.Status == RunStatus.Waiting && run.StatusReason == reason)
            .Select(run => run.BotId)
            .Distinct()
            .ToListAsync(cancellationToken);

    /// <summary>The runs that wait for this reason, oldest first. Run rows are metadata: no conversation content.</summary>
    public Task<List<Run>> ListRunsWaitingFor(string reason, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .Where(run => run.Status == RunStatus.Waiting && run.StatusReason == reason)
            .OrderBy(run => run.Id)
            .ToListAsync(cancellationToken);

    /// <summary>The ids of a thread's root runs, oldest first.</summary>
    public Task<List<Guid>> ListRootRunIds(Guid threadId, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .Where(run => run.ThreadId == threadId && run.ParentRunId == null)
            .OrderBy(run => run.Id)
            .Select(run => run.Id)
            .ToListAsync(cancellationToken);

    /// <summary>The ids among <paramref name="among"/> that are root runs of the thread, oldest first.</summary>
    public Task<List<Guid>> ListRootRunIds(Guid threadId, IReadOnlyCollection<Guid> among, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .Where(run => run.ThreadId == threadId && run.ParentRunId == null && among.Contains(run.Id))
            .OrderBy(run => run.Id)
            .Select(run => run.Id)
            .ToListAsync(cancellationToken);

    /// <summary>Whether another completed root run on this thread already answered <paramref name="triggerMessageId"/>.</summary>
    public Task<bool> HasEarlierCompletedRunForTrigger(
        Guid threadId,
        Guid triggerMessageId,
        Guid runId,
        CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .AnyAsync(
                run => run.ThreadId == threadId
                    && run.ParentRunId == null
                    && run.TriggerMessageId == triggerMessageId
                    && run.Status == RunStatus.Completed
                    && run.Id != runId,
                cancellationToken);

    /// <summary>Whether any run in the delegation tree rooted at <paramref name="rootRunId"/> is tainted.</summary>
    public Task<bool> AnyRunInTreeTainted(Guid rootRunId, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .AnyAsync(run => run.RootRunId == rootRunId && run.Tainted, cancellationToken);

    /// <summary>
    /// Each of these runs whose conversation the caller can see, by id. A run has no audience of its own, so it is
    /// joined to its thread, which row-level security hides when it is another person's private conversation.
    /// </summary>
    public async Task<Dictionary<Guid, RunGlance>> ListVisibleGlances(IReadOnlyCollection<Guid> runIds, CancellationToken cancellationToken)
    {
        var found = await db.Runs.AsNoTracking()
            .Where(run => runIds.Contains(run.Id))
            .Join(db.Threads, run => run.ThreadId, thread => thread.Id, (run, thread) => new
            {
                run.Id,
                run.Status,
                run.ThreadId,
                run.Error,
                Hidden = thread.ArchivedAt != null
                    && (thread.Origin == ThreadOrigin.RoutineCheck
                        || thread.Origin == ThreadOrigin.DailyReview
                        || thread.Origin == ThreadOrigin.Initiative),
            })
            .ToListAsync(cancellationToken);
        return found.ToDictionary(
            run => run.Id,
            run => new RunGlance(
                run.Status,
                run.Hidden ? null : run.ThreadId,
                run.Error?.Message,
                run.Hidden && run.Status is RunStatus.Completed));
    }

    /// <summary>For each of the threads that has one, the id of its active root run.</summary>
    public async Task<Dictionary<Guid, Guid>> ListActiveRunIds(IReadOnlyCollection<Guid> threadIds, CancellationToken cancellationToken)
    {
        var active = await db.Runs.AsNoTracking()
            .Where(run => threadIds.Contains(run.ThreadId) && run.ParentRunId == null
                && (run.Status == RunStatus.Queued || run.Status == RunStatus.Running || run.Status == RunStatus.Waiting))
            .Select(run => new { run.ThreadId, run.Id })
            .ToListAsync(cancellationToken);
        return active.GroupBy(run => run.ThreadId).ToDictionary(group => group.Key, group => group.Min(run => run.Id));
    }

    /// <summary>The run and the runs above it in its tree, nearest first, ending with the root.</summary>
    public Task<List<Run>> ListSelfAndAncestors(Guid runId, CancellationToken cancellationToken) =>
        db.Runs.FromSql(
                $"""
                WITH RECURSIVE chain AS (
                  SELECT id, parent_run_id, 0 AS distance FROM runs WHERE id = {runId}
                  UNION ALL
                  SELECT parent.id, parent.parent_run_id, chain.distance + 1
                  FROM runs parent JOIN chain ON parent.id = chain.parent_run_id)
                SELECT runs.* FROM runs JOIN chain ON runs.id = chain.id ORDER BY chain.distance
                """)
            .AsNoTracking()
            .ToListAsync(cancellationToken);

    /// <summary>The run and every run below it in its tree.</summary>
    public Task<List<Run>> ListSelfAndDescendants(Guid runId, CancellationToken cancellationToken) =>
        db.Runs.FromSql(
                $"""
                WITH RECURSIVE tree AS (
                  SELECT id FROM runs WHERE id = {runId}
                  UNION ALL
                  SELECT child.id FROM runs child JOIN tree ON child.parent_run_id = tree.id)
                SELECT runs.* FROM runs JOIN tree ON runs.id = tree.id
                """)
            .AsNoTracking()
            .ToListAsync(cancellationToken);

    /// <summary>The person each of the runs acts for, by run.</summary>
    public Task<Dictionary<Guid, Guid>> ListPrincipals(IReadOnlyCollection<Guid> runIds, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking()
            .Where(run => runIds.Contains(run.Id))
            .ToDictionaryAsync(run => run.Id, run => run.PrincipalUserId, cancellationToken);

    /// <summary>How many runs a tree holds, its root included.</summary>
    public Task<int> CountRunsInTree(Guid rootRunId, CancellationToken cancellationToken) =>
        db.Runs.CountAsync(run => run.RootRunId == rootRunId, cancellationToken);

    /// <summary>How many runs one run has begun beneath itself by handing work over, ended ones included.</summary>
    public Task<int> CountChildren(Guid parentRunId, CancellationToken cancellationToken) =>
        db.Runs.CountAsync(run => run.ParentRunId == parentRunId, cancellationToken);

    /// <summary>What every model call of a tree has cost so far, finished runs and working ones alike.</summary>
    public async Task<decimal> SumTreeCost(Guid rootRunId, CancellationToken cancellationToken) =>
        await db.UsageRecords.Where(usage => usage.RootRunId == rootRunId).SumAsync(usage => (decimal?)usage.Cost, cancellationToken) ?? 0m;

    /// <summary>The calls of one run recorded with missing or zero token usage, earlier executions included.</summary>
    public Task<int> CountUnmeteredCalls(Guid runId, CancellationToken cancellationToken) =>
        db.UsageRecords.CountAsync(
            usage => usage.RunId == runId && usage.InputTokens == 0 && usage.OutputTokens == 0,
            cancellationToken);

    /// <summary>The runs below the root that have not ended, deepest first, locked until the transaction ends.</summary>
    public async Task<List<Run>> ListOpenDescendantsForUpdate(Guid rootRunId, CancellationToken cancellationToken) =>
        await db.Runs.FromSql(
                $"""
                SELECT * FROM runs
                WHERE root_run_id = {rootRunId} AND id <> {rootRunId} AND status IN ('queued', 'running', 'waiting')
                ORDER BY depth DESC, id
                FOR UPDATE
                """)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// Root runs whose conversation the caller can see, newest id first, at most <paramref name="limit"/> of them.
    /// A run has no audience, so it is joined to its thread, which row-level security hides when the conversation is
    /// someone else's. A space admin is not exempt. <see cref="RunListFilter.After"/> excludes that id and every
    /// newer one. <see cref="RunListFilter.WaitingForCaller"/> keeps a root only when a call in its tree is one this
    /// person may answer.
    /// </summary>
    public async Task<List<ListedRun>> ListVisibleRoots(RunListFilter filter, int limit, CancellationToken cancellationToken)
    {
        var roots = db.Runs.AsNoTracking().Where(run => run.ParentRunId == null);

        if (filter.After is { } after)
        {
            // A run id is a version 7 UUID, so id order is the order the runs were created.
            roots = roots.Where(run => run.Id.CompareTo(after) < 0);
        }

        if (filter.BotId is { } botId)
        {
            roots = roots.Where(run => run.BotId == botId);
        }

        if (filter.Outcome is { } outcome)
        {
            roots = roots.Where(run => run.Status == outcome);
        }

        if (filter.Started is { } started)
        {
            roots = roots.Where(run => run.Trigger == started);
        }

        if (filter.WaitingForCaller)
        {
            var waiting = RootsWithAnAnswerableCall(filter.UserId, filter.IsSpaceAdmin, filter.SecretToolNames);
            roots = roots.Where(run => waiting.Any(id => id == run.Id));
        }

        return await (
            from run in roots
            join thread in db.Threads.AsNoTracking() on run.ThreadId equals thread.Id
            join bot in db.Bots.AsNoTracking() on run.BotId equals bot.Id
            orderby run.Id descending
            select new ListedRun(run, bot.Name, thread.Id))
            .Take(limit)
            .ToListAsync(cancellationToken);
    }

    /// <summary>Which of these roots have a call in the tree that <paramref name="userId"/> may answer.</summary>
    public async Task<List<Guid>> ListRootsWaitingFor(
        IReadOnlyCollection<Guid> rootIds,
        Guid userId,
        bool isSpaceAdmin,
        IReadOnlyCollection<string> secretToolNames,
        CancellationToken cancellationToken)
    {
        if (rootIds.Count == 0)
        {
            return [];
        }

        var waiting = RootsWithAnAnswerableCall(userId, isSpaceAdmin, secretToolNames);
        return await waiting.Where(id => rootIds.Contains(id)).Distinct().ToListAsync(cancellationToken);
    }

    #endregion

    #region Writes

    public void Add(Run run) => db.Runs.Add(run);

    public void Add(UsageRecord usage) => db.UsageRecords.Add(usage);

    /// <summary>Wakes every server's workers when the transaction commits. PostgreSQL delivers nothing if it rolls back.</summary>
    public Task SignalWorkers(CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync($"SELECT pg_notify({WakeChannel}, '')", cancellationToken);

    /// <summary>
    /// Adds a run's usage to <c>subtree_usage</c> on the run itself and on every run above it in its tree, once, when
    /// it has ended. The rows are locked root first, the order every other writer of a tree takes them in.
    /// </summary>
    public async Task AddToSubtreeUsage(Guid runId, RunUsage usage, CancellationToken cancellationToken)
    {
        var chain = await db.Runs.FromSql(
                $"""
                WITH RECURSIVE chain AS (
                  SELECT id, parent_run_id, 0 AS distance FROM runs WHERE id = {runId}
                  UNION ALL
                  SELECT parent.id, parent.parent_run_id, chain.distance + 1
                  FROM runs parent JOIN chain ON parent.id = chain.parent_run_id)
                SELECT runs.* FROM runs JOIN chain ON runs.id = chain.id ORDER BY chain.distance DESC FOR UPDATE OF runs
                """)
            .ToListAsync(cancellationToken);

        foreach (var run in chain)
        {
            run.SubtreeUsage = run.SubtreeUsage.Plus(usage);
        }
    }

    /// <summary>Asks the run and every run below it in its tree to stop, in one statement.</summary>
    public Task<int> RequestCancel(Guid runId, CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"""
            WITH RECURSIVE tree AS (
              SELECT id FROM runs WHERE id = {runId}
              UNION ALL
              SELECT child.id FROM runs child JOIN tree ON child.parent_run_id = tree.id)
            UPDATE runs SET cancel_requested_at = now()
            FROM tree
            WHERE runs.id = tree.id AND runs.cancel_requested_at IS NULL
              AND runs.status IN ('queued', 'running', 'waiting')
            """,
            cancellationToken);

    #endregion

    #region Leases

    /// <summary>
    /// Leases runnable root runs across all spaces to this worker. The caller's transaction has no space set: the
    /// function is the bypass, it returns ids only, and the worker then opens a scope for each run's own space.
    /// </summary>
    public Task<List<ClaimedRun>> Claim(string worker, int limit, CancellationToken cancellationToken) =>
        db.Database
            .SqlQuery<ClaimedRun>($"SELECT run_id, space_id, principal_user_id FROM sys.claim_runs({worker}, {limit})")
            .ToListAsync(cancellationToken);

    /// <summary>
    /// Whether this worker still holds the root run whose lease covers <paramref name="runId"/>, and whether a stop
    /// was requested of <paramref name="runId"/> itself. A child run has no lease of its own: its tree's root holds it.
    /// </summary>
    public async Task<LeaseState> ReadLease(Guid leaseRunId, Guid runId, RunFence fence, CancellationToken cancellationToken)
    {
        if (leaseRunId == runId)
        {
            return await ReadLease(runId, fence, cancellationToken);
        }

        var held = await ReadLease(leaseRunId, fence, cancellationToken);
        var cancelRequested = await db.Runs.AsNoTracking()
            .AnyAsync(found => found.Id == runId && found.CancelRequestedAt != null, cancellationToken);
        return held with { CancelRequested = cancelRequested };
    }

    /// <summary>Whether this worker still holds the run, and whether a stop was requested.</summary>
    public async Task<LeaseState> ReadLease(Guid runId, RunFence fence, CancellationToken cancellationToken)
    {
        var run = await db.Runs.AsNoTracking()
            .Where(found => found.Id == runId)
            .Select(found => new { found.Status, found.LeaseOwner, found.Attempt, found.CancelRequestedAt })
            .SingleOrDefaultAsync(cancellationToken);
        return new LeaseState(
            run is { Status: RunStatus.Running } && run.LeaseOwner == fence.Worker && run.Attempt == fence.Attempt,
            run?.CancelRequestedAt is not null);
    }

    /// <summary>Pushes the lease out again. False when the run is no longer this worker's.</summary>
    public async Task<bool> RenewLease(Guid runId, RunFence fence, CancellationToken cancellationToken) =>
        await db.Database.ExecuteSqlAsync(
            $"""
            UPDATE runs SET lease_expires_at = now() + interval '45 seconds'
            WHERE id = {runId} AND lease_owner = {fence.Worker} AND attempt = {fence.Attempt} AND status = 'running'
            """,
            cancellationToken) == 1;

    /// <summary>Gives the lease up at once, so another worker can take the run without waiting for it to expire.</summary>
    public Task ReleaseLease(Guid runId, RunFence fence, CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"""
            UPDATE runs SET lease_expires_at = now() - interval '1 second'
            WHERE id = {runId} AND lease_owner = {fence.Worker} AND attempt = {fence.Attempt} AND status = 'running'
            """,
            cancellationToken);

    #endregion

    #region Answerable Calls

    /// <summary>
    /// Root ids with a pending call this person may answer. The root must be waiting and not being cancelled, the
    /// same gate as an answer: a child run's own status does not count. The root's conversation is joined, so a call
    /// on a delegated child stays hidden when that conversation is private. The run's own person may answer any call.
    /// A space admin may answer one they can see, except a secret, which stays with the run's person.
    /// </summary>
    private IQueryable<Guid> RootsWithAnAnswerableCall(
        Guid userId,
        bool isSpaceAdmin,
        IReadOnlyCollection<string> secretToolNames)
    {
        var secrets = secretToolNames.ToArray();
        return
            from call in db.ToolCalls.AsNoTracking()
            join run in db.Runs.AsNoTracking() on call.RunId equals run.Id
            join root in db.Runs.AsNoTracking() on run.RootRunId equals root.Id
            join thread in db.Threads.AsNoTracking() on root.ThreadId equals thread.Id
            where call.Status == ToolCallStatus.PendingApproval
                && root.Status == RunStatus.Waiting
                && root.CancelRequestedAt == null
                && thread.Id == root.ThreadId
                && (run.PrincipalUserId == userId || (isSpaceAdmin && !secrets.Contains(call.ToolName)))
            select root.Id;
    }

    #endregion
}
