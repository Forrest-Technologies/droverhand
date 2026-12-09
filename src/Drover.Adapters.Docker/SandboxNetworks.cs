namespace Drover.Adapters.Docker;

/// <summary>
/// The networks of sandboxes that can reach the web. Each is its own <c>Internal</c> network: no route to the host,
/// the outside or any other sandbox, with a /29 block of its own. The server's container is attached to it under the
/// alias <c>drover-egress</c>, and nothing else ever is, so the only thing a sandbox can talk to is Drover's egress
/// proxy. The engine's embedded resolver gives it no way to look up outside names.
/// </summary>
internal sealed class SandboxNetworks(EngineClient engine, DockerOptions options, ILogger logger)
{
    #region Private Fields

    private string? serverId;

    #endregion

    #region Constants

    /// <summary>The most networks one start-up pass clears away. The size of a batch, not a limit: the rest wait for the next pass.</summary>
    private const int MaxPerPass = 500;

    #endregion

    #region Properties

    /// <summary>True once the server's own container has been found, which is what lets it be attached to a sandbox's network.</summary>
    public bool Ready => Volatile.Read(ref serverId) is not null;

    #endregion

    #region Public Methods

    /// <summary>
    /// Finds the server's own container through the engine. A server that runs outside a container on this engine has
    /// none, and then no sandbox can have a network. Returns whether the container was found.
    /// </summary>
    public async Task<bool> FindServer(CancellationToken cancellationToken)
    {
        var found = await engine.InspectContainer(options.ServerContainer, cancellationToken);
        Volatile.Write(ref serverId, found?.Id);

        return found is not null;
    }

    /// <summary>
    /// Makes sure the sandbox's network exists, with the server attached, and returns its name. Any failure is the one
    /// sentence a person can act on, and leaves the sandbox with no route, which is the safe outcome.
    /// </summary>
    public async Task<string> Ensure(string containerName, Guid key, CancellationToken cancellationToken)
    {
        var server = Volatile.Read(ref serverId) ?? throw DockerFailures.NetworkSetup();
        var name = ContainerProfile.NetworkFor(containerName);

        try
        {
            var network = await engine.InspectNetwork(name, cancellationToken) ?? await Make(name, key, cancellationToken);

            if (network.Containers?.ContainsKey(server) != true)
            {
                await engine.ConnectNetwork(name, new ConnectNetworkRequest(server, new EndpointSettings([ContainerProfile.EgressAlias])), cancellationToken);
            }

            return name;
        }
        catch (SandboxProviderException failure)
        {
            logger.LogWarning("The network of sandbox {Container} could not be set up: {Failure}", containerName, failure.Failure);
            throw DockerFailures.NetworkSetup();
        }
    }

    /// <summary>Detaches the server from the sandbox's network and removes it. Best effort: the start-up pass clears what is left.</summary>
    public async Task Remove(string containerName, CancellationToken cancellationToken)
    {
        var name = ContainerProfile.NetworkFor(containerName);

        try
        {
            if (await engine.InspectNetwork(name, cancellationToken) is not { } network)
            {
                return;
            }

            if (Volatile.Read(ref serverId) is { } server && network.Containers?.ContainsKey(server) == true)
            {
                await engine.DisconnectNetwork(name, server, cancellationToken);
            }

            await engine.RemoveNetwork(name, cancellationToken);
        }
        catch (SandboxProviderException failure)
        {
            logger.LogWarning("The network of sandbox {Container} could not be removed: {Failure}", containerName, failure.Failure);
        }
    }

    /// <summary>
    /// One pass over the networks the adapter made: one that no container but the server is attached to is removed,
    /// and one that a sandbox is attached to gets the server back if it is missing, as it is after the server's own
    /// container was made again. At most <see cref="MaxPerPass"/> networks are handled and the count is logged.
    /// </summary>
    public async Task Settle(CancellationToken cancellationToken)
    {
        var server = Volatile.Read(ref serverId);

        if (server is null)
        {
            return;
        }

        var removed = 0;
        var reattached = 0;

        foreach (var network in (await engine.ListManagedNetworks(cancellationToken)).Take(MaxPerPass))
        {
            var members = network.Containers?.Keys.ToList() ?? [];

            if (members.All(member => member == server))
            {

                if (members.Contains(server))
                {
                    await engine.DisconnectNetwork(network.Name, server, cancellationToken);
                }

                await engine.RemoveNetwork(network.Name, cancellationToken);
                removed++;
            }
            else if (!members.Contains(server))
            {
                await engine.ConnectNetwork(network.Name, new ConnectNetworkRequest(server, new EndpointSettings([ContainerProfile.EgressAlias])), cancellationToken);
                reattached++;
            }
        }

        if (removed + reattached > 0)
        {
            logger.LogInformation("Sandbox networks settled: {Removed} left over removed, {Reattached} given the server again", removed, reattached);
        }
    }

    #endregion

    #region Private Methods

    private async Task<NetworkReply> Make(string name, Guid key, CancellationToken cancellationToken)
    {
        var used = (await engine.ListManagedNetworks(cancellationToken))
            .SelectMany(network => network.IPAM?.Config ?? [])
            .Select(block => block.Subnet)
            .OfType<string>()
            .ToList();
        var subnet = SubnetPool.Next(options.Subnet, key, used) ?? throw DockerFailures.NetworkSetup();

        _ = await engine.CreateNetwork(
            new CreateNetworkRequest(
                name,
                "bridge",
                Internal: true,
                new Dictionary<string, string> { [SandboxLabels.Managed] = "true", [SandboxLabels.Key] = key.ToString("D") },
                new NetworkIpam([new IpamBlock(subnet)])),
            cancellationToken);

        return await engine.InspectNetwork(name, cancellationToken) ?? throw DockerFailures.NetworkSetup();
    }

    #endregion
}
