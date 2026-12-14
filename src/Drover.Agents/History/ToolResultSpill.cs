namespace Drover.Agents.History;

/// <summary>
/// Gives the model the opening and the end of a long result of this run's own tools, with a note to read the rest
/// through <c>tool_result_read</c>. Without this, one long result (a command's output, a fetched page, a large list) is
/// sent again on every later model call of its run. It is decided once per result, from the result alone, so the model
/// sees the same version on every call: nothing it has read is changed afterwards, which keeps a provider's prompt cache
/// and any reasoning bound to earlier messages valid. Only the outgoing copy changes: the stored message and the
/// <c>tool_calls</c> row keep the whole result, which is what the reader reads.
/// </summary>
public static class ToolResultSpill
{
    #region Constants

    /// <summary>How much of a long result's opening the model reads at once.</summary>
    public const int HeadCharacters = 6_000;

    /// <summary>How much of a long result's end the model reads at once: a command's error is often in its last lines.</summary>
    public const int TailCharacters = 2_000;

    #endregion

    #region Public Methods

    /// <summary>
    /// The message with every tool result longer than <paramref name="limit"/> characters cut to its opening and end and
    /// a note on how to read the rest. The same message when none is that long, or when <paramref name="limit"/> is zero
    /// or less.
    /// </summary>
    public static ChatMessage Spill(ChatMessage message, int limit)
    {
        if (limit <= 0 || !message.Contents.Any(content => content is FunctionResultContent result && EarlierToolResults.Text(result).Length > limit))
        {
            return message;
        }

        var spilled = message.Clone();
        spilled.Contents = [.. message.Contents.Select(content => content is FunctionResultContent result && EarlierToolResults.Text(result) is { } text && text.Length > limit
            ? new FunctionResultContent(result.CallId, Note(result.CallId, text, limit)) { Exception = result.Exception }
            : content)];
        return spilled;
    }

    #endregion

    #region Private Methods

    private static string Note(string callId, string text, int limit)
    {
        var head = Math.Min(HeadCharacters, limit * 3 / 4);
        var tail = Math.Min(TailCharacters, limit / 4);
        return $"[This result is {text.Length:N0} characters long. Its first {head:N0} and last {tail:N0} characters are shown. Read the rest with {LookupTools.ReadResultName} and id \"{callId}\": by offset, or with find to get the lines that contain a word. When a tool takes a filter, a limit or a list of fields, ask it for only what you need.]\n{text[..head]}\n[... {text.Length - head - tail:N0} characters left out ...]\n{text[^tail..]}";
    }

    #endregion
}
