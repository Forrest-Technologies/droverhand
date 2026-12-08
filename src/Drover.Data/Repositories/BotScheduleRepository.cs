namespace Drover.Data.Repositories;

/// <summary>A schedule that has come due, as <c>sys.claim_due_schedules</c> returns it: ids only.</summary>
public sealed record DueSchedule(Guid SpaceId, Guid ScheduleId, Guid OwnerUserId);

/// <summary>A call routine found by its address, as <c>sys.find_call_routine</c> returns it: ids only.</summary>
public sealed record CalledRoutine(Guid SpaceId, Guid ScheduleId, Guid OwnerUserId);

/// <summary>A bot's schedules, and the claim the scheduler makes on the ones that have come due.</summary>
public sealed class BotScheduleRepository(DroverDbContext db)
{
    #region Private Fields

    // Mixed into the advisory lock key so it cannot collide with another lock taken on the same space.
    private const long ScheduleLockSeed = 0x44524F56_45520006;

    #endregion

    #region Public Methods

    /// <summary>
    /// Makes saves of schedules in one space take turns until the transaction ends, so two saves count the space's
    /// schedules, and compare with the bot's others, one after the other. Spaces never wait on each other.
    /// </summary>
    public Task LockSpaceSchedules(CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text, {ScheduleLockSeed}))",
            cancellationToken);

    public Task<List<BotSchedule>> ListSchedules(Guid botId, CancellationToken cancellationToken) =>
        db.BotSchedules.AsNoTracking()
            .Where(schedule => schedule.BotId == botId)
            .OrderBy(schedule => schedule.Id)
            .ToListAsync(cancellationToken);

    /// <summary>How many schedules the space holds, across all of its bots. The space is the transaction's own.</summary>
    public Task<int> CountSchedules(CancellationToken cancellationToken) =>
        db.BotSchedules.CountAsync(cancellationToken);

    /// <summary>The cron expressions of the schedules with these ids that still exist, by id.</summary>
    public Task<Dictionary<Guid, string>> ListCrons(IReadOnlyCollection<Guid> ids, CancellationToken cancellationToken) =>
        db.BotSchedules.AsNoTracking()
            .Where(schedule => ids.Contains(schedule.Id))
            .ToDictionaryAsync(schedule => schedule.Id, schedule => schedule.Cron, cancellationToken);

    /// <summary>The bot's schedule, read only.</summary>
    public Task<BotSchedule?> FindSchedule(Guid botId, Guid id, CancellationToken cancellationToken) =>
        db.BotSchedules.AsNoTracking().SingleOrDefaultAsync(schedule => schedule.Id == id && schedule.BotId == botId, cancellationToken);

    /// <summary>
    /// The schedules in the transaction's space that run as <paramref name="ownerUserId"/>, across its bots, leaving out
    /// those of removed bots. Row-level security only keeps spaces apart, so the owner filter is the access check.
    /// </summary>
    public Task<List<BotSchedule>> ListSchedulesOwnedBy(Guid ownerUserId, CancellationToken cancellationToken) =>
        OwnedBy(db.BotSchedules.AsNoTracking(), ownerUserId)
            .OrderBy(schedule => schedule.Id)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// All routines of live bots, ordered by enabled status, next run, and id, with unknown times last in each status.
    /// </summary>
    public Task<List<BotSchedule>> ListSchedulesOfLiveBots(CancellationToken cancellationToken) =>
        SchedulesOfLiveBots()
            .OrderByDescending(schedule => schedule.Enabled)
            .ThenBy(schedule => schedule.NextRunAt)
            .ThenBy(schedule => schedule.Id)
            .ToListAsync(cancellationToken);

    /// <summary>A page ordered by immutable id, so an edit or run cannot move its cursor.</summary>
    public Task<List<BotSchedule>> ListSchedulePage(Guid? after, int limit, CancellationToken cancellationToken) =>
        SchedulesOfLiveBots()
            .Where(schedule => after == null || schedule.Id.CompareTo(after.Value) > 0)
            .OrderBy(schedule => schedule.Id)
            .Take(limit)
            .ToListAsync(cancellationToken);

    /// <summary>The schedule, tracked, when it runs as <paramref name="ownerUserId"/> and its bot is not removed.</summary>
    public Task<BotSchedule?> GetOwnedScheduleForUpdate(Guid ownerUserId, Guid id, CancellationToken cancellationToken) =>
        OwnedBy(db.BotSchedules, ownerUserId).SingleOrDefaultAsync(schedule => schedule.Id == id, cancellationToken);

    /// <summary>
    /// The database's own clock. The claim compares the caller's moment with it, so the scheduler reads it to say when
    /// the two differ. It reads no table, so it needs no tenant.
    /// </summary>
    public Task<DateTimeOffset> ReadDatabaseClock(CancellationToken cancellationToken) =>
        db.Database.SqlQuery<DateTimeOffset>($"SELECT now() AS \"Value\"").SingleAsync(cancellationToken);

    /// <summary>The schedule, tracked and locked until the transaction ends, so two firings of it take turns.</summary>
    public async Task<BotSchedule?> LockSchedule(Guid id, CancellationToken cancellationToken) =>
        (await db.BotSchedules.FromSql($"SELECT * FROM bot_schedules WHERE id = {id} FOR UPDATE").ToListAsync(cancellationToken))
            .SingleOrDefault();

    /// <summary>The bot's schedule, tracked and locked until the transaction ends.</summary>
    public async Task<BotSchedule?> GetScheduleForUpdate(Guid botId, Guid id, CancellationToken cancellationToken) =>
        (await db.BotSchedules
            .FromSql($"SELECT * FROM bot_schedules WHERE id = {id} AND bot_id = {botId} FOR UPDATE")
            .ToListAsync(cancellationToken))
            .SingleOrDefault();

    /// <summary>
    /// Claims the enabled schedules, in every space, that were due at <paramref name="now"/>, and moves each one's
    /// <c>next_run_at</c> to <paramref name="claimUntil"/> in the same statement, so no other caller claims it again
    /// before then. This crosses spaces, so it goes through <c>sys.claim_due_schedules</c>, which returns ids only:
    /// the caller then reads each schedule inside its own space's tenant scope, where it writes the real next time.
    /// </summary>
    public Task<List<DueSchedule>> ClaimDue(DateTimeOffset now, DateTimeOffset claimUntil, int limit, CancellationToken cancellationToken) =>
        db.Database
            .SqlQuery<DueSchedule>(
                $"""
                SELECT space_id, schedule_id, owner_user_id
                FROM sys.claim_due_schedules({now}, {claimUntil}, {limit})
                """)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// The enabled call routine whose address ends in <paramref name="callKey"/>, in whatever space it is, or null. A
    /// call carries no space, so this crosses spaces through <c>sys.find_call_routine</c>, which returns ids only and
    /// never the secret's hash or the prompt: the caller checks the secret inside the routine's own tenant scope.
    /// </summary>
    public async Task<CalledRoutine?> FindCallRoutine(string callKey, CancellationToken cancellationToken) =>
        (await db.Database
            .SqlQuery<CalledRoutine>(
                $"""
                SELECT space_id, schedule_id, owner_user_id
                FROM sys.find_call_routine({callKey})
                """)
            .ToListAsync(cancellationToken))
        .SingleOrDefault();

    public Task<BotSchedule?> FindEnabledCall(Guid id, CancellationToken cancellationToken) =>
        db.BotSchedules.AsNoTracking()
            .SingleOrDefaultAsync(schedule => schedule.Id == id && schedule.Trigger == ScheduleTrigger.Call && schedule.Enabled,
                cancellationToken);

    /// <summary>
    /// Counts one refused call on the routine <paramref name="id"/> in a single statement, with no row lock, starting
    /// the day's counts again when <paramref name="today"/> is a new day.
    /// </summary>
    public Task CountRefusedCall(Guid id, DateOnly today, CancellationToken cancellationToken) =>
        db.BotSchedules
            .Where(schedule => schedule.Id == id)
            .ExecuteUpdateAsync(
                setters => setters
                    .SetProperty(schedule => schedule.CallsToday, schedule => schedule.CallsDay == today ? schedule.CallsToday + 1 : 1)
                    .SetProperty(schedule => schedule.CallsRefusedToday, schedule => schedule.CallsDay == today ? schedule.CallsRefusedToday + 1 : 1)
                    .SetProperty(schedule => schedule.CallsStartedToday, schedule => schedule.CallsDay == today ? schedule.CallsStartedToday : 0)
                    .SetProperty(schedule => schedule.CallsFilteredToday, schedule => schedule.CallsDay == today ? schedule.CallsFilteredToday : 0)
                    .SetProperty(schedule => schedule.CallsRepeatedToday, schedule => schedule.CallsDay == today ? schedule.CallsRepeatedToday : 0)
                    .SetProperty(schedule => schedule.CallsDay, (DateOnly?)today),
                cancellationToken);

    public async Task<bool> TryCountRefusedSignedCall(
        Guid spaceId, Guid id, Guid secretId, DateTimeOffset at, string refusalJson, CancellationToken cancellationToken)
    {
        // An optional diagnostic must give way when a verified call or an edit already holds the routine.
        await db.Database.ExecuteSqlAsync($"SET LOCAL lock_timeout = '1ms'", cancellationToken);
        var today = DateOnly.FromDateTime(at.UtcDateTime);
        try
        {
            await db.BotSchedules
                .Where(schedule => schedule.SpaceId == spaceId && schedule.Id == id && schedule.Enabled
                    && schedule.CallSigningSecretId == secretId && (schedule.CallsDay == null || schedule.CallsDay <= today))
                .ExecuteUpdateAsync(setters => setters
                    .SetProperty(schedule => schedule.CallsToday, schedule => schedule.CallsDay == today ? schedule.CallsToday + 1 : 1)
                    .SetProperty(schedule => schedule.CallsRefusedToday, schedule => schedule.CallsDay == today ? schedule.CallsRefusedToday + 1 : 1)
                    .SetProperty(schedule => schedule.CallsStartedToday, schedule => schedule.CallsDay == today ? schedule.CallsStartedToday : 0)
                    .SetProperty(schedule => schedule.CallsFilteredToday, schedule => schedule.CallsDay == today ? schedule.CallsFilteredToday : 0)
                    .SetProperty(schedule => schedule.CallsRepeatedToday, schedule => schedule.CallsDay == today ? schedule.CallsRepeatedToday : 0)
                    .SetProperty(schedule => schedule.LastCallRefusalJson, refusalJson)
                    .SetProperty(schedule => schedule.CallsDay, today),
                    cancellationToken);

            return true;
        }
        catch (PostgresException failure)
        {
            if (failure.SqlState != PostgresErrorCodes.LockNotAvailable)
            {
                throw;
            }

            // PostgreSQL aborted the transaction. The caller disposes it without committing.
            return false;
        }
    }

    public Task PurgeDeliveries(Guid spaceId, Guid scheduleId, DateTimeOffset before, CancellationToken cancellationToken) =>
        db.RoutineDeliveries.Where(delivery => delivery.SpaceId == spaceId && delivery.ScheduleId == scheduleId
            && delivery.ReceivedAt < before).ExecuteDeleteAsync(cancellationToken);

    public Task<bool> HasDelivery(
        Guid spaceId,
        Guid scheduleId,
        string deliveryId,
        string? signedBodyHash,
        CancellationToken cancellationToken) =>
        db.RoutineDeliveries.AnyAsync(
            delivery => delivery.SpaceId == spaceId
                && delivery.ScheduleId == scheduleId
                && (delivery.DeliveryId == deliveryId
                    || (signedBodyHash != null && delivery.SignedBodyHash == signedBodyHash)),
            cancellationToken);

    public void AddDelivery(RoutineDelivery delivery) => db.RoutineDeliveries.Add(delivery);

    public void Add(BotSchedule schedule) => db.BotSchedules.Add(schedule);

    public void Remove(BotSchedule schedule) => db.BotSchedules.Remove(schedule);

    #endregion

    #region Private Methods

    private IQueryable<BotSchedule> SchedulesOfLiveBots() =>
        db.BotSchedules.AsNoTracking()
            .Where(schedule => db.Bots.Any(bot => bot.Id == schedule.BotId && bot.Status != BotStatus.Removed));

    private IQueryable<BotSchedule> OwnedBy(IQueryable<BotSchedule> schedules, Guid ownerUserId) =>
        schedules.Where(schedule => schedule.OwnerUserId == ownerUserId
            && db.Bots.Any(bot => bot.Id == schedule.BotId && bot.Status != BotStatus.Removed));

    #endregion
}
