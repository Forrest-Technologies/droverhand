namespace Drover.Engine.Initiative;

/// <summary>
/// One pass of the initiative loop: claims the people whose change check or brief time is due in every space, checks
/// each in code, and starts a planning pass only for those whose inputs changed or whose brief time came. The server's
/// schedule loop calls <see cref="RunDue"/> on its own tick, so nothing wakes up on a timer of its own.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item>Finding due rows crosses spaces, so it goes through <c>sys.claim_due_initiative</c>, which returns ids only and
/// moves each due time to the end of this pass's claim. Two servers never claim one row for one due time.</item>
/// <item>Each row is then checked inside its own space's tenant scope, as its person, by <see cref="InitiativeChecks"/>.
/// The feeds the person marked are read between its two transactions, with no model and no scope open. One row that
/// fails does not stop the pass: its claim runs out after <see cref="ClaimFor"/> and it is due again then.</item>
/// <item>The same pass posts what a person's bot was holding for its time (a message for later, a push that waited out quiet
/// hours), claimed through <c>sys.claim_due_outreach</c> and posted in the person's own scope by
/// <see cref="OutreachService"/>.</item>
/// <item>Event triggers (a calendar change pushed to the server, a mail arriving) are not built here. They would call
/// <see cref="Check"/> for the person the event is about, which is the same check and the same debounce.</item>
/// </list>
/// </remarks>
public sealed class InitiativeRunner(
    RunScopes scopes,
    IEnumerable<IToolSource> toolSources,
    IOptions<DeploymentPolicyOptions> deployment,
    IOptions<RunOptions> runOptions,
    RunEventHub hub,
    RunSignal signal,
    PushNotifier push,
    UserSignalHub signals,
    TimeProvider time,
    ILogger<InitiativeRunner> logger)
{
    #region Private Fields

    /// <summary>The most rows one claim takes. A pass claims again while a claim comes back full.</summary>
    private const int MaxPerClaim = 50;

    /// <summary>The most claims in one pass, so one pass cannot run on without end.</summary>
    private const int MaxClaimsPerPass = 20;

    private const string Unavailable = "unavailable";

    #endregion

    #region Properties

    /// <summary>How long a claim holds a row. A check takes a few short transactions and some reads.</summary>
    public static TimeSpan ClaimFor { get; } = TimeSpan.FromMinutes(5);

    #endregion

    #region Public Methods

    /// <summary>Claims the people who are due and checks each. Returns how many planning passes were started.</summary>
    public async Task<int> RunDue(CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowInitiative)
        {
            return 0;
        }

        await DeliverDue(cancellationToken);
        var started = 0;

        for (var claim = 0; claim < MaxClaimsPerPass; claim++)
        {
            var now = time.GetUtcNow();
            var claimUntil = ToDatabasePrecision(now + ClaimFor);
            var due = await scopes.WithoutTenant(
                services => services.GetRequiredService<InitiativeRepository>().ClaimDue(now, claimUntil, MaxPerClaim, cancellationToken),
                cancellationToken);

            foreach (var entry in due)
            {
                started += await Check(entry, claimUntil, cancellationToken) ? 1 : 0;
            }

            if (due.Count < MaxPerClaim)
            {
                break;
            }
        }

        return started;
    }

    /// <summary>
    /// Checks one claimed row, and starts a pass for the person when that is worth doing. Returns whether one started.
    /// </summary>
    public async Task<bool> Check(DueInitiative entry, DateTimeOffset claimUntil, CancellationToken cancellationToken)
    {
        try
        {
            var tenant = scopes.For(entry.SpaceId, entry.AudienceUserId);
            var pending = await tenant.Transact(
                services => services.GetRequiredService<InitiativeChecks>().Begin(entry, claimUntil, cancellationToken),
                cancellationToken);

            if (pending is null)
            {
                return false;
            }

            var hashes = await ReadFeeds(pending.Feeds, cancellationToken);
            var queued = await tenant.Transact(
                services => services.GetRequiredService<InitiativeChecks>().Finish(pending, hashes, cancellationToken),
                cancellationToken);

            if (queued is null)
            {
                return false;
            }

            hub.Publish(queued.Run.RootRunId, queued.Events);
            signal.Wake();
            return true;
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            // One person does not end the pass; the row is due again when its claim runs out. Only the kind of failure:
            // its text could hold what a tool server answered.
            logger.LogWarning(
                "Checking initiative for bot {BotId} failed; it is tried again when its claim runs out: {Failure}",
                entry.BotId,
                failure.GetType().Name);
            return false;
        }
    }

    #endregion

    #region Outreach

    /// <summary>Posts what the people who are due have been holding, a claim at a time, like the loop over checks.</summary>
    private async Task DeliverDue(CancellationToken cancellationToken)
    {
        for (var claim = 0; claim < MaxClaimsPerPass; claim++)
        {
            var now = time.GetUtcNow();
            var due = await scopes.WithoutTenant(
                services => services.GetRequiredService<OutreachRepository>().ClaimDue(now, ToDatabasePrecision(now + ClaimFor), MaxPerClaim, cancellationToken),
                cancellationToken);

            foreach (var entry in due)
            {
                await Deliver(entry, cancellationToken);
            }

            if (due.Count < MaxPerClaim)
            {
                break;
            }
        }
    }

    private async Task Deliver(DueOutreach entry, CancellationToken cancellationToken)
    {
        try
        {
            var delivery = await scopes.For(entry.SpaceId, entry.AudienceUserId).Transact(
                services => services.GetRequiredService<OutreachService>().DeliverDue(entry.BotId, entry.AudienceUserId, cancellationToken),
                cancellationToken);

            if (delivery?.ThreadId is { } thread)
            {
                signals.Publish(delivery.SpaceId, delivery.UserId, new UserSignal(UserSignalKinds.ThreadChanged, thread, null));
            }

            if (delivery is { Push: true, ThreadId: { } main })
            {
                push.Outreach(delivery.SpaceId, delivery.UserId, delivery.BotId, main);
            }
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            // One person does not end the pass; what they hold is due again when its claim runs out. Only the kind of failure.
            logger.LogWarning(
                "Posting what bot {BotId} held for a person failed; it is tried again when its claim runs out: {Failure}",
                entry.BotId,
                failure.GetType().Name);
        }
    }

    #endregion

    #region Feeds

    /// <summary>
    /// What each change feed answers now, as a hash, read as the person with no model. A feed that cannot be read counts
    /// as "unavailable", so a server that is down starts nothing, and one that comes back starts at most one pass.
    /// The answer itself is never kept, shown or sent anywhere.
    /// </summary>
    private async Task<IReadOnlyDictionary<Guid, string>> ReadFeeds(IReadOnlyList<FeedRead> feeds, CancellationToken cancellationToken)
    {
        Dictionary<Guid, string> hashes = [];

        foreach (var feed in feeds)
        {
            hashes[feed.ToolId] = await ReadFeed(feed, cancellationToken);
        }

        return hashes;
    }

    private async Task<string> ReadFeed(FeedRead feed, CancellationToken cancellationToken)
    {
        var source = toolSources.FirstOrDefault(found => found.Kind is ToolSourceKind.Mcp);

        if (source is null || feed.Endpoint.Endpoint is not { } endpoint)
        {
            return Unavailable;
        }

        try
        {
            var outcome = await source.CallTool(
                endpoint with { Timeout = runOptions.Value.ToolCallTimeout },
                feed.ToolName,
                JsonSerializer.SerializeToElement(new { }),
                cancellationToken);
            var text = outcome.IsError ? Unavailable : outcome.Result.GetRawText();
            return Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(text)));
        }
        catch (ToolSourceException failure)
        {
            logger.LogInformation("A change feed could not be read: {Failure}", failure.Failure);
            return Unavailable;
        }
    }

    /// <summary>PostgreSQL keeps microseconds, so the claim is compared with what the database stored.</summary>
    private static DateTimeOffset ToDatabasePrecision(DateTimeOffset moment) =>
        new(moment.UtcTicks - (moment.UtcTicks % 10), TimeSpan.Zero);

    #endregion
}
