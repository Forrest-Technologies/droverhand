namespace Drover.Presentation.ViewModels;

/// <summary>The Memory section of the bot editor: its words and its choices. The fields write straight to the draft.</summary>
public static class MemorySectionFields
{
    #region Private Fields

    private static readonly string[] strategies = ["summarization", "sliding_window"];

    private static readonly int[] presets = [25, CompactionThreshold.DefaultPercent, 75, 90];

    #endregion

    #region Constants

    /// <summary>The choice that gives the start as a number of tokens instead of a share of the model's context.</summary>
    public const string TokensChoice = "tokens";

    #endregion

    #region Properties

    public static string Note =>
        "With Remember across conversations on, the bot keeps notes on what it learns about each person it talks to.";

    public static string RememberLabel => "Remember across conversations";

    public static string CompactionLabel => "When a conversation grows long";

    public static IReadOnlyList<ChoiceOption> Strategies => [.. strategies.Select(strategy => new ChoiceOption(strategy, BotSummaries.Compaction(strategy)))];

    public static string CompactAtLabel => "Start at";

    public static string CompactAtTokensLabel => "Start at this many tokens";

    public static string KeepRecentLabel => "Always keep the newest messages";

    public static string KeepRecentPlaceholder => CompactionThreshold.DefaultKeepRecentMessages.ToString(CultureInfo.InvariantCulture);

    #endregion

    #region Public Methods

    /// <summary>The shares offered, then a number of tokens. A share set another way, through the API, is listed too, never lost.</summary>
    public static IReadOnlyList<ChoiceOption> StartChoices(BotDraft draft)
    {
        List<int> shares = [.. presets];

        if (!draft.CompactByTokens && int.TryParse(draft.CompactAtPercent.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var other) && !shares.Contains(other))
        {
            shares.Add(other);
            shares.Sort();
        }

        return
        [
            .. shares.Select(share => new ChoiceOption(share.ToString(CultureInfo.InvariantCulture), $"{share}% of the model's context")),
            new ChoiceOption(TokensChoice, "A number of tokens"),
        ];
    }

    public static string StartChoice(BotDraft draft) =>
        draft.CompactByTokens ? TokensChoice : draft.CompactAtPercent.Trim() is { Length: > 0 } share ? share : CompactionThreshold.DefaultPercent.ToString(CultureInfo.InvariantCulture);

    public static void ChooseStart(BotDraft draft, string choice)
    {
        draft.CompactByTokens = choice == TokensChoice;

        if (!draft.CompactByTokens)
        {
            draft.CompactAtPercent = choice;
        }
    }

    /// <summary>What the keep count does, for the strategy the bot has.</summary>
    public static string KeepRecentHint(BotDraft draft) => draft.Compaction is "sliding_window"
        ? "These always reach the model. Older ones are dropped."
        : "These stay as written. Older ones are summarized.";

    /// <summary>
    /// Where shortening starts on the chosen model, said quietly under the choice. Empty while the model's size is not
    /// known, never a guess.
    /// </summary>
    public static string StartHint(BotDraft draft, ModelCapabilitiesResponse? model)
    {
        if (model?.ContextSize is not > 0)
        {
            return string.Empty;
        }

        if (draft.CompactionTokens(model) is not { } tokens)
        {
            return string.Empty;
        }

        if (!draft.CompactByTokens)
        {
            return $"About {BotSummaries.Count(tokens)} tokens on this model.";
        }

        var usable = Math.Max(1L, model.ContextSize.Value - (long)(model.MaxOutputSize ?? CompactionThreshold.DefaultReserveTokens));
        return tokens >= usable
            ? "More than this model can read, so only its own limit shortens the conversation."
            : $"About {Math.Max(1L, tokens * 100L / usable)}% of what this model can read.";
    }

    #endregion
}
