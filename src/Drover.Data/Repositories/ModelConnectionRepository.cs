namespace Drover.Data.Repositories;

/// <summary>
/// Model connections and their catalog. Every method runs inside a tenant scope the service has opened. Reads that
/// are used after the scope closes are untracked, so a later scope reloads the row instead of reusing a stale one.
/// </summary>
public sealed class ModelConnectionRepository(DroverDbContext db)
{
    #region Private Fields

    // Mixed into the advisory lock key so it cannot collide with another lock taken on the same space.
    private const long KindLockSeed = 0x44524F56_4552000D;

    #endregion

    #region Public Methods

    /// <summary>
    /// Makes the rest of the transaction the only one that adds the space's connection of a kind there is one of per
    /// space, such as a sign-in kind. Two sign-ins that both find none would otherwise each add one. Held until the
    /// transaction ends.
    /// </summary>
    public Task LockKind(string kind, CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"SELECT pg_advisory_xact_lock(hashtextextended(sys.current_space()::text || {kind}, {KindLockSeed}))",
            cancellationToken);

    /// <summary>The space's oldest connection of a kind, untracked, or null when it has none.</summary>
    public Task<ModelConnection?> FindConnectionOfKind(string kind, CancellationToken cancellationToken) =>
        db.ModelConnections.AsNoTracking()
            .Where(connection => connection.Kind == kind)
            .OrderBy(connection => connection.Id)
            .FirstOrDefaultAsync(cancellationToken);

    public async Task<ModelConnection?> LockConnection(Guid id, CancellationToken cancellationToken) =>
        (await db.ModelConnections.FromSql($"SELECT * FROM model_connections WHERE id = {id} FOR UPDATE")
            .ToListAsync(cancellationToken)).SingleOrDefault();

    public Task<int> CountBots(Guid id, CancellationToken cancellationToken) =>
        db.Bots.FromSql($"""
            SELECT * FROM bots WHERE model_connection_id = {id}
                OR sandbox_settings -> 'screen_reader' ->> 'model_connection_id' = {id.ToString()}
                OR voice -> 'speak' ->> 'connection_id' = {id.ToString()}
                OR voice -> 'live' ->> 'connection_id' = {id.ToString()}
            """).CountAsync(cancellationToken);

    public async Task<bool> IsDefault(Guid spaceId, Guid id, CancellationToken cancellationToken)
    {
        var settings = await db.Spaces.Where(space => space.Id == spaceId).Select(space => space.Settings)
            .SingleAsync(cancellationToken);
        var defaults = settings.BotDefaults;
        return defaults.ModelConnectionId == id || defaults.Voice?.Speak?.ConnectionId == id
            || defaults.Voice?.Live?.ConnectionId == id || settings.Voice?.Listen?.ConnectionId == id
            || settings.Voice?.Speak?.ConnectionId == id || settings.Voice?.Live?.ConnectionId == id
            || settings.Voice?.Cellular?.ConnectionId == id;
    }

    public async Task Remove(ModelConnection connection, CancellationToken cancellationToken)
    {
        var id = connection.Id;
        await db.ModelCatalog.Where(entry => entry.ModelConnectionId == id).ExecuteDeleteAsync(cancellationToken);
        await db.UsageRecords.Where(record => record.ModelConnectionId == id)
            .ExecuteUpdateAsync(set => set.SetProperty(record => record.ModelConnectionId, (Guid?)null), cancellationToken);
        await db.Threads.Where(thread => thread.ModelConnectionId == id)
            .ExecuteUpdateAsync(set => set.SetProperty(thread => thread.ModelConnectionId, (Guid?)null)
                .SetProperty(thread => thread.Model, (string?)null), cancellationToken);
        db.ModelConnections.Remove(connection);
    }

    // Other people's credentials are invisible under row security. The foreign key still protects them.
    public static bool HasOtherSignIns(Exception failure) =>
        failure is DbUpdateException
        {
            InnerException: PostgresException
            {
                SqlState: PostgresErrorCodes.ForeignKeyViolation,
                ConstraintName: "fk_model_connection_credentials_model_connections_space_id_mod",
            },
        };

    public void Add(ModelConnection connection) => db.ModelConnections.Add(connection);

    public void Add(ModelCatalogEntry entry) => db.ModelCatalog.Add(entry);

    /// <summary>The tracked row, for a change the caller commits. Null when it does not exist in this space.</summary>
    public Task<ModelConnection?> GetConnection(Guid id, CancellationToken cancellationToken) =>
        db.ModelConnections.SingleOrDefaultAsync(connection => connection.Id == id, cancellationToken);

    public Task<ModelConnection?> FindConnection(Guid id, CancellationToken cancellationToken) =>
        db.ModelConnections.AsNoTracking().SingleOrDefaultAsync(connection => connection.Id == id, cancellationToken);

    public Task<List<ModelConnection>> ListConnections(CancellationToken cancellationToken) =>
        db.ModelConnections.AsNoTracking().OrderBy(connection => connection.Name).ThenBy(connection => connection.Id)
            .ToListAsync(cancellationToken);

    public Task<List<ModelCatalogEntry>> ListCatalog(Guid connectionId, CancellationToken cancellationToken) =>
        db.ModelCatalog.AsNoTracking()
            .Where(entry => entry.ModelConnectionId == connectionId)
            .OrderBy(entry => entry.DisplayName).ThenBy(entry => entry.Model)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// Adds an available row for a model the catalog does not have, and does nothing when a row is already there, so two
    /// requests that add the same model both go on to update it instead of one of them failing on the key.
    /// </summary>
    public Task<int> AddCatalogEntryIfMissing(Guid connectionId, string model, DateTimeOffset seenAt, CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"""
            INSERT INTO model_catalog (space_id, model_connection_id, model, display_name, state, last_seen_at)
            VALUES (sys.current_space(), {connectionId}, {model}, {model}, 'available', {seenAt})
            ON CONFLICT DO NOTHING
            """,
            cancellationToken);

    public Task<int> CountCatalog(Guid connectionId, CancellationToken cancellationToken) =>
        db.ModelCatalog.CountAsync(entry => entry.ModelConnectionId == connectionId, cancellationToken);

    /// <summary>Every catalog row of the space that is offered now, across its connections.</summary>
    public Task<List<ModelCatalogEntry>> ListAvailableCatalog(CancellationToken cancellationToken) =>
        db.ModelCatalog.AsNoTracking()
            .Where(entry => entry.State == AvailabilityState.Available)
            .OrderBy(entry => entry.Model)
            .ToListAsync(cancellationToken);

    public Task<ModelCatalogEntry?> FindCatalogEntry(Guid connectionId, string model, CancellationToken cancellationToken) =>
        db.ModelCatalog.AsNoTracking()
            .SingleOrDefaultAsync(entry => entry.ModelConnectionId == connectionId && entry.Model == model, cancellationToken);

    /// <summary>
    /// The tracked catalog row of one model, locked until the transaction ends. A change to its capabilities writes the
    /// whole value, so two changes that overlap would overwrite each other: the second waits for the first and reads
    /// what it left.
    /// </summary>
    public async Task<ModelCatalogEntry?> GetCatalogEntryForUpdate(Guid connectionId, string model, CancellationToken cancellationToken) =>
        (await db.ModelCatalog
            .FromSql($"SELECT * FROM model_catalog WHERE model_connection_id = {connectionId} AND model = {model} FOR UPDATE")
            .ToListAsync(cancellationToken)).SingleOrDefault();

    /// <summary>
    /// The tracked catalog rows of one connection, for the upsert, locked until the transaction ends for the same
    /// reason as <see cref="GetCatalogEntryForUpdate"/>: a refresh that read a row before an admin's change to it and
    /// wrote after would put the old value back.
    /// </summary>
    public Task<List<ModelCatalogEntry>> GetCatalogForUpdate(Guid connectionId, CancellationToken cancellationToken) =>
        db.ModelCatalog
            .FromSql($"SELECT * FROM model_catalog WHERE model_connection_id = {connectionId} FOR UPDATE")
            .ToListAsync(cancellationToken);

    /// <summary>
    /// True when a save failed because another request stored the same model first. The transaction is lost, so the
    /// caller starts a new scope, reads again, and updates the row instead of adding it.
    /// </summary>
    public static bool IsAlreadyStored(Exception failure) =>
        failure is DbUpdateException { InnerException: PostgresException { SqlState: PostgresErrorCodes.UniqueViolation } };

    #endregion
}
