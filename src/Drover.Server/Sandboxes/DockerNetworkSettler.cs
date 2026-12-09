namespace Drover.Server.Sandboxes;

/// <summary>
/// Lets the Docker adapter find the server's own container and tidy its networks: at start, again soon if the engine
/// is not answering yet (the proxy to it is not waited for), and then every few minutes. The work is the adapter's.
/// </summary>
public sealed class DockerNetworkSettler(DockerSandboxProvider provider, TimeProvider time, ILogger<DockerNetworkSettler> logger) : BackgroundService
{
    #region Private Fields

    private static readonly TimeSpan retryAfter = TimeSpan.FromSeconds(30);

    private static readonly TimeSpan settledEvery = TimeSpan.FromMinutes(5);

    #endregion

    #region Protected Methods

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        try
        {
            while (!stoppingToken.IsCancellationRequested)
            {
                var settled = await Settle(stoppingToken);
                await Task.Delay(settled ? settledEvery : retryAfter, time, stoppingToken);
            }
        }
        catch (OperationCanceledException)
        {
            logger.LogDebug("The Docker network settler is stopping");
        }
    }

    #endregion

    #region Private Methods

    private async Task<bool> Settle(CancellationToken stoppingToken)
    {
        try
        {
            await provider.Settle(stoppingToken);

            return true;
        }
        catch (SandboxProviderException failure)
        {
            // The engine is not there yet, or refused a call. Fixed words only.
            logger.LogInformation("Docker sandbox networks were not settled: {Failure}", failure.Failure);

            return false;
        }
    }

    #endregion
}
