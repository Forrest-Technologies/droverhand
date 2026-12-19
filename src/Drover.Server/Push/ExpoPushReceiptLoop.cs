namespace Drover.Server.Push;

/// <summary>Asks Expo for delivery receipts on a timer. Does nothing while Expo push is off.</summary>
public sealed class ExpoPushReceiptLoop(ExpoPushReceipts receipts, ILogger<ExpoPushReceiptLoop> logger) : BackgroundService
{
    #region Constants

    private static readonly TimeSpan period = TimeSpan.FromMinutes(5);

    #endregion

    #region Overrides

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var timer = new PeriodicTimer(period);
        while (await timer.WaitForNextTickAsync(stoppingToken))
        {
            try
            {
                await receipts.Check(stoppingToken);
            }
            catch (Exception exception) when (exception is not OperationCanceledException)
            {
                logger.LogError(exception, "Expo push receipts could not be checked");
            }
        }
    }

    #endregion
}
