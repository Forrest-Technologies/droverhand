namespace Drover.Domain.Mail;

/// <summary>
/// The mailbox could not be read or reached. The message it carries is never in this exception's text, only the fact
/// that the mailbox was unavailable, so a failure can be logged without logging mail.
/// </summary>
public sealed class InboundMailUnavailableException(string message, Exception? inner = null) : Exception(message, inner);
