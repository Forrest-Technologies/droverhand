namespace Drover.Server.Sandboxes;

/// <summary>
/// Stops the server at start when more than one sandbox provider is registered. A server uses exactly one: the broker
/// and the sweep take a single provider, and would otherwise be handed whichever was added last, with no error.
/// </summary>
public sealed class SandboxProviderStartupCheck(IEnumerable<ISandboxProvider> providers) : IHostedService
{
    #region Interface Implementations

    public Task StartAsync(CancellationToken cancellationToken)
    {
        SandboxAvailability.OnlyProvider(providers);
        return Task.CompletedTask;
    }

    public Task StopAsync(CancellationToken cancellationToken) => Task.CompletedTask;

    #endregion
}
