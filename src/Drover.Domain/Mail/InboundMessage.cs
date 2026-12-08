namespace Drover.Domain.Mail;

/// <summary>
/// One message a mailbox received. Every word of it comes from outside DroverHand: the sender, the subject, the body,
/// and the attachments are untrusted text, and nothing in them is a grant or an instruction.
/// </summary>
/// <param name="MessageId">The mailbox's own id for the message, the same when it is delivered twice. It is the replay key.</param>
/// <param name="From">The sender's address, as the mailbox reports it.</param>
/// <param name="FromName">The sender's display name, when the mailbox gives one.</param>
/// <param name="To">The address the message was sent to, one of which is the routine's own.</param>
/// <param name="Subject">The subject line, as sent.</param>
/// <param name="Text">The plain text body, or null when the message has none.</param>
/// <param name="Html">The HTML body, or null when the message has none. The server reduces it to text.</param>
/// <param name="Attachments">The files the message carries, already bounded by the adapter.</param>
public sealed record InboundMessage(
    string MessageId,
    string From,
    string? FromName,
    string To,
    string Subject,
    string? Text,
    string? Html,
    IReadOnlyList<InboundAttachment> Attachments)
{
    #region Properties

    /// <summary>
    /// When the mailbox received the message, as the adapter read it. A message with no id gets a key from this and its
    /// content, so it must be the same on every read of the same message.
    /// </summary>
    public DateTimeOffset ReceivedAt { get; init; }

    /// <summary>
    /// The bytes the message counts against a routine's limit: its bodies and the attachment contents. Bounded by the
    /// adapter, so a message that is too large to hold is never returned in full.
    /// </summary>
    public long SizeBytes => EncodedSize(Text) + EncodedSize(Html) + Attachments.Sum(attachment => attachment.Content.Length);

    #endregion

    #region Private Methods

    private static long EncodedSize(string? text) => text is null ? 0 : Encoding.UTF8.GetByteCount(text);

    #endregion
}

/// <summary>One file a message carries, with the name the sender gave it and the bytes as they arrived.</summary>
public sealed record InboundAttachment(string FileName, string? ContentType, ReadOnlyMemory<byte> Content);
