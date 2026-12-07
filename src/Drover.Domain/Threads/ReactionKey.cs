namespace Drover.Domain.Threads;

/// <summary>
/// The reaction keys this build accepts, in the order the reaction bar offers them. A key means nothing to the server
/// unless another issue gives it a meaning. Any other key is refused, never stored.
/// </summary>
public static class ReactionKey
{
    #region Constants

    public const string Love = "love";

    public const string Good = "good";

    public const string Bad = "bad";

    public const string Laugh = "laugh";

    public const string Emphasis = "emphasis";

    public const string Question = "question";

    #endregion

    #region Public Methods

    /// <summary>Every key, in the order the bar offers them.</summary>
    public static IReadOnlyList<string> All => [Love, Good, Bad, Laugh, Emphasis, Question];

    /// <summary>True for a key this build accepts.</summary>
    public static bool IsAccepted(string key) => key is Love or Good or Bad or Laugh or Emphasis or Question;

    /// <summary>The key that excludes <paramref name="key"/>, when one does: good and bad cannot both be the person's.</summary>
    public static string? Opposite(string key) => key switch
    {
        Good => Bad,
        Bad => Good,
        _ => null,
    };

    #endregion
}
