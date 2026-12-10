namespace Drover.Engine.Bots;

/// <summary>
/// What a person sets on a schedule. A null thread mode or trigger is a word the request spelled wrongly. A call
/// routine and an email routine take no time: their cron and time zone are not read.
/// </summary>
public sealed record ScheduleEdit(
    string Cron,
    string TimeZone,
    string Prompt,
    ScheduleThreadMode? ThreadMode,
    bool Enabled,
    Guid? SourceThreadId = null,
    ScheduleTrigger? Trigger = ScheduleTrigger.Time,
    RoutineCallAuthRequest? CallAuth = null,
    RoutineEventFilter? EventFilter = null,
    int? MaxCallsPerDay = null,
    bool ClearMaxCallsPerDay = false,
    EmailSenderRule? EmailSenderRule = null,
    IReadOnlyList<string>? EmailSenders = null);

/// <summary>
/// The result of a change to a schedule, with how its last run stands for the person who made the change. With
/// neither a schedule nor a problem, there is none such.
/// </summary>
public sealed record ScheduleChange(BotSchedule? Schedule, string? Problem, RunGlance? LastRun = null)
{
    /// <summary>
    /// A call routine's new secret, set only by the change that made it: the routine was added as a call routine, made
    /// one, or had its secret replaced. It is never given again.
    /// </summary>
    public string? CallSecret { get; init; }

    /// <summary>
    /// An email routine's new address, set only by the change that made it or replaced it. The address is the secret,
    /// so it is given here and never read again.
    /// </summary>
    public string? EmailAddress { get; init; }

    public int? CallsADayCap { get; init; }

    public static ScheduleChange NotFound { get; } = new(null, null);
}

/// <summary>A time checked before it is saved: the server's sentence when it would refuse it, or the next times it runs.</summary>
public sealed record ScheduleCheck(string? Problem, IReadOnlyList<DateTimeOffset> Next);

/// <summary>What a change to a routine produced once: a call routine's secret, or an email routine's address.</summary>
public sealed record WhenSet(string? Secret = null, string? EmailAddress = null);

/// <summary>
/// A schedule and, when the last time it was due started a run whose conversation the caller can see, how that run
/// stands now. A run in another person's private conversation is left out: the caller learns only that it started.
/// </summary>
public sealed record ScheduleView(BotSchedule Schedule, RunGlance? LastRun, int? CallsADayCap = null);

/// <summary>The routines and their visible last-run details for one page of the space list.</summary>
public sealed record SchedulePageView(IReadOnlyList<ScheduleView> Schedules, bool HasMore);

/// <summary>
/// A bot's schedules. They are checked and stored here, with the next time each is due; <see cref="ScheduleFiring"/>
/// sends one when that time comes. A schedule is checked against the deployment's rules on the shortest time between
/// two runs of one bot, across its routines that are on, and the most schedules a bot and a space may hold.
/// </summary>
public sealed class ScheduleService(
    BotRepository bots,
    BotScheduleRepository schedules,
    AccountRepository accounts,
    ThreadRepository threads,
    RunRepository runs,
    AuditLog audit,
    ISecretVault vault,
    PolicyService policies,
    TimeProvider time,
    IOptions<DeploymentPolicyOptions> deployment,
    IOptions<InboundMailOptions> mail,
    ILogger<ScheduleService> logger)
{
    #region Private Fields

    private const int SpaceSchedulePageSize = 30;

    private const int DeliveryPageSize = 30;

    private const int MaxPromptLength = 8_000;

    private const int MaxCronLength = 100;

    private const int CheckedTimes = 3;

    private const int CallKeyBytes = 24;

    private const int CallSecretBytes = 32;

    private const string NotACallRoutine = "Only a routine started by a call has a secret.";

    private const string NotAnEmailRoutine = "Only a routine started by an email has an address.";

    private const string NotTheOwners =
        "Only the person who made this schedule can change what it sends or when, or turn it back on, because it runs as them. You can turn it off or remove it.";

    /// <summary>How far ahead a schedule's times are compared to find the shortest gap between two of them.</summary>
    private static readonly TimeSpan gapSearch = TimeSpan.FromDays(366);

    #endregion

    #region Constants

    /// <summary>Said when a call routine is asked for and the deployment's <c>AllowCallRoutines</c> is off.</summary>
    public const string CallRoutinesOff = "Routines started by a call are turned off on this server.";

    /// <summary>Said when an email routine is asked for and this server has no mailbox to give it an address from.</summary>
    public const string MailNotSetUp =
        "Email is not set up on this server. Set the mailbox a routine's address is made under first.";

    #endregion

    #region Public Methods

    /// <summary>The bot's schedules, each with how its last run is going, or null when there is no such bot.</summary>
    public async Task<List<ScheduleView>?> ListSchedules(Guid botId, CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null)
        {
            return null;
        }

        return await WithLastRuns(await schedules.ListSchedules(botId, cancellationToken), cancellationToken);
    }

    /// <summary>Every schedule of the space's live bots, in next-run order, for the legacy endpoint.</summary>
    public async Task<List<ScheduleView>> ListSpaceSchedules(CancellationToken cancellationToken) =>
        await WithLastRuns(await schedules.ListSchedulesOfLiveBots(cancellationToken), cancellationToken);

    /// <summary>A page of schedules of the space's live bots, each with how its last run is going.</summary>
    public async Task<SchedulePageView> ListSpaceSchedulePage(Guid? after, CancellationToken cancellationToken)
    {
        var found = await schedules.ListSchedulePage(after, SpaceSchedulePageSize + 1, cancellationToken);
        var hasMore = found.Count > SpaceSchedulePageSize;
        var page = hasMore ? found[..SpaceSchedulePageSize] : found;
        return new(await WithLastRuns(page, cancellationToken), hasMore);
    }

    /// <summary>
    /// The first time the schedule is due after <paramref name="after"/>, in UTC, or null when it is off. Counted from
    /// a moment, not from the last time it was due, so a schedule that missed several times while the server was down
    /// is due once, not once for each.
    /// </summary>
    public static DateTimeOffset? NextOccurrence(BotSchedule schedule, DateTimeOffset after) =>
        schedule.Enabled && schedule.Trigger is ScheduleTrigger.Time
            ? CronExpression.Parse(schedule.Cron, CronFormat.Standard)
                .GetNextOccurrence(after, TimeZoneInfo.FindSystemTimeZoneById(schedule.TimeZone))?.ToUniversalTime()
            : null;

    /// <summary>
    /// Checks a time as saving it on would: the sentence a save would refuse it with, or its next three times in UTC.
    /// Lets the editor explain an expression it cannot put in words before anything is saved. The time is compared
    /// with the bot's other routines that are on, leaving out <paramref name="scheduleId"/>, the one being edited. A time
    /// saved off (<paramref name="enabled"/> false) is not compared, as a save would not compare it.
    /// </summary>
    public async Task<ScheduleCheck> Check(Guid botId, string cron, string timeZone, Guid? scheduleId, bool enabled, CancellationToken cancellationToken)
    {
        var edit = new ScheduleEdit(cron, timeZone, string.Empty, ScheduleThreadMode.SameThread, enabled);
        var now = time.GetUtcNow();

        if ((FindTimeProblem(edit, now) ?? await FindIntervalProblem(botId, scheduleId, edit, cancellationToken)) is { } problem)
        {
            return new ScheduleCheck(problem, []);
        }

        var expression = CronExpression.Parse(edit.Cron.Trim(), CronFormat.Standard);
        var zone = TimeZoneInfo.FindSystemTimeZoneById(edit.TimeZone.Trim());
        List<DateTimeOffset> next = [];
        var after = now;

        while (next.Count < CheckedTimes && expression.GetNextOccurrence(after, zone) is { } occurrence)
        {
            after = occurrence.ToUniversalTime();
            next.Add(after);
        }

        return new ScheduleCheck(null, next);
    }

    public Task<ScheduleChange> Create(Guid botId, ScheduleEdit edit, Guid actorUserId, CancellationToken cancellationToken) =>
        Create(botId, edit, AuditActor.Person(actorUserId), cancellationToken);

    internal async Task<ScheduleChange> Create(Guid botId, ScheduleEdit edit, AuditActor actor, CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null)
        {
            return ScheduleChange.NotFound;
        }

        // Taken before the interval check reads the bot's other routines, so two saves at once take turns and the
        // second sees the first.
        await schedules.LockSpaceSchedules(cancellationToken);

        if (await FindProblem(botId, null, edit, actor, cancellationToken) is { } problem)
        {
            return new ScheduleChange(null, problem);
        }

        var maxPerSpace = deployment.Value.Rules.MaxSchedulesPerSpace;

        if (await schedules.CountSchedules(cancellationToken) >= maxPerSpace)
        {
            return new ScheduleChange(null, $"A space on this server holds at most {maxPerSpace} schedules. Remove one first.");
        }

        var maxPerBot = deployment.Value.Rules.MaxSchedulesPerBot;

        if ((await schedules.ListSchedules(botId, cancellationToken)).Count >= maxPerBot)
        {
            return new ScheduleChange(null, $"A bot has at most {maxPerBot} schedules. Remove one first.");
        }

        var schedule = new BotSchedule
        {
            BotId = botId,
            OwnerUserId = actor.UserId,
            Cron = string.Empty,
            TimeZone = string.Empty,
            Prompt = edit.Prompt,
            ThreadMode = edit.ThreadMode!.Value,
            SourceThreadId = await FindSourceThread(botId, edit.SourceThreadId, actor, cancellationToken),
            Enabled = edit.Enabled,
        };
        var when = await SetWhen(schedule, edit, cancellationToken);
        schedule.NextRunAt = NextRun(schedule);
        schedules.Add(schedule);
        RecordFilterChange(schedule, actor, before: null);
        audit.Record(actor, "bot.schedule_added", AuditTargets.Bot, botId, null, Snapshot(schedule), About(schedule));

        logger.LogInformation("Schedule {ScheduleId} added to bot {BotId}", schedule.Id, botId);
        return await WithLastRun(schedule, cancellationToken) with
        {
            CallSecret = edit.CallAuth?.Secret is null ? when.Secret : null,
            EmailAddress = when.EmailAddress,
        };
    }

    public Task<ScheduleChange> Update(Guid botId, Guid scheduleId, ScheduleEdit edit, Guid actorUserId, CancellationToken cancellationToken) =>
        Update(botId, scheduleId, edit, AuditActor.Person(actorUserId), cancellationToken);

    internal async Task<ScheduleChange> Update(Guid botId, Guid scheduleId, ScheduleEdit edit, AuditActor actor, CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null
            || await schedules.GetScheduleForUpdate(botId, scheduleId, cancellationToken) is not { } schedule)
        {
            return ScheduleChange.NotFound;
        }

        // A bot never reaches a call or email routine: its address, its secret, and its sender rule are for people who
        // may edit the bot. A bot cannot turn one into a timed routine with its own prompt either.
        if (actor.BotId is not null
            && (schedule.Trigger is ScheduleTrigger.Call or ScheduleTrigger.Email
                || edit.Trigger is ScheduleTrigger.Call or ScheduleTrigger.Email))
        {
            return ScheduleChange.NotFound;
        }

        if (schedule.OwnerUserId != actor.UserId)
        {
            if (actor.BotId is not null)
            {
                return ScheduleChange.NotFound;
            }

            var turnedOff = TurnOffForOwner(schedule, edit, actor.UserId);
            return turnedOff.Schedule is { } kept ? await WithLastRun(kept, cancellationToken) : turnedOff;
        }

        if (edit.Enabled)
        {
            // A routine that will be on is checked against the bot's others, so saves at once take turns.
            await schedules.LockSpaceSchedules(cancellationToken);
        }

        if (await FindProblem(botId, scheduleId, edit, actor, cancellationToken, schedule) is { } problem)
        {
            return new ScheduleChange(null, problem);
        }

        var before = Snapshot(schedule);
        var beforeFilter = schedule.EventFilterJson;
        var hadAddress = schedule.CallKey is not null;
        var when = await SetWhen(schedule, edit, cancellationToken);
        RecordFilterChange(schedule, actor, beforeFilter);
        if (hadAddress && when.Secret is not null)
        {
            RecordSecretReplacement(schedule, actor);
        }

        schedule.Prompt = edit.Prompt;
        schedule.ThreadMode = edit.ThreadMode!.Value;
        schedule.Enabled = edit.Enabled;
        schedule.NextRunAt = NextRun(schedule);
        schedule.FailedAttempts = 0;

        if (audit.Record(actor, "bot.schedule_changed", AuditTargets.Bot, botId, before, Snapshot(schedule), About(schedule)))
        {
            logger.LogInformation("Schedule {ScheduleId} of bot {BotId} changed", schedule.Id, botId);
        }

        return await WithLastRun(schedule, cancellationToken) with
        {
            CallSecret = edit.CallAuth?.Secret is null ? when.Secret : null,
            EmailAddress = when.EmailAddress,
        };
    }

    /// <summary>
    /// The routines that run as <paramref name="userId"/>, across the space's bots, leaving out those of removed bots,
    /// each with how its last run is going. Any member may list their own, whatever their role, since a routine keeps
    /// running as the person who made it. The list is not capped: the per-bot rule may be set to no limit.
    /// </summary>
    public async Task<List<ScheduleView>> ListMine(Guid userId, CancellationToken cancellationToken)
    {
        return await WithLastRuns(await schedules.ListSchedulesOwnedBy(userId, cancellationToken), cancellationToken);
    }

    /// <summary>
    /// Turns off a routine that runs as <paramref name="userId"/>, whatever their role. Someone else's routine, or one
    /// of a removed bot, is not found, so a member does not learn it exists. Changing or turning one back on stays with
    /// owners and admins.
    /// </summary>
    public async Task<ScheduleChange> TurnOffMine(Guid scheduleId, Guid userId, CancellationToken cancellationToken)
    {
        if (await schedules.GetOwnedScheduleForUpdate(userId, scheduleId, cancellationToken) is not { } schedule)
        {
            return ScheduleChange.NotFound;
        }

        if (schedule.Enabled)
        {
            var before = Snapshot(schedule);
            schedule.Enabled = false;
            schedule.NextRunAt = null;
            audit.Record(userId, "bot.schedule_changed", AuditTargets.Bot, schedule.BotId, before, Snapshot(schedule), About(schedule));
            logger.LogInformation("Schedule {ScheduleId} of bot {BotId} turned off by its owner", schedule.Id, schedule.BotId);
        }

        return await WithLastRun(schedule, cancellationToken);
    }

    /// <summary>
    /// Gives a call routine a new secret, which ends the old one at once, and returns it once. Any owner or admin of
    /// the space may, not only the person who made the routine: replacing a secret that may have leaked is a way to
    /// stop calls, not to change what the routine does. Not found when there is no such bot or routine.
    /// </summary>
    public async Task<ScheduleChange> ReplaceCallSecret(Guid botId, Guid scheduleId, Guid actorUserId, CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null
            || await schedules.GetScheduleForUpdate(botId, scheduleId, cancellationToken) is not { } schedule)
        {
            return ScheduleChange.NotFound;
        }

        if (schedule.Trigger is not ScheduleTrigger.Call)
        {
            return new ScheduleChange(null, NotACallRoutine);
        }

        if (!deployment.Value.Rules.AllowCallRoutines)
        {
            return new ScheduleChange(null, CallRoutinesOff);
        }

        var auth = CallSettings.Read<RoutineCallAuth>(schedule.CallAuthJson);
        var secret = await SetCallSecret(schedule, auth, supplied: null, cancellationToken);
        RecordSecretReplacement(schedule, AuditActor.Person(actorUserId));
        logger.LogInformation("The secret of call routine {ScheduleId} of bot {BotId} was replaced", schedule.Id, botId);
        return await WithLastRun(schedule, cancellationToken) with { CallSecret = secret };
    }

    /// <summary>
    /// Gives an email routine a new address, which ends the old one at once, and returns it once. Any owner or admin of
    /// the space may, not only the person who made the routine: replacing an address that may have leaked is a way to
    /// stop deliveries, not to change what the routine does. Not found when there is no such bot or routine.
    /// </summary>
    public async Task<ScheduleChange> ReplaceEmailAddress(
        Guid botId, Guid scheduleId, Guid actorUserId, CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null
            || await schedules.GetScheduleForUpdate(botId, scheduleId, cancellationToken) is not { } schedule)
        {
            return ScheduleChange.NotFound;
        }

        if (schedule.Trigger is not ScheduleTrigger.Email)
        {
            return new ScheduleChange(null, NotAnEmailRoutine);
        }

        if (!mail.Value.IsConfigured)
        {
            return new ScheduleChange(null, MailNotSetUp);
        }

        var localPart = MailAddress.NewLocalPart();
        schedule.EmailKeyHash = MailAddress.HashBytes(localPart);
        audit.Record(AuditActor.Person(actorUserId), "routine.address_replaced", AuditTargets.Bot, botId, null, null, About(schedule));
        logger.LogInformation("The address of email routine {ScheduleId} of bot {BotId} was replaced", schedule.Id, botId);
        return await WithLastRun(schedule, cancellationToken) with
        {
            EmailAddress = MailAddress.Full(localPart, mail.Value.Domain!.Trim()),
        };
    }

    public async Task<bool> SetSpaceCallLimit(
        Guid spaceId, int? limit, Guid userId, CancellationToken cancellationToken)
    {
        if (await accounts.GetSpaceForUpdate(spaceId, cancellationToken) is not { } space)
        {
            return false;
        }

        var before = space.Settings.MaxCallDeliveriesPerRoutinePerDay;
        space.Settings = space.Settings with { MaxCallDeliveriesPerRoutinePerDay = limit };
        if (audit.Record(userId, "space.routine_call_limit_changed", AuditTargets.Space, spaceId,
                AuditLog.Snapshot(new { MaxCallsPerDay = before }), AuditLog.Snapshot(new { MaxCallsPerDay = limit })))
        {
            logger.LogInformation("Daily call limit changed for space {SpaceId}", spaceId);
        }

        return true;
    }


    public async Task<ScheduleChange> SetAcceptingCalls(
        Guid botId, Guid scheduleId, bool acceptingCalls, Guid userId, CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null
            || await schedules.GetScheduleForUpdate(botId, scheduleId, cancellationToken) is not
            { Trigger: ScheduleTrigger.Call or ScheduleTrigger.Email } schedule)
        {
            return ScheduleChange.NotFound;
        }

        var before = Snapshot(schedule);
        schedule.AcceptingCalls = acceptingCalls;
        if (audit.Record(AuditActor.Person(userId), "routine.accepting_calls_changed", AuditTargets.Bot, botId,
                before, Snapshot(schedule), About(schedule)))
        {
            logger.LogInformation("Accept calls changed for routine {ScheduleId} of bot {BotId}", scheduleId, botId);
        }

        return await WithLastRun(schedule, cancellationToken);
    }


    public async Task<RoutineDeliveryPage?> ListDeliveries(
        Guid botId, Guid scheduleId, RoutineDeliveryCursor? before, CancellationToken cancellationToken)
    {
        if (await schedules.FindDeliverySchedule(botId, scheduleId, cancellationToken) is not { } schedule)
        {
            return null;
        }

        var cutoff = policies.RoutineDeliveryCutoff(time.GetUtcNow());
        var rows = await schedules.ListDeliveries(scheduleId, before?.ReceivedAt, before?.Id,
            DeliveryPageSize + 1, cutoff, cancellationToken);
        var hasMore = rows.Count > DeliveryPageSize;
        var page = hasMore ? rows[..DeliveryPageSize] : rows;
        var visibleRuns = await runs.ListVisibleGlances([.. page.Select(row => row.RunId).OfType<Guid>()],
            cancellationToken);
        var result = page.Select(row => new RoutineDeliveryResponse(
            row.Id, row.ReceivedAt, row.EventKind, row.DeliveryId, Words.Of(row.Outcome), row.Reason, row.BodyBytes,
            row.RunId is { } runId && visibleRuns.ContainsKey(runId) ? runId : null,
            row.RepeatCount, row.LastRepeatedAt)).ToList();
        var next = hasMore ? new RoutineDeliveryCursor(page[^1].ReceivedAt, page[^1].Id) : null;
        return new RoutineDeliveryPage(result, policies.Deployment.RoutineDeliveryLogDays, next);
    }


    /// <summary>The SHA-256 of a call routine's secret, as it is stored and compared.</summary>
    public static byte[] HashCallSecret(string secret) => SHA256.HashData(Encoding.UTF8.GetBytes(secret));

    /// <summary>Removes a schedule. False when there is no such bot or schedule.</summary>
    public Task<bool> Remove(Guid botId, Guid scheduleId, Guid actorUserId, CancellationToken cancellationToken) =>
        Remove(botId, scheduleId, AuditActor.Person(actorUserId), cancellationToken);

    internal async Task<bool> Remove(Guid botId, Guid scheduleId, AuditActor actor, CancellationToken cancellationToken)
    {
        if (await FindBot(botId, cancellationToken) is null
            || await schedules.GetScheduleForUpdate(botId, scheduleId, cancellationToken) is not { } schedule)
        {
            return false;
        }

        if (actor.BotId is not null
            && (schedule.OwnerUserId != actor.UserId || schedule.Trigger is ScheduleTrigger.Call or ScheduleTrigger.Email))
        {
            return false;
        }

        await DeleteSigningSecret(schedule, cancellationToken);
        schedules.Remove(schedule);
        audit.Record(actor, "bot.schedule_removed", AuditTargets.Bot, botId, Snapshot(schedule), null, About(schedule));

        logger.LogInformation("Schedule {ScheduleId} removed from bot {BotId}", schedule.Id, botId);
        return true;
    }

    #endregion

    #region Private Methods

    private async Task<Guid?> FindSourceThread(
        Guid botId, Guid? threadId, AuditActor actor, CancellationToken cancellationToken)
    {
        if (actor.BotId != botId || threadId is not { } id
            || await threads.FindThread(id, cancellationToken) is not { IsMain: false, Origin: ThreadOrigin.Chat } thread
            || thread.BotId != botId || thread.OwnerUserId != actor.UserId || thread.AudienceUserId != actor.UserId)
        {
            return null;
        }

        return id;
    }

    /// <summary>
    /// A schedule runs as the person who made it, with their notes, their sign-ins, and their private conversation,
    /// so nobody else may change what it sends or when. Another admin may turn it off (or remove it), and nothing more.
    /// </summary>
    private ScheduleChange TurnOffForOwner(BotSchedule schedule, ScheduleEdit edit, Guid actorUserId)
    {
        var noTime = schedule.Trigger is ScheduleTrigger.Call or ScheduleTrigger.Email;
        var rewrites = ChangesCallSettings(schedule, edit) || ChangesEmailSettings(schedule, edit)
            || edit.Trigger != schedule.Trigger
            || (!noTime && edit.Cron.Trim() != schedule.Cron)
            || (!noTime && edit.TimeZone.Trim() != schedule.TimeZone)
            || edit.Prompt != schedule.Prompt
            || edit.ThreadMode != schedule.ThreadMode;

        if (rewrites || (edit.Enabled && !schedule.Enabled))
        {
            return new ScheduleChange(null, NotTheOwners);
        }

        if (!edit.Enabled && schedule.Enabled)
        {
            var before = Snapshot(schedule);
            schedule.Enabled = false;
            schedule.NextRunAt = null;
            schedule.FailedAttempts = 0;
            audit.Record(actorUserId, "bot.schedule_changed", AuditTargets.Bot, schedule.BotId, before, Snapshot(schedule), About(schedule));
            logger.LogInformation("Schedule {ScheduleId} of bot {BotId} turned off by someone other than its owner", schedule.Id, schedule.BotId);
        }

        return new ScheduleChange(schedule, null);
    }

    private static bool ChangesEmailSettings(BotSchedule schedule, ScheduleEdit edit) =>
        schedule.Trigger is ScheduleTrigger.Email
        && (edit.EmailSenderRule is { } rule && rule != schedule.EmailSenderRule
            || edit.EmailSenders is { } senders && !senders.Select(sender => sender.Trim().ToLowerInvariant())
                .SequenceEqual(schedule.EmailSenders));

    private static bool ChangesCallSettings(BotSchedule schedule, ScheduleEdit edit)
    {
        if (edit.CallAuth is { } input && (input.Secret is not null
            || CallPresets.Resolve(input) is not { } proposed
            || proposed != CallSettings.Read<RoutineCallAuth>(schedule.CallAuthJson)))
        {
            return true;
        }

        return edit.EventFilter is { } filter && !SameFilter(schedule.EventFilterJson, WriteFilter(filter));
    }

    private static string? WriteFilter(RoutineEventFilter filter) =>
        CallSettings.Write(filter == new RoutineEventFilter() ? null : filter);

    private static bool SameFilter(string? previous, string? current) =>
        JsonNode.DeepEquals(previous is null ? null : JsonNode.Parse(previous), current is null ? null : JsonNode.Parse(current));

    private async Task<List<ScheduleView>> WithLastRuns(
        IReadOnlyList<BotSchedule> page, CancellationToken cancellationToken)
    {
        var runIds = page.Select(schedule => schedule.LastRunId).OfType<Guid>().ToArray();
        var glances = await runs.ListVisibleGlances(runIds, cancellationToken);
        var spaceLimits = page.FirstOrDefault(schedule => schedule.Trigger is ScheduleTrigger.Call or ScheduleTrigger.Email) is { } called
            ? await policies.GetCalls(called.SpaceId, cancellationToken)
            : null;
        return [.. page.Select(schedule => new ScheduleView(schedule, Glance(schedule, glances), DailyCap(schedule, spaceLimits)))];
    }

    private static RunGlance? Glance(BotSchedule schedule, Dictionary<Guid, RunGlance> glances) =>
        schedule.LastRunId is { } runId && glances.TryGetValue(runId, out var glance) ? glance : null;

    private async Task<ScheduleChange> WithLastRun(BotSchedule schedule, CancellationToken cancellationToken)
    {
        var view = (await WithLastRuns([schedule], cancellationToken))[0];
        return new ScheduleChange(schedule, null, view.LastRun) { CallsADayCap = view.CallsADayCap };
    }

    private static int? DailyCap(BotSchedule schedule, CallLimits? spaceLimits) =>
        schedule.Trigger is ScheduleTrigger.Call or ScheduleTrigger.Email
            && spaceLimits?.DailyCap(schedule.MaxCallsPerDay) is < int.MaxValue and var cap
                ? cap
                : null;

    // Never the address or the secret's hash: the audit log is read by people who need neither.
    private static JsonObject Snapshot(BotSchedule schedule) =>
        AuditLog.Snapshot(new
        {
            schedule.Trigger,
            schedule.Cron,
            schedule.TimeZone,
            schedule.Prompt,
            schedule.ThreadMode,
            schedule.Enabled,
            schedule.AcceptingCalls,
            schedule.MaxCallsPerDay,
            schedule.EmailSenderRule,
        });

    private async Task<WhenSet> SetWhen(BotSchedule schedule, ScheduleEdit edit, CancellationToken cancellationToken)
    {
        if (edit.Trigger is ScheduleTrigger.Call)
        {
            var current = CallSettings.Read<RoutineCallAuth>(schedule.CallAuthJson);
            var auth = edit.CallAuth is { } supplied ? CallPresets.Resolve(supplied) : current;
            var needsSecret = schedule.CallKey is null || (current is null) != (auth is null)
                || current?.KeyEncoding != auth?.KeyEncoding || edit.CallAuth?.Secret is not null;

            var wasNotCall = schedule.Trigger is not ScheduleTrigger.Call;
            ClearEmail(schedule);
            schedule.Trigger = ScheduleTrigger.Call;
            schedule.AcceptingCalls = wasNotCall ? true : schedule.AcceptingCalls;
            schedule.Cron = string.Empty;
            schedule.TimeZone = string.Empty;
            schedule.CallKey ??= Base64Url.EncodeToString(RandomNumberGenerator.GetBytes(CallKeyBytes));
            schedule.CallAuthJson = CallSettings.Write(auth);
            schedule.MaxCallsPerDay = edit.ClearMaxCallsPerDay ? null : edit.MaxCallsPerDay ?? schedule.MaxCallsPerDay;
            if (edit.EventFilter is { } filter)
            {
                schedule.EventFilterJson = WriteFilter(filter);
            }

            return new(needsSecret ? await SetCallSecret(schedule, auth, edit.CallAuth?.Secret, cancellationToken) : null);
        }

        if (edit.Trigger is ScheduleTrigger.Email)
        {
            return await SetEmail(schedule, edit, cancellationToken);
        }

        await DeleteSigningSecret(schedule, cancellationToken);
        ClearEmail(schedule);
        schedule.Trigger = ScheduleTrigger.Time;
        schedule.AcceptingCalls = true;
        schedule.MaxCallsPerDay = null;
        schedule.Cron = edit.Cron.Trim();
        schedule.TimeZone = edit.TimeZone.Trim();
        schedule.CallKey = null;
        schedule.CallSecretHash = null;
        schedule.CallAuthJson = null;
        schedule.EventFilterJson = null;
        schedule.LastCallRefusalJson = null;
        schedule.CallsDay = null;
        schedule.CallsToday = 0;
        schedule.CallsStartedToday = 0;
        schedule.CallsFilteredToday = 0;
        schedule.CallsRefusedToday = 0;
        schedule.CallsRepeatedToday = 0;
        schedule.CallHourStartedAt = null;
        schedule.CallsThisHour = 0;
        return new();
    }

    /// <summary>
    /// Makes the routine an email routine, keeping its address unless it had none, and returns the address once when it
    /// was made. An address that was replaced by hand is never restored: a save keeps the one the routine has.
    /// </summary>
    private async Task<WhenSet> SetEmail(BotSchedule schedule, ScheduleEdit edit, CancellationToken cancellationToken)
    {
        var hadAddress = schedule.Trigger is ScheduleTrigger.Email && schedule.EmailKeyHash is not null;
        await DeleteSigningSecret(schedule, cancellationToken);

        schedule.CallKey = null;
        schedule.CallSecretHash = null;
        schedule.CallAuthJson = null;
        schedule.EventFilterJson = null;
        schedule.LastCallRefusalJson = null;
        schedule.Trigger = ScheduleTrigger.Email;
        schedule.Cron = string.Empty;
        schedule.TimeZone = string.Empty;
        schedule.AcceptingCalls = hadAddress ? schedule.AcceptingCalls : true;
        schedule.EmailSenderRule = edit.EmailSenderRule
            ?? (hadAddress ? schedule.EmailSenderRule : EmailSenderRule.ListedSenders);
        schedule.EmailSenders = NormalizeSenders(edit.EmailSenders ?? (hadAddress ? schedule.EmailSenders : []));
        schedule.MaxCallsPerDay = edit.ClearMaxCallsPerDay ? null : edit.MaxCallsPerDay ?? schedule.MaxCallsPerDay;

        if (hadAddress)
        {
            return new();
        }

        var localPart = MailAddress.NewLocalPart();
        schedule.EmailKeyHash = MailAddress.HashBytes(localPart);
        return new(EmailAddress: MailAddress.Full(localPart, mail.Value.Domain!.Trim()));
    }

    private static string[] NormalizeSenders(IReadOnlyList<string> senders) =>
        [.. senders.Select(sender => sender.Trim().ToLowerInvariant()).Where(sender => sender.Length > 0).Distinct()];

    /// <summary>Leaves an email routine's address, sender rule, and list behind when a routine is no longer one.</summary>
    private static void ClearEmail(BotSchedule schedule)
    {
        schedule.EmailKeyHash = null;
        schedule.EmailSenderRule = EmailSenderRule.ListedSenders;
        schedule.EmailSenders = [];
    }

    private async Task<string> SetCallSecret(
        BotSchedule schedule, RoutineCallAuth? auth, string? supplied, CancellationToken cancellationToken)
    {
        var bytes = RandomNumberGenerator.GetBytes(CallSecretBytes);
        var secret = supplied ?? (auth?.KeyEncoding == CallPresets.PrefixedBase64Key
            ? $"whsec_{Convert.ToBase64String(bytes)}"
            : Base64Url.EncodeToString(bytes));

        if (auth is null)
        {
            schedule.CallSecretHash = HashCallSecret(secret);
        }
        else
        {
            var before = schedule.CallSigningSecretId;
            schedule.CallSigningSecretId = await vault.Store(SecretKind.RoutineCallSigning, secret, null, cancellationToken);
            if (before is { } id)
            {
                await vault.Delete(id, cancellationToken);
            }

            schedule.CallSecretHash = null;
        }

        return secret;
    }

    private async Task DeleteSigningSecret(BotSchedule schedule, CancellationToken cancellationToken)
    {
        if (schedule.CallSigningSecretId is { } id)
        {
            schedule.CallSigningSecretId = null;
            await vault.Delete(id, cancellationToken);
        }
    }

    private void RecordSecretReplacement(BotSchedule schedule, AuditActor actor) =>
        audit.Record(actor, schedule.CallSigningSecretId is null ? "bot.schedule_secret_replaced" : "routine.secret_replaced",
            AuditTargets.Bot, schedule.BotId, null, null, About(schedule));

    private void RecordFilterChange(BotSchedule schedule, AuditActor actor, string? before)
    {
        if (!SameFilter(before, schedule.EventFilterJson))
        {
            audit.Record(actor, "routine.filter_changed", AuditTargets.Bot, schedule.BotId, null, null, About(schedule));
        }
    }

    private static JsonObject About(BotSchedule schedule) => new() { ["schedule_id"] = schedule.Id };

    private async Task<string?> FindProblem(
        Guid botId, Guid? scheduleId, ScheduleEdit edit, AuditActor actor, CancellationToken cancellationToken,
        BotSchedule? schedule = null)
    {
        switch (edit.Trigger)
        {
            case null:
                return "Choose time, call, or email for what starts the routine.";
            case ScheduleTrigger.Call when actor.BotId is not null:
                return "A bot cannot make a routine started by a call. Ask an owner or admin of the space.";
            case ScheduleTrigger.Call when !deployment.Value.Rules.AllowCallRoutines:
                return CallRoutinesOff;
            case ScheduleTrigger.Call:
                if (edit.MaxCallsPerDay is <= 0 || (edit.MaxCallsPerDay is not null && edit.ClearMaxCallsPerDay))
                {
                    return "Set a positive number of calls a day or use the space's limit.";
                }

                var auth = edit.CallAuth is { } input ? CallPresets.Resolve(input) : CallSettings.Read<RoutineCallAuth>(schedule?.CallAuthJson);
                if (edit.CallAuth is not null && auth is null)
                {
                    return "Choose a known call preset.";
                }

                var filter = edit.EventFilter ?? CallSettings.Read<RoutineEventFilter>(schedule?.EventFilterJson);
                return FindPromptProblem(edit) ?? CallSettings.Validate(auth, edit.CallAuth?.Secret, filter);
            case ScheduleTrigger.Email when actor.BotId is not null:
                return "A bot cannot make a routine started by an email. Ask an owner or admin of the space.";
            case ScheduleTrigger.Email when !mail.Value.IsConfigured:
                return MailNotSetUp;
            case ScheduleTrigger.Email:
                return FindEmailProblem(edit, schedule) ?? FindPromptProblem(edit);
            default:
                if (edit.CallAuth is not null || edit.EventFilter is not null || edit.MaxCallsPerDay is not null || edit.ClearMaxCallsPerDay
                    || edit.EmailSenderRule is not null || edit.EmailSenders is not null)
                {
                    return "Only a routine started by a call or an email can take its own delivery settings.";
                }

                return FindWritingProblem(edit, time.GetUtcNow()) ?? await FindIntervalProblem(botId, scheduleId, edit, cancellationToken);
        }
    }

    /// <summary>
    /// Says so when an email routine's own settings cannot be saved: a cap that is not a positive number, a call-only
    /// setting, no sender rule, or a sender list that is missing or unreadable.
    /// </summary>
    private static string? FindEmailProblem(ScheduleEdit edit, BotSchedule? schedule)
    {
        if (edit.CallAuth is not null || edit.EventFilter is not null)
        {
            return "Only a routine started by a call can verify or filter its deliveries.";
        }

        if (edit.MaxCallsPerDay is <= 0 || (edit.MaxCallsPerDay is not null && edit.ClearMaxCallsPerDay))
        {
            return "Set a positive number of messages a day or use the space's limit.";
        }

        if ((edit.EmailSenderRule ?? schedule?.EmailSenderRule) is not { } rule)
        {
            return "Choose who may start the routine: the senders it lists, or anyone with its address.";
        }

        var senders = edit.EmailSenders ?? schedule?.EmailSenders ?? [];

        if (rule is EmailSenderRule.ListedSenders && senders.Count == 0)
        {
            return "List at least one sender or domain, or let anyone with the address start the routine.";
        }

        return rule is EmailSenderRule.ListedSenders ? MailAddress.ValidateSenders(senders) : null;
    }

    private static string? FindTimeProblem(ScheduleEdit edit, DateTimeOffset now)
    {
        if (edit.Cron.Trim().Length > MaxCronLength || !CronExpression.TryParse(edit.Cron.Trim(), CronFormat.Standard, out _))
        {
            return "Write the time as five cron fields: minute, hour, day of month, month, day of week. For example 0 9 * * 1-5.";
        }

        if (!TimeZoneInfo.TryFindSystemTimeZoneById(edit.TimeZone.Trim(), out var zone))
        {
            return "Choose a time zone by its IANA name, for example Europe/Berlin.";
        }

        // A day that no month has, such as 30 February, parses and then never comes.
        return CronExpression.Parse(edit.Cron.Trim(), CronFormat.Standard).GetNextOccurrence(now, zone) is null
            ? "That time never comes: no date matches it. For example, 0 0 30 2 * asks for 30 February."
            : null;
    }

    private static string? FindWritingProblem(ScheduleEdit edit, DateTimeOffset now)
    {
        return FindTimeProblem(edit, now) ?? FindPromptProblem(edit);
    }

    private static string? FindPromptProblem(ScheduleEdit edit)
    {
        if (string.IsNullOrWhiteSpace(edit.Prompt) || edit.Prompt.Length > MaxPromptLength)
        {
            return $"Write what to ask the bot, in up to {MaxPromptLength} characters.";
        }

        return edit.ThreadMode is null ? "Choose new_thread, same_thread, or only_when_needed for the routine." : null;
    }

    /// <summary>
    /// Says so when a routine saved on would run the bot more often than the deployment allows: two of its own times in
    /// the coming year closer together than the floor, or one of them that close to a time of the bot's other routines
    /// that are on (<paramref name="scheduleId"/>, the one being edited, left out). A routine saved off is not checked;
    /// turning it on is a save and is. A floor of one minute or less allows every schedule, since cron has nothing finer.
    /// Pairs among the other routines alone are not this save's to refuse: they were saved before the rule held them.
    /// </summary>
    private async Task<string?> FindIntervalProblem(Guid botId, Guid? scheduleId, ScheduleEdit edit, CancellationToken cancellationToken)
    {
        var minutes = deployment.Value.Rules.MinScheduleIntervalMinutes;

        if (minutes <= 1 || !edit.Enabled)
        {
            return null;
        }

        var floor = TimeSpan.FromMinutes(minutes);
        var from = time.GetUtcNow();
        var expression = CronExpression.Parse(edit.Cron.Trim(), CronFormat.Standard);
        var zone = TimeZoneInfo.FindSystemTimeZoneById(edit.TimeZone.Trim());

        if (RepeatsWithin(expression.GetOccurrences(from, from + gapSearch, zone), floor))
        {
            return $"Schedules on this server run at most once every {minutes} minutes. Choose a time that repeats less often.";
        }

        var others = (await schedules.ListSchedules(botId, cancellationToken))
            .Where(other => other.Enabled && other.Id != scheduleId && other.Trigger is ScheduleTrigger.Time)
            .Select(other => TimesOf(other, from))
            .OfType<IEnumerable<DateTimeOffset>>()
            .ToList();

        return others.Count > 0 && ComesWithin(expression.GetOccurrences(from, from + gapSearch, zone), others, floor)
            ? $"With this bot's other routines it would run more often than once every {minutes} minutes, which this server does not allow. Choose a time further from the others."
            : null;
    }

    /// <summary>The coming year's times of a stored routine, or null when its time or zone cannot be read here.</summary>
    private static IEnumerable<DateTimeOffset>? TimesOf(BotSchedule schedule, DateTimeOffset from) =>
        CronExpression.TryParse(schedule.Cron, CronFormat.Standard, out var expression)
        && TimeZoneInfo.TryFindSystemTimeZoneById(schedule.TimeZone, out var zone)
            ? expression.GetOccurrences(from, from + gapSearch, zone)
            : null;

    private static bool RepeatsWithin(IEnumerable<DateTimeOffset> times, TimeSpan floor)
    {
        DateTimeOffset? previous = null;

        foreach (var next in times)
        {
            if (previous is { } last && next - last < floor)
            {
                return true;
            }

            previous = next;
        }

        return false;
    }

    /// <summary>
    /// Whether one of <paramref name="own"/> times comes within <paramref name="floor"/> of a time of
    /// <paramref name="others"/>. Every sequence is in order, so they are walked together, one time at a time, and the
    /// walk stops at the first pair too close, or once the own times are spent and nothing after them can be.
    /// </summary>
    private static bool ComesWithin(IEnumerable<DateTimeOffset> own, IReadOnlyList<IEnumerable<DateTimeOffset>> others, TimeSpan floor)
    {
        PriorityQueue<(IEnumerator<DateTimeOffset> Times, bool Own), DateTimeOffset> queue = new();
        List<IEnumerator<DateTimeOffset>> opened = [];

        try
        {
            foreach (var (times, isOwn) in others.Select(times => (times, false)).Prepend((own, true)))
            {
                var walk = times.GetEnumerator();
                opened.Add(walk);

                if (walk.MoveNext())
                {
                    queue.Enqueue((walk, isOwn), walk.Current);
                }
            }

            var ownLeft = queue.UnorderedItems.Any(entry => entry.Element.Own);
            DateTimeOffset? lastOwn = null;
            DateTimeOffset? lastOther = null;

            while (queue.TryDequeue(out var entry, out var at))
            {
                if (!ownLeft && (lastOwn is not { } ended || at - ended >= floor))
                {
                    return false;
                }

                if (entry.Own ? lastOther is { } other && at - other < floor : lastOwn is { } mine && at - mine < floor)
                {
                    return true;
                }

                if (entry.Own)
                {
                    lastOwn = at;
                }
                else
                {
                    lastOther = at;
                }

                if (entry.Times.MoveNext())
                {
                    queue.Enqueue(entry, entry.Times.Current);
                }
                else if (entry.Own)
                {
                    ownLeft = false;
                }
            }

            return false;
        }
        finally
        {
            foreach (var walk in opened)
            {
                walk.Dispose();
            }
        }
    }

    private DateTimeOffset? NextRun(BotSchedule schedule) => NextOccurrence(schedule, time.GetUtcNow());

    private async Task<Bot?> FindBot(Guid botId, CancellationToken cancellationToken) =>
        await bots.FindBot(botId, cancellationToken) is { Status: not BotStatus.Removed } bot ? bot : null;

    #endregion
}
