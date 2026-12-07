namespace Drover.Engine.Runs;

/// <summary>
/// The bots and conversations a person chose as chips in a message. The server validates every span and resolves
/// every id in the sender's own tenant scope, then stores structured parts. It never trusts a name or an excerpt from
/// the client, and a reference never widens what the sender or the bot may read.
/// </summary>
public sealed partial class RunService
{
    #region Private Methods

    /// <summary>Why the references cannot be parts of this message, before any of them is resolved.</summary>
    private static string? FindReferenceProblem(string text, IReadOnlyList<MessageReferenceRequest> references)
    {
        if (references.Count == 0)
        {
            return null;
        }

        if (references.Any(reference => reference is null))
        {
            return "A reference is a bot or a conversation.";
        }

        var lastEnd = 0;

        foreach (var reference in references.OrderBy(reference => reference.Start))
        {
            if (reference.Kind is not (MessageReferenceKinds.Bot or MessageReferenceKinds.Conversation))
            {
                return "A reference is a bot or a conversation.";
            }

            if (reference.Start < 0 || reference.Length <= 0 || reference.Start > text.Length - reference.Length)
            {
                return "A reference does not match the message text.";
            }

            if (reference.Start < lastEnd)
            {
                return "Two references overlap.";
            }

            lastEnd = reference.Start + reference.Length;
        }

        return null;
    }

    /// <summary>
    /// The message's parts with each chip replaced by its part, in the order the chips stand in the text. A bot must
    /// be one the sender can message, and a conversation one the sender can see; either answer is the same for an id
    /// that does not exist, so a refusal says nothing about another space.
    /// </summary>
    private async Task<ReferencedParts> ResolveReferences(
        string text,
        IReadOnlyList<MessageReferenceRequest> references,
        CancellationToken cancellationToken)
    {
        List<MessagePart> parts = [];
        var cursor = 0;

        foreach (var reference in references.OrderBy(reference => reference.Start))
        {
            var resolution = reference.Kind switch
            {
                MessageReferenceKinds.Bot => await ResolveMentionedBot(reference.Id, cancellationToken),
                _ => await ResolveReferencedConversation(reference.Id, cancellationToken),
            };

            if (resolution.Problem is { } problem)
            {
                return new ReferencedParts(null, problem);
            }

            if (resolution.Part is not { } part)
            {
                return new ReferencedParts(null, "A reference could not be read.");
            }

            if (reference.Start > cursor)
            {
                AddWords(parts, text[cursor..reference.Start]);
            }

            parts.Add(part);
            cursor = reference.Start + reference.Length;
        }

        if (cursor < text.Length)
        {
            AddWords(parts, text[cursor..]);
        }

        return new ReferencedParts(parts, null);
    }

    private async Task<ReferenceResolution> ResolveMentionedBot(Guid botId, CancellationToken cancellationToken)
    {
        var bot = await bots.FindMessageableBot(botId, cancellationToken);
        return bot is not null
            ? new ReferenceResolution(new BotMentionPart(bot.Id, bot.Name), null)
            : new ReferenceResolution(null, "You cannot mention a bot you cannot message.");
    }

    private async Task<ReferenceResolution> ResolveReferencedConversation(
        Guid threadId,
        CancellationToken cancellationToken)
    {
        var thread = await threads.FindThread(threadId, cancellationToken);

        if (thread is null)
        {
            return new ReferenceResolution(null, "You cannot reference a conversation you cannot see.");
        }

        var bot = await bots.FindBot(thread.BotId, cancellationToken);
        var title = string.IsNullOrWhiteSpace(thread.Title) ? bot?.Name ?? "A conversation" : thread.Title.Trim();
        var recent = await messages.ListLatestMessages(
            thread.Id,
            ThreadReference.MessagesToRead,
            cancellationToken,
            conversationOnly: true);
        var reading = ThreadReference.Read(recent);
        return new ReferenceResolution(
            new ThreadReferencePart(thread.Id, title, reading.Excerpt, reading.CutoffMessageId, reading.Cut),
            null);
    }

    private static void AddWords(List<MessagePart> parts, string text)
    {
        if (text.Length > 0)
        {
            parts.Add(new TextPart(text));
        }
    }

    #endregion

    #region Nested Types

    private sealed record ReferenceResolution(MessagePart? Part, string? Problem);

    private sealed record ReferencedParts(IReadOnlyList<MessagePart>? Parts, string? Problem);

    #endregion
}
