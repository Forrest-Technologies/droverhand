namespace Drover.Data.Repositories;

/// <summary>
/// Short-lived jobs queued for a person's computer. Every query runs inside the caller's tenant scope, where
/// row-level security limits visibility to one space and one person.
/// </summary>
public sealed class ConnectorJobRepository(DroverDbContext db)
{
    #region Public Methods

    public void Add(ConnectorJob job) => db.ConnectorJobs.Add(job);

    public Task<ConnectorJob?> Find(Guid id, CancellationToken cancellationToken) =>
        db.ConnectorJobs.AsNoTracking().SingleOrDefaultAsync(job => job.Id == id, cancellationToken);

    public Task<int> CountActive(Guid connectorId, CancellationToken cancellationToken) =>
        db.ConnectorJobs.CountAsync(
            job => job.ConnectorId == connectorId
                && (job.Status == ConnectorJobStatus.Queued || job.Status == ConnectorJobStatus.Claimed),
            cancellationToken);

    /// <summary>
    /// Atomically claims the oldest queued job for <paramref name="connectorId"/> in one statement with
    /// <c>FOR UPDATE SKIP LOCKED</c>, setting <paramref name="claimId"/> and <paramref name="leaseExpiresAt"/>.
    /// </summary>
    public async Task<ConnectorJob?> ClaimNext(
        Guid connectorId,
        Guid claimId,
        DateTimeOffset leaseExpiresAt,
        CancellationToken cancellationToken)
    {
        var claimed = await db.ConnectorJobs
            .FromSql(
                $"""
                UPDATE connector_jobs
                SET status = 'claimed', claim_id = {claimId}, lease_expires_at = {leaseExpiresAt}
                WHERE id = (
                  SELECT id FROM connector_jobs
                  WHERE connector_id = {connectorId} AND status = 'queued'
                  ORDER BY id
                  LIMIT 1
                  FOR UPDATE SKIP LOCKED)
                RETURNING *
                """)
            .AsNoTracking()
            .ToListAsync(cancellationToken);
        return claimed.SingleOrDefault();
    }

    public async Task<bool> TryRenewLease(
        Guid id,
        Guid connectorId,
        Guid claimId,
        DateTimeOffset now,
        DateTimeOffset leaseExpiresAt,
        CancellationToken cancellationToken) =>
        await db.ConnectorJobs
            .Where(job => job.Id == id
                && job.ConnectorId == connectorId
                && job.ClaimId == claimId
                && job.Status == ConnectorJobStatus.Claimed
                && job.LeaseExpiresAt > now)
            .ExecuteUpdateAsync(
                setters => setters.SetProperty(job => job.LeaseExpiresAt, leaseExpiresAt),
                cancellationToken) == 1;

    public async Task<bool> TryComplete(
        Guid id,
        Guid connectorId,
        Guid claimId,
        DateTimeOffset now,
        JsonElement result,
        CancellationToken cancellationToken) =>
        await db.ConnectorJobs
            .Where(job => job.Id == id
                && job.ConnectorId == connectorId
                && job.ClaimId == claimId
                && job.Status == ConnectorJobStatus.Claimed
                && job.LeaseExpiresAt > now)
            .ExecuteUpdateAsync(
                setters => setters
                    .SetProperty(job => job.Status, ConnectorJobStatus.Done)
                    .SetProperty(job => job.Result, (JsonElement?)result),
                cancellationToken) == 1;

    public Task<int> Delete(Guid id, CancellationToken cancellationToken) =>
        db.ConnectorJobs.Where(job => job.Id == id).ExecuteDeleteAsync(cancellationToken);

    #endregion
}
