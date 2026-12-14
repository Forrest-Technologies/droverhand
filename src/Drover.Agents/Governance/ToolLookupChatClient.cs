namespace Drover.Agents.Governance;

/// <summary>
/// Sits next to the model. The model is sent the listed tools and the lookup tools only; the framework above keeps
/// every tool, wrapped by the function middleware, so a call to any of them passes the gate. A <c>tools_use</c> call
/// in the model's answer becomes the call to the real tool before anything else reads it, so the function loop, the
/// gate, the stored history and every event see the real tool. On the way down, a stored call to a tool that is not listed is written back as the <c>tools_use</c> call the model
/// made, so the model is never shown a call to a tool it was not given.
/// </summary>
public sealed class ToolLookupChatClient(IChatClient inner, ToolLookup lookup) : DelegatingChatClient(inner)
{
    #region Overrides

    public override async Task<ChatResponse> GetResponseAsync(
        IEnumerable<ChatMessage> messages,
        ChatOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        var response = await base.GetResponseAsync(Disguise(messages), Listed(options), cancellationToken);

        foreach (var message in response.Messages)
        {
            message.Contents = Resolve(message.Contents);
        }

        return response;
    }

    public override async IAsyncEnumerable<ChatResponseUpdate> GetStreamingResponseAsync(
        IEnumerable<ChatMessage> messages,
        ChatOptions? options = null,
        [EnumeratorCancellation] CancellationToken cancellationToken = default)
    {
        await foreach (var update in base.GetStreamingResponseAsync(Disguise(messages), Listed(options), cancellationToken))
        {
            update.Contents = Resolve(update.Contents);
            yield return update;
        }
    }

    #endregion

    #region Private Methods

    private ChatOptions? Listed(ChatOptions? options)
    {
        if (options?.Tools is not { } tools || !tools.Any(tool => lookup.Holds(tool.Name)))
        {
            return options;
        }

        var listed = options.Clone();
        listed.Tools = [.. tools.Where(tool => !lookup.Holds(tool.Name))];
        return listed;
    }

    private IList<AIContent> Resolve(IList<AIContent> contents) =>
        contents.Any(content => content is FunctionCallContent { Name: ToolLookup.UseName })
            ? [.. contents.Select(content => content is FunctionCallContent call && lookup.Resolve(call) is { } real ? real : content)]
            : contents;

    /// <summary>Copies only the messages that change; the history the caller holds is never altered.</summary>
    private List<ChatMessage> Disguise(IEnumerable<ChatMessage> messages) =>
    [
        .. messages.Select(message => message.Contents.Any(IsHeld)
            ? new ChatMessage(message.Role, [.. message.Contents.Select(content => IsHeld(content) ? lookup.Disguise((FunctionCallContent)content) : content)])
            {
                AuthorName = message.AuthorName,
                CreatedAt = message.CreatedAt,
                MessageId = message.MessageId,
                AdditionalProperties = message.AdditionalProperties,
                RawRepresentation = message.RawRepresentation,
            }
            : message),
    ];

    private bool IsHeld(AIContent content) => content is FunctionCallContent call && lookup.Holds(call.Name);

    #endregion
}
