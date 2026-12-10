namespace Drover.Engine.Mail;

/// <summary>
/// One message from the mailbox after the server has made it safe to keep: no null characters, every display field
/// bounded, and an id that is never empty. Nothing here is trusted: the sender, subject, body, and attachment names are
/// still outside material.
/// </summary>
public sealed record MailMessage(
    string MessageId,
    string From,
    string FromName,
    string Subject,
    string Text,
    IReadOnlyList<MailAttachment> Attachments,
    DateTimeOffset ReceivedAt,
    long SizeBytes)
{
    #region Public Methods

    /// <summary>
    /// This message with the routine's secret local part, and the whole address it is part of, replaced wherever it is
    /// echoed. A message id, a subject, a sender field, a body, or an attachment name can hold it, so all are redacted
    /// before they reach the database, a run event, or the model.
    /// </summary>
    public MailMessage Redact(string localPart, string domain)
    {
        if (localPart.Length == 0)
        {
            return this;
        }

        var address = MailAddress.Full(localPart, domain);
        return this with
        {
            MessageId = Redacted(MessageId, address, localPart),
            From = Redacted(From, address, localPart),
            FromName = Redacted(FromName, address, localPart),
            Subject = Redacted(Subject, address, localPart),
            Text = Redacted(Text, address, localPart),
            Attachments = [.. Attachments.Select(attachment => attachment with { FileName = Redacted(attachment.FileName, address, localPart) })],
        };
    }

    #endregion

    #region Private Methods

    private static string Redacted(string text, string address, string localPart) =>
        string.IsNullOrEmpty(text)
            ? text
            : text.Replace(address, "[redacted]", StringComparison.OrdinalIgnoreCase)
                .Replace(localPart, "[redacted]", StringComparison.OrdinalIgnoreCase);

    #endregion
}

/// <summary>One file a message carries, with its bounded name and the bytes as they arrived.</summary>
public sealed record MailAttachment(string FileName, string? ContentType, ReadOnlyMemory<byte> Content);
