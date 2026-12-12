namespace Drover.Engine.Initiative;

/// <summary>A read tool the person marked as a change feed, and how to reach its server as them.</summary>
public sealed record FeedRead(Guid ToolId, string ToolName, ResolvedToolEndpoint Endpoint);


/// <summary>One person's claimed check, after the first of its two transactions: what the second needs.</summary>
public sealed record PendingCheck(DueInitiative Due, bool BriefDue, IReadOnlyList<FeedRead> Feeds);


/// <summary>
/// One person's change check and planning pass, in two short tenant transactions as that person with the feed reads
/// between them, never inside one. The check decides in code, with no model, whether a pass is worth making.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item><see cref="Begin"/> holds the claim <c>sys.claim_due_initiative</c> made. The row is locked; it must still hold
/// that claim, and the real next times are written at once, so a check that goes wrong is tried again at its next time
/// and never at once. Nothing is read, and no pass can start, unless initiative is allowed, the bot is active, the person
/// is still a member, their level is not off, they are not paused, and the day's budget is not spent.</item>
/// <item><see cref="Finish"/> compares a fingerprint of the person's inputs with the last one: the newest message of
/// their conversations with the bot, what each change feed answers, and the plan. A pass starts when the fingerprint
/// changed and none started within the pass interval, or when the brief time came. The first check only records
/// what is there. A pass already under way is never joined by another.</item>
/// </list>
/// </remarks>
public sealed class InitiativeChecks(
    InitiativeRepository initiatives,
    InitiativeService service,
    BotRepository bots,
    AccountRepository accounts,
    ToolRepository tools,
    ToolConnectionRepository connections,
    ToolConnectionService connectionEndpoints,
    ThreadRepository threads,
    MessageRepository messages,
    ThreadLine line,
    PolicyService policies,
    TimeProvider time,
    ILogger<InitiativeChecks> logger)
{
    #region Public Methods

    /// <summary>
    /// Takes up a claimed row. Null when this caller does not hold the claim any more, or no pass may start for the
    /// person now; the row's next times are written either way.
    /// </summary>
    public async Task<PendingCheck?> Begin(DueInitiative due, DateTimeOffset claimUntil, CancellationToken cancellationToken)
    {
        var settings = await initiatives.LockSettings(due.BotId, due.AudienceUserId, cancellationToken);

        if (settings is null || settings.NextCheckAt != claimUntil && settings.NextBriefAt != claimUntil)
        {
            return null;
        }

        var now = time.GetUtcNow();
        var claimedBrief = due.BriefDue && settings.NextBriefAt == claimUntil;
        var holdsBrief = claimedBrief && IsCurrentBrief(settings, now);
        Reschedule(settings, settings.NextCheckAt == claimUntil, claimedBrief, now);

        if (await FindEligibleBot(settings, now, cancellationToken) is not { } bot)
        {
            return null;
        }

        return new(due, holdsBrief, await ReadFeeds(bot, settings, cancellationToken));
    }

    /// <summary>
    /// Decides, from what the feeds answered, whether to start a pass, and starts it when so. Returns the queued run,
    /// for the caller to announce to the workers once the transaction has committed, or null when no pass started.
    /// </summary>
    public async Task<QueuedRun?> Finish(
        PendingCheck check,
        IReadOnlyDictionary<Guid, string> feedHashes,
        CancellationToken cancellationToken)
    {
        var due = check.Due;
        var settings = await initiatives.LockSettings(due.BotId, due.AudienceUserId, cancellationToken);
        var now = time.GetUtcNow();

        if (settings is null || await FindEligibleBot(settings, now, cancellationToken) is not { } bot)
        {
            return null;
        }

        var newest = settings.Sources.Contains(InitiativeSource.Conversations)
            ? await initiatives.FindNewestMessageAt(due.BotId, due.AudienceUserId, cancellationToken)
            : null;
        var plan = await initiatives.FindPlan(due.BotId, due.AudienceUserId, cancellationToken);
        var planAt = PlanVersion(plan, now);
        var fingerprint = Fingerprint(newest, feedHashes);
        var reasons = Compare(settings, fingerprint, planAt, check.BriefDue);
        if (reasons.HasFlag(PassReasons.Plan) && planAt > plan?.UpdatedAt)
        {
            reasons |= PassReasons.Deadline;
        }

        if (reasons is PassReasons.None || await initiatives.HasPassUnderway(due.BotId, due.AudienceUserId, cancellationToken))
        {
            RememberFirstSight(settings, fingerprint, planAt);
            return null;
        }

        if (!check.BriefDue && !HasWaitedSinceLastPass(settings, now))
        {
            return null;
        }

        settings.Fingerprint = fingerprint;
        settings.PlanSeenAt = planAt;
        settings.LastPassAt = now;
        logger.LogInformation(
            "A planning pass starts for bot {BotId} because of {Reasons}",
            bot.Id,
            reasons);
        return await StartPass(bot, due.AudienceUserId, reasons, now, cancellationToken);
    }

    #endregion

    #region Eligibility

    /// <summary>The bot, when a pass may start for this person now. Reads only.</summary>
    private async Task<Bot?> FindEligibleBot(BotInitiative settings, DateTimeOffset now, CancellationToken cancellationToken)
    {
        if (!policies.Deployment.AllowInitiative
            || settings.Level is InitiativeLevel.Off
            || settings.PausedUntil > now
            || await bots.FindBot(settings.BotId, cancellationToken) is not { Status: BotStatus.Active, InitiativeAllowed: true } bot
            || await accounts.FindRole(settings.SpaceId, settings.AudienceUserId, cancellationToken) is null)
        {
            return null;
        }

        return await service.Budget(bot.Id, settings.AudienceUserId, cancellationToken) is { } budget
            && InitiativeService.Spent(budget.Settings.DailyBudget, budget.Spend)
            ? null
            : bot;
    }

    private bool HasWaitedSinceLastPass(BotInitiative settings, DateTimeOffset now) =>
        settings.LastPassAt is not { } last || now - last >= TimeSpan.FromMinutes(policies.Deployment.InitiativePassMinutes);

    private TimeSpan Interval => TimeSpan.FromMinutes(policies.Deployment.InitiativeCheckMinutes);

    /// <summary>
    /// Whether the due brief belongs to the person's current local day. The last brief or settings change anchors the
    /// scheduled weekday, so a brief missed through an outage is advanced instead of firing days later.
    /// </summary>
    private static bool IsCurrentBrief(BotInitiative settings, DateTimeOffset now)
    {
        var zone = ZoneOf(settings.QuietHours.TimeZone);
        var anchor = settings.LastBriefAt is { } last && last > settings.UpdatedAt ? last : settings.UpdatedAt;
        var scheduled = InitiativeSchedule.NextBrief(settings.BriefTime, zone, anchor);
        return scheduled <= now
            && TimeZoneInfo.ConvertTime(scheduled, zone).Date == TimeZoneInfo.ConvertTime(now, zone).Date;
    }

    #endregion

    #region Change Detection

    /// <summary>Writes the next check, and the next brief when its time was reached. The claim is released here.</summary>
    private void Reschedule(BotInitiative settings, bool holdsCheck, bool holdsBrief, DateTimeOffset now)
    {
        if (holdsCheck)
        {
            settings.NextCheckAt = now + Interval;
        }

        if (holdsBrief)
        {
            settings.NextBriefAt = InitiativeSchedule.NextBrief(
                settings.BriefTime,
                ZoneOf(settings.QuietHours.TimeZone),
                now);
            settings.UpdatedAt = now;
        }
    }

    /// <summary>
    /// A deadline advances the plan version once, even when nobody edits the plan. Match PostgreSQL timestamp
    /// precision so an extra tick in a JSON date cannot start another pass after the version is read back.
    /// </summary>
    internal static DateTimeOffset? PlanVersion(BotPlan? plan, DateTimeOffset through)
    {
        if (plan is null)
        {
            return null;
        }

        var version = InitiativeRunner.ToDatabasePrecision(plan.UpdatedAt);
        foreach (var entry in plan.Content.Upcoming.Concat(plan.Content.Loops))
        {
            if (entry.Due is { } due)
            {
                var deadline = InitiativeRunner.ToDatabasePrecision(due);
                if (deadline <= through && deadline > version)
                {
                    version = deadline;
                }
            }
        }

        return version;
    }

    /// <summary>
    /// What changed since the last pass or check. A person's first check changes nothing: it records what is there,
    /// so a person is never started on a pass for what was always so.
    /// </summary>
    private static PassReasons Compare(BotInitiative settings, string fingerprint, DateTimeOffset? planAt, bool briefDue)
    {
        var reasons = briefDue ? PassReasons.BriefTime : PassReasons.None;

        if (settings.Fingerprint is null)
        {
            return reasons;
        }

        if (settings.Fingerprint != fingerprint)
        {
            reasons |= PassReasons.Inputs;
        }

        return planAt != settings.PlanSeenAt ? reasons | PassReasons.Plan : reasons;
    }

    private static void RememberFirstSight(BotInitiative settings, string fingerprint, DateTimeOffset? planAt)
    {
        if (settings.Fingerprint is not null)
        {
            return;
        }

        settings.Fingerprint = fingerprint;
        settings.PlanSeenAt = planAt;
    }

    /// <summary>A hash of what the checks compare, so a change is noticed and nothing is kept of what was read.</summary>
    private static string Fingerprint(DateTimeOffset? newestMessageAt, IReadOnlyDictionary<Guid, string> feedHashes)
    {
        var text = new StringBuilder().Append(newestMessageAt?.UtcTicks.ToString(CultureInfo.InvariantCulture));

        foreach (var (toolId, hash) in feedHashes.OrderBy(feed => feed.Key))
        {
            text.Append('|').Append(toolId).Append('=').Append(hash);
        }

        return Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(text.ToString())));
    }

    #endregion

    #region Feeds

    /// <summary>
    /// The read tools the person marked as change feeds that may be read now, with how to reach each one as them.
    /// Only a tool the bot may use without asking, that only reads, on a connection that is on, and whose definition
    /// nobody needs to review, is read. Reads happen with no model, and only for the person's own sources.
    /// </summary>
    private async Task<IReadOnlyList<FeedRead>> ReadFeeds(Bot bot, BotInitiative settings, CancellationToken cancellationToken)
    {
        if (settings.ChangeFeeds.Count == 0 || !settings.Sources.Contains(InitiativeSource.ToolReads))
        {
            return [];
        }

        var granted = (await tools.ListGrantedTools(bot.Id, cancellationToken))
            .Where(found => settings.ChangeFeeds.Contains(found.Tool.Id)
                && found is { Effect: GrantEffect.Allow, Tool: { SourceKind: ToolSourceKind.Mcp, State: AvailabilityState.Available } })
            .ToList();
        var rows = await connections.ListConnections(
            [.. granted.Select(found => found.Tool.ToolConnectionId).OfType<Guid>().Distinct()],
            cancellationToken);
        var unreviewed = await connections.ListToolsNeedingReview([.. granted.Select(found => found.Tool.Id)], cancellationToken);
        List<FeedRead> feeds = [];

        foreach (var found in granted.Where(found => !unreviewed.Contains(found.Tool.Id)))
        {
            if (rows.FirstOrDefault(row => row.Id == found.Tool.ToolConnectionId) is not { Status: not ConnectionStatus.Disabled } connection
                || found.Tool.SensitivityOn(connection) is not ToolSensitivity.Read)
            {
                continue;
            }

            var endpoint = await connectionEndpoints.Resolve(connection, settings.AudienceUserId, cancellationToken);
            feeds.Add(new(found.Tool.Id, found.Tool.Name, endpoint));
        }

        return feeds;
    }

    #endregion

    #region Starting A Pass

    /// <summary>
    /// A planning pass as an ordinary run as the person: a conversation private to them, hidden from every list from the
    /// start and never shown, with a fixed message saying what started it, and the run that answers it.
    /// </summary>
    private async Task<QueuedRun> StartPass(
        Bot bot,
        Guid userId,
        PassReasons reasons,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        var thread = new ChatThread
        {
            BotId = bot.Id,
            OwnerUserId = userId,
            AudienceUserId = userId,
            Origin = ThreadOrigin.Initiative,
            ArchivedAt = now,
            Title = InitiativePass.Title,
            LastActivityAt = now,
        };
        threads.Add(thread);
        var message = new Message
        {
            Role = MessageRole.User,
            AuthorUserId = userId,
            Parts = [new TextPart(InitiativePass.StartText(reasons))],
            CreatedAt = now,
        };
        await messages.AppendMessages(thread, [message], cancellationToken);
        return await line.Queue(thread, message, userId, cancellationToken);
    }

    private static TimeZoneInfo ZoneOf(string name) =>
        TimeZoneInfo.TryFindSystemTimeZoneById(name, out var zone) ? zone : TimeZoneInfo.Utc;

    #endregion
}
