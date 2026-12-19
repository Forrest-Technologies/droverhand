namespace Drover.Data.Repositories;

/// <summary>
/// A person's Expo installations. Every method except the two that cross people runs inside a tenant scope the
/// service has opened with the person set. The token never leaves this repository except to send a wake-up.
/// </summary>
public sealed class ExpoPushRepository(DroverDbContext db)
{
    #region Registrations

    public async Task Save(ExpoPushRegistration registration, int keep, CancellationToken cancellationToken)
    {
        var lockKey = $"expo-push-registrations:{registration.UserId}";
        await db.Database.ExecuteSqlAsync($"SELECT pg_advisory_xact_lock(hashtextextended({lockKey}, 0))", cancellationToken);

        var sameToken = await db.ExpoPushRegistrations
            .Where(row => row.Token == registration.Token && row.InstallationId != registration.InstallationId)
            .ToListAsync(cancellationToken);
        if (sameToken.Count > 0)
        {
            db.ExpoPushRegistrations.RemoveRange(sameToken);
        }

        var existing = await db.ExpoPushRegistrations.SingleOrDefaultAsync(
            row => row.InstallationId == registration.InstallationId,
            cancellationToken);

        if (existing is null)
        {
            await db.ExpoPushRegistrations
                .OrderByDescending(row => row.UpdatedAt)
                .ThenByDescending(row => row.Id)
                .Skip(keep - 1)
                .ExecuteDeleteAsync(cancellationToken);
            db.ExpoPushRegistrations.Add(registration);
            return;
        }

        existing.Token = registration.Token;
        existing.UpdatedAt = registration.UpdatedAt;
        existing.PendingTicketId = null;
        existing.TicketedAt = null;
    }

    public async Task<IReadOnlyList<ExpoPushRegistration>> List(CancellationToken cancellationToken) =>
        await db.ExpoPushRegistrations.AsNoTracking().OrderBy(row => row.CreatedAt).ToListAsync(cancellationToken);

    public Task<ExpoPushRegistration?> Find(Guid installationId, CancellationToken cancellationToken) =>
        db.ExpoPushRegistrations.AsNoTracking()
            .SingleOrDefaultAsync(row => row.InstallationId == installationId, cancellationToken);

    public Task Remove(Guid installationId, CancellationToken cancellationToken) =>
        db.ExpoPushRegistrations.Where(row => row.InstallationId == installationId).ExecuteDeleteAsync(cancellationToken);

    public Task RemoveIds(IReadOnlyCollection<Guid> ids, CancellationToken cancellationToken) =>
        db.ExpoPushRegistrations.Where(row => ids.Contains(row.Id)).ExecuteDeleteAsync(cancellationToken);

    public async Task RememberTicket(Guid id, string ticketId, DateTimeOffset at, CancellationToken cancellationToken)
    {
        var row = await db.ExpoPushRegistrations.SingleOrDefaultAsync(candidate => candidate.Id == id, cancellationToken);
        if (row is null)
        {
            return;
        }

        row.PendingTicketId = ticketId;
        row.TicketedAt = at;
    }

    public async Task ClearTicket(Guid id, CancellationToken cancellationToken)
    {
        var row = await db.ExpoPushRegistrations.SingleOrDefaultAsync(candidate => candidate.Id == id, cancellationToken);
        if (row is null)
        {
            return;
        }

        row.PendingTicketId = null;
        row.TicketedAt = null;
    }

    #endregion

    #region Across People

    /// <summary>
    /// Drops another person's registration of this token, so one token never wakes two accounts. Returns ids only.
    /// </summary>
    public async Task<IReadOnlyList<Guid>> ReleaseToken(string token, CancellationToken cancellationToken) =>
        await db.Database
            .SqlQuery<Guid>($"SELECT id AS \"Value\" FROM sys.release_expo_push_token({token})")
            .ToListAsync(cancellationToken);

    /// <summary>Tickets whose receipts are due, across people. Ids only; the token is read later in that person's scope.</summary>
    public async Task<IReadOnlyList<DueExpoPushReceipt>> ClaimDueReceipts(
        DateTimeOffset at,
        DateTimeOffset claimUntil,
        int maxRows,
        CancellationToken cancellationToken) =>
        await db.Database
            .SqlQuery<DueExpoPushReceipt>(
                $"SELECT user_id, registration_id, ticket_id FROM sys.claim_due_expo_push_receipts({at}, {claimUntil}, {maxRows})")
            .ToListAsync(cancellationToken);

    #endregion
}


/// <summary>One pending Expo ticket claimed for a receipt check. No token.</summary>
public sealed record DueExpoPushReceipt(Guid UserId, Guid RegistrationId, string TicketId);
