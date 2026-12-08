namespace Drover.Server.Runs;

/// <summary>
/// The mailbox reader: asks the configured mailbox for mail that has not been handled yet, every
/// <see cref="InboundMailOptions.Interval"/>, and hands each message to <see cref="RoutineMail"/>, which opens a tenant
/// scope of its own to find and start the routine it names. No tenant transaction is held while the mailbox is read or
/// acknowledged. A pass that fails is logged and the next one tries again. This is registered only when the server has a
/// mailbox domain and an inbound mail adapter; without them there is nothing to read.
/// </summary>
public sealed class InboundMailLoop(
    IEnumerable<IInboundMail> mailboxes,
    RoutineMail routines,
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

    /// <summary>
    /// Reads one batch, hands each message over, and acknowledges the ones that were handled. A message whose handling
    /// fails is not acknowledged, so it is read again and keys to the delivery it already logged.
    /// </summary>
    private async Task ReadOnce(IInboundMail mail, CancellationToken stoppingToken)
    {
        try
        {
            var messages = await mail.Read(options.Value.BatchSize, stoppingToken);

            if (messages.Count == 0)
            {
                return;
            }

            List<string> handled = [];

            foreach (var message in messages)
            {
                try
                {
                    await routines.Receive(message, stoppingToken);
                    handled.Add(message.MessageId);
                }
                catch (OperationCanceledException)
                {
                    throw;
                }
                catch (Exception failure)
                {
                    // The message may be in the text of a failure. Only its kind is logged.
                    logger.LogWarning("Handling a message from the mailbox failed: {Failure}", failure.GetType().Name);
                }
            }

            if (handled.Count > 0)
            {
                await mail.Acknowledge(handled, stoppingToken);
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
