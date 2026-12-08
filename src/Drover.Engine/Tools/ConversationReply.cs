namespace Drover.Engine.Tools;

/// <summary>Lets a bot choose the message that its answer quotes in the current conversation.</summary>
internal static class ConversationReply
{
    #region Constants

    public const string Name = "conversation.reply_to";

    private const string MessageId = "message_id";

    private const string BeforeMessageId = "before_message_id";

    private const string Unavailable = "This message cannot be replied to.";

    private const int PageSize = 20;

    #endregion

    #region Public Methods

    public static BuiltinTool Tool() =>
        new(
            Name,
            "Reply to a message",
            """
            Show a clickable quote above your answer when replying to a specific message. Call with message_id to
            select it, then answer normally. Omit it to list IDs and quoted excerpts. Use before_message_id to page back.
            """,
            JsonElement.Parse(
                """
                {"type":"object","properties":{
                  "message_id":{"type":"string"},
                  "before_message_id":{"type":"string"}
                },"additionalProperties":false}
                """),
            ToolSensitivity.Read,
            Choose)
        {
            Risk = ToolRisk.Contained,
            IsIdempotent = true,
        };

    public static Guid? SelectedMessage(JsonElement result) =>
        result.ValueKind is JsonValueKind.Object && result.TryGetProperty(MessageId, out var value)
            && value.ValueKind is JsonValueKind.String && value.TryGetGuid(out var id) ? id : null;

    #endregion

    #region Private Methods

    private static Task<JsonElement> Choose(BuiltinToolCall call, CancellationToken cancellationToken) =>
        call.Tenant.Transact(
            async services =>
            {
                var messages = services.GetRequiredService<MessageRepository>();
                if (call.ThreadId is not { } threadId || call.IsDelegated
                    || await messages.GetThread(threadId, cancellationToken) is not { } thread)
                {
                    throw new BuiltinToolException("A message can be quoted only in the current conversation.");
                }

                var target = ReadId(call.Arguments, MessageId);
                var before = ReadId(call.Arguments, BeforeMessageId);
                if (target is { } targetId)
                {
                    await ReadSource(messages, thread, targetId, call.RunId, cancellationToken);
                    return JsonSerializer.SerializeToElement(new { message_id = targetId });
                }

                var recent = before is { } oldest
                    ? await messages.ListMessagesBefore(thread.Id,
                        await ReadSource(messages, thread, oldest, call.RunId, cancellationToken), PageSize, cancellationToken)
                    : await messages.ListLatestMessages(thread.Id, PageSize, cancellationToken, conversationOnly: true);
                return JsonSerializer.SerializeToElement(new
                {
                    messages = recent.Where(message => IsEarlier(thread, message, call.RunId))
                        .Select(message => new
                        {
                            message_id = message.Id,
                            from = message.Role is MessageRole.User ? "person" : "bot",
                            excerpt = QuoteExcerpt.Of(message.ToResponse(), call.Redact),
                        }),
                });
            },
            cancellationToken);

    private static async Task<Message> ReadSource(
        MessageRepository messages, ChatThread thread, Guid id, Guid runId, CancellationToken cancellationToken)
    {
        var source = await messages.FindMessage(id, cancellationToken);
        return source is not null && IsEarlier(thread, source, runId)
            ? source
            : throw new BuiltinToolException(Unavailable);
    }

    private static bool IsEarlier(ChatThread thread, Message source, Guid runId) =>
        ConversationQuotes.CanQuote(thread, source) && !(source.Role is MessageRole.Assistant && source.RunId == runId);

    private static Guid? ReadId(JsonElement arguments, string name)
    {
        if (arguments.ValueKind is not JsonValueKind.Object || !arguments.TryGetProperty(name, out var value))
        {
            return null;
        }

        return value.ValueKind is JsonValueKind.String && value.TryGetGuid(out var id)
            ? id
            : throw new BuiltinToolException(Unavailable);
    }

    #endregion
}
