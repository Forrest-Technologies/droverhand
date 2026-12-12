namespace Drover.Engine.Runs;

/// <summary>Fold only adjacent, unambiguous repeats in the outgoing copy, before estimating or retrying it.</summary>
internal static class RepeatedToolResults
{
    #region Private Fields

    private const int MinimumBytes = 512;

    private static readonly JsonElement repeated =
        JsonSerializer.SerializeToElement("[Output omitted: identical JSON on the next call.]");

    #endregion

    #region Public Methods

    public static ModelChatRequest Fold(ModelChatRequest request, int keepRecent)
    {
        var messages = request.Messages;
        var keepFrom = messages.Count - Math.Max(1, keepRecent);
        ModelChatMessage[]? copy = null;

        for (var i = 1; i < keepFrom && i + 2 < messages.Count; i++)
        {
            if (Result(messages[i]) is not { } result
                || Call(messages[i - 1], result) is not { } call
                || Result(messages[i + 2]) is not { } output
                || Call(messages[i + 1], output) is not { } next
                || next.CallId == call.CallId || next.Name != call.Name
                || !Repeats(call, result, next, output))
            {
                continue;
            }

            copy ??= [.. messages];
            copy[i] = messages[i] with { Contents = [result with { Result = repeated }] };
        }

        return copy is null ? request : request with { Messages = copy };
    }

    #endregion

    #region Private Methods

    private static ModelToolResult? Result(ModelChatMessage message) =>
        message is { Role: "tool", Contents: [ModelToolResult { HasError: false, Citations.Count: 0 } result] }
            ? result
            : null;

    private static ModelToolCall? Call(ModelChatMessage message, ModelToolResult result)
    {
        if (message.Role != "assistant")
        {
            return null;
        }

        ModelToolCall? found = null;
        foreach (var part in message.Contents)
        {
            if (part is ModelText or ModelReasoning)
            {
                continue;
            }

            if (found is not null || part is not ModelToolCall call || call.CallId != result.CallId)
            {
                return null;
            }

            found = call;
        }

        return found;
    }

    private static bool Repeats(
        ModelToolCall call,
        ModelToolResult result,
        ModelToolCall next,
        ModelToolResult output)
    {
        var json = JsonMarshal.GetRawUtf8Value(result.Result);
        return json.Length >= MinimumBytes
            && JsonMarshal.GetRawUtf8Value(call.Arguments).SequenceEqual(JsonMarshal.GetRawUtf8Value(next.Arguments))
            && json.SequenceEqual(JsonMarshal.GetRawUtf8Value(output.Result));
    }

    #endregion
}
