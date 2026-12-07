namespace Drover.Engine.Phone;

/// <summary>
/// Resolves and records a space's phone calls. Reads the connection and its key in the caller's short tenant
/// transaction; the provider call itself happens after that transaction ends.
/// </summary>
public sealed class PhoneCallService(
    PhoneConnectionRepository connections,
    PhoneCallRepository calls,
    ISecretVault vault,
    IEnumerable<IPhoneCallerProvider> providers,
    PolicyService policy,
    TenantContext tenant,
    AuditLog audit,
    TimeProvider time,
    ILogger<PhoneCallService> logger)
{
    #region Public Methods

    public async Task<PhoneCallConnection> Prepare(string? providerKind, CancellationToken cancellationToken)
    {
        var selected = await Select(providerKind, cancellationToken);
        var key = selected.Connection.KeySecretId is { } secretId
            ? await vault.Reveal(secretId, cancellationToken)
            : throw new BuiltinToolException(
                $"The phone provider {selected.Provider.DisplayName} is not ready. Test its connection first.");
        return selected with { ApiKey = key };
    }

    public Task<PhoneCallConnection> DescribeProvider(
        string? providerKind,
        CancellationToken cancellationToken) => Select(providerKind, cancellationToken);

    public async Task<PhoneCallRead> PrepareRead(string providerCallId, CancellationToken cancellationToken)
    {
        var stored = await calls.FindByProviderCallId(providerCallId, cancellationToken)
            ?? throw new BuiltinToolException("This call was not placed in this space.");
        var connection = await Prepare(stored.ProviderKind, cancellationToken);
        return new(stored.Id, stored.ProviderCallId, connection);
    }

    public void Record(PhoneCall call, Guid botId)
    {
        var now = time.GetUtcNow();
        call.CreatedAt = now;
        call.UpdatedAt = now;
        calls.Add(call);
        audit.Record(
            AuditActor.BotFor(botId, call.PrincipalUserId),
            "phone.call_placed",
            AuditTargets.PhoneCall,
            call.Id,
            null,
            null,
            new JsonObject
            {
                ["provider_kind"] = call.ProviderKind,
                ["provider_call_id"] = call.ProviderCallId,
            });
        logger.LogInformation(
            "Phone call {PhoneCallId} placed for bot {BotId} through provider {ProviderKind}",
            call.Id,
            call.BotId,
            call.ProviderKind);
    }

    public async Task RecordStatus(Guid id, PhoneCallStatus status, CancellationToken cancellationToken)
    {
        var call = await calls.Get(id, cancellationToken)
            ?? throw new InvalidOperationException("The phone call was removed before its status could be updated.");
        call.Status = status;
        call.UpdatedAt = time.GetUtcNow();
    }

    #endregion

    #region Private Methods

    private async Task<PhoneCallConnection> Select(string? requestedKind, CancellationToken cancellationToken)
    {
        if (!policy.Deployment.AllowPhoneCalls)
        {
            throw new BuiltinToolException(PhoneConnectionService.RefusedByPolicy);
        }

        var ready = await connections.ListConnections(cancellationToken);
        var offered = providers.ToList();
        var spaceId = tenant.SpaceId ?? throw new InvalidOperationException("No space is set for this run.");
        var effective = await policy.GetEffective(spaceId, cancellationToken);

        if (!string.IsNullOrWhiteSpace(requestedKind))
        {
            var kind = requestedKind.Trim();

            if (offered.FirstOrDefault(provider => provider.Kind == kind) is not { } provider)
            {
                throw new BuiltinToolException($"The phone provider kind {kind} is not available on this server.");
            }

            if (ready.FirstOrDefault(connection => connection.Kind == kind) is not { } connection)
            {
                throw new BuiltinToolException($"This space has no {provider.DisplayName} phone connection.");
            }

            if (connection.Status is not ConnectionStatus.Ready
                || !provider.Capabilities.HasFlag(PhoneCapabilities.Calls))
            {
                throw new BuiltinToolException(
                    $"The {provider.DisplayName} phone connection is not ready to place calls. Test it first.");
            }

            return new(provider, connection, effective, null);
        }

        List<PhoneCallConnection> callable =
        [
            .. ready
                .Where(connection => connection.Status is ConnectionStatus.Ready)
                .Select(connection => (
                    Connection: connection,
                    Provider: offered.FirstOrDefault(provider => provider.Kind == connection.Kind)))
                .Where(found => found.Provider?.Capabilities.HasFlag(PhoneCapabilities.Calls) is true)
                .Select(found => new PhoneCallConnection(found.Provider!, found.Connection, effective, null)),
        ];

        return callable switch
        {
            [var only] => only,
            [] => throw new BuiltinToolException(
                "This space has no ready phone provider that can place calls. Connect and test one first."),
            _ => throw new BuiltinToolException(
                $$"""
                More than one phone provider can place calls. Name one with provider: {{string.Join(
                    ", ",
                    callable.Select(choice => choice.Provider.DisplayName))}}.
                """),
        };
    }

    #endregion
}

/// <summary>A ready provider and connection, plus the secret and outbound policy needed only by the call.</summary>
public sealed record PhoneCallConnection(
    IPhoneCallerProvider Provider,
    PhoneConnection Connection,
    EffectivePolicy Policy,
    string? ApiKey);

/// <summary>
/// A stored call and the ready connection used to read it, with its key available only for this request.
/// </summary>
public sealed record PhoneCallRead(Guid Id, string ProviderCallId, PhoneCallConnection Connection);
