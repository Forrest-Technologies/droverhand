namespace Drover.Data.Repositories;

/// <summary>
/// The space's phone connections, at most one per provider kind. Every method runs inside a tenant scope the service
/// has opened, so the space is the one the scope is for and no other.
/// </summary>
public sealed class PhoneConnectionRepository(DroverDbContext db)
{
    #region Public Methods

    /// <summary>Every phone connection of the space, untracked, oldest first.</summary>
    public Task<List<PhoneConnection>> ListConnections(CancellationToken cancellationToken) =>
        db.PhoneConnections.AsNoTracking()
            .OrderBy(connection => connection.CreatedAt)
            .ThenBy(connection => connection.Kind)
            .ToListAsync(cancellationToken);

    /// <summary>One phone connection of the space by provider kind, untracked, or null when none exists.</summary>
    public Task<PhoneConnection?> FindByKind(string kind, CancellationToken cancellationToken) =>
        db.PhoneConnections.AsNoTracking().SingleOrDefaultAsync(connection => connection.Kind == kind, cancellationToken);

    /// <summary>One phone connection of the space by provider kind, tracked so the caller can change it, or null.</summary>
    public Task<PhoneConnection?> GetByKind(string kind, CancellationToken cancellationToken) =>
        db.PhoneConnections.SingleOrDefaultAsync(connection => connection.Kind == kind, cancellationToken);

    public void Add(PhoneConnection connection) => db.PhoneConnections.Add(connection);

    public void Remove(PhoneConnection connection) => db.PhoneConnections.Remove(connection);

    #endregion
}
