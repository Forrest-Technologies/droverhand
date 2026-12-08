namespace Drover.Engine.Mail;

/// <summary>
/// One message from the mailbox to the routine whose address it names. The message carries an address and no space, so
/// the routine is found across spaces through <c>sys.find_email_routine</c>, which takes the hash of the address's
/// local part and returns ids only. Everything after that runs in the routine's own tenant scope as its owner
/// (<see cref="ScheduleFiring.ReceiveMail"/>). No tenant transaction is held while the mailbox is read.
/// </summary>
/// <remarks>
/// A message that names no routine, or cannot be read, is <see cref="MailOutcome.Handled"/>: there is no routine to log
/// it on, and retrying it would never end. A database or storage failure is <see cref="MailOutcome.Transient"/>, so the
/// mailbox keeps the message. A failure is logged by kind only, since its text could hold the message. The message is
/// redacted with the routine's secret local part before anything reads it again.
/// </remarks>
public sealed class RoutineMail(RunScopes scopes, ILogger<RoutineMail> logger)
{
    #region Public Methods

    /// <summary>What the server came to for this message: handled, or kept for another try.</summary>
    public async Task<MailOutcome> Receive(InboundMessage raw, CancellationToken cancellationToken)
    {
        if (MailAddress.LocalPartOf(raw.To) is not { } localPart || MailAddress.DomainOf(raw.To) is not { } domain)
        {
            logger.LogDebug("A message from the mailbox names no routine address");
            return MailOutcome.Handled;
        }

        MailMessage message;

        try
        {
            if (!MailMessageText.TryRead(raw, out message, out var problem))
            {
                logger.LogInformation("A message from the mailbox could not be read: {Problem}", problem);
                return MailOutcome.Handled;
            }
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            logger.LogWarning("A message from the mailbox could not be read: {Failure}", failure.GetType().Name);
            return MailOutcome.Handled;
        }

        message = message.Redact(localPart, domain);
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
            return MailOutcome.Transient;
        }

        if (found is null)
        {
            return MailOutcome.Handled;
        }

        try
        {
            var outcome = MailOutcome.Transient;
            await scopes.For(found.SpaceId, found.OwnerUserId).InScope(async services =>
                outcome = await services.GetRequiredService<ScheduleFiring>().ReceiveMail(found.ScheduleId, hash, message, cancellationToken));
            return outcome;
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            // The message, its subject, and its sender could all be in the text of a failure. Only its kind is logged.
            logger.LogWarning("Receiving an email for routine {ScheduleId} failed: {Failure}", found.ScheduleId, failure.GetType().Name);
            return MailOutcome.Transient;
        }
    }

    #endregion
}
