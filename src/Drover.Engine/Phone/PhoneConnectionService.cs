namespace Drover.Engine.Phone;

/// <summary>
/// The result of a change to one phone connection of the space. With neither a connection nor a problem, no connection
/// of that kind exists.
/// </summary>
public sealed record PhoneConnectionChange(PhoneConnection? Connection, string? Problem, bool IsConflict = false)
{
    public static PhoneConnectionChange NotFound { get; } = new(null, null);

    public static PhoneConnectionChange Invalid(string problem) => new(null, problem);

    public static PhoneConnectionChange Conflict(string problem) => new(null, problem, IsConflict: true);
}

/// <summary>
/// What the phone setup screen reads: every connected provider in the space, the kinds this server offers, and whether
/// the server allows phone calls at all.
/// </summary>
public sealed record PhoneConnectionView(
    IReadOnlyList<PhoneConnection> Connections,
    IReadOnlyList<IPhoneCallerProvider> Kinds,
    bool PhoneCallsAllowed);

/// <summary>
/// What a test found. <paramref name="Problem"/> is set when the deployment does not allow phone calls at all, in
/// which case nothing was asked of the provider and nothing was written.
/// </summary>
public sealed record PhoneConnectionTest(ConnectionTestResult? Result, PhoneConnection? Connection, string? Problem);

/// <summary>
/// The space's phone connections, unique per space and provider kind: connected, re-keyed, tested and disconnected by
/// an owner or admin. Connect, re-key, disconnect and read run in the tenant scope the endpoint filter opened. A test
/// waits on the provider, so it opens its own short scopes: read what is needed and close, ask the provider, then open
/// a new scope to write, and write nothing when the key or the kind changed meanwhile. The key goes to the vault and is
/// never returned, logged, or written to an audit entry. No mutating route works when the deployment does not allow
/// phone calls.
/// </summary>
public sealed class PhoneConnectionService(
    PhoneConnectionRepository connections,
    ISecretVault vault,
    IEnumerable<IPhoneCallerProvider> providers,
    CellularCalls cellular,
    PolicyService policy,
    AuditLog audit,
    TenantScope scope,
    TenantContext tenant,
    TimeProvider time,
    ILogger<PhoneConnectionService> logger)
{
    #region Private Fields

    public const int MaxKeyLength = 512;

    public const string NotConnected = "This space has no phone connection of that kind.";

    /// <summary>What every refusing route says when the deployment does not allow phone calls.</summary>
    public const string RefusedByPolicy = "The operator of this server has not allowed phone calls (deployment rule AllowPhoneCalls).";

    #endregion

    #region Public Methods

    /// <summary>The kinds this server offers, in registration order.</summary>
    public IReadOnlyList<IPhoneCallerProvider> OfferedKinds() => [.. providers];

    public async Task<PhoneConnectionView> Read(CancellationToken cancellationToken) =>
        new(
            await connections.ListConnections(cancellationToken),
            OfferedKinds(),
            policy.Deployment.AllowPhoneCalls);

    /// <summary>
    /// Capabilities declared by providers that currently have a ready connection in this space. Tools for a capability
    /// are offered only when this includes it.
    /// </summary>
    public Task<PhoneCapabilities> ReadyCapabilities(CancellationToken cancellationToken) =>
        ReadyCapabilities(includeCellular: true, cancellationToken);

    public async Task<PhoneCapabilities> ReadyCapabilities(
        bool includeCellular,
        CancellationToken cancellationToken)
    {
        if (!policy.Deployment.AllowPhoneCalls)
        {
            return PhoneCapabilities.None;
        }

        var ready = await connections.ListConnections(cancellationToken);
        var capabilities = PhoneCapabilities.None;

        if (includeCellular && tenant.SpaceId is { } spaceId && tenant.UserId is { } userId
            && cellular.Ready(spaceId, userId))
        {
            capabilities |= PhoneCapabilities.Calls;
        }

        foreach (var connection in ready)
        {
            if (connection.Status is not ConnectionStatus.Ready)
            {
                continue;
            }

            if (providers.FirstOrDefault(provider => provider.Kind == connection.Kind) is { } provider)
            {
                capabilities |= provider.Capabilities;
            }
        }

        return capabilities;
    }

    /// <summary>
    /// Connects one phone provider kind to the space. Each kind may be connected at most once per space; connecting
    /// an already-connected kind is refused as a conflict. The new connection is pending until it is tested.
    /// </summary>
    public async Task<PhoneConnectionChange> Connect(SetPhoneConnectionRequest request, Guid actorUserId, CancellationToken cancellationToken)
    {
        if (!policy.Deployment.AllowPhoneCalls)
        {
            return PhoneConnectionChange.Invalid(RefusedByPolicy);
        }

        var kind = request.Kind?.Trim() ?? string.Empty;

        if (providers.FirstOrDefault(provider => provider.Kind == kind) is not { } provider)
        {
            return PhoneConnectionChange.Invalid($"The kind {kind} is not available on this server.");
        }

        if (FindKeyProblem(request.ApiKey) is { } keyProblem)
        {
            return PhoneConnectionChange.Invalid(keyProblem);
        }

        if (await connections.FindByKind(kind, cancellationToken) is not null)
        {
            return PhoneConnectionChange.Conflict($"{provider.DisplayName} is already connected in this space.");
        }

        var key = request.ApiKey!.Trim();
        var now = time.GetUtcNow();
        var connection = new PhoneConnection
        {
            Kind = kind,
            KeySecretId = await vault.Store(SecretKind.PhoneCallerKey, key, null, cancellationToken),
            CreatedByUserId = actorUserId,
            CreatedAt = now,
            UpdatedAt = now,
        };
        MarkUntested(connection);
        connections.Add(connection);
        audit.Record(actorUserId, "phone_caller.connected", AuditTargets.PhoneCaller, connection.Id, null, Snapshot(connection));
        logger.LogInformation("Phone connection {ConnectionId} of kind {Kind} connected", connection.Id, kind);
        return new(connection, null);
    }

    /// <summary>Stores a new key as a new secret and deletes the old one. The connection is pending until it is tested again.</summary>
    public async Task<PhoneConnectionChange> ReplaceKey(string kind, string? apiKey, Guid actorUserId, CancellationToken cancellationToken)
    {
        if (!policy.Deployment.AllowPhoneCalls)
        {
            return PhoneConnectionChange.Invalid(RefusedByPolicy);
        }

        if (FindKeyProblem(apiKey) is { } keyProblem)
        {
            return PhoneConnectionChange.Invalid(keyProblem);
        }

        if (await connections.GetByKind(kind.Trim(), cancellationToken) is not { } connection)
        {
            return PhoneConnectionChange.NotFound;
        }

        var previous = connection.KeySecretId;
        connection.KeySecretId = await vault.Store(SecretKind.PhoneCallerKey, apiKey!.Trim(), null, cancellationToken);

        if (previous is { } old)
        {
            await vault.Delete(old, cancellationToken);
        }

        connection.UpdatedAt = time.GetUtcNow();
        MarkUntested(connection);
        audit.Record(actorUserId, "phone_caller.key_replaced", AuditTargets.PhoneCaller, connection.Id, null, null);
        logger.LogInformation("Phone connection {ConnectionId} of kind {Kind} has a new key", connection.Id, connection.Kind);
        return new(connection, null);
    }

    /// <summary>Removes one phone connection and its key from the space. A problem naming the deployment rule when calls are off.</summary>
    public async Task<PhoneConnectionChange> Disconnect(string kind, Guid actorUserId, CancellationToken cancellationToken)
    {
        if (!policy.Deployment.AllowPhoneCalls)
        {
            return PhoneConnectionChange.Invalid(RefusedByPolicy);
        }

        if (await connections.GetByKind(kind.Trim(), cancellationToken) is not { } connection)
        {
            return PhoneConnectionChange.NotFound;
        }

        if (connection.KeySecretId is { } key)
        {
            await vault.Delete(key, cancellationToken);
        }

        connections.Remove(connection);
        audit.Record(actorUserId, "phone_caller.disconnected", AuditTargets.PhoneCaller, connection.Id, Snapshot(connection), null);
        logger.LogInformation("Phone connection {ConnectionId} of kind {Kind} disconnected", connection.Id, connection.Kind);
        return new(connection, null);
    }

    /// <summary>
    /// Asks the provider the one read-only question that places no call. Records ready, or failed with the mapped
    /// reason; a rate limit leaves the status as it was. <c>Problem</c> is set when the deployment does not allow
    /// phone calls, null when the space has no connection of that kind. No scope is open while the provider answers.
    /// </summary>
    public async Task<PhoneConnectionTest?> Test(string kind, CancellationToken cancellationToken)
    {
        if (!policy.Deployment.AllowPhoneCalls)
        {
            return new(null, null, RefusedByPolicy);
        }

        var normalized = kind.Trim();

        if (await ReadForTest(normalized, cancellationToken) is not { } read)
        {
            return null;
        }

        var result = await Ask(read, cancellationToken);
        var connection = await Record(read.Connection, result, cancellationToken) ?? read.Connection;
        logger.LogInformation("Phone connection {ConnectionId} of kind {Kind} tested: succeeded {Succeeded}, failure {Failure}", read.Connection.Id, read.Connection.Kind, result.Succeeded, result.Failure);
        return new(result, connection, null);
    }

    #endregion

    #region Validation

    private static string? FindKeyProblem(string? apiKey) =>
        string.IsNullOrWhiteSpace(apiKey) || apiKey.Trim().Length > MaxKeyLength || apiKey.Trim().Any(character => char.IsWhiteSpace(character) || char.IsControl(character))
            ? "Paste the key without spaces or line breaks."
            : null;

    #endregion

    #region Testing

    /// <summary>First scope: the connection and its key. Closed when this returns.</summary>
    private async Task<ReadConnection?> ReadForTest(string kind, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);

        if (await connections.FindByKind(kind, cancellationToken) is not { } connection)
        {
            return null;
        }

        var spaceId = tenant.SpaceId ?? throw new InvalidOperationException("No space is set for this request.");
        var effective = await policy.GetEffective(spaceId, cancellationToken);
        var key = connection.KeySecretId is { } secret ? await vault.Reveal(secret, cancellationToken) : null;
        await work.Commit(cancellationToken);
        return new(connection, key, effective);
    }

    /// <summary>No scope is open here. The adapter's requests carry the space's outbound rule.</summary>
    private async Task<ConnectionTestResult> Ask(ReadConnection read, CancellationToken cancellationToken)
    {
        var connection = read.Connection;

        if (providers.FirstOrDefault(provider => provider.Kind == connection.Kind) is not { } provider)
        {
            return ConnectionTestResult.Failed(ModelFailure.Rejected, "This server has no adapter for that kind of phone connection.");
        }

        using var attempt = OutboundAttempt.Begin(read.Policy);
        return await provider.TestConnection(read.Key ?? string.Empty, cancellationToken);
    }

    /// <summary>
    /// Second scope: write the outcome. A connection that changed while the provider answered is another connection,
    /// so nothing is written about it.
    /// </summary>
    private async Task<PhoneConnection?> Record(PhoneConnection asked, ConnectionTestResult result, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);

        if (await connections.GetByKind(asked.Kind, cancellationToken) is not { } connection || HasChanged(connection, asked))
        {
            return null;
        }

        if (result.Succeeded || result.Failure is not ModelFailure.RetryLater)
        {
            connection.Status = result.Succeeded ? ConnectionStatus.Ready : ConnectionStatus.Failed;
            connection.LastError = result.Succeeded ? null : result.Message;
        }

        connection.TestedAt = time.GetUtcNow();
        connection.UpdatedAt = time.GetUtcNow();
        await work.Commit(cancellationToken);
        return connection;
    }

    private static bool HasChanged(PhoneConnection now, PhoneConnection asked) =>
        now.Id != asked.Id || now.KeySecretId != asked.KeySecretId || now.Kind != asked.Kind;

    #endregion

    #region Private Methods

    private static void MarkUntested(PhoneConnection connection)
    {
        connection.Status = ConnectionStatus.Pending;
        connection.TestedAt = null;
        connection.LastError = null;
    }

    // What an audit entry keeps: never the key or its secret's id.
    private static JsonObject Snapshot(PhoneConnection connection) =>
        AuditLog.Snapshot(new
        {
            connection.Kind,
            HasKey = connection.KeySecretId is not null,
        });

    #endregion

    #region Nested Types

    private sealed record ReadConnection(PhoneConnection Connection, string? Key, EffectivePolicy Policy);

    #endregion
}
