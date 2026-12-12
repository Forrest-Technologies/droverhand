namespace Drover.Data.Repositories;

/// <summary>
/// A person's initiative row that has come due, as <c>sys.claim_due_initiative</c> returns it: ids and whether the
/// brief time was reached, never a setting.
/// </summary>
public sealed record DueInitiative(Guid SpaceId, Guid BotId, Guid AudienceUserId, bool BriefDue);


/// <summary>Per-person initiative settings and game plans, inside the caller's tenant scope.</summary>
public sealed class InitiativeRepository(DroverDbContext db)
{
    #region Private Fields

    private const long PlanLockSeed = 0x44524F56_4552544E;

    #endregion

    #region Public Methods

    public Task<BotInitiative?> FindSettings(Guid botId, Guid audienceUserId, CancellationToken cancellationToken) =>
        db.BotInitiative.SingleOrDefaultAsync(
            setting => setting.BotId == botId && setting.AudienceUserId == audienceUserId,
            cancellationToken);

    public Task<BotPlan?> FindPlan(Guid botId, Guid audienceUserId, CancellationToken cancellationToken) =>
        db.BotPlans.SingleOrDefaultAsync(
            plan => plan.BotId == botId && plan.AudienceUserId == audienceUserId,
            cancellationToken);

    /// <summary>The person's settings, tracked and locked until the transaction ends, so two checks take turns.</summary>
    public async Task<BotInitiative?> LockSettings(Guid botId, Guid audienceUserId, CancellationToken cancellationToken) =>
        (await db.BotInitiative
            .FromSql(
                $"""
                SELECT * FROM bot_initiative
                WHERE bot_id = {botId} AND audience_user_id = {audienceUserId}
                FOR UPDATE
                """)
            .ToListAsync(cancellationToken))
            .SingleOrDefault();

    /// <summary>
    /// When the newest stored message of the person's own conversations with the bot was written, or null when there is
    /// none. A planning pass's own conversation and a delegation's are not the person's conversations, so they never count.
    /// </summary>
    public Task<DateTimeOffset?> FindNewestMessageAt(Guid botId, Guid audienceUserId, CancellationToken cancellationToken) =>
        db.Messages.AsNoTracking()
            .Where(message => message.Position != null && message.DeletedAt == null)
            .Join(
                db.Threads.Where(thread => thread.BotId == botId
                    && thread.AudienceUserId == audienceUserId
                    && thread.Origin != ThreadOrigin.Initiative
                    && thread.Origin != ThreadOrigin.Delegation),
                message => message.ThreadId,
                thread => thread.Id,
                (message, _) => (DateTimeOffset?)message.CreatedAt)
            .MaxAsync(cancellationToken);

    /// <summary>
    /// Whether a planning pass for the person with the bot is queued, running or waiting, so a second does not pile on.
    /// </summary>
    public Task<bool> HasPassUnderway(Guid botId, Guid audienceUserId, CancellationToken cancellationToken) =>
        db.Runs.AsNoTracking().AnyAsync(
            run => run.BotId == botId
                && run.PrincipalUserId == audienceUserId
                && run.Trigger == RunTrigger.Initiative
                && (run.Status == RunStatus.Queued
                    || run.Status == RunStatus.Running
                    || run.Status == RunStatus.Waiting),
            cancellationToken);

    /// <summary>
    /// Claims the rows, in every space, whose check or brief time was due at <paramref name="now"/>, and moves each due
    /// time to <paramref name="claimUntil"/> in the same statement, so no other caller claims them again before then.
    /// This crosses spaces, so it goes through <c>sys.claim_due_initiative</c>, which returns ids only: the caller then
    /// reads each row inside its own space's tenant scope, as its person, where it writes the real next times.
    /// </summary>
    public Task<List<DueInitiative>> ClaimDue(
        DateTimeOffset now,
        DateTimeOffset claimUntil,
        int limit,
        CancellationToken cancellationToken) =>
        db.Database
            .SqlQuery<DueInitiative>(
                $"""
                SELECT space_id, bot_id, audience_user_id, brief_due
                FROM sys.claim_due_initiative({now}, {claimUntil}, {limit})
                """)
            .ToListAsync(cancellationToken);

    public void Add(BotInitiative setting) => db.BotInitiative.Add(setting);

    public void Add(BotPlan plan) => db.BotPlans.Add(plan);

    /// <summary>Serializes updates to one person's settings and plan through the transaction.</summary>
    public Task Lock(Guid botId, Guid audienceUserId, CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"""
            SELECT pg_advisory_xact_lock(
                hashtextextended({botId}::text || {audienceUserId}::text, {PlanLockSeed}))
            """,
            cancellationToken);

    #endregion
}
