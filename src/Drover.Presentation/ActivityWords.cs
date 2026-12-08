namespace Drover.Ui;

/// <summary>A call that was answered somewhere else before a bulk answer reached it.</summary>
/// <param name="Approved">True when it was approved, false when it was denied, null when the decision could not be read.</param>
/// <param name="By">Who answered it, when <paramref name="Approved"/> is known.</param>
public sealed record ActivityElsewhere(bool? Approved, string By);

/// <summary>
/// The Activity screen in words: a run's outcome, how it started, and what a bulk answer came to.
/// </summary>
public static class ActivityWords
{
    #region Public Methods

    /// <summary>
    /// The outcome first. A failure names its cause as a sentence: "Failed: The model did not answer."
    /// </summary>
    public static string Outcome(string status, string? cause = null)
    {
        if (status == "failed")
        {
            return cause?.Trim() is { Length: > 0 } text ? $"Failed: {AsSentence(text)}" : "Failed";
        }

        return status switch
        {
            "completed" => "Finished",
            "cancelled" => "Cancelled",
            "waiting" => "Waiting",
            _ => "Working",
        };
    }

    /// <summary>
    /// How the run started: "You asked", "Routine: Every weekday at 08:00", "Called from outside",
    /// "Scout handed it over", or "On its own".
    /// </summary>
    public static string Started(string started, string? routineName = null, string? handedBy = null) => started switch
    {
        "schedule" when routineName is { Length: > 0 } name => $"Routine: {name}",
        "schedule" => "A routine",
        "call" => "Called from outside",
        "message" => "You asked",
        "delegation" when handedBy is { Length: > 0 } name => $"{name} handed it over",
        "delegation" => "A bot handed it over",
        "initiative" => "On its own",
        _ => "Started another way",
    };

    /// <summary>The row's one line: who, how it started, and the first line of what was asked.</summary>
    public static string Line(string botName, string started, string? asked)
    {
        var first = RoutineWords.FirstLine(asked ?? string.Empty);
        return first.Length == 0 ? $"{botName}. {started}" : $"{botName}. {started}: {first}";
    }

    /// <summary>When it started, and how long it took once it has ended.</summary>
    public static string Timing(string moment, TimeSpan? took) =>
        took is { } duration ? $"{moment}, took {Words.Duration(duration)}" : moment;

    /// <summary>What a screen reader reads for a run: its outcome, then its line.</summary>
    public static string RunName(string outcome, string line) => $"{outcome}, {line}";

    /// <summary>"Sample bot asks to run a command."</summary>
    public static string Approval(string botName, string ask) => $"{botName} asks to {ask}";

    /// <summary>A takeover, which is opened in the conversation rather than approved here.</summary>
    public static string Takeover(string botName) => $"{botName} asks you to take over its screen";

    /// <summary>A secret, which is typed in the conversation rather than approved here.</summary>
    public static string Secret(string botName) => $"{botName} asks you to type a value on the screen";

    /// <summary>The checkbox for one waiting call: "Select: Sample bot asks to run a command".</summary>
    public static string Select(string sentence) => $"Select: {sentence}";

    /// <summary>Runs that arrived while the list was being read: "Show 3 new runs".</summary>
    public static string NewRuns(int count) => $"Show {Words.Count(count, "new run")}";

    /// <summary>The confirmation's title: "Approve 2 calls?"</summary>
    public static string Confirm(bool approve, int count) =>
        $"{(approve ? "Approve" : "Deny")} {Words.Count(count, "call")}?";

    /// <summary>
    /// What a bulk answer came to. "2 approved. 1 was already denied by Pat."
    /// <paramref name="notSent"/> were still waiting when the answer stopped, so they were not sent.
    /// </summary>
    public static string BulkResult(bool approved, int completed, IReadOnlyList<ActivityElsewhere> elsewhere, int notSent = 0)
    {
        List<string> parts = [];

        if (completed > 0)
        {
            parts.Add($"{completed.ToString("N0", CultureInfo.InvariantCulture)} {(approved ? "approved" : "denied")}.");
        }

        foreach (var group in elsewhere.GroupBy(item => (item.Approved, item.By)))
        {
            parts.Add(Already(group.Key.Approved, group.Count(), group.Key.By));
        }

        if (notSent > 0)
        {
            var number = notSent.ToString("N0", CultureInfo.InvariantCulture);
            parts.Add(notSent == 1 ? "1 was not sent." : $"{number} were not sent.");
        }

        return string.Join(' ', parts);
    }

    #endregion

    #region Private Methods

    private static string AsSentence(string text)
    {
        var trimmed = text.Trim();
        return trimmed.EndsWith('.') || trimmed.EndsWith('?') || trimmed.EndsWith('!') ? trimmed : $"{trimmed}.";
    }

    private static string Already(bool? approved, int count, string person)
    {
        var number = count.ToString("N0", CultureInfo.InvariantCulture);

        if (approved is not { } yes)
        {
            return count == 1 ? "1 was already answered." : $"{number} were already answered.";
        }

        var verb = yes ? "approved" : "denied";
        return count == 1
            ? $"1 was already {verb} by {person}."
            : $"{number} were already {verb} by {person}.";
    }

    #endregion
}
