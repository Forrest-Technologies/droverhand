namespace Drover.Engine.Sandboxes;

/// <summary>
/// What Drover's egress proxy asks about a sandbox: whether a sandbox id and token are good, and what its network may
/// reach now. The token is checked first, outside the database. Only then does the proxy cross spaces, through
/// <c>sys.broker_space_for_sandbox</c>, which returns the space id of a running or paused sandbox and nothing else;
/// the rest is read inside that space's own tenant scope, as the space, with no person set.
/// </summary>
/// <remarks>
/// The rules are the owner bot's setting as it reads at this request, not a copy taken earlier, so a change the person
/// just made, or a sandbox just retired, applies to the next connection. A setting the deployment forbids is read as
/// off, and no connection is made on a rule the provider could not enforce.
/// </remarks>
public sealed class SandboxEgressDirectory(RunScopes scopes, IEgressTokens tokens, IOptions<DeploymentPolicyOptions> deployment)
{
    #region Public Methods

    /// <summary>The grant for the sandbox, or null for a wrong token, an unknown or retired sandbox, or a gone owner.</summary>
    public async Task<EgressGrant?> Find(Guid sandboxId, string token, CancellationToken cancellationToken)
    {
        if (!tokens.Verify(sandboxId, token))
        {
            return null;
        }

        var space = await scopes.WithoutTenant(
            services => services.GetRequiredService<SandboxRepository>().FindSpaceForEgress(sandboxId, cancellationToken),
            cancellationToken);

        if (space is not { } spaceId)
        {
            return null;
        }

        return await scopes.For(spaceId, Audience.Everyone).Transact(
            async services =>
            {
                var row = await services.GetRequiredService<SandboxRepository>().FindSandbox(sandboxId, cancellationToken);

                if (row is not { State: SandboxState.Running or SandboxState.Paused })
                {
                    return null;
                }

                var owner = await services.GetRequiredService<BotRepository>().FindBot(row.OwnerBotId, cancellationToken);

                return owner is null ? null : new EgressGrant(spaceId, sandboxId, RulesFor(owner));
            },
            cancellationToken);
    }

    #endregion

    #region Private Methods

    private NetworkPolicy RulesFor(Bot owner)
    {
        var rules = owner.SandboxSettings.ToNetworkPolicy().Normalized();

        return rules.Access is NetworkAccess.Open && !deployment.Value.Rules.AllowOpenSandboxNetwork
            ? new NetworkPolicy(NetworkAccess.Off, [])
            : rules;
    }

    #endregion
}
