namespace Drover.Engine.Connectors;

/// <summary>
/// Pairing, listing, removing, validating, and updating a person's own computers in a space. Every row belongs to one
/// person in one space under PostgreSQL row-level security. Only <see cref="Pair"/> crosses spaces, via
/// <c>sys.connector_for_pairing_code</c>, returning ids only before consuming the code inside the connector's own
/// tenant scope.
/// </summary>
public sealed class ConnectorService(
    ConnectorRepository connectors,
    ConnectorJobRepository jobs,
    BotRepository bots,
    AccountRepository accounts,
    AuditLog audit,
    ConnectorHub hub,
    TenantScope scope,
    TenantContext tenant,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time)
{
    #region Constants

    public const int MaxPairedPerSpace = 10;

    public const int MaxFolders = 16;

    public const int MaxAgents = 16;

    public const int MaxNameLength = 64;

    public const int MaxPlatformLength = 64;

    public const int MaxVersionLength = 64;

    public const int MaxFolderPathLength = 1024;

    public const int MaxScreenSide = 16384;

    public const string TurnedOff =
        "Local connectors are turned off on this server (deployment rule AllowLocalConnectors).";

    public const string LimitReached =
        "You can pair at most 10 computers in a space. Remove one first.";

    public const string UnknownBotSentence = "One of those bots is not in this space. Load the list again and choose.";

    private const string Alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

    #endregion

    #region Properties

    public static TimeSpan PairingCodeLifetime { get; } = TimeSpan.FromMinutes(10);

    public static TimeSpan LastSeenWriteInterval { get; } = TimeSpan.FromSeconds(20);

    public static TimeSpan ConnectedWindow { get; } = TimeSpan.FromSeconds(60);

    #endregion

    #region Public Methods

    /// <summary>Lists the caller's own paired computers in the current tenant scope.</summary>
    public async Task<List<ConnectorSummary>> ListPaired(CancellationToken cancellationToken)
    {
        var now = time.GetUtcNow();
        var paired = await connectors.ListPaired(cancellationToken);
        var chosen = await connectors.ListChosenBots(cancellationToken);
        return [.. paired.Select(connector => ToSummary(connector, chosen.GetValueOrDefault(connector.Id) ?? [], now))];
    }

    /// <summary>
    /// Sets which bots may use one of the caller's own computers, in the request's tenant scope. The chosen bots are
    /// kept while <see cref="ConnectorBotsRequest.OnlyChosenBots"/> is off, so turning it on again restores them.
    /// Not found when the computer is not the caller's; refused when a bot is not one of the space's.
    /// </summary>
    public async Task<SetConnectorBotsResult> SetBots(
        Guid connectorId,
        Guid actorUserId,
        ConnectorBotsRequest request,
        CancellationToken cancellationToken)
    {
        var connector = await connectors.Get(connectorId, cancellationToken);

        if (connector is not { PairedAt: not null })
        {
            return SetConnectorBotsResult.NotFound();
        }

        HashSet<Guid> wanted = [.. request.BotIds ?? []];
        var known = await bots.ListBots(cancellationToken);

        if (!wanted.IsSubsetOf(known.Select(bot => bot.Id)))
        {
            return SetConnectorBotsResult.Refused(UnknownBotSentence);
        }

        var before = (await connectors.ListChosenBots(cancellationToken)).GetValueOrDefault(connector.Id) ?? [];
        await connectors.ReplaceChosenBots(connector, wanted, cancellationToken);
        audit.Record(
            actorUserId,
            "connector.bots_changed",
            AuditTargets.Connector,
            connector.Id,
            before: AuditLog.Snapshot(new { connector.OnlyChosenBots, BotIds = before.Select(bot => bot.Id).Order().ToList() }),
            after: AuditLog.Snapshot(new { request.OnlyChosenBots, BotIds = wanted.Order().ToList() }));
        connector.OnlyChosenBots = request.OnlyChosenBots;

        var names = known
            .Where(bot => wanted.Contains(bot.Id))
            .Select(bot => new ConnectorBotChoice(bot.Id, bot.Name))
            .ToList();
        return SetConnectorBotsResult.Set(ToSummary(connector, names, time.GetUtcNow()));
    }

    /// <summary>
    /// Removes the caller's own unpaired rows in this space and creates a new 12-character pairing code, valid for ten
    /// minutes and stored only as a SHA-256 hash. Runs inside the request's tenant scope.
    /// </summary>
    public async Task<CreatePairingResult> CreatePairingCode(
        Guid spaceId,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowLocalConnectors)
        {
            return CreatePairingResult.Refused(TurnedOff);
        }

        await connectors.LockForOwner(spaceId, userId, cancellationToken);
        await connectors.DeleteUnpaired(cancellationToken);

        if (await connectors.CountPaired(cancellationToken) >= MaxPairedPerSpace)
        {
            return CreatePairingResult.Refused(LimitReached);
        }

        var raw = RandomNumberGenerator.GetString(Alphabet, 12);
        var display = $"{raw[..4]}-{raw[4..8]}-{raw[8..]}";
        var now = time.GetUtcNow();
        var expiresAt = now + PairingCodeLifetime;

        var connector = new Connector
        {
            AudienceUserId = userId,
            PairingCodeHash = HashCode(raw),
            PairingExpiresAt = expiresAt,
            CreatedAt = now,
        };
        connectors.Add(connector);
        return CreatePairingResult.Created(new ConnectorPairingResponse(connector.Id, display, expiresAt));
    }

    /// <summary>
    /// Exchanges a one-time pairing code for a paired connector identity. Opens its own short scopes: first with no
    /// tenant set to resolve the code hash through <c>sys.connector_for_pairing_code</c>, then inside the connector's
    /// own space and user scope to consume it atomically and audit the pairing.
    /// </summary>
    public async Task<PairConnectorResult> Pair(PairConnectorRequest request, CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowLocalConnectors)
        {
            return PairConnectorResult.Refused(TurnedOff);
        }

        if (string.IsNullOrWhiteSpace(request.Code))
        {
            return PairConnectorResult.Unauthorized();
        }

        if (ValidatePairInput(request) is { } problem)
        {
            return PairConnectorResult.Invalid(problem);
        }

        var hash = HashCode(NormalizeCode(request.Code));
        ConnectorPairingTarget? target;

        await using (var lookup = await scope.Begin(cancellationToken))
        {
            target = await connectors.FindForPairingCode(hash, cancellationToken);
            await lookup.Commit(cancellationToken);
        }

        if (target is null)
        {
            return PairConnectorResult.Unauthorized();
        }

        var requestedName = request.Name.Trim();
        var platform = request.Platform.Trim();
        var version = string.IsNullOrWhiteSpace(request.Version) ? null : request.Version.Trim();

        tenant.Set(target.SpaceId, target.UserId);
        await using var work = await scope.Begin(cancellationToken);
        await connectors.LockForOwner(target.SpaceId, target.UserId, cancellationToken);

        if (await accounts.FindRole(target.SpaceId, target.UserId, cancellationToken) is null)
        {
            return PairConnectorResult.Unauthorized();
        }

        if (await connectors.CountPaired(cancellationToken) >= MaxPairedPerSpace)
        {
            return PairConnectorResult.Refused(LimitReached);
        }

        var existing = await connectors.ListPaired(cancellationToken);
        var assignedName = PickUniqueName(existing.Select(item => item.Name), requestedName);
        var credentialStamp = Guid.CreateVersion7();
        var now = time.GetUtcNow();

        var consumed = await connectors.TryConsumePairing(
            target.ConnectorId,
            hash,
            assignedName,
            platform,
            version,
            credentialStamp,
            now,
            cancellationToken);

        if (!consumed)
        {
            return PairConnectorResult.Unauthorized();
        }

        var accountName = await accounts.FindDisplayName(target.UserId, cancellationToken) ?? string.Empty;
        var spaceName = (await accounts.GetSpace(target.SpaceId, cancellationToken))?.Name ?? string.Empty;

        audit.Record(
            target.UserId,
            "connector.paired",
            AuditTargets.Connector,
            target.ConnectorId,
            before: null,
            after: AuditLog.Snapshot(new { Name = assignedName, Platform = platform, Version = version }));

        await work.Commit(cancellationToken);
        return PairConnectorResult.Paired(new PairedConnector(
            target.SpaceId,
            target.UserId,
            target.ConnectorId,
            credentialStamp,
            assignedName,
            accountName,
            spaceName));
    }

    /// <summary>
    /// Whether the connector row still exists, is paired, and carries <paramref name="credentialStamp"/>. Runs in its
    /// own short tenant scope for credential validation.
    /// </summary>
    public async Task<bool> IsCredentialCurrent(
        Guid spaceId,
        Guid userId,
        Guid connectorId,
        Guid credentialStamp,
        CancellationToken cancellationToken)
    {
        tenant.Set(spaceId, userId);
        await using var work = await scope.Begin(cancellationToken);
        var connector = await connectors.Find(connectorId, cancellationToken);
        await work.Commit(cancellationToken);
        return connector is { PairedAt: not null } && connector.CredentialStamp == credentialStamp;
    }

    /// <summary>
    /// Stores the folders, agents, version, per-computer switches, and screen reported by the connector itself. A
    /// state with no screen clears the one stored, and with it every approval of that screen. Writes
    /// <c>last_seen_at</c> at most once per <see cref="LastSeenWriteInterval"/>. Runs inside the connector's tenant scope.
    /// </summary>
    public async Task<UpdateConnectorStateResult> UpdateState(
        Guid connectorId,
        Guid credentialStamp,
        ConnectorStateRequest request,
        CancellationToken cancellationToken)
    {
        if (ValidateState(request, out var folders, out var agents, out var version, out var screen) is { } problem)
        {
            return UpdateConnectorStateResult.Invalid(problem);
        }

        var connector = await connectors.Get(connectorId, cancellationToken);

        if (connector is null || connector.PairedAt is null || connector.CredentialStamp != credentialStamp)
        {
            return UpdateConnectorStateResult.Unauthorized();
        }

        var browser = connector.Platform == Connector.BrowserPlatform;
        if (browser && (folders.Count > 0 || agents.Count > 0 || screen is not null
            || request.AllowRoutines || request.AllowShared) || !browser && request.BrowserEnabled)
        {
            return UpdateConnectorStateResult.Invalid("A paired browser can only offer its browser tabs.");
        }

        // A computer that stops offering its screen takes back every approval of it, so turning it on again asks
        // again in each conversation. Its folder approvals stay.
        if (connector.Screen is not null && screen is null)
        {
            await connectors.RemoveScreenApprovals(connector.Id, cancellationToken);
        }

        connector.Folders = folders;
        connector.Agents = agents;
        connector.Version = version;
        connector.Screen = screen;
        connector.AllowRoutines = request.AllowRoutines;
        connector.AllowShared = request.AllowShared;

        var now = time.GetUtcNow();

        // Withdrawing a browser clears its presence immediately, even while a cancelled claim winds down.
        if (browser && !request.BrowserEnabled)
        {
            await jobs.LockForConnector(connectorId, cancellationToken);
            await jobs.CancelOutstanding(connectorId, cancellationToken);
            connector.LastSeenAt = null;
        }
        else if (connector.LastSeenAt is null || now - connector.LastSeenAt >= LastSeenWriteInterval)
        {
            connector.LastSeenAt = now;
        }

        return UpdateConnectorStateResult.Updated();
    }

    /// <summary>
    /// Removes the caller's own connector from the space, audits paired removals, commits, and ends any open claims or
    /// live jobs for that connector. Opens its own short tenant scope so in-process signals fire after commit.
    /// </summary>
    public async Task<bool> Remove(Guid spaceId, Guid connectorId, Guid actorUserId, CancellationToken cancellationToken)
    {
        tenant.Set(spaceId, actorUserId);

        await using (var work = await scope.Begin(cancellationToken))
        {
            var connector = await connectors.Get(connectorId, cancellationToken);

            if (connector is null)
            {
                return false;
            }

            connectors.Remove(connector);

            if (connector.PairedAt is not null)
            {
                RecordRemoval(actorUserId, connector);
            }

            await work.Commit(cancellationToken);
        }

        hub.NotifyConnectorRemoved(connectorId);
        return true;
    }

    /// <summary>
    /// Removes the authenticated connector's own row, audits the removal, commits, and ends any open claims or live
    /// jobs for that connector. Opens its own short tenant scope so in-process signals fire after commit.
    /// </summary>
    public async Task<bool> RemoveSelf(
        Guid spaceId,
        Guid connectorId,
        Guid credentialStamp,
        Guid userId,
        CancellationToken cancellationToken)
    {
        tenant.Set(spaceId, userId);

        await using (var work = await scope.Begin(cancellationToken))
        {
            var connector = await connectors.Get(connectorId, cancellationToken);

            if (connector is null || connector.PairedAt is null || connector.CredentialStamp != credentialStamp)
            {
                return false;
            }

            connectors.Remove(connector);
            RecordRemoval(userId, connector);
            await work.Commit(cancellationToken);
        }

        hub.NotifyConnectorRemoved(connectorId);
        return true;
    }

    #endregion

    #region Validation

    private static string? ValidatePairInput(PairConnectorRequest request)
    {
        if (request.Name is null || HasControlCharacters(request.Name))
        {
            return "Computer name must not contain control characters.";
        }

        var name = request.Name.Trim();

        if (name.Length is 0 or > MaxNameLength)
        {
            return $"Computer name must be between 1 and {MaxNameLength} characters.";
        }

        if (request.Platform is null || HasControlCharacters(request.Platform))
        {
            return "Platform must not contain control characters.";
        }

        if (request.Platform.Trim().Length > MaxPlatformLength)
        {
            return $"Platform must be at most {MaxPlatformLength} characters.";
        }

        if (request.Version is not null)
        {
            if (HasControlCharacters(request.Version))
            {
                return "Version must not contain control characters.";
            }

            if (request.Version.Trim().Length > MaxVersionLength)
            {
                return $"Version must be at most {MaxVersionLength} characters.";
            }
        }

        return null;
    }

    private static string? ValidateState(
        ConnectorStateRequest request,
        out List<ConnectorFolder> folders,
        out List<string> agents,
        out string? version,
        out ConnectorScreen? screen)
    {
        folders = [];
        agents = [];
        version = null;
        screen = null;

        if (request.Version is not null)
        {
            if (HasControlCharacters(request.Version))
            {
                return "Version must not contain control characters.";
            }

            var trimmedVersion = request.Version.Trim();

            if (trimmedVersion.Length > MaxVersionLength)
            {
                return $"Version must be at most {MaxVersionLength} characters.";
            }

            version = trimmedVersion.Length == 0 ? null : trimmedVersion;
        }

        var rawFolders = request.Folders ?? [];

        if (rawFolders.Count > MaxFolders)
        {
            return $"A computer can offer at most {MaxFolders} folders.";
        }

        foreach (var item in rawFolders)
        {
            if (item is null || item.Name is null || item.Path is null)
            {
                return "Each folder must include a name and a path.";
            }

            if (HasControlCharacters(item.Name) || HasControlCharacters(item.Path))
            {
                return "Folder names and paths must not contain control characters.";
            }

            var folderName = item.Name.Trim();
            var folderPath = item.Path.Trim();

            if (folderName.Length is 0 or > MaxNameLength)
            {
                return $"Each folder name must be between 1 and {MaxNameLength} characters.";
            }

            if (folderPath.Length is 0 or > MaxFolderPathLength)
            {
                return $"Each folder path must be between 1 and {MaxFolderPathLength} characters.";
            }

            folders.Add(new ConnectorFolder(folderName, folderPath));
        }

        var rawAgents = request.Agents ?? [];

        if (rawAgents.Count > MaxAgents)
        {
            return $"A computer can report at most {MaxAgents} agents.";
        }

        foreach (var item in rawAgents)
        {
            if (item is null || HasControlCharacters(item))
            {
                return "Agent names must not contain control characters.";
            }

            var agentName = item.Trim();

            if (agentName.Length is 0 or > MaxNameLength)
            {
                return $"Each agent name must be between 1 and {MaxNameLength} characters.";
            }

            agents.Add(agentName);
        }

        return ValidateScreen(request.Screen, out screen);
    }

    private static string? ValidateScreen(ConnectorScreenItem? item, out ConnectorScreen? screen)
    {
        screen = null;

        if (item is null)
        {
            return null;
        }

        if (item.Width is < 1 or > MaxScreenSide || item.Height is < 1 or > MaxScreenSide)
        {
            return $"The screen's width and height must each be between 1 and {MaxScreenSide} pixels.";
        }

        if (item.Platform is not ("windows" or "macos" or "linux" or "android"))
        {
            return "The screen's platform must be windows, macos, linux, or android.";
        }

        screen = new ConnectorScreen(item.Width, item.Height, item.Platform);

        return null;
    }

    private static bool HasControlCharacters(string value) => value.Any(char.IsControl);

    #endregion

    #region Private Methods

    private void RecordRemoval(Guid actorUserId, Connector connector) =>
        audit.Record(
            actorUserId,
            "connector.removed",
            AuditTargets.Connector,
            connector.Id,
            before: AuditLog.Snapshot(new { connector.Name, connector.Platform, connector.Version }),
            after: null);

    private ConnectorSummary ToSummary(Connector connector, IReadOnlyList<ConnectorBotChoice> chosen, DateTimeOffset now) => new(
        connector.Id,
        connector.Name,
        connector.Platform,
        connector.Version,
        [.. connector.Folders.Select(folder => new ConnectorFolderItem(folder.Name, folder.Path))],
        [.. connector.Agents],
        connector.AllowRoutines,
        connector.AllowShared,
        LocalReach.IsConnected(connector, hub.HasOpenClaim, now),
        connector.LastSeenAt,
        connector.PairedAt!.Value,
        connector.Screen is { } screen ? new ConnectorScreenItem(screen.Width, screen.Height, screen.Platform) : null,
        connector.OnlyChosenBots,
        [.. chosen.Select(bot => new ConnectorBotItem(bot.Id, bot.Name))]);

    private static string PickUniqueName(IEnumerable<string> existingNames, string requestedName)
    {
        var taken = new HashSet<string>(existingNames, StringComparer.OrdinalIgnoreCase);

        if (!taken.Contains(requestedName))
        {
            return requestedName;
        }

        for (var number = 2; ; number++)
        {
            var suffix = $" {number}";
            var maxBase = MaxNameLength - suffix.Length;
            var baseName = requestedName.Length <= maxBase
                ? requestedName
                : requestedName[..maxBase].TrimEnd();
            var candidate = $"{baseName}{suffix}";

            if (!taken.Contains(candidate))
            {
                return candidate;
            }
        }
    }

    private static string NormalizeCode(string code) =>
        code.Replace("-", string.Empty, StringComparison.Ordinal).Trim().ToUpperInvariant();

    private static string HashCode(string normalized) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(normalized)));

    #endregion
}
