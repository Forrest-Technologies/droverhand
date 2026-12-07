namespace Drover.Engine.Initiative;

/// <summary>
/// The words of a morning brief. The headings are Drover's own and fixed. The lines under them are plain text a pass or
/// the plan wrote, one to a line, never instructions. A brief with nothing under any heading is not a message.
/// </summary>
public static class OutreachBrief
{
    #region Private Fields

    private const string Greeting = "Your morning brief.";

    #endregion

    #region Public Methods

    /// <summary>
    /// The brief as one message, or null when every section is empty: a day with nothing to say sends nothing. The
    /// lines come already flattened and cut by whoever made them.
    /// </summary>
    public static string? Compose(
        IReadOnlyList<string> today,
        IReadOnlyList<string> needsYou,
        IReadOnlyList<string> prepared,
        IReadOnlyList<string> suggestions)
    {
        if (today.Count + needsYou.Count + prepared.Count + suggestions.Count == 0)
        {
            return null;
        }

        var text = new StringBuilder(Greeting);
        Section(text, "Today", today);
        Section(text, "Needs you", needsYou);
        Section(text, "Prepared overnight", prepared);
        Section(text, "Suggestions", suggestions);
        return text.ToString();
    }

    /// <summary>How long a call has waited, in words a line can hold: "3 hours", "40 minutes", "2 days".</summary>
    public static string Waited(TimeSpan span) => span switch
    {
        { TotalDays: >= 2 } => $"{(int)span.TotalDays} days",
        { TotalHours: >= 2 } => $"{(int)span.TotalHours} hours",
        { TotalMinutes: >= 2 } => $"{(int)span.TotalMinutes} minutes",
        _ => "a moment",
    };

    #endregion

    #region Private Methods

    private static void Section(StringBuilder text, string heading, IReadOnlyList<string> lines)
    {
        if (lines.Count == 0)
        {
            return;
        }

        text.Append("\n\n").Append(heading);

        foreach (var line in lines)
        {
            text.Append("\n- ").Append(line);
        }
    }

    #endregion
}
