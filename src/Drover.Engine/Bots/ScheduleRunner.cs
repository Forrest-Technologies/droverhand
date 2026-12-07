namespace Drover.Engine.Bots;

/// <summary>
/// One pass of the scheduler: claims the schedules that are due in every space and sends each one. The server's
/// scheduler loop calls <see cref="SendDue"/> every <see cref="Interval"/>; the status page reads
/// <see cref="LastPassAt"/>.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item>Finding due schedules crosses spaces, so it goes through <c>sys.claim_due_schedules</c>, which returns ids
/// only and moves each schedule's <c>next_run_at</c> to the end of this pass's claim. Two servers never claim one
/// schedule for one due time.</item>
/// <item>Each schedule is then sent by <see cref="ScheduleFiring"/> inside its own space's tenant scope, as its owner.
/// One that fails does not stop the pass: <see cref="ScheduleFiring.RecordFailure"/> writes it on the schedule, whose
/// claim runs out after <see cref="ClaimFor"/>, so it is due again then and tried again rather than lost.</item>
/// </list>
/// </remarks>
public sealed class ScheduleRunner(RunScopes scopes, TimeProvider time, ILogger<ScheduleRunner> logger)
{
    #region Private Fields

    /// <summary>The most schedules one claim takes. A pass claims again while a claim comes back full.</summary>
    private const int MaxPerClaim = 50;

    /// <summary>The most claims in one pass, so one pass cannot run on without end.</summary>
    private const int MaxClaimsPerPass = 20;

    private long lastPassTicks;

    private long clockAheadTicks = long.MinValue;

    #endregion

    #region Properties

    /// <summary>The time between two passes. Cron has nothing finer than a minute.</summary>
    public static TimeSpan Interval { get; } = TimeSpan.FromSeconds(30);

    /// <summary>How long a claim holds a schedule. Sending one takes a short transaction, far less than this.</summary>
    public static TimeSpan ClaimFor { get; } = TimeSpan.FromMinutes(5);

    /// <summary>
    /// How far a caller's clock may run ahead of the database's and still claim. <c>sys.claim_due_schedules</c>
    /// refuses a moment further ahead, so no caller can claim early.
    /// </summary>
    public static TimeSpan MostAhead { get; } = TimeSpan.FromMinutes(1);

    /// <summary>How far a caller's clock may run behind the database's and still claim.</summary>
    public static TimeSpan MostBehind { get; } = TimeSpan.FromHours(1);

    /// <summary>
    /// This server's clock less the database's, as the last pass read them, or null before the first pass has. Outside
    /// <see cref="ClaimsWith"/> no due schedule is claimed.
    /// </summary>
    public TimeSpan? ClockAhead =>
        Interlocked.Read(ref clockAheadTicks) is var ticks and not long.MinValue ? new TimeSpan(ticks) : null;

    /// <summary>When this server last finished a pass, or null when it has not finished one since it started.</summary>
    public DateTimeOffset? LastPassAt =>
        Interlocked.Read(ref lastPassTicks) is var ticks and > 0 ? new DateTimeOffset(ticks, TimeSpan.Zero) : null;

    #endregion

    #region Public Methods

    /// <summary>Whether the database accepts a claim from a clock this far ahead of its own (behind when negative).</summary>
    public static bool ClaimsWith(TimeSpan clockAhead) => clockAhead <= MostAhead && clockAhead >= -MostBehind;

    /// <summary>
    /// A difference between the clocks in whole minutes, rounded up, for a sentence. Only a difference the claim refuses
    /// is said, and that is more than a minute, so it always reads as two minutes or more and never as inside the range.
    /// </summary>
    public static int WholeMinutes(TimeSpan clockAhead) => (int)Math.Ceiling(Math.Abs(clockAhead.TotalMinutes));

    /// <summary>
    /// Claims the due schedules and sends each. Returns how many were handled. Each pass first reads the database's
    /// clock and keeps the difference in <see cref="ClockAhead"/>; the claim itself still decides.
    /// </summary>
    public async Task<int> SendDue(CancellationToken cancellationToken)
    {
        var handled = 0;
        var databaseNow = await scopes.WithoutTenant(
            services => services.GetRequiredService<BotScheduleRepository>().ReadDatabaseClock(cancellationToken),
            cancellationToken);
        Interlocked.Exchange(ref clockAheadTicks, (time.GetUtcNow() - databaseNow).Ticks);

        for (var claim = 0; claim < MaxClaimsPerPass; claim++)
        {
            var now = time.GetUtcNow();
            var claimUntil = ToDatabasePrecision(now + ClaimFor);
            var due = await scopes.WithoutTenant(
                services => services.GetRequiredService<BotScheduleRepository>().ClaimDue(now, claimUntil, MaxPerClaim, cancellationToken),
                cancellationToken);

            foreach (var entry in due)
            {
                handled += await Send(entry, claimUntil, cancellationToken) ? 1 : 0;
            }

            if (due.Count < MaxPerClaim)
            {
                break;
            }
        }

        Interlocked.Exchange(ref lastPassTicks, time.GetUtcNow().UtcTicks);
        return handled;
    }

    #endregion

    #region Private Methods

    private async Task<bool> Send(DueSchedule entry, DateTimeOffset claimUntil, CancellationToken cancellationToken)
    {
        try
        {
            ScheduleFire? fire = null;
            await scopes.For(entry.SpaceId, entry.OwnerUserId).InScope(async services =>
                fire = await services.GetRequiredService<ScheduleFiring>().Fire(entry.ScheduleId, claimUntil, cancellationToken));
            return fire is not null;
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            // One schedule does not end the pass. Only the kind of failure is logged: its text could hold the prompt.
            logger.LogWarning("Sending schedule {ScheduleId} failed: {Failure}", entry.ScheduleId, failure.GetType().Name);
            await RecordFailure(entry, claimUntil, cancellationToken);
            return false;
        }
    }

    /// <summary>
    /// Writes the failure to the schedule in a new scope, since the failed one rolled back. A schedule that could not
    /// be sent is due again when its claim runs out; a failure here is logged by its type and goes no further.
    /// </summary>
    private async Task RecordFailure(DueSchedule entry, DateTimeOffset claimUntil, CancellationToken cancellationToken)
    {
        try
        {
            await scopes.For(entry.SpaceId, entry.OwnerUserId).InScope(services =>
                services.GetRequiredService<ScheduleFiring>().RecordFailure(entry.ScheduleId, claimUntil, cancellationToken));
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            logger.LogWarning("Recording the failure of schedule {ScheduleId} failed: {Failure}", entry.ScheduleId, failure.GetType().Name);
        }
    }

    /// <summary>PostgreSQL keeps microseconds, so the claim is compared with what the database stored.</summary>
    private static DateTimeOffset ToDatabasePrecision(DateTimeOffset moment) =>
        new(moment.UtcTicks - (moment.UtcTicks % 10), TimeSpan.Zero);

    #endregion
}
