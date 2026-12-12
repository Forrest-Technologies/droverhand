namespace Drover.Data.Repositories;

/// <summary>A live, unused pairing code resolved through <c>sys.connector_for_pairing_code</c>: ids only.</summary>
public sealed record ConnectorPairingTarget(Guid SpaceId, Guid UserId, Guid ConnectorId);


/// <summary>A paired computer and whether its bot selection allows the calling bot.</summary>
public sealed record ConnectorAccess(Connector Computer, bool Allowed);


/// <summary>A bot chosen to use one of the person's computers, with the name it has now.</summary>
public sealed record ConnectorBotChoice(Guid Id, string Name);


/// <summary>
/// Connectors and their per-conversation approvals inside the caller's tenant scope. Row-level security limits every
/// query to the caller's own space and person. Only <see cref="FindForPairingCode"/> crosses spaces, through
/// <c>sys.connector_for_pairing_code</c>, returning ids only.
/// </summary>
public sealed class ConnectorRepository(DroverDbContext db)
{
    #region Constants

    /// <summary>The partial unique index preventing duplicate paired names for one person in one space, ignoring case.</summary>
    public const string UniquePairedNameIndex = "ux_connectors_space_id_audience_user_id_lower_name";

    private const long OwnerLockSeed = 0x434F4E4E;

    #endregion

    #region Connectors

    public void Add(Connector connector) => db.Connectors.Add(connector);

    public void Remove(Connector connector) => db.Connectors.Remove(connector);

    /// <summary>Serializes pairing changes for one person in one space until the current transaction ends.</summary>
    public Task LockForOwner(Guid spaceId, Guid userId, CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"SELECT pg_advisory_xact_lock(hashtextextended({$"{spaceId:N}:{userId:N}"}, {OwnerLockSeed}))",
            cancellationToken);

    public Task<Connector?> Find(Guid id, CancellationToken cancellationToken) =>
        db.Connectors.AsNoTracking().SingleOrDefaultAsync(connector => connector.Id == id, cancellationToken);

    public Task<Connector?> Get(Guid id, CancellationToken cancellationToken) =>
        db.Connectors.SingleOrDefaultAsync(connector => connector.Id == id, cancellationToken);

    public Task<List<Connector>> ListPaired(CancellationToken cancellationToken) =>
        db.Connectors.AsNoTracking()
            .Where(connector => connector.PairedAt != null)
            .OrderBy(connector => connector.Name)
            .ThenBy(connector => connector.Id)
            .ToListAsync(cancellationToken);

    public Task<int> CountPaired(CancellationToken cancellationToken) =>
        db.Connectors.CountAsync(connector => connector.PairedAt != null, cancellationToken);

    public Task<Connector?> FindPairedByName(string name, CancellationToken cancellationToken) =>
        db.Connectors
            .FromSql($"SELECT * FROM connectors WHERE paired_at IS NOT NULL AND lower(name) = lower({name})")
            .AsNoTracking()
            .SingleOrDefaultAsync(cancellationToken);

    public Task<int> DeleteUnpaired(CancellationToken cancellationToken) =>
        db.Connectors.Where(connector => connector.PairedAt == null).ExecuteDeleteAsync(cancellationToken);

    public Task<int> Delete(Guid id, CancellationToken cancellationToken) =>
        db.Connectors.Where(connector => connector.Id == id).ExecuteDeleteAsync(cancellationToken);

    public Task<int> TryTouchLastSeen(
        Guid id,
        DateTimeOffset seenAt,
        DateTimeOffset minIntervalBefore,
        CancellationToken cancellationToken) =>
        db.Connectors
            .Where(connector => connector.Id == id
                && (connector.Platform != Connector.BrowserPlatform || connector.LastSeenAt != null)
                && (connector.LastSeenAt == null || connector.LastSeenAt < minIntervalBefore))
            .ExecuteUpdateAsync(
                setters => setters.SetProperty(connector => connector.LastSeenAt, seenAt),
                cancellationToken);

    #endregion

    #region Chosen Bots

    /// <summary>The bots chosen for each of the person's computers, removed bots left out, by computer.</summary>
    public async Task<Dictionary<Guid, List<ConnectorBotChoice>>> ListChosenBots(CancellationToken cancellationToken) =>
        (await db.ConnectorBots.AsNoTracking()
            .Join(
                db.Bots.Where(bot => bot.Status != BotStatus.Removed),
                chosen => chosen.BotId,
                bot => bot.Id,
                (chosen, bot) => new { chosen.ConnectorId, bot.Id, bot.Name })
            .OrderBy(row => row.Name)
            .ThenBy(row => row.Id)
            .ToListAsync(cancellationToken))
        .GroupBy(row => row.ConnectorId)
        .ToDictionary(group => group.Key, group => group.Select(row => new ConnectorBotChoice(row.Id, row.Name)).ToList());

    /// <summary>Read the computers and their current choices together, in the same order as ListPaired.</summary>
    public Task<List<ConnectorAccess>> ListAccess(Guid botId, CancellationToken cancellationToken) =>
        db.Connectors.AsNoTracking()
            .Where(computer => computer.PairedAt != null)
            .OrderBy(computer => computer.Name)
            .ThenBy(computer => computer.Id)
            .Select(computer => new ConnectorAccess(
                computer,
                !computer.OnlyChosenBots || db.ConnectorBots.Any(
                    choice => choice.ConnectorId == computer.Id && choice.BotId == botId)))
            .ToListAsync(cancellationToken);

    /// <summary>Replaces the bots chosen for the computer with <paramref name="botIds"/>, in the caller's transaction.</summary>
    public async Task ReplaceChosenBots(Connector connector, IReadOnlyCollection<Guid> botIds, CancellationToken cancellationToken)
    {
        await db.ConnectorBots.Where(chosen => chosen.ConnectorId == connector.Id).ExecuteDeleteAsync(cancellationToken);
        db.ConnectorBots.AddRange(botIds.Select(botId => new ConnectorBot
        {
            SpaceId = connector.SpaceId,
            AudienceUserId = connector.AudienceUserId,
            ConnectorId = connector.Id,
            BotId = botId,
        }));
    }

    #endregion

    #region Pairing

    /// <summary>
    /// Resolves the SHA-256 hash of a live, unused pairing code across spaces through
    /// <c>sys.connector_for_pairing_code</c>. Returns ids only, or null when no live code matches.
    /// </summary>
    public async Task<ConnectorPairingTarget?> FindForPairingCode(string codeHash, CancellationToken cancellationToken) =>
        (await db.Database
            .SqlQuery<ConnectorPairingTarget>(
                $"""
                SELECT space_id, user_id, connector_id
                FROM sys.connector_for_pairing_code({codeHash})
                """)
            .ToListAsync(cancellationToken))
        .SingleOrDefault();

    /// <summary>
    /// Atomically consumes a live pairing code in one statement inside the connector's own tenant scope. Returns true
    /// only for the single caller that won the race.
    /// </summary>
    public async Task<bool> TryConsumePairing(
        Guid id,
        string codeHash,
        string name,
        string platform,
        string? version,
        Guid credentialStamp,
        DateTimeOffset pairedAt,
        CancellationToken cancellationToken) =>
        await db.Connectors
            .Where(connector => connector.Id == id
                && connector.PairingCodeHash == codeHash
                && connector.PairedAt == null
                && connector.PairingExpiresAt > pairedAt)
            .ExecuteUpdateAsync(
                setters => setters
                    .SetProperty(connector => connector.PairingCodeHash, (string?)null)
                    .SetProperty(connector => connector.PairedAt, pairedAt)
                    .SetProperty(connector => connector.Name, name)
                    .SetProperty(connector => connector.Platform, platform)
                    .SetProperty(connector => connector.Version, version)
                    .SetProperty(connector => connector.CredentialStamp, credentialStamp)
                    .SetProperty(
                        connector => connector.LastSeenAt,
                        platform == Connector.BrowserPlatform ? null : (DateTimeOffset?)pairedAt),
                cancellationToken) == 1;

    #endregion

    #region Approvals

    public void AddApproval(ConnectorThreadApproval approval) => db.ConnectorThreadApprovals.Add(approval);

    public Task<ConnectorThreadApproval?> FindApproval(
        Guid connectorId,
        Guid threadId,
        Guid botId,
        ConnectorApprovalScope scope,
        CancellationToken cancellationToken) =>
        db.ConnectorThreadApprovals.AsNoTracking()
            .SingleOrDefaultAsync(
                approval => approval.ConnectorId == connectorId
                    && approval.ThreadId == threadId
                    && approval.BotId == botId
                    && approval.Scope == scope,
                cancellationToken);

    public Task<ConnectorThreadApproval?> GetApproval(
        Guid connectorId,
        Guid threadId,
        Guid botId,
        ConnectorApprovalScope scope,
        CancellationToken cancellationToken) =>
        db.ConnectorThreadApprovals
            .SingleOrDefaultAsync(
                approval => approval.ConnectorId == connectorId
                    && approval.ThreadId == threadId
                    && approval.BotId == botId
                    && approval.Scope == scope,
                cancellationToken);

    /// <summary>
    /// True when the person approved the bot for this computer's folders in any conversation. An approval of the
    /// screen does not count: it never covers the folders.
    /// </summary>
    public Task<bool> HasFolderApprovalForBot(Guid connectorId, Guid botId, CancellationToken cancellationToken) =>
        db.ConnectorThreadApprovals.AnyAsync(
            approval => approval.ConnectorId == connectorId
                && approval.BotId == botId
                && approval.Scope == ConnectorApprovalScope.Folder,
            cancellationToken);

    /// <summary>Removes every approval of this computer's screen, in the caller's transaction. Folder approvals stay.</summary>
    public Task<int> RemoveScreenApprovals(Guid connectorId, CancellationToken cancellationToken) =>
        db.ConnectorThreadApprovals
            .Where(approval => approval.ConnectorId == connectorId && approval.Scope == ConnectorApprovalScope.Screen)
            .ExecuteDeleteAsync(cancellationToken);

    public Task<List<ConnectorThreadApproval>> ListApprovals(Guid connectorId, CancellationToken cancellationToken) =>
        db.ConnectorThreadApprovals.AsNoTracking()
            .Where(approval => approval.ConnectorId == connectorId)
            .OrderBy(approval => approval.ApprovedAt)
            .ToListAsync(cancellationToken);

    #endregion
}
