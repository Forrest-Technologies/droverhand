namespace Drover.Agents.History;

/// <summary>
/// Translates between the framework's messages and Drover's message parts. Conversation content is Drover's data, so
/// only what Drover's part schema can hold is stored: text, reasoning, the sources a reply cites, tool calls, tool
/// results, bot mentions, thread references, handoff notes, and the body of a call that started a routine. Sources are
/// shown to people and not given back to a model. A thread reference's excerpt and a call's body are quoted reference
/// data, never instructions. Approval requests and responses are working state; they live in the session and in
/// <c>tool_calls</c>, not in messages.
/// </summary>
public static class MessageParts
{
    #region Public Methods

    /// <summary>
    /// The message as the model reads it. A handoff note is a user-role turn holding quoted reference data, so a
    /// request whose first row is a note does not open with an assistant turn. A file part a person sent becomes what
    /// <paramref name="files"/> holds for it, and a line saying it could not be opened when it holds nothing. A file
    /// part in a bot's reply is a file the bot shared: the call that shared it and its result already say so, and its
    /// content is not given back. A thread reference is quoted only when <paramref name="readableThreads"/> names it,
    /// so a later reader of a shared thread never receives a conversation it cannot see.
    /// </summary>
    public static ChatMessage ToChatMessage(
        this Message message,
        IReadOnlyDictionary<Guid, FileForModel>? files = null,
        IReadOnlySet<Guid>? readableThreads = null) =>
        new(
            CarriesHandoff(message) ? ChatRole.User : ToChatRole(message.Role),
            [
                .. message.Parts.OrderBy(part => part is QuotePart ? 0 : 1)
                    .Where(part => message.Role is not MessageRole.Assistant || !IsFile(part))
                    .SelectMany(part => ToContents(part, files, readableThreads)),
            ])
        {
            MessageId = message.Id.ToString("N"),
            CreatedAt = message.CreatedAt,
        };

    /// <summary>The ids of the files people sent in the messages, each once. A file a bot shared is not given to a model.</summary>
    public static IReadOnlyCollection<Guid> FileIds(this IEnumerable<Message> messages) =>
    [
        .. messages
            .Where(message => message.Role is not MessageRole.Assistant)
            .SelectMany(message => message.Parts)
            .Select(part => part switch
            {
                ImagePart image => image.FileId,
                FilePart file => file.FileId,
                _ => Guid.Empty,
            })
            .Where(id => id != Guid.Empty)
            .Distinct(),
    ];

    /// <summary>
    /// Null when the message holds nothing Drover stores. A model's reply keeps the id its model call gave it
    /// (<paramref name="keepReplyId"/>), so the row has the id the run's events already named, and the
    /// <paramref name="model"/> that wrote it.
    /// </summary>
    public static Message? ToMessage(
        this ChatMessage message,
        Guid runId,
        Guid botId,
        Guid principalUserId,
        bool keepReplyId = false,
        string? model = null)
    {
        var parts = Joined(message.Contents.SelectMany(content => ToParts(content, runId)));

        if (parts.Count == 0)
        {
            return null;
        }

        var role = ToMessageRole(message.Role);
        return new Message
        {
            Id = keepReplyId && role is MessageRole.Assistant && Guid.TryParseExact(message.MessageId, "N", out var replyId)
                ? replyId
                : Guid.CreateVersion7(),
            Role = role,
            RunId = runId,
            AuthorBotId = role is MessageRole.Assistant ? botId : null,
            AuthorUserId = role is MessageRole.User ? principalUserId : null,
            Parts = parts,
            Model = role is MessageRole.Assistant ? model : null,
            CreatedAt = DateTimeOffset.UtcNow,
        };
    }

    public static JsonElement ToJson(object? value) =>
        value is JsonElement element ? element : JsonSerializer.SerializeToElement(value, AIJsonUtilities.DefaultOptions);

    #endregion

    #region Private Methods

    private static bool IsFile(MessagePart part) => part is ImagePart or FilePart;

    private static bool CarriesHandoff(Message message) => message.Parts.Any(part => part is HandoffPart);

    private static IEnumerable<AIContent> ToContents(
        MessagePart part,
        IReadOnlyDictionary<Guid, FileForModel>? files,
        IReadOnlySet<Guid>? readableThreads) => part switch
        {
            ImagePart image => ToContents(image.FileId, image.Name ?? "a picture", files),
            FilePart file => ToContents(file.FileId, file.Name, files),
            _ => ToContent(part, readableThreads) is { } content ? [content] : [],
        };

    private static IEnumerable<AIContent> ToContents(Guid fileId, string name, IReadOnlyDictionary<Guid, FileForModel>? files)
    {
        if (files is null || !files.TryGetValue(fileId, out var given))
        {
            yield return new TextContent($"[The person attached {name} here. It could not be opened.]");
            yield break;
        }

        yield return new TextContent(given.Text);

        foreach (var image in given.Images ?? [])
        {
            yield return new DataContent(image.Data, image.MediaType);
        }
    }

    private static AIContent? ToContent(MessagePart part, IReadOnlySet<Guid>? readableThreads) => part switch
    {
        TextPart text => new TextContent(text.Text),
        QuotePart quote => new TextContent(QuoteText(quote)),
        ReasoningPart reasoning => new TextReasoningContent(reasoning.Text),
        ToolCallPart call => new FunctionCallContent(call.CallId, call.ToolName, ToArguments(call.Arguments)),
        ToolResultPart result => ToolResult(result.CallId, result.Result, result.IsError),
        HandoffPart handoff => new TextContent(HandoffReference.Text(handoff)),
        BotMentionPart mention => new TextContent($"@{mention.BotName}"),
        ThreadReferencePart reference => new TextContent(
            ThreadReference.DescribeForModel(reference, readableThreads?.Contains(reference.ThreadId) ?? false)),
        CallBodyPart body => new TextContent(body.DescribeForModel()),
        EmailBodyPart email => new TextContent(email.DescribeForModel()),
        _ => null,
    };

    private static string QuoteText(QuotePart quote)
    {
        var lines = quote.Excerpt.Replace("\r", string.Empty, StringComparison.Ordinal).Split('\n');
        var excerpt = string.Join("\n", lines.Select(line => $"> {line}"));
        return $"Replying to {quote.AuthorLabel}'s earlier message, quoted for reference:\n{excerpt}";
    }

    // A model streams its reasoning in small pieces, and a message can hold them one by one. Pieces next to each other
    // are one thought, stored as one text, exactly as streamed; reasoning on either side of anything else stays apart.
    private static List<MessagePart> Joined(IEnumerable<MessagePart> parts)
    {
        List<MessagePart> joined = [];
        foreach (var part in parts)
        {
            if (part is ReasoningPart next && joined is [.., ReasoningPart last])
            {
                joined[^1] = new ReasoningPart($"{last.Text}{next.Text}");
                continue;
            }

            joined.Add(part);
        }

        return joined;
    }

    public static FunctionResultContent ToolResult(string callId, JsonElement result, bool isError) =>
        new(callId, result) { Exception = isError ? new InvalidOperationException("Tool execution failed.") : null };

    private static IEnumerable<MessagePart> ToParts(AIContent content, Guid runId) =>
        content is TextContent text
            ? [.. text.Text is { Length: > 0 } words ? [new TextPart(words)] : Array.Empty<MessagePart>(), .. Sources(text)]
            : ToPart(content, runId) is { } part ? [part] : [];

    // A citation is the provider's word for where a reply came from. Only a web address is kept, so a source can never
    // lead anywhere but a browser.
    private static IEnumerable<SourcePart> Sources(AIContent content) =>
        (content.Annotations ?? [])
            .OfType<CitationAnnotation>()
            .Where(citation => citation.Url is { IsAbsoluteUri: true, Scheme: "http" or "https" })
            .Select(citation => new SourcePart(citation.Url!, string.IsNullOrWhiteSpace(citation.Title) ? null : citation.Title.Trim()));

    private static MessagePart? ToPart(AIContent content, Guid runId) => content switch
    {
        TextReasoningContent { Text.Length: > 0 } reasoning => new ReasoningPart(reasoning.Text),
        FunctionCallContent call => new ToolCallPart(
            ToolCallIds.For(runId, call.CallId),
            call.CallId,
            call.Name,
            ToJson(call.Arguments ?? new Dictionary<string, object?>())),
        FunctionResultContent result => new ToolResultPart(
            ToolCallIds.For(runId, result.CallId),
            result.CallId,
            result.Exception is not null,
            ToJson(result.Result)),
        _ => null,
    };

    private static Dictionary<string, object?> ToArguments(JsonElement arguments) =>
        arguments.ValueKind is JsonValueKind.Object
            ? arguments.EnumerateObject().ToDictionary(property => property.Name, property => (object?)property.Value.Clone())
            : [];

    private static ChatRole ToChatRole(MessageRole role) => role switch
    {
        MessageRole.System => ChatRole.System,
        MessageRole.User => ChatRole.User,
        MessageRole.Assistant => ChatRole.Assistant,
        _ => ChatRole.Tool,
    };

    private static MessageRole ToMessageRole(ChatRole role)
    {
        if (role == ChatRole.System)
        {
            return MessageRole.System;
        }

        if (role == ChatRole.User)
        {
            return MessageRole.User;
        }

        return role == ChatRole.Tool ? MessageRole.Tool : MessageRole.Assistant;
    }

    #endregion
}
