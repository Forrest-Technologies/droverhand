namespace Drover.Data.Repositories;

/// <summary>A schedule that has come due, as <c>sys.claim_due_schedules</c> returns it: ids only.</summary>
public sealed record DueSchedule(Guid SpaceId, Guid ScheduleId, Guid OwnerUserId);

/// <summary>A call routine found by its address, as <c>sys.find_call_routine</c> returns it: ids only.</summary>
public sealed record CalledRoutine(Guid SpaceId, Guid ScheduleId, Guid OwnerUserId);

/// <summary>An email routine found by the hash of its address, as <c>sys.find_email_routine</c> returns it: ids only.</summary>
public sealed record EmailRoutine(Guid SpaceId, Guid ScheduleId, Guid OwnerUserId);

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
        db.Database.SqlQuery<DateTimeOffset>($"SELECT clock_timestamp() AS \"Value\"").SingleAsync(cancellationToken);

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

    /// <summary>
    /// The enabled email routine whose address hashes to <paramref name="addressHash"/>, in whatever space it is, or
    /// null. An email carries no space, so this crosses spaces through <c>sys.find_email_routine</c>, which takes the
    /// hash and returns ids only. The plain address never reaches SQL or a log.
    /// </summary>
    public async Task<EmailRoutine?> FindEmailRoutine(string addressHash, CancellationToken cancellationToken) =>
        (await db.Database
            .SqlQuery<EmailRoutine>(
                $"""
                SELECT space_id, schedule_id, owner_user_id
                FROM sys.find_email_routine({addressHash})
                """)
            .ToListAsync(cancellationToken))
        .SingleOrDefault();

    public Task<BotSchedule?> FindEnabledCall(Guid id, CancellationToken cancellationToken) =>
        db.BotSchedules.AsNoTracking()
            .SingleOrDefaultAsync(schedule => schedule.Id == id && schedule.Trigger == ScheduleTrigger.Call && schedule.Enabled,
                cancellationToken);

    /// <summary>The routine whose deliveries a space's admins may read: one started by a call or an email.</summary>
    public Task<BotSchedule?> FindDeliverySchedule(Guid botId, Guid scheduleId, CancellationToken cancellationToken) =>
        SchedulesOfLiveBots().SingleOrDefaultAsync(schedule => schedule.BotId == botId && schedule.Id == scheduleId
            && (schedule.Trigger == ScheduleTrigger.Call || schedule.Trigger == ScheduleTrigger.Email), cancellationToken);

    public async Task<List<RoutineDelivery>> ListDeliveries(
        Guid scheduleId, DateTimeOffset? before, Guid? beforeId, int count, DateTimeOffset notBefore,
        CancellationToken cancellationToken)
    {
        var deliveries = db.RoutineDeliveries.AsNoTracking().Where(delivery => delivery.ScheduleId == scheduleId
            && delivery.ReceivedAt >= notBefore);
        if (before is { } at && beforeId is { } id)
        {
            deliveries = deliveries.Where(delivery => delivery.ReceivedAt < at
                || (delivery.ReceivedAt == at && delivery.Id.CompareTo(id) < 0));
        }

        return await deliveries.OrderByDescending(delivery => delivery.ReceivedAt)
            .ThenByDescending(delivery => delivery.Id).Take(count).ToListAsync(cancellationToken);
    }

    public Task PurgeDeliveries(Guid spaceId, Guid scheduleId, DateTimeOffset before, CancellationToken cancellationToken) =>
        db.RoutineDeliveries.Where(delivery => delivery.SpaceId == spaceId && delivery.ScheduleId == scheduleId
            && delivery.ReceivedAt < before).ExecuteDeleteAsync(cancellationToken);

    /// <summary>The replay key for this delivery, tracked so a repeat can update it. Log rows are not keys.</summary>
    public async Task<RoutineDelivery?> FindKeyDelivery(
        Guid spaceId, Guid scheduleId, string deliveryId, string? signedBodyHash, CancellationToken cancellationToken)
    {
        if (signedBodyHash is not null)
        {
            var byHash = await RoutineDeliveryKeys.BySignedBody(db.RoutineDeliveries, spaceId, scheduleId, signedBodyHash)
                .SingleOrDefaultAsync(cancellationToken);
            if (byHash is not null)
            {
                return byHash;
            }
        }

        return await RoutineDeliveryKeys.ByDeliveryId(db.RoutineDeliveries, spaceId, scheduleId, deliveryId)
            .SingleOrDefaultAsync(cancellationToken);
    }

    public void AddDelivery(RoutineDelivery delivery) => db.RoutineDeliveries.Add(delivery);

    /// <summary>
    /// When the log is already full, drops the oldest log rows so one more fits. Does nothing while there is room,
    /// and never deletes a replay key. The new row is saved with the caller's commit.
    /// </summary>
    public async Task TrimLogDeliveries(Guid spaceId, Guid scheduleId, CancellationToken cancellationToken)
    {
        var logs = db.RoutineDeliveries.Where(row => row.SpaceId == spaceId && row.ScheduleId == scheduleId
            && (row.Outcome == RoutineDeliveryOutcome.Refused
                || row.Outcome == RoutineDeliveryOutcome.Capped
                || row.Outcome == RoutineDeliveryOutcome.RateLimited
                || row.Outcome == RoutineDeliveryOutcome.Dropped));
        var count = await logs.CountAsync(cancellationToken);
        var overflow = count - (RoutineDelivery.MaxLogRows - 1);
        if (overflow <= 0)
        {
            return;
        }

        var oldest = logs.OrderBy(row => row.ReceivedAt).ThenBy(row => row.Id).Take(overflow).Select(row => row.Id);
        await db.RoutineDeliveries.Where(row => oldest.Contains(row.Id)).ExecuteDeleteAsync(cancellationToken);
    }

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
