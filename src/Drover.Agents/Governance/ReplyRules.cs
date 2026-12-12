namespace Drover.Agents.Governance;

/// <summary>
/// Chat-client middleware for a bot's rules about its replies. It sits between the framework's tool loop and the
/// model, so it sees each model call's answer before the framework stores it and before the run streams it on.
/// When the bot has a rule about replies, the answer is held back until it is complete: nothing a rule forbids is
/// shown, even for a moment, and nothing of it is stored. A bot with no such rule streams exactly as before.
/// A tool call the model writes is passed on only as the bot's rules leave its arguments, with or without a rule
/// about replies. The governor decides; this class only holds the text and puts back what the governor allows.
/// </summary>
public sealed class ReplyRules(IChatClient inner, IRunGovernor governor) : DelegatingChatClient(inner)
{
    #region Overrides

    public override async Task<ChatResponse> GetResponseAsync(
        IEnumerable<ChatMessage> messages,
        ChatOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        var response = await base.GetResponseAsync(messages, options, cancellationToken);
        var holds = await governor.HoldsReplies(cancellationToken);

        foreach (var message in response.Messages)
        {
            await RuleOnCalls(message.Contents, cancellationToken);

            if (holds)
            {
                message.Contents = await Rule(message.Contents, cancellationToken);
            }
        }

        return response;
    }

    public override async IAsyncEnumerable<ChatResponseUpdate> GetStreamingResponseAsync(
        IEnumerable<ChatMessage> messages,
        ChatOptions? options = null,
        [EnumeratorCancellation] CancellationToken cancellationToken = default)
    {
        if (!await governor.HoldsReplies(cancellationToken))
        {
            await foreach (var update in base.GetStreamingResponseAsync(messages, options, cancellationToken))
            {
                await RuleOnCalls(update.Contents, cancellationToken);
                yield return update;
            }

            yield break;
        }

        // Held back: the whole answer is collected first, so a rule sees complete text and decides before any of
        // it leaves this server.
        List<ChatResponseUpdate> held = [];
        StringBuilder? text = null;
        StringBuilder? reasoning = null;

        await foreach (var update in base.GetStreamingResponseAsync(messages, options, cancellationToken))
        {
            await RuleOnCalls(update.Contents, cancellationToken);
            AccumulateSaid(update.Contents, ref text, ref reasoning);
            held.Add(update);
        }

        if (held.Count == 0)
        {
            yield break;
        }

        // One update carries everything that is said. The originals keep their identity and metadata, while
        // non-text content such as tool calls and usage stays in its original order.
        var said = await RuleSaid(text?.ToString(), reasoning?.ToString(), cancellationToken);
        var first = held[0];
        yield return new ChatResponseUpdate(first.Role, said)
        {
            MessageId = first.MessageId,
            ResponseId = first.ResponseId,
            ModelId = first.ModelId,
            CreatedAt = first.CreatedAt,
            AuthorName = first.AuthorName,
        };

        foreach (var update in held)
        {
            update.Contents = WithoutSaid(update.Contents, null);
            yield return update;
        }
    }

    #endregion

    #region Private Methods

    // A tool call the model wrote is passed on only as the bot's rules leave it, so the text a rule removes is
    // never in an event, a stored message, an approval, or what the model is shown again.
    private async Task RuleOnCalls(IList<AIContent> contents, CancellationToken cancellationToken)
    {
        for (var index = 0; index < contents.Count; index++)
        {
            if (contents[index] is not FunctionCallContent call)
            {
                continue;
            }

            var written = MessageParts.ToJson(call.Arguments);
            var left = await governor.RuleOnCallArguments(call.CallId, call.Name, written, cancellationToken);

            if (left.ValueKind is JsonValueKind.Object && !JsonElement.DeepEquals(left, written))
            {
                call.Arguments = left.EnumerateObject().ToDictionary(argument => argument.Name, argument => (object?)argument.Value);
            }
        }
    }

    private static bool IsSaid(AIContent content) => content is TextContent or TextReasoningContent;

    // Text and reasoning are each ruled on as one whole, so a match split across pieces is still a match. What is
    // not said, such as a tool call, is left for the tool gate.
    private async Task<IList<AIContent>> Rule(IList<AIContent> contents, CancellationToken cancellationToken)
    {
        StringBuilder? text = null;
        StringBuilder? reasoning = null;
        AccumulateSaid(contents, ref text, ref reasoning);

        return WithoutSaid(
            contents,
            await RuleSaid(text?.ToString(), reasoning?.ToString(), cancellationToken));
    }

    private static void AccumulateSaid(
        IList<AIContent> contents,
        ref StringBuilder? text,
        ref StringBuilder? reasoning)
    {
        for (var index = 0; index < contents.Count; index++)
        {
            switch (contents[index])
            {
                case TextContent said:
                    (text ??= new StringBuilder()).Append(said.Text);
                    break;
                case TextReasoningContent thought:
                    (reasoning ??= new StringBuilder()).Append(thought.Text);
                    break;
            }
        }
    }

    private async Task<IList<AIContent>> RuleSaid(
        string? text,
        string? reasoning,
        CancellationToken cancellationToken)
    {
        List<AIContent> ruled = [];

        if (reasoning is { Length: > 0 })
        {
            ruled.Add(new TextReasoningContent(await governor.RuleOnReply(reasoning, cancellationToken)));
        }

        if (text is { Length: > 0 })
        {
            ruled.Add(new TextContent(await governor.RuleOnReply(text, cancellationToken)));
        }

        return ruled;
    }

    private static IList<AIContent> WithoutSaid(IList<AIContent> contents, IList<AIContent>? prefix)
    {
        var saidCount = 0;

        for (var index = 0; index < contents.Count; index++)
        {
            if (IsSaid(contents[index]))
            {
                saidCount++;
            }
        }

        if (saidCount == 0 && prefix is null)
        {
            return contents;
        }

        var prefixCount = prefix?.Count ?? 0;
        List<AIContent> left = [];
        left.EnsureCapacity(prefixCount + contents.Count - saidCount);

        if (prefix is not null)
        {
            for (var index = 0; index < prefix.Count; index++)
            {
                left.Add(prefix[index]);
            }
        }

        for (var index = 0; index < contents.Count; index++)
        {
            if (!IsSaid(contents[index]))
            {
                left.Add(contents[index]);
            }
        }

        return left;
    }

    #endregion
}
