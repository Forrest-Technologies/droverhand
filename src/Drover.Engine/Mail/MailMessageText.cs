namespace Drover.Engine.Mail;

/// <summary>
/// Turns one raw message from the mailbox into what the server keeps. It strips null characters from every text field,
/// bounds every field that is shown, counts every field toward the message's size, and gives a message with no usable id
/// a stable one made from its own content, so it is still a single replay key. A field it cannot bound, such as an
/// overlong sender address, makes the message unreadable, and the server drops it as handled rather than retrying it.
/// </summary>
public static class MailMessageText
{
    #region Constants

    /// <summary>The longest message id kept; a longer one is replaced by its SHA-256.</summary>
    public const int MaxMessageIdLength = 200;

    /// <summary>The longest sender address kept. A real one is far shorter.</summary>
    public const int MaxFromLength = 320;

    /// <summary>The longest sender display name kept.</summary>
    public const int MaxFromNameLength = 200;

    /// <summary>The longest subject kept.</summary>
    public const int MaxSubjectLength = 500;

    /// <summary>The longest attachment name kept.</summary>
    public const int MaxAttachmentNameLength = 200;

    #endregion

    #region Public Methods

    /// <summary>
    /// The message made safe to keep, or why it cannot be read. A message with no address at all is handled before this
    /// is asked, because there is no routine to log it on.
    /// </summary>
    public static bool TryRead(InboundMessage raw, out MailMessage message, out string? problem)
    {
        problem = null;
        var from = Clean(raw.From);

        if (from.Length > MaxFromLength)
        {
            message = null!;
            problem = "The sender address is longer than a message can carry.";
            return false;
        }

        var fromName = Bounded(Clean(raw.FromName ?? string.Empty), MaxFromNameLength);
        var subject = Bounded(Clean(raw.Subject), MaxSubjectLength);
        var text = Clean(raw.Text ?? string.Empty);
        var html = Clean(raw.Html ?? string.Empty);
        var receivedAt = raw.ReceivedAt;
        var messageId = MessageIdOf(raw, from, subject, text, html, receivedAt);
        var body = !string.IsNullOrWhiteSpace(text) ? text : HtmlText.ToText(html) ?? string.Empty;

        List<MailAttachment> attachments = [];

        foreach (var attachment in raw.Attachments)
        {
            var name = Bounded(Clean(attachment.FileName), MaxAttachmentNameLength);
            attachments.Add(new MailAttachment(name, attachment.ContentType, attachment.Content));
        }

        var size = Encoding.UTF8.GetByteCount(from) + Encoding.UTF8.GetByteCount(fromName)
            + Encoding.UTF8.GetByteCount(subject) + Encoding.UTF8.GetByteCount(messageId)
            + Encoding.UTF8.GetByteCount(text) + Encoding.UTF8.GetByteCount(html)
            + attachments.Sum(attachment => Encoding.UTF8.GetByteCount(attachment.FileName)
                + attachment.Content.Length);

        message = new MailMessage(messageId, from, fromName, subject, body, attachments, receivedAt, size);
        return true;
    }

    /// <summary>
    /// The key the receive loop counts attempts under. It is the same key the delivery is replayed by, and it is never
    /// empty, so a message without an id is still one message.
    /// </summary>
    public static string Key(InboundMessage raw)
    {
        var from = Clean(raw.From);
        var subject = Bounded(Clean(raw.Subject), MaxSubjectLength);
        var text = Clean(raw.Text ?? string.Empty);
        var html = Clean(raw.Html ?? string.Empty);
        return MessageIdOf(raw, from, subject, text, html, raw.ReceivedAt);
    }

    /// <summary>The text with every null character removed, as no database and no model should ever see one.</summary>
    public static string Clean(string text) => text.Contains('\0') ? text.Replace("\0", string.Empty, StringComparison.Ordinal) : text;

    #endregion

    #region Private Methods

    private static string MessageIdOf(
        InboundMessage raw, string from, string subject, string text, string html, DateTimeOffset receivedAt)
    {
        var id = Clean(raw.MessageId).Trim();

        if (id.Length == 0)
        {
            return Fallback(from, subject, text, html, receivedAt);
        }

        return id.Length > MaxMessageIdLength
            ? Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(id)))
            : id;
    }

    /// <summary>
    /// A stable key for a message the mailbox did not identify: the same sender, subject, time, and body is the same
    /// message, and anything different is a different one.
    /// </summary>
    private static string Fallback(string from, string subject, string text, string html, DateTimeOffset receivedAt) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(string.Join(
            '\n', from, subject, receivedAt.ToUniversalTime().ToString("O", CultureInfo.InvariantCulture), text, html))));

    private static string Bounded(string text, int limit) => text.Length <= limit ? text : text[..limit];

    #endregion
}
