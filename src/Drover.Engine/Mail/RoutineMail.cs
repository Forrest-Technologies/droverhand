namespace Drover.Engine.Mail;

/// <summary>
/// One message from the mailbox to the routine whose address it names. The message carries an address and no space, so
/// the routine is found across spaces through <c>sys.find_email_routine</c>, which takes the hash of the address's
/// local part and returns ids only. Everything after that runs in the routine's own tenant scope as its owner
/// (<see cref="ScheduleFiring.ReceiveMail"/>). No tenant transaction is held while the mailbox is read.
/// </summary>
/// <remarks>
/// The message is read by the receive loop before this is called. A message that names no routine is dropped without a
/// trace: there is no routine to log it on, and a stranger must not be able to grow a log by writing to a mailbox. A
/// failure after the routine is found is logged by kind only, since its text could hold the message.
/// </remarks>
public sealed class RoutineMail(RunScopes scopes, ILogger<RoutineMail> logger)
{
    #region Public Methods

    /// <summary>True when the message started, repeated, or was logged against a routine it names.</summary>
    public async Task<bool> Receive(InboundMessage message, CancellationToken cancellationToken)
    {
        if (MailAddress.LocalPartOf(message.To) is not { } localPart)
        {
            return false;
        }

        var hash = MailAddress.Hash(localPart);
        EmailRoutine? found;

        try
        {
            found = await scopes.WithoutTenant(
                services => services.GetRequiredService<BotScheduleRepository>().FindEmailRoutine(hash, cancellationToken),
                cancellationToken);
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            logger.LogWarning("Finding the routine an email names failed: {Failure}", failure.GetType().Name);
            return false;
        }

        if (found is null)
        {
            return false;
        }

        var received = false;

        try
        {
            await scopes.For(found.SpaceId, found.OwnerUserId).InScope(async services =>
                received = await services.GetRequiredService<ScheduleFiring>().ReceiveMail(found.ScheduleId, hash, message, cancellationToken));
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            // The message, its subject, and its sender could all be in the text of a failure. Only its kind is logged.
            logger.LogWarning("Receiving an email for routine {ScheduleId} failed: {Failure}", found.ScheduleId, failure.GetType().Name);
            return false;
        }

        return received;
    }

    #endregion
}
