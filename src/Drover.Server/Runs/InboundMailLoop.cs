namespace Drover.Server.Runs;

/// <summary>
/// The mailbox reader: asks the configured mailbox for mail that has not been handled yet, every
/// <see cref="InboundMailOptions.Interval"/>, and lets <see cref="InboundMailRun"/> hand each message to the routine it
/// names. The run keeps only what it finished, so a message the server could not finish comes back. No tenant
/// transaction is held while the mailbox is read or acknowledged. A pass that fails is logged and the next one tries
/// again. This is registered only when the server has a mailbox domain.
/// </summary>
public sealed class InboundMailLoop(
    IEnumerable<IInboundMail> mailboxes,
    InboundMailRun run,
    IOptions<InboundMailOptions> options,
    TimeProvider time,
    ILogger<InboundMailLoop> logger) : BackgroundService
{
    #region Protected Methods

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        if (mailboxes.FirstOrDefault() is not { } mail)
        {
            logger.LogWarning("A mailbox is configured but no inbound mail adapter is registered, so no email starts a routine");
            return;
        }

        using var timer = new PeriodicTimer(options.Value.Interval, time);

        try
        {
            do
            {
                await ReadOnce(mail, stoppingToken);
            }
            while (await timer.WaitForNextTickAsync(stoppingToken));
        }
        catch (OperationCanceledException stopping)
        {
            logger.LogDebug("The mailbox reader is stopping: {Reason}", stopping.GetType().Name);
        }
    }

    #endregion

    #region Private Methods

    private async Task ReadOnce(IInboundMail mail, CancellationToken stoppingToken)
    {
        try
        {
            var read = await run.ReadOnce(mail, stoppingToken);

            if (read > 0)
            {
                logger.LogInformation("Read {Count} messages from the mailbox", read);
            }
        }
        catch (InboundMailUnavailableException failure)
        {
            logger.LogWarning("The mailbox could not be read: {Failure}", failure.InnerException?.GetType().Name ?? failure.GetType().Name);
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception failure)
        {
            logger.LogWarning("Reading the mailbox failed: {Failure}", failure.GetType().Name);
        }
    }

    #endregion
}
