namespace Drover.Agents.History;

/// <summary>
/// Shortens what an earlier run's tools returned, on its way to the model. Without this, one long result, such as a
/// list of every record a tool server holds, is sent again on every model call of every later run in the thread. A
/// run reads its own results whole. An earlier result keeps its opening, and the conversation keeps what the bot said
/// about it; the model calls the tool again when it needs the rest. Only the outgoing copy changes: the stored result
/// and the <c>tool_calls</c> row stay whole.
/// </summary>
public static class EarlierToolResults
{
    #region Constants

    /// <summary>How much of a shortened result's opening the model still reads.</summary>
    public const int KeptCharacters = 500;

    #endregion

    #region Public Methods

    /// <summary>
    /// The message with every tool result longer than <paramref name="limit"/> characters cut to its opening and a
    /// note that says so. The same message when none is that long, or when <paramref name="limit"/> is zero or less.
    /// </summary>
    public static ChatMessage Shorten(ChatMessage message, int limit)
    {
        if (limit <= 0 || !message.Contents.Any(content => content is FunctionResultContent result && Text(result).Length > limit))
        {
            return message;
        }

        var shortened = message.Clone();
        shortened.Contents = [.. message.Contents.Select(content => content is FunctionResultContent result && Text(result) is { } text && text.Length > limit
            ? new FunctionResultContent(result.CallId, Note(text, Math.Min(limit, KeptCharacters))) { Exception = result.Exception }
            : content)];
        return shortened;
    }

    #endregion

    #region Private Methods

    private static string Note(string text, int kept) =>
        $"[This result is from an earlier turn. It was {text.Length:N0} characters long; only the first {kept:N0} are shown. Call the tool again if you need the rest.]\n{text[..kept]}";

    /// <summary>A result as the model reads it: a text result without its quotes, anything else as JSON.</summary>
    internal static string Text(FunctionResultContent result) => Text(result.Result);

    /// <summary>A stored or given result as the model reads it: a text result without its quotes, anything else as JSON.</summary>
    internal static string Text(object? result) => result switch
    {
        null => string.Empty,
        string text => text,
        JsonElement { ValueKind: JsonValueKind.String } element => element.GetString() ?? string.Empty,
        JsonElement element => element.GetRawText(),
        var other => JsonSerializer.Serialize(other),
    };

    #endregion
}
