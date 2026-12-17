namespace Drover.Engine.Connectors;

/// <summary>
/// Server-side broker for the connector job channel. Inserts a job in a short tenant scope, waits outside any tenant
/// scope using in-process wakes from <see cref="ConnectorHub"/> with a 5-second database fallback, forwards streamed
/// output in arrival order up to the per-job cap, enforces unclaimed (30 s) and lease (45 s) deadlines, and deletes
/// the <c>connector_jobs</c> row on every exit. A screen job's picture travels through the hub to the waiting call
/// and is never written to the row.
/// </summary>
public sealed class ConnectorBroker(
    ConnectorHub hub,
    RunScopes scopes,
    IOptions<RunOptions> runOptions,
    TimeProvider time,
    ILogger<ConnectorBroker> logger)
{
    #region Constants

    public const int MaxActiveJobsPerConnector = 8;

    public const long MaxOutputBodyBytes = 256 * 1024;

    /// <summary>The most a result's JSON may take, with or without a picture beside it.</summary>
    public const long MaxResultBodyBytes = 2 * 1024 * 1024;

    /// <summary>The most a screen result's PNG may take.</summary>
    public const int MaxPictureBytes = ConnectorLimits.MaxPictureBytes;

    /// <summary>
    /// The body limit of the result route: the JSON, the largest picture as base64, and room for the field names.
    /// </summary>
    public const long MaxScreenResultBodyBytes = MaxResultBodyBytes + (((MaxPictureBytes + 2L) / 3) * 4) + 1024;

    public const string PictureLostSentence = "The picture did not arrive. Try again.";

    private const int MaxStreamNameLength = 32;

    #endregion

    #region Properties

    public static TimeSpan ClaimLongPollTimeout { get; } = TimeSpan.FromSeconds(25);

    public static TimeSpan LeaseDuration { get; } = TimeSpan.FromSeconds(45);

    public static TimeSpan UnclaimedTimeout { get; } = TimeSpan.FromSeconds(30);

    public static TimeSpan FallbackPollInterval { get; } = TimeSpan.FromSeconds(5);

    /// <summary>Runs between a claim's empty database read and its wait. Not used outside tests.</summary>
    internal Func<CancellationToken, Task>? BeforeClaimWait { get; set; }

    /// <summary>Runs as a tool call enters its post-insert wait loop. Not used outside tests.</summary>
    internal Action? OnJobWaitEntered { get; set; }

    /// <summary>
    /// Runs after a result has committed to the job row and before the waiting call is woken. Not used outside tests.
    /// </summary>
    internal Func<Task>? AfterResultStored { get; set; }

    /// <summary>
    /// Runs each time a tool call's or a claim's wait has armed its timer. A timer is sized from a read of the clock,
    /// so a test moves a fake clock only after this, never between that read and the timer. Not used outside tests.
    /// </summary>
    internal Action? OnWaitArmed { get; set; }

    #endregion

    #region Public Methods

    /// <summary>
    /// Queues one job for <paramref name="connectorId"/> in a short tenant scope, signals waiting claims after commit,
    /// then waits outside any tenant scope for output and the final result. Always deletes the job row before exit.
    /// </summary>
    public Task<ConnectorJobOutcome> RunJob(
        BuiltinToolCall call,
        Guid connectorId,
        ConnectorJobKind kind,
        JsonElement request,
        CancellationToken cancellationToken) =>
        QueueAndWait(call, connectorId, kind, request, takesPicture: false, cancellationToken);

    /// <summary>
    /// <see cref="RunJob"/> for a job whose result may carry a picture of the screen. The picture reaches the outcome
    /// through <see cref="ConnectorHub"/> and never through the job row. A job run any other way takes no picture.
    /// </summary>
    public Task<ConnectorJobOutcome> RunScreenJob(
        BuiltinToolCall call,
        Guid connectorId,
        ConnectorJobKind kind,
        JsonElement request,
        CancellationToken cancellationToken) =>
        QueueAndWait(call, connectorId, kind, request, takesPicture: true, cancellationToken);

    /// <summary>
    /// Long-polls up to <see cref="ClaimLongPollTimeout"/> for the oldest queued job for
    /// <paramref name="connectorId"/>. Never holds a tenant scope across the wait. Ends immediately with
    /// <see cref="ClaimJobOutcome.Unauthorized"/> when the connector is removed.
    /// </summary>
    public async Task<ClaimJobResult> Claim(
        Guid spaceId,
        Guid userId,
        Guid connectorId,
        Guid credentialStamp,
        CancellationToken cancellationToken)
    {
        var tenant = scopes.For(spaceId, userId);
        using var waiter = hub.EnterClaim(spaceId, userId, connectorId);
        var deadline = time.GetUtcNow() + ClaimLongPollTimeout;

        while (true)
        {
            // Arm the waiter before reading the database so an insert between read and wait is never lost.
            var signal = waiter.PrepareWait();

            var (exists, claimed) = await TryClaimOnce(tenant, connectorId, credentialStamp, cancellationToken);

            if (!exists)
            {
                return ClaimJobResult.Unauthorized();
            }

            if (claimed is not null)
            {
                hub.NotifyJobClaimed(claimed.Id, claimed.LeaseExpiresAt!.Value);
                return ClaimJobResult.Assigned(ToAssignment(claimed));
            }

            if (BeforeClaimWait is { } hook)
            {
                await hook(cancellationToken);
            }

            if (waiter.IsRemoved)
            {
                return ClaimJobResult.Unauthorized();
            }

            var remaining = deadline - time.GetUtcNow();

            if (remaining <= TimeSpan.Zero)
            {
                return ClaimJobResult.Empty();
            }

            var waitFor = remaining < FallbackPollInterval ? remaining : FallbackPollInterval;

            try
            {
                // Parked only once the timer is armed: a test that waits for a parked claim and then moves its fake
                // clock must never move it between the read of the time above and the timer that read sized.
                await WaitForSignalOrDelay(
                    signal,
                    waitFor,
                    time,
                    () =>
                    {
                        waiter.MarkWaiting(true);
                        OnWaitArmed?.Invoke();
                    },
                    cancellationToken);
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                logger.LogDebug("Ended open claim for connector {ConnectorId} on cancellation", connectorId);
                return waiter.IsRemoved ? ClaimJobResult.Unauthorized() : ClaimJobResult.Empty();
            }
            finally
            {
                waiter.MarkWaiting(false);
            }

            if (waiter.IsRemoved)
            {
                return ClaimJobResult.Unauthorized();
            }
        }
    }

    /// <summary>
    /// Renews a claimed job's lease by <see cref="LeaseDuration"/> and signals the waiting call after commit. Returns
    /// <see cref="HeartbeatJobOutcome.Cancel"/> when the job row is gone or its <c>tool_calls</c> row is no longer
    /// <c>running</c> (deleting the job row in the latter case), and <see cref="HeartbeatJobOutcome.Conflict"/> when
    /// the claim id, connector, status, or lease does not match.
    /// </summary>
    public async Task<HeartbeatJobOutcome> Heartbeat(
        Guid spaceId,
        Guid userId,
        Guid connectorId,
        Guid jobId,
        Guid claimId,
        CancellationToken cancellationToken)
    {
        var tenant = scopes.For(spaceId, userId);
        DateTimeOffset? renewedLease = null;
        var cancelledRow = false;

        var outcome = await tenant.Transact(
            async services =>
            {
                var now = time.GetUtcNow();
                var connectorRepo = services.GetRequiredService<ConnectorRepository>();
                var jobRepo = services.GetRequiredService<ConnectorJobRepository>();
                var toolCallRepo = services.GetRequiredService<ToolCallRepository>();

                await connectorRepo.TryTouchLastSeen(
                    connectorId,
                    now,
                    now - ConnectorService.LastSeenWriteInterval,
                    cancellationToken);

                var job = await jobRepo.Find(jobId, cancellationToken);

                if (job is null)
                {
                    return HeartbeatJobOutcome.Cancel;
                }

                if (job.ConnectorId != connectorId
                    || job.ClaimId != claimId
                    || job.Status != ConnectorJobStatus.Claimed
                    || job.LeaseExpiresAt is not { } currentLease
                    || currentLease <= now)
                {
                    return HeartbeatJobOutcome.Conflict;
                }

                var toolCallStatus = await toolCallRepo.FindStatus(job.ToolCallId, cancellationToken);

                if (toolCallStatus != ToolCallStatus.Running
                    || BrowserCommand.IsBrowserRequest(job.Request)
                        && !await BrowserStillAllowed(services, job, cancellationToken))
                {
                    if (await jobRepo.TryDeleteClaimed(jobId, connectorId, claimId, now, cancellationToken))
                    {
                        cancelledRow = true;
                        return HeartbeatJobOutcome.Cancel;
                    }

                    return await jobRepo.Find(jobId, cancellationToken) is null
                        ? HeartbeatJobOutcome.Cancel
                        : HeartbeatJobOutcome.Conflict;
                }

                var nextLease = now + LeaseDuration;

                if (await jobRepo.TryRenewLease(jobId, connectorId, claimId, now, nextLease, cancellationToken))
                {
                    renewedLease = nextLease;
                    return HeartbeatJobOutcome.Renewed;
                }

                return await jobRepo.Find(jobId, cancellationToken) is null
                    ? HeartbeatJobOutcome.Cancel
                    : HeartbeatJobOutcome.Conflict;
            },
            cancellationToken);

        // Signal the waiting call only after the database transaction has committed.
        if (outcome == HeartbeatJobOutcome.Renewed && renewedLease is { } lease)
        {
            hub.NotifyHeartbeat(jobId, lease);
        }
        else if (cancelledRow)
        {
            hub.NotifyJobCancelled(jobId);
        }

        return outcome;
    }

    /// <summary>
    /// Validates the active claim for <paramref name="jobId"/> in a short scope and publishes one output chunk in
    /// arrival order after commit. Past the per-job output cap, text is dropped and the call's result marks truncated.
    /// </summary>
    public async Task<JobWriteResult> SubmitOutput(
        Guid spaceId,
        Guid userId,
        Guid connectorId,
        Guid jobId,
        ConnectorJobOutputRequest request,
        CancellationToken cancellationToken)
    {
        if (ValidateOutput(request, out var stream) is { } problem)
        {
            return JobWriteResult.Invalid(problem);
        }

        var tenant = scopes.For(spaceId, userId);

        var outcome = await tenant.Transact(
            async services =>
            {
                var now = time.GetUtcNow();
                var connectorRepo = services.GetRequiredService<ConnectorRepository>();
                var jobRepo = services.GetRequiredService<ConnectorJobRepository>();

                await connectorRepo.TryTouchLastSeen(
                    connectorId,
                    now,
                    now - ConnectorService.LastSeenWriteInterval,
                    cancellationToken);

                if (await jobRepo.IsClaimActive(jobId, connectorId, request.ClaimId, now, cancellationToken))
                {
                    return JobWriteOutcome.Accepted;
                }

                return await jobRepo.Find(jobId, cancellationToken) is null
                    ? JobWriteOutcome.Gone
                    : JobWriteOutcome.Conflict;
            },
            cancellationToken);

        if (outcome == JobWriteOutcome.Accepted)
        {
            hub.PublishOutput(jobId, stream, request.Text);
            return JobWriteResult.Accepted();
        }

        return outcome == JobWriteOutcome.Gone ? JobWriteResult.Gone() : JobWriteResult.Conflict();
    }

    /// <summary>
    /// Stores the final result for <paramref name="jobId"/> when the claim is still active, commits, and wakes the
    /// waiting tool call after commit. A picture in the request is handed to the waiting call through
    /// <see cref="ConnectorHub"/> and never stored; with no call waiting in this process the bytes are dropped and the
    /// stored result is the failure the call then reports.
    /// </summary>
    public async Task<JobWriteResult> SubmitResult(
        Guid spaceId,
        Guid userId,
        Guid connectorId,
        Guid jobId,
        ConnectorJobResultRequest request,
        CancellationToken cancellationToken)
    {
        if (request.Result.ValueKind == JsonValueKind.Undefined)
        {
            return JobWriteResult.Invalid("A job result payload is required.");
        }

        if (ValidateResultSize(request) is { } tooLarge)
        {
            return JobWriteResult.TooLarge(tooLarge);
        }

        var picture = request.Picture;

        if (picture is not null && PictureFormat.MediaType(picture) is null)
        {
            return JobWriteResult.Invalid("A picture must be a PNG or a JPEG.");
        }

        var offer = picture is null
            ? ConnectorHub.PictureOffer.Held
            : hub.OfferPicture(jobId, connectorId, spaceId, userId, request.ClaimId, picture);

        if (offer == ConnectorHub.PictureOffer.NotWanted)
        {
            return JobWriteResult.Invalid("This job takes no picture.");
        }

        var stored = offer == ConnectorHub.PictureOffer.NoWaiter
            ? JsonSerializer.SerializeToElement(new StoredJobResult(PictureLost(), true))
            : JsonSerializer.SerializeToElement(new StoredJobResult(SanitizeJson(request.Result), request.IsError));
        var tenant = scopes.For(spaceId, userId);

        var outcome = await tenant.Transact(
            async services =>
            {
                var now = time.GetUtcNow();
                var connectorRepo = services.GetRequiredService<ConnectorRepository>();
                var jobRepo = services.GetRequiredService<ConnectorJobRepository>();

                await connectorRepo.TryTouchLastSeen(
                    connectorId,
                    now,
                    now - ConnectorService.LastSeenWriteInterval,
                    cancellationToken);

                if (await jobRepo.TryComplete(jobId, connectorId, request.ClaimId, now, stored, cancellationToken))
                {
                    return JobWriteOutcome.Accepted;
                }

                return await jobRepo.Find(jobId, cancellationToken) is null
                    ? JobWriteOutcome.Gone
                    : JobWriteOutcome.Conflict;
            },
            cancellationToken);

        if (outcome == JobWriteOutcome.Accepted)
        {
            if (AfterResultStored is { } hook)
            {
                await hook();
            }

            hub.NotifyJobCompleted(jobId);
            return JobWriteResult.Accepted();
        }

        if (picture is not null)
        {
            hub.WithdrawPicture(jobId, picture);
        }

        return outcome == JobWriteOutcome.Gone ? JobWriteResult.Gone() : JobWriteResult.Conflict();
    }

    public static string NotConnectedSentence(string connectorName) =>
        $"{connectorName} is not connected. Start the connector there and try again.";

    public static string StoppedAnsweringSentence(string connectorName) =>
        $"{connectorName} stopped answering. Check the connector is running there, then ask again.";

    public static string BusySentence(string connectorName) => $"{connectorName} is busy.";

    public static string RemovedSentence(string connectorName) =>
        $"{connectorName} was removed. Pair it again to use it.";

    #endregion

    #region Private Methods

    private async Task<ConnectorJobOutcome> QueueAndWait(
        BuiltinToolCall call,
        Guid connectorId,
        ConnectorJobKind kind,
        JsonElement request,
        bool takesPicture,
        CancellationToken cancellationToken)
    {
        var jobId = Guid.CreateVersion7();
        var maxOutputChars = Math.Max(1, runOptions.Value.MaxToolResultCharacters / 2);
        using var liveJob = hub.RegisterJob(
            jobId,
            connectorId,
            call.Tenant.SpaceId,
            call.Tenant.UserId,
            maxOutputChars,
            takesPicture);

        var (connectorName, insertedAt) = await InsertJob(call, jobId, connectorId, kind, request, cancellationToken);
        var rowDeleted = false;
        var outputPump = PumpOutput(liveJob, call);

        // Signal waiting claims only after the job insert transaction has committed.
        hub.NotifyJobQueued(connectorId);

        try
        {
            var unclaimedDeadline = insertedAt + UnclaimedTimeout;
            OnJobWaitEntered?.Invoke();

            while (true)
            {
                cancellationToken.ThrowIfCancellationRequested();
                var state = liveJob.ReadState();

                if (state.ConnectorRemoved)
                {
                    throw new BuiltinToolException(RemovedSentence(connectorName));
                }

                if (state.Cancelled)
                {
                    throw new BuiltinToolException(StoppedAnsweringSentence(connectorName));
                }

                if (state.Completed)
                {
                    var row = await TakeCompletedRow(call.Tenant, jobId);
                    rowDeleted = true;
                    liveJob.CompleteOutput();
                    await outputPump;
                    var picture = liveJob.TakePicture(row?.ClaimId);
                    return BuildOutcome(row, connectorName, call, liveJob.OutputTruncated, picture);
                }

                var now = time.GetUtcNow();

                if (!state.Claimed)
                {
                    if (now >= unclaimedDeadline)
                    {
                        var synced = await SyncFromDatabase(call.Tenant, jobId, cancellationToken);

                        if (synced is not null)
                        {
                            ApplyRowState(liveJob, synced, now);

                            if (synced.Status != ConnectorJobStatus.Queued)
                            {
                                continue;
                            }
                        }

                        throw new BuiltinToolException(NotConnectedSentence(connectorName));
                    }
                }
                else
                {
                    var leaseDeadline = state.LeaseExpiresAt ?? (insertedAt + LeaseDuration);

                    if (now >= leaseDeadline)
                    {
                        // Confirm lease loss with one database re-read before failing the call.
                        var synced = await SyncFromDatabase(call.Tenant, jobId, cancellationToken);

                        if (synced is not null)
                        {
                            if (synced.Status == ConnectorJobStatus.Done)
                            {
                                liveJob.SyncCompleted();
                                continue;
                            }

                            if (synced.Status == ConnectorJobStatus.Claimed
                                && synced.LeaseExpiresAt is { } freshLease
                                && freshLease > time.GetUtcNow())
                            {
                                liveJob.SyncClaimed(freshLease);
                                continue;
                            }
                        }

                        throw new BuiltinToolException(StoppedAnsweringSentence(connectorName));
                    }
                }

                var waitTask = liveJob.PrepareWait();
                var nextDeadline = state.Claimed
                    ? state.LeaseExpiresAt ?? (insertedAt + LeaseDuration)
                    : unclaimedDeadline;
                var remaining = nextDeadline - time.GetUtcNow();
                var waitFor = remaining < FallbackPollInterval ? remaining : FallbackPollInterval;

                if (waitFor > TimeSpan.Zero)
                {
                    var woken = await WaitForSignalOrDelay(
                        waitTask,
                        waitFor,
                        time,
                        () => OnWaitArmed?.Invoke(),
                        cancellationToken);

                    if (!woken)
                    {
                        var synced = await SyncFromDatabase(call.Tenant, jobId, cancellationToken)
                            ?? throw new BuiltinToolException(StoppedAnsweringSentence(connectorName));

                        ApplyRowState(liveJob, synced, time.GetUtcNow());
                    }
                }
            }
        }
        finally
        {
            liveJob.CompleteOutput();

            try
            {
                await outputPump;
            }
            catch (OperationCanceledException)
            {
                logger.LogDebug("Stopped output pump for cancelled connector job {JobId}", jobId);
            }

            if (!rowDeleted)
            {
                await DeleteRowQuietly(call.Tenant, jobId);
            }
        }
    }

    private async Task<(string ConnectorName, DateTimeOffset InsertedAt)> InsertJob(
        BuiltinToolCall call,
        Guid jobId,
        Guid connectorId,
        ConnectorJobKind kind,
        JsonElement request,
        CancellationToken cancellationToken) =>
        await call.Tenant.Transact(
            async services =>
            {
                var connectorRepo = services.GetRequiredService<ConnectorRepository>();
                var jobRepo = services.GetRequiredService<ConnectorJobRepository>();
                var runRepo = services.GetRequiredService<RunRepository>();
                var threadRepo = services.GetRequiredService<ThreadRepository>();

                await jobRepo.LockForConnector(connectorId, cancellationToken);

                var connector = await connectorRepo.Find(connectorId, cancellationToken);

                if (connector is null || connector.PairedAt is null)
                {
                    throw new BuiltinToolException("That computer is no longer paired.");
                }

                if ((connector.Platform == Connector.BrowserPlatform) != BrowserCommand.IsBrowserRequest(request))
                {
                    throw new BuiltinToolException("This connector cannot accept that kind of job.");
                }

                var now = time.GetUtcNow();
                var connected = LocalReach.IsConnected(connector, hub.HasOpenClaim, now);

                if (!connected)
                {
                    throw new BuiltinToolException(NotConnectedSentence(connector.Name));
                }

                if (await jobRepo.CountActive(connectorId, cancellationToken) >= MaxActiveJobsPerConnector)
                {
                    throw new BuiltinToolException(BusySentence(connector.Name));
                }

                var (unattended, shared) = await ResolveRootFlags(call, runRepo, threadRepo, cancellationToken);

                jobRepo.Add(new ConnectorJob
                {
                    Id = jobId,
                    AudienceUserId = call.Tenant.UserId,
                    ConnectorId = connectorId,
                    ToolCallId = call.ToolCallId,
                    Kind = kind,
                    Request = SanitizeJson(request),
                    Status = ConnectorJobStatus.Queued,
                    Unattended = unattended,
                    Shared = shared,
                    CreatedAt = now,
                });

                return (connector.Name, now);
            },
            cancellationToken);

    private static async Task<(bool Unattended, bool Shared)> ResolveRootFlags(
        BuiltinToolCall call,
        RunRepository runs,
        ThreadRepository threads,
        CancellationToken cancellationToken)
    {
        var run = await runs.FindRun(call.RunId, cancellationToken);

        if (run is null)
        {
            var fallbackShared = call.AudienceUserId != Guid.Empty && call.AudienceUserId != call.Tenant.UserId;
            return (false, fallbackShared);
        }

        var rootRun = run.RootRunId == run.Id
            ? run
            : await runs.FindRun(run.RootRunId, cancellationToken) ?? run;
        var rootThread = await threads.FindThread(rootRun.ThreadId, cancellationToken);

        var unattended = rootRun.Trigger != RunTrigger.Message;
        var shared = rootThread is null || rootThread.AudienceUserId != call.Tenant.UserId;
        return (unattended, shared);
    }

    private async Task<(bool Exists, ConnectorJob? Job)> TryClaimOnce(
        RunTenant tenant,
        Guid connectorId,
        Guid credentialStamp,
        CancellationToken cancellationToken) =>
        await tenant.Transact(
            async services =>
            {
                var connectorRepo = services.GetRequiredService<ConnectorRepository>();
                var jobRepo = services.GetRequiredService<ConnectorJobRepository>();
                var connector = await connectorRepo.Find(connectorId, cancellationToken);

                if (connector is null || connector.PairedAt is null || connector.CredentialStamp != credentialStamp)
                {
                    return (false, null);
                }

                var now = time.GetUtcNow();
                await connectorRepo.TryTouchLastSeen(
                    connectorId,
                    now,
                    now - ConnectorService.LastSeenWriteInterval,
                    cancellationToken);

                var claimed = await jobRepo.ClaimNext(
                    connectorId,
                    Guid.CreateVersion7(),
                    now + LeaseDuration,
                    cancellationToken);

                if (claimed is not null && connector.Platform == Connector.BrowserPlatform
                    && !await BrowserStillAllowed(services, claimed, cancellationToken))
                {
                    await jobRepo.Delete(claimed.Id, cancellationToken);
                    return (true, null);
                }

                return (true, claimed);
            },
            cancellationToken);

    // A prompt can outlive a deployment, a bot selection or a tool grant. Recheck before the extension gets
    // any arguments and again on the heartbeat it sends after consent, immediately before acting.
    private async Task<bool> BrowserStillAllowed(
        IServiceProvider services,
        ConnectorJob job,
        CancellationToken token)
    {
        var rules = services.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules;
        if (!rules.AllowLocalConnectors || !rules.AllowLocalScreen || job.Unattended || job.Shared
            || !hub.HasLiveJob(job.Id, job.ConnectorId) || !BrowserCommand.IsBrowserRequest(job.Request))
        {
            return false;
        }

        if (job.Request.GetProperty("action").GetString() == "pilot"
            && !await LocalPilot.FastUseReady(services, job.SpaceId, rules, token))
        {
            return false;
        }

        var call = await services.GetRequiredService<ToolCallRepository>().GetToolCall(job.ToolCallId, token);
        if (call is not { Status: ToolCallStatus.Running } || !LocalBrowser.IsBrowserTool(call.ToolName))
        {
            return false;
        }

        var run = await services.GetRequiredService<RunRepository>().FindRun(call.RunId, token);
        if (run is null || run.PrincipalUserId != job.AudienceUserId
            || run.BotId != job.Request.GetProperty("botId").GetGuid())
        {
            return false;
        }

        var bot = await services.GetRequiredService<BotRepository>().FindBot(run.BotId, token);
        var grant = await services.GetRequiredService<ToolRepository>().FindEffectiveGrant(run.BotId, call.ToolId, token);
        if (bot is not { Status: BotStatus.Active } || grant is not (GrantEffect.Allow or GrantEffect.Ask))
        {
            return false;
        }

        if (grant == GrantEffect.Ask && call.DecidedByUserId != job.AudienceUserId)
        {
            var level = await services.GetRequiredService<PolicyService>().GetApprovalLevel(bot, token);
            if (ApprovalLevels.NeedsPerson(level, ToolRisk.Risky))
            {
                return false;
            }
        }

        var reach = await LocalReach.Read(services, run.Id, hub.HasOpenClaim, time.GetUtcNow(), token);
        return reach.Browsers.Any(browser => browser.Id == job.ConnectorId)
            && reach.RootThreadId == job.Request.GetProperty("conversation").GetGuid();
    }

    private static Task<ConnectorJob?> TakeCompletedRow(RunTenant tenant, Guid jobId) =>
        tenant.Transact(
            async services =>
            {
                var jobRepo = services.GetRequiredService<ConnectorJobRepository>();
                var row = await jobRepo.Find(jobId, CancellationToken.None);
                await jobRepo.Delete(jobId, CancellationToken.None);
                return row;
            },
            CancellationToken.None);

    private static Task<ConnectorJob?> SyncFromDatabase(
        RunTenant tenant,
        Guid jobId,
        CancellationToken cancellationToken) =>
        tenant.Transact(
            services => services.GetRequiredService<ConnectorJobRepository>().Find(jobId, cancellationToken),
            cancellationToken);

    private static void ApplyRowState(ConnectorHub.LiveJob liveJob, ConnectorJob row, DateTimeOffset now)
    {
        if (row.Status == ConnectorJobStatus.Done)
        {
            liveJob.SyncCompleted();
        }
        else if (row.Status == ConnectorJobStatus.Claimed)
        {
            liveJob.SyncClaimed(row.LeaseExpiresAt ?? now + LeaseDuration);
        }
    }

    private async Task DeleteRowQuietly(RunTenant tenant, Guid jobId)
    {
        try
        {
            await tenant.Transact(
                services => services.GetRequiredService<ConnectorJobRepository>().Delete(jobId, CancellationToken.None),
                CancellationToken.None);
        }
        catch (Exception ex)
        {
            logger.LogWarning(ex, "Could not delete finished connector job {JobId}", jobId);
        }
    }

    private static async Task PumpOutput(ConnectorHub.LiveJob liveJob, BuiltinToolCall call)
    {
        await foreach (var chunk in liveJob.ReadOutput())
        {
            var text = call.Redact(chunk.Text);

            if (text.Length > 0)
            {
                await call.Output(chunk with { Text = text });
            }
        }
    }

    private static ConnectorJobOutcome BuildOutcome(
        ConnectorJob? row,
        string connectorName,
        BuiltinToolCall call,
        bool outputTruncated,
        byte[]? picture)
    {
        if (row?.Result is not { } stored)
        {
            throw new BuiltinToolException(StoppedAnsweringSentence(connectorName));
        }

        var (payload, isError) = UnpackResult(stored);
        var redacted = call.RedactJson(payload);
        var truncated = outputTruncated || HasTruncatedTrue(redacted);
        var finalPayload = outputTruncated ? WithTruncatedTrue(redacted) : redacted;
        return new ConnectorJobOutcome(finalPayload, isError, truncated, isError ? null : picture);
    }

    private static (JsonElement Payload, bool IsError) UnpackResult(JsonElement stored)
    {
        if (stored.ValueKind == JsonValueKind.Object
            && stored.TryGetProperty("payload", out var payload)
            && stored.TryGetProperty("isError", out var errorProp)
            && errorProp.ValueKind is JsonValueKind.True or JsonValueKind.False)
        {
            return (payload.Clone(), errorProp.GetBoolean());
        }

        return (stored.Clone(), false);
    }

    private static bool HasTruncatedTrue(JsonElement element) =>
        element.ValueKind == JsonValueKind.Object
        && element.TryGetProperty("truncated", out var value)
        && value.ValueKind == JsonValueKind.True;

    private static JsonElement WithTruncatedTrue(JsonElement element)
    {
        if (element.ValueKind != JsonValueKind.Object)
        {
            return element;
        }

        if (JsonNode.Parse(element.GetRawText()) is not JsonObject node)
        {
            return element;
        }

        node["truncated"] = true;
        return JsonSerializer.SerializeToElement(node);
    }

    private static JsonElement SanitizeJson(JsonElement element)
    {
        var raw = element.GetRawText();

        if (!raw.Contains("\\u0000", StringComparison.OrdinalIgnoreCase))
        {
            return element;
        }

        return JsonElement.Parse(raw.Replace("\\u0000", "\\uFFFD", StringComparison.OrdinalIgnoreCase));
    }

    private static string? ValidateResultSize(ConnectorJobResultRequest request)
    {
        if (Encoding.UTF8.GetByteCount(request.Result.GetRawText()) > MaxResultBodyBytes)
        {
            return "A job result must be at most 2 MiB.";
        }

        return request.Picture is { Length: > MaxPictureBytes } ? "A picture must be at most 4 MiB." : null;
    }

    private static JsonElement PictureLost() =>
        JsonSerializer.SerializeToElement(new JsonObject { ["error"] = PictureLostSentence });

    private static string? ValidateOutput(ConnectorJobOutputRequest request, out string stream)
    {
        stream = string.Empty;

        if (request.Stream is null || request.Stream.Any(char.IsControl))
        {
            return "Output stream name must not contain control characters.";
        }

        var trimmed = request.Stream.Trim();

        if (trimmed.Length is 0 or > MaxStreamNameLength)
        {
            return $"Output stream name must be between 1 and {MaxStreamNameLength} characters.";
        }

        if (request.Text is null)
        {
            return "Output text is required.";
        }

        stream = trimmed;
        return null;
    }

    private static ConnectorJobAssignment ToAssignment(ConnectorJob job) => new(
        job.Id,
        job.ClaimId!.Value,
        BrowserCommand.IsBrowserRequest(job.Request) ? ConnectorJobKinds.Browser : WireKind(job.Kind, job.Request),
        job.Request,
        job.Unattended,
        job.Shared,
        job.LeaseExpiresAt!.Value);

    // Distinct wire names make older connectors refuse a request instead of taking a picture or pressing once.
    private static string WireKind(ConnectorJobKind kind, JsonElement request) => kind switch
    {
        ConnectorJobKind.Run => "run",
        ConnectorJobKind.ReadFile => "read_file",
        ConnectorJobKind.WriteFile => "write_file",
        ConnectorJobKind.ListFiles => "list_files",
        ConnectorJobKind.Agent => "agent",
        ConnectorJobKind.ScreenWindows => ConnectorJobKinds.ScreenWindows,
        ConnectorJobKind.ScreenLook when request.ValueKind is JsonValueKind.Object
            && request.TryGetProperty("treeOnly", out var tree) && tree.ValueKind is JsonValueKind.True
                => ConnectorJobKinds.ScreenTree,
        ConnectorJobKind.ScreenLook => ConnectorJobKinds.ScreenLook,
        ConnectorJobKind.ScreenClick when request.ValueKind is JsonValueKind.Object
            && request.TryGetProperty("steps", out _) => ConnectorJobKinds.ScreenQueue,
        ConnectorJobKind.ScreenClick => ConnectorJobKinds.ScreenClick,
        ConnectorJobKind.ScreenType => ConnectorJobKinds.ScreenType,
        ConnectorJobKind.ScreenKey when request.ValueKind is JsonValueKind.Object
            && request.TryGetProperty("repeat", out _) => ConnectorJobKinds.ScreenRepeat,
        ConnectorJobKind.ScreenKey => ConnectorJobKinds.ScreenKey,
        ConnectorJobKind.ScreenScroll => ConnectorJobKinds.ScreenScroll,
        ConnectorJobKind.ScreenOpen => ConnectorJobKinds.ScreenOpen,
        ConnectorJobKind.ScreenClipboardRead => ConnectorJobKinds.ScreenClipboardRead,
        ConnectorJobKind.ScreenClipboardWrite => ConnectorJobKinds.ScreenClipboardWrite,
        ConnectorJobKind.ScreenNotifications => ConnectorJobKinds.ScreenNotifications,
        _ => throw new ArgumentOutOfRangeException(nameof(kind), kind, "Unknown connector job kind."),
    };

    /// <summary>
    /// Waits for <paramref name="signal"/> or for <paramref name="delay"/> on <paramref name="time"/>. True when the
    /// signal came first. <paramref name="armed"/> runs once the timer exists and before the wait.
    /// </summary>
    private static async Task<bool> WaitForSignalOrDelay(
        Task signal,
        TimeSpan delay,
        TimeProvider time,
        Action armed,
        CancellationToken cancellationToken)
    {
        if (signal.IsCompleted)
        {
            return true;
        }

        if (delay <= TimeSpan.Zero)
        {
            return false;
        }

        using var delayCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var delayTask = Task.Delay(delay, time, delayCts.Token);
        armed();
        var winner = await Task.WhenAny(signal, delayTask);

        if (winner == signal)
        {
            await delayCts.CancelAsync();
            return true;
        }

        await delayTask;
        return false;
    }

    #endregion

    #region Nested Types

    private sealed record StoredJobResult(
        [property: JsonPropertyName("payload")] JsonElement Payload,
        [property: JsonPropertyName("isError")] bool IsError);

    #endregion
}
