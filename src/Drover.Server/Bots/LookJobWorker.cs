namespace Drover.Server.Bots;

/// <summary>Runs the engine's look jobs for as long as the server is up. All of the work is in <c>Drover.Engine</c>.</summary>
public sealed class LookJobWorker(LookJobRunner runner) : BackgroundService
{
    #region Protected Methods

    protected override Task ExecuteAsync(CancellationToken stoppingToken) => runner.Run(stoppingToken);

    #endregion
}
