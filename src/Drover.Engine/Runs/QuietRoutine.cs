namespace Drover.Engine.Runs;

/// <summary>The final response convention for a routine that only opens a conversation when needed.</summary>
internal static class QuietRoutine
{
    #region Private Fields

    private const string SilentReply = "NO_RESPONSE";

    #endregion

    #region Properties

    public static string Instructions =>
        $"""
        This scheduled routine only opens a conversation when you have something to report.
        Follow the prompt's criteria for what to report. If it gives no criteria, report material findings
        and any check you could not complete. If the check succeeds and there is nothing to report,
        return exactly {SilentReply} as your entire final reply.
        """;

    #endregion

    #region Public Methods

    public static bool IsSilentReply(Message message) =>
        message.Role is MessageRole.Assistant
        && message.Parts.All(part => part is TextPart or ReasoningPart)
        && string.Concat(message.Parts.OfType<TextPart>().Select(part => part.Text)).Trim() == SilentReply;

    #endregion
}
