namespace Drover.Engine.Runs;

/// <summary>Validates a quote target in the current conversation and builds its server-owned preview.</summary>
internal static class ConversationQuotes
{
    #region Public Methods

    public static bool CanQuote(ChatThread thread, Message? source) =>
        source is { Position: not null, ShelvedAt: null, DeletedAt: null, Withheld: false }
        && source.ThreadId == thread.Id
        && source.AudienceUserId == thread.AudienceUserId
        && source.Role is MessageRole.User or MessageRole.Assistant;

    public static async Task<QuotePart> Snapshot(
        ChatThread thread,
        Message source,
        BotRepository bots,
        AccountRepository accounts,
        CancellationToken cancellationToken,
        Func<string, string>? redact = null)
    {
        var authorUserId = source.Role is MessageRole.User ? source.AuthorUserId : null;
        var author = source.Role is MessageRole.Assistant
            ? (await bots.FindBot(source.AuthorBotId ?? thread.BotId, cancellationToken))?.Name ?? "Bot"
            : authorUserId is { } userId
                ? await accounts.FindDisplayName(userId, cancellationToken) ?? "Unknown person"
                : "Unknown person";
        return new(source.Id, QuoteExcerpt.Of(redact?.Invoke(author) ?? author),
            QuoteExcerpt.Of(source.ToResponse(), redact), authorUserId);
    }

    #endregion
}
