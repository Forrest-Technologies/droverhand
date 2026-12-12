namespace Drover.Engine.Initiative;

public sealed record InitiativeSpend(
    decimal? Cost,
    string Currency,
    long InputTokens,
    long OutputTokens,
    bool HasUnpricedCalls);


/// <summary>A read tool a person may mark as a change feed, and whether they did.</summary>
public sealed record FeedChoice(Guid ToolId, string Name, string Connection, bool Selected);


public sealed record PersonInitiative(
    Bot Bot,
    BotInitiative Settings,
    PlanContent Plan,
    InitiativeSpend Spend,
    bool DeploymentAllowed,
    IReadOnlyList<FeedChoice> Feeds);


public sealed record InitiativeEdit(
    InitiativeLevel Level,
    IReadOnlyList<InitiativeSource> Sources,
    InitiativeQuietHours QuietHours,
    TimeOnly BriefTime,
    InitiativeBudget DailyBudget,
    UntrustedAction ActAfterUntrusted,
    IReadOnlyList<string> MutedTopics,
    InitiativeKinds Kinds,
    DreamApply DreamApply,
    IReadOnlyList<Guid>? ChangeFeeds = null);


/// <summary>
/// A person's initiative settings and daily use for one bot. No caller can name another audience: every method uses
/// the signed-in person from its arguments and database row-level security enforces the same rule.
/// </summary>
public sealed class InitiativeService(
    InitiativeRepository initiatives,
    BotRepository bots,
    UsageRepository usage,
    ToolRepository tools,
    ToolConnectionRepository connections,
    PolicyService policies,
    TimeProvider time)
{
    #region Public Methods

    public async Task<PersonInitiative?> Get(
        Guid botId,
        Guid userId,
        string timeZone,
        CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return null;
        }

        var settings = ShownWith(await initiatives.FindSettings(botId, userId, cancellationToken), timeZone)
            ?? Default(bot, userId, TryZone(timeZone).Id);
        var zone = TryZone(settings.QuietHours.TimeZone);
        var plan = (await initiatives.FindPlan(botId, userId, cancellationToken))?.Content ?? PlanContent.Empty;
        return new(
            bot,
            settings,
            plan,
            await Spend(botId, userId, zone, cancellationToken),
            policies.Deployment.AllowInitiative,
            await Feeds(botId, settings, cancellationToken));
    }

    public async Task<PersonInitiative?> Set(
        Guid botId,
        Guid userId,
        InitiativeEdit edit,
        CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return null;
        }

        var zone = TryZone(edit.QuietHours.TimeZone);
        var problem = FindProblem(edit);
        if (problem is not null)
        {
            throw new InitiativeException(problem);
        }

        await initiatives.Lock(botId, userId, cancellationToken);
        var settings = await initiatives.FindSettings(botId, userId, cancellationToken);
        if (settings is null)
        {
            settings = Default(bot, userId, zone.Id);
            initiatives.Add(settings);
        }

        var wasOff = settings.Level is InitiativeLevel.Off;
        var before = (settings.Sources, settings.ChangeFeeds);
        settings.Level = edit.Level;
        settings.Sources = [.. edit.Sources.Distinct()];
        settings.QuietHours = edit.QuietHours with { TimeZone = zone.Id };
        settings.BriefTime = edit.BriefTime;
        settings.DailyBudget = edit.DailyBudget;
        settings.ActAfterUntrusted = edit.ActAfterUntrusted;
        settings.MutedTopics =
        [
            .. edit.MutedTopics
                .Select(NoteText.Flatten)
                .Where(text => text.Length > 0)
                .Distinct(StringComparer.Ordinal),
        ];
        settings.Kinds = edit.Kinds;
        settings.DreamApply = edit.DreamApply;
        var now = time.GetUtcNow();
        settings.UpdatedAt = now;
        var feeds = await Feeds(botId, settings, cancellationToken);
        Reschedule(settings, wasOff, ChangedInputs(settings, before, KeepOffered(edit.ChangeFeeds, feeds)), now);

        var plan = (await initiatives.FindPlan(botId, userId, cancellationToken))?.Content ?? PlanContent.Empty;
        return new(
            bot,
            settings,
            plan,
            await Spend(botId, userId, zone, cancellationToken),
            policies.Deployment.AllowInitiative,
            await Feeds(botId, settings, cancellationToken));
    }

    public async Task<bool> IsEnabledFor(Bot bot, Guid userId, CancellationToken cancellationToken)
    {
        if (!policies.Deployment.AllowInitiative || !bot.InitiativeAllowed)
        {
            return false;
        }

        var settings = await initiatives.FindSettings(bot.Id, userId, cancellationToken);
        return settings is null || settings.Level is not InitiativeLevel.Off;
    }

    public async Task<RecalledPlan?> Recall(
        Bot bot,
        ChatThread thread,
        Guid userId,
        MemoryService memory,
        CancellationToken cancellationToken)
    {
        if (thread.AudienceUserId != userId || !await IsEnabledFor(bot, userId, cancellationToken))
        {
            return null;
        }

        var plan = await initiatives.FindPlan(bot.Id, userId, cancellationToken);
        var limit = memory.LimitsFor(bot.MemorySettings).NotesCharacters;
        return plan is null
            ? new([], limit)
            : new(
                [
                    .. Read(plan.Content, PlanList.Goals),
                    .. Read(plan.Content, PlanList.Upcoming),
                    .. Read(plan.Content, PlanList.Loops),
                    .. Read(plan.Content, PlanList.Ideas),
                ],
                limit)
            {
                Tainted = plan.Content.Entries.Any(entry => entry.Tainted),
            };
    }

    public async Task<(BotInitiative Settings, InitiativeSpend Spend)?> Budget(
        Guid botId,
        Guid userId,
        CancellationToken cancellationToken)
    {
        var settings = await initiatives.FindSettings(botId, userId, cancellationToken)
            ?? await NewSettingsFor(botId, userId, cancellationToken);
        if (settings is null)
        {
            return null;
        }

        var zone = TryZone(settings.QuietHours.TimeZone);
        return (settings, await Spend(botId, userId, zone, cancellationToken));
    }

    /// <summary>
    /// What a planning pass for this person may do, or null when none may run: initiative is off on this server, off
    /// for this bot, off for this person, or paused by them until later. A pass that was queued before the person paused
    /// is refused here too, so a pause holds for a pass already waiting. A person who never chose has the default only
    /// once the bot has met them (<see cref="Enroll"/>), so a pass never starts for someone who has no row.
    /// </summary>
    public async Task<InitiativeGate?> FindGate(Bot bot, Guid userId, CancellationToken cancellationToken)
    {
        if (!policies.Deployment.AllowInitiative || !bot.InitiativeAllowed)
        {
            return null;
        }

        var settings = await initiatives.FindSettings(bot.Id, userId, cancellationToken);

        if (settings is null or { Level: InitiativeLevel.Off } || settings.PausedUntil > time.GetUtcNow())
        {
            return null;
        }

        return InitiativeGate.For(settings);
    }

    /// <summary>
    /// Gives a person the default settings the first time they talk to a bot that may take initiative, so the default
    /// (tell me and draft) holds without them opening a card. The time zone is not known yet, so their days are counted
    /// in UTC and no brief is scheduled until they save their settings. Does nothing when they already have a row.
    /// </summary>
    public async Task Enroll(Bot bot, Guid userId, CancellationToken cancellationToken)
    {
        if (!policies.Deployment.AllowInitiative || !bot.InitiativeAllowed)
        {
            return;
        }

        await initiatives.Lock(bot.Id, userId, cancellationToken);

        if (await initiatives.FindSettings(bot.Id, userId, cancellationToken) is not null)
        {
            return;
        }

        var settings = Default(bot, userId, "UTC");
        settings.NextCheckAt = time.GetUtcNow() + CheckInterval;
        initiatives.Add(settings);
    }

    /// <summary>
    /// Stops passes and outreach until the end of the person's day (<paramref name="paused"/>), or lets them go on
    /// again. The day ends at midnight in the person's own time zone: the one they saved, or when they have not saved
    /// settings yet, <paramref name="timeZone"/>.
    /// </summary>
    public async Task<PersonInitiative?> Pause(
        Guid botId,
        Guid userId,
        bool paused,
        string timeZone,
        CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return null;
        }

        await initiatives.Lock(botId, userId, cancellationToken);
        var settings = await initiatives.FindSettings(botId, userId, cancellationToken);

        if (settings is null)
        {
            settings = Default(bot, userId, TryZone(timeZone).Id);
            settings.NextCheckAt = time.GetUtcNow() + CheckInterval;
            initiatives.Add(settings);
        }

        var zone = TryZone(NeverSaved(settings) ? timeZone : settings.QuietHours.TimeZone);
        var now = time.GetUtcNow();
        settings.PausedUntil = paused ? InitiativeSchedule.NextMidnight(zone, now) : null;

        if (!paused)
        {
            SkipMissedBrief(settings, zone, now);
        }

        settings.UpdatedAt = now;
        var plan = (await initiatives.FindPlan(botId, userId, cancellationToken))?.Content ?? PlanContent.Empty;
        return new(
            bot,
            settings,
            plan,
            await Spend(botId, userId, TryZone(settings.QuietHours.TimeZone), cancellationToken),
            policies.Deployment.AllowInitiative,
            await Feeds(botId, settings, cancellationToken));
    }

    /// <summary>
    /// Takes the plan as it is now as seen, so the edits a planning pass made to it do not start the next pass. The
    /// person's own edits stay a change until a check or a pass has seen them.
    /// </summary>
    public async Task AcceptPlan(Guid botId, Guid userId, CancellationToken cancellationToken)
    {
        if (await initiatives.LockSettings(botId, userId, cancellationToken) is not { } settings)
        {
            return;
        }

        var plan = await initiatives.FindPlan(botId, userId, cancellationToken);
        settings.PlanSeenAt = InitiativeChecks.PlanVersion(plan, settings.LastPassAt ?? time.GetUtcNow());
    }

    public static bool Spent(InitiativeBudget budget, InitiativeSpend spend) =>
        budget.Cost is { } cost && (spend.HasUnpricedCalls || spend.Cost >= cost)
        || budget.Tokens is { } tokens && spend.InputTokens + spend.OutputTokens >= tokens;

    #endregion

    #region Private Methods

    /// <summary>
    /// The read tools the person can choose as change feeds: tools of this bot's own grants that the bot may use without
    /// asking, that only read, on a connection that is on. Whether a feed is read right now is decided again by each check.
    /// </summary>
    private async Task<IReadOnlyList<FeedChoice>> Feeds(Guid botId, BotInitiative settings, CancellationToken cancellationToken)
    {
        var granted = (await tools.ListGrantedTools(botId, cancellationToken))
            .Where(found => found is { Effect: GrantEffect.Allow, Tool: { SourceKind: ToolSourceKind.Mcp, ToolConnectionId: not null } })
            .ToList();
        var rows = await connections.ListConnections(
            [.. granted.Select(found => found.Tool.ToolConnectionId).OfType<Guid>().Distinct()],
            cancellationToken);
        List<FeedChoice> choices = [];

        foreach (var found in granted)
        {
            if (rows.FirstOrDefault(row => row.Id == found.Tool.ToolConnectionId) is { Status: not ConnectionStatus.Disabled } connection
                && found.Tool.SensitivityOn(connection) is ToolSensitivity.Read)
            {
                choices.Add(new(found.Tool.Id, found.Tool.Name, connection.Name, settings.ChangeFeeds.Contains(found.Tool.Id)));
            }
        }

        return [.. choices.OrderBy(choice => choice.Connection, StringComparer.Ordinal).ThenBy(choice => choice.Name, StringComparer.Ordinal)];
    }

    private TimeSpan CheckInterval => TimeSpan.FromMinutes(policies.Deployment.InitiativeCheckMinutes);

    /// <summary>
    /// A brief that came due while passes were paused is skipped, and the next weekday brief is planned.
    /// </summary>
    private static void SkipMissedBrief(BotInitiative settings, TimeZoneInfo zone, DateTimeOffset now)
    {
        if (settings.NextBriefAt <= now)
        {
            settings.NextBriefAt = InitiativeSchedule.NextBrief(settings.BriefTime, zone, now);
        }
    }

    /// <summary>
    /// Plans the person's next brief and check. A new level or a new set of inputs starts the checks from what the
    /// person has now, so changing a setting is never itself a reason for a pass.
    /// </summary>
    private void Reschedule(BotInitiative settings, bool wasOff, bool inputsChanged, DateTimeOffset now)
    {
        if (inputsChanged || wasOff)
        {
            settings.Fingerprint = null;
        }

        if (settings.Level is InitiativeLevel.Off)
        {
            settings.NextBriefAt = null;
            return;
        }

        settings.NextBriefAt = InitiativeSchedule.NextBrief(settings.BriefTime, TryZone(settings.QuietHours.TimeZone), now);

        if (wasOff || settings.NextCheckAt is null)
        {
            settings.NextCheckAt = now + CheckInterval;
        }
    }

    /// <summary>Only a read tool the person was offered can be a change feed; any other id is left out.</summary>
    private static IReadOnlyList<Guid>? KeepOffered(IReadOnlyList<Guid>? chosen, IReadOnlyList<FeedChoice> offered) =>
        chosen is null ? null : [.. offered.Select(feed => feed.ToolId).Intersect(chosen)];

    /// <summary>Whether what the checks compare changed, and records a new set of change feeds when one was given.</summary>
    private static bool ChangedInputs(
        BotInitiative settings,
        (IReadOnlyList<InitiativeSource> Sources, IReadOnlyList<Guid> ChangeFeeds) before,
        IReadOnlyList<Guid>? changeFeeds)
    {
        if (changeFeeds is not null)
        {
            settings.ChangeFeeds = [.. changeFeeds.Distinct()];
        }

        return !before.Sources.Order().SequenceEqual(settings.Sources.Order())
            || !before.ChangeFeeds.Order().SequenceEqual(settings.ChangeFeeds.Order());
    }

    /// <summary>
    /// The settings a person is shown. Before they save any, the row <see cref="Enroll"/> made counts their days in UTC;
    /// they are shown their own zone instead, on a copy, so reading never changes what is stored.
    /// </summary>
    private static BotInitiative? ShownWith(BotInitiative? stored, string timeZone) =>
        stored is null || !NeverSaved(stored) || !TryZone(timeZone, out var zone)
            ? stored
            : new()
            {
                SpaceId = stored.SpaceId,
                BotId = stored.BotId,
                AudienceUserId = stored.AudienceUserId,
                Level = stored.Level,
                Sources = stored.Sources,
                QuietHours = stored.QuietHours with { TimeZone = zone.Id },
                BriefTime = stored.BriefTime,
                DailyBudget = stored.DailyBudget,
                NextCheckAt = stored.NextCheckAt,
                NextBriefAt = stored.NextBriefAt,
                PausedUntil = stored.PausedUntil,
                ChangeFeeds = stored.ChangeFeeds,
                LastPassAt = stored.LastPassAt,
                LastBriefAt = stored.LastBriefAt,
                LastBriefSent = stored.LastBriefSent,
                ActAfterUntrusted = stored.ActAfterUntrusted,
                MutedTopics = stored.MutedTopics,
                Kinds = stored.Kinds,
                DreamApply = stored.DreamApply,
                UpdatedAt = stored.UpdatedAt,
            };

    /// <summary>
    /// True for the row <see cref="Enroll"/> made and the person has not saved over: it counts their days in UTC and has
    /// no brief time, which saving settings always sets for a person who has initiative on.
    /// </summary>
    private static bool NeverSaved(BotInitiative settings) =>
        settings is { NextBriefAt: null, Level: not InitiativeLevel.Off } && settings.QuietHours.TimeZone == "UTC";

    private BotInitiative Default(Bot bot, Guid userId, string timeZone) => new()
    {
        SpaceId = bot.SpaceId,
        BotId = bot.Id,
        AudienceUserId = userId,
        QuietHours = new(new(21, 0), new(7, 0), timeZone),
        UpdatedAt = time.GetUtcNow(),
    };

    private async Task<BotInitiative?> NewSettingsFor(Guid botId, Guid userId, CancellationToken cancellationToken)
    {
        var bot = await bots.FindBot(botId, cancellationToken);
        return bot is null ? null : Default(bot, userId, "UTC");
    }

    private async Task<InitiativeSpend> Spend(
        Guid botId,
        Guid userId,
        TimeZoneInfo zone,
        CancellationToken cancellationToken)
    {
        var since = UsageService.Since(UsagePeriods.Today, zone, time.GetUtcNow());
        var currency = await usage.FindCurrency(botId, userId, since, cancellationToken) ?? "USD";
        var total = await usage.SumForBot(botId, userId, since, currency, cancellationToken);
        return new(
            total.PricedCalls == 0 && !total.IsEmpty ? null : total.Cost,
            currency,
            total.InputTokens,
            total.OutputTokens,
            total.UnpricedCalls > 0);
    }

    private static string? FindProblem(InitiativeEdit edit)
    {
        if (edit.DailyBudget is { Cost: not null, Tokens: not null })
        {
            return "Choose a daily budget in cost or tokens, not both.";
        }

        if (edit.DailyBudget.Cost is <= 0 || edit.DailyBudget.Tokens is <= 0)
        {
            return "Write a positive daily budget, or choose no limit.";
        }

        if (edit.Sources.Count == 0)
        {
            return "Choose at least one thing the planning pass may read.";
        }

        if (!TryZone(edit.QuietHours.TimeZone, out _))
        {
            return "Choose a known time zone for quiet hours.";
        }

        return null;
    }

    private static TimeZoneInfo TryZone(string name) =>
        TryZone(name, out var zone) ? zone : TimeZoneInfo.Utc;

    private static bool TryZone(string name, out TimeZoneInfo zone)
    {
        if (TimeZoneInfo.TryFindSystemTimeZoneById(
                string.IsNullOrWhiteSpace(name) ? "UTC" : name.Trim(),
                out var found))
        {
            zone = found;
            return true;
        }

        zone = TimeZoneInfo.Utc;
        return false;
    }

    private static IReadOnlyList<RecalledPlanEntry> Read(PlanContent content, PlanList list) =>
    [
        .. (list switch
        {
            PlanList.Goals => content.Goals,
            PlanList.Upcoming => content.Upcoming,
            PlanList.Loops => content.Loops,
            _ => content.Ideas,
        }).Select(entry => new RecalledPlanEntry(
            entry.Id,
            list,
            entry.Text,
            entry.Due,
            entry.Source,
            entry.SourceRef,
            entry.UpdatedAt)),
    ];

    #endregion
}


public sealed class InitiativeException(string message) : Exception(message);
