namespace Drover.Ui.Chat;

/// <summary>Message quote snapshots, with navigation only to sources in the shown conversation.</summary>
internal static class ReplyQuotes
{
    #region Public Methods

    public static void Apply(List<ChatMessage> conversation, IReadOnlyList<MessageView> stored, Guid? reader)
    {
        var sources = stored.ToDictionary(message => message.Id.ToString());
        for (var index = 0; index < conversation.Count; index++)
        {
            var message = conversation[index];
            if (!message.FromPerson || !sources.TryGetValue(message.Key, out var source)
                || source.Parts.FirstOrDefault(part => part.Kind is "quote") is not { QuotedMessageId: { } id } part)
            {
                continue;
            }

            var key = id.ToString();
            var reachable = conversation.Any(candidate => candidate.Key == key);
            var earlier = stored.Any(candidate => candidate.Versions?.Contains(id) is true);
            var quote = new QuoteView(
                part.QuotedAuthorUserId is { } author && author == reader ? "You" : part.Author,
                part.Text,
                null,
                key,
                reachable,
                reachable ? null : earlier ? "From an earlier version" : "Not in this conversation any more");
            conversation[index] = message with { Quote = quote };
        }
    }

    #endregion
}
