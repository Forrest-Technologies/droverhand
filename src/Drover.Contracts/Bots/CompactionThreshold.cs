namespace Drover.Contracts.Bots;

/// <summary>
/// Where a long conversation starts being shortened, worked out one way for the server that does it and the screens
/// that tell a person where that is. A token count the person gave wins; otherwise a share of the model's usable input,
/// which is its context less the room kept for the answer.
/// </summary>
public static class CompactionThreshold
{

    #region Constants

    /// <summary>The share of the model's usable input at which shortening starts when a bot says nothing else.</summary>
    public const int DefaultPercent = 50;

    /// <summary>The newest messages left alone when a bot says nothing else.</summary>
    public const int DefaultKeepRecentMessages = 6;

    /// <summary>The room kept for the answer when neither the bot nor the model says how long it may be.</summary>
    public const int DefaultReserveTokens = 4096;

    public const int MaxPercent = 100;

    public const int MaxTokens = 10_000_000;

    #endregion

    #region Public Methods

    /// <summary>
    /// The token count at which shortening starts, or null when it cannot be known: no count was given and the model's
    /// context is not known, or is no larger than the room kept for the answer. Never below one.
    /// </summary>
    public static int? Tokens(int? atTokens, int? atPercent, int? contextTokens, int? maxOutputTokens)
    {
        if (atTokens is > 0)
        {
            return atTokens;
        }

        if (contextTokens is not > 0)
        {
            return null;
        }

        var usable = contextTokens.Value - (long)(maxOutputTokens is > 0 ? maxOutputTokens.Value : DefaultReserveTokens);

        if (usable <= 0)
        {
            return null;
        }

        var percent = atPercent is > 0 and <= MaxPercent ? atPercent.Value : DefaultPercent;
        return (int)Math.Max(1L, usable * percent / 100);
    }

    #endregion
}
