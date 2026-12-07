namespace Drover.Data.Repositories;

/// <summary>Stores and reads the look job of a bot. Runs inside the caller's tenant scope.</summary>
public sealed class LookJobRepository(DroverDbContext db)
{
    #region Public Methods

    public Task<LookJob?> FindForBot(Guid botId, CancellationToken cancellationToken) =>
        db.LookJobs.AsNoTracking().SingleOrDefaultAsync(job => job.BotId == botId, cancellationToken);

    /// <summary>The bot's job, tracked and locked, so two requests cannot both replace or finish it.</summary>
    public Task<LookJob?> GetForBotForUpdate(Guid botId, CancellationToken cancellationToken) =>
        db.LookJobs
            .FromSql($"SELECT * FROM look_jobs WHERE bot_id = {botId} FOR UPDATE")
            .SingleOrDefaultAsync(cancellationToken);

    /// <summary>The job by its own id, tracked and locked. Null once it was replaced or discarded.</summary>
    public Task<LookJob?> GetForUpdate(Guid id, CancellationToken cancellationToken) =>
        db.LookJobs
            .FromSql($"SELECT * FROM look_jobs WHERE id = {id} FOR UPDATE")
            .SingleOrDefaultAsync(cancellationToken);

    /// <summary>
    /// Takes the bot's job out and returns it, or null when it has none. The row is gone before the next statement
    /// of the scope, so a new job for the same bot can be added in the same scope.
    /// </summary>
    public async Task<LookJob?> TakeForBot(Guid botId, CancellationToken cancellationToken)
    {
        var taken = await db.LookJobs
            .FromSql($"DELETE FROM look_jobs WHERE bot_id = {botId} RETURNING *")
            .AsNoTracking()
            .ToListAsync(cancellationToken);
        return taken.SingleOrDefault();
    }

    public void Add(LookJob job) => db.LookJobs.Add(job);

    public void Remove(LookJob job) => db.LookJobs.Remove(job);

    #endregion
}
