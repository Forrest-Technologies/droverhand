namespace Drover.Engine.Mail;

/// <summary>
/// One pass over the mailbox: read what has arrived, hand each message to the routine it names, and acknowledge only
/// what the server finished with. A message that could not be finished is kept by the mailbox and tried again, up to
/// <see cref="InboundMailOptions.MaxAttempts"/> times, so one poisoned message cannot stop the mailbox for ever. The
/// attempts live in memory, bounded, and a message that reaches the limit is acknowledged with a warning that names
/// only a hash of its key. No tenant transaction is open while the mailbox is read or acknowledged.
/// </summary>
public sealed class InboundMailRun(
    RoutineMail routines,
    IOptions<InboundMailOptions> options,
    ILogger<InboundMailRun> logger)
{
    #region Private Fields

    private readonly MailAttempts attempts = new(options.Value.Remembered);

    #endregion

    #region Public Methods

    /// <summary>Reads one batch and returns how many messages it read.</summary>
    public async Task<int> ReadOnce(IInboundMail mail, CancellationToken cancellationToken)
    {
        var messages = await mail.Read(options.Value.BatchSize, cancellationToken);

        if (messages.Count == 0)
        {
            return 0;
        }

        List<string> acknowledged = [];

        foreach (var message in messages)
        {
            var key = MailMessageText.Key(message);
            var made = attempts.Start(key);

            if (made > options.Value.Tries)
            {
                Acknowledged(message.MessageId, key, acknowledged);
                continue;
            }

            MailOutcome outcome;

            try
            {
                outcome = await routines.Receive(message, cancellationToken);
            }
            catch (OperationCanceledException)
            {
                throw;
            }
            catch (Exception failure)
            {
                // The message may be in the text of a failure. Only its kind is logged.
                logger.LogWarning("Handling a message from the mailbox failed: {Failure}", failure.GetType().Name);
                outcome = MailOutcome.Transient;
            }

            if (outcome is MailOutcome.Handled)
            {
                Acknowledged(message.MessageId, key, acknowledged);
                continue;
            }

            if (made >= options.Value.Tries)
            {
                logger.LogWarning(
                    "A message from the mailbox could not be handled after {Attempts} tries and is being let go: {MessageKey}",
                    made,
                    KeyHash(key));
                Acknowledged(message.MessageId, key, acknowledged);
                continue;
            }

            attempts.Remember(key, made);
        }

        if (acknowledged.Count > 0)
        {
            await mail.Acknowledge(acknowledged, cancellationToken);
        }

        return messages.Count;
    }

    #endregion

    #region Private Methods

    private void Acknowledged(string messageId, string key, List<string> acknowledged)
    {
        attempts.Forget(key);
        acknowledged.Add(messageId);
    }

    private static string KeyHash(string key) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(key)))[..16];

    #endregion
}

/// <summary>
/// The attempts kept for messages the server has not finished, bounded so the map cannot grow without end. The oldest
/// key is forgotten first, and a message that is finally handled or let go takes its own count with it.
/// </summary>
internal sealed class MailAttempts(int limit)
{
    #region Private Fields

    private readonly Dictionary<string, int> counts = [];

    private readonly Queue<string> order = [];

    #endregion

    #region Properties

    internal int Count => counts.Count;

    #endregion

    #region Public Methods

    /// <summary>The attempt this is, counting from one.</summary>
    internal int Start(string key) => counts.GetValueOrDefault(key) + 1;

    internal void Remember(string key, int made)
    {
        counts[key] = made;
        order.Enqueue(key);

        while (counts.Count > Math.Max(1, limit) && order.TryDequeue(out var oldest))
        {
            counts.Remove(oldest);
        }
    }

    internal void Forget(string key) => counts.Remove(key);

    #endregion
}
